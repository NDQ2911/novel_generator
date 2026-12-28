"""Chunking and local hybrid retrieval (SQLite FTS5 BM25 + optional embeddings)."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .frontmatter import read_doc
from .story import Story
from .textutil import VI_STOPWORDS, normalize_text, words
from .tokens import estimate_tokens

MAX_CHUNK_TOKENS = 500
HARD_CHUNK_LIMIT = 600
HEADING_RE = re.compile(r"^#{2,6}\s+(.+)$", re.MULTILINE)
CHAPTER_RE = re.compile(r"^chapters/ch-\d{3}\.md$")


@dataclass
class Chunk:
    id: str
    path: str
    heading: str
    text: str
    tokens: int


@dataclass
class ChunkHit:
    chunk: Chunk
    score: float


def _split_paragraphs(text: str) -> list[str]:
    parts = re.split(r"\n\s*\n", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _split_long_paragraph(paragraph: str, limit: int) -> list[str]:
    """Chia một đoạn quá dài thành các mảnh theo từ, mỗi mảnh <= limit token."""
    words_list = paragraph.split()
    pieces: list[str] = []
    current: list[str] = []
    for w in words_list:
        candidate = " ".join(current + [w])
        if current and estimate_tokens(candidate) > limit:
            pieces.append(" ".join(current))
            current = [w]
        else:
            current.append(w)
    if current:
        pieces.append(" ".join(current))
    return pieces or [paragraph]


def _chunk_doc(path: str, text: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    matches = list(HEADING_RE.finditer(text))
    sections: list[tuple[str, str, str]] = []  # (heading, heading_line, body_text)
    first_start = matches[0].start() if matches else len(text)
    preamble = text[:first_start].strip()
    if preamble:
        sections.append(("", "", preamble))
    for i, m in enumerate(matches):
        heading = m.group(1).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()
        if not body:
            continue
        sections.append((heading, m.group(0).strip(), body))

    i = 0
    for heading, heading_line, body in sections:
        if heading == "":
            first_prefix = ""
            cont_prefix = ""
        else:
            first_prefix = heading_line
            cont_prefix = f"## {heading} (tiếp)"
        section_text = (first_prefix + "\n" + body) if first_prefix else body
        if estimate_tokens(section_text) <= HARD_CHUNK_LIMIT:
            chunks.append(Chunk(f"{path}#{i}", path, heading, section_text, estimate_tokens(section_text)))
            i += 1
            continue
        produced = _chunk_section(path, heading, first_prefix, cont_prefix, body, i)
        chunks.extend(produced)
        i += len(produced)
    return chunks


def _chunk_section(path: str, heading: str, first_prefix: str, cont_prefix: str,
                   body: str, start_index: int) -> list[Chunk]:
    paragraphs: list[str] = []
    for p in _split_paragraphs(body):
        if estimate_tokens(p) > MAX_CHUNK_TOKENS - 50:
            paragraphs.extend(_split_long_paragraph(p, MAX_CHUNK_TOKENS - 80))
        else:
            paragraphs.append(p)
    chunks: list[Chunk] = []
    index = start_index
    pieces: list[str] = []
    current_prefix = first_prefix

    def render(prefix: str, items: list[str]) -> str:
        joined = "\n\n".join(items)
        return f"{prefix}\n{joined}" if prefix else joined

    def flush() -> None:
        nonlocal pieces, current_prefix, index
        if not pieces:
            return
        full = render(current_prefix, pieces).strip()
        if full:
            chunks.append(Chunk(f"{path}#{index}", path, heading, full, estimate_tokens(full)))
            index += 1
        pieces = []
        current_prefix = cont_prefix

    for paragraph in paragraphs:
        if pieces and estimate_tokens(render(current_prefix, pieces + [paragraph])) > MAX_CHUNK_TOKENS:
            flush()
        # nếu một đoạn đơn lẻ vẫn vượt sau khi đã chẻ, chẻ tiếp theo từ
        if not pieces and estimate_tokens(render(current_prefix, [paragraph])) > MAX_CHUNK_TOKENS:
            for sub in _split_long_paragraph(paragraph, MAX_CHUNK_TOKENS // 2):
                if pieces and estimate_tokens(render(current_prefix, pieces + [sub])) > MAX_CHUNK_TOKENS:
                    flush()
                pieces.append(sub)
            continue
        pieces.append(paragraph)
    flush()
    return chunks


def _chunk_chapter(path: str, text: str) -> list[Chunk]:
    paragraphs: list[str] = []
    for p in _split_paragraphs(text):
        if estimate_tokens(p) > MAX_CHUNK_TOKENS:
            paragraphs.extend(_split_long_paragraph(p, MAX_CHUNK_TOKENS - 50))
        else:
            paragraphs.append(p)
    chunks: list[Chunk] = []
    pieces: list[str] = []
    index = 0

    def flush() -> None:
        nonlocal pieces, index
        if not pieces:
            return
        full = "\n\n".join(pieces).strip()
        if full:
            chunks.append(Chunk(f"{path}#p{index}", path, "", full, estimate_tokens(full)))
            index += 1
        pieces = []

    for p in paragraphs:
        if pieces and estimate_tokens("\n\n".join(pieces + [p])) > MAX_CHUNK_TOKENS:
            flush()
        pieces.append(p)
    flush()
    return chunks


def chunk_text(path: str, text: str, *, kind: str = "doc") -> list[Chunk]:
    if kind == "doc":
        return _chunk_doc(path, text)
    if kind == "chapter":
        return _chunk_chapter(path, text)
    raise ValueError(f"kind không hợp lệ: {kind}")


def iter_indexable_files(story: Story) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    root = story.root
    bible = root / "bible"
    if bible.exists():
        for p in sorted(bible.rglob("*.md")):
            result.append((story.rel(p), "doc"))
    arcs = root / "outline" / "arcs"
    if arcs.exists():
        for p in sorted(arcs.glob("*.md")):
            result.append((story.rel(p), "doc"))
    chapters = root / "chapters"
    if chapters.exists():
        for p in sorted(chapters.glob("ch-*.md")):
            if CHAPTER_RE.match(story.rel(p)):
                result.append((story.rel(p), "chapter"))
    result.sort(key=lambda item: item[0])
    return result


class SearchIndex:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.last_warning: str | None = None
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS chunks(
                id TEXT PRIMARY KEY, path TEXT, heading TEXT, text TEXT, tokens INTEGER
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                id UNINDEXED, text, tokenize='unicode61 remove_diacritics 2'
            );
            CREATE TABLE IF NOT EXISTS vectors(
                id TEXT, model TEXT, vec BLOB, PRIMARY KEY(id, model)
            );
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def _signature(self, story: Story) -> str:
        items = []
        for rel, _kind in iter_indexable_files(story):
            p = story.resolve(rel)
            try:
                st = p.stat()
            except OSError:
                continue
            items.append((rel, st.st_size, st.st_mtime_ns))
        return json.dumps(items, ensure_ascii=False)

    def rebuild(self, story: Story) -> int:
        cur = self.conn.cursor()
        cur.execute("DELETE FROM chunks")
        cur.execute("DELETE FROM chunks_fts")
        cur.execute("DELETE FROM vectors")
        count = 0
        for rel, kind in iter_indexable_files(story):
            try:
                doc = read_doc(story.resolve(rel))
            except Exception:
                continue
            for ch in chunk_text(rel, doc.body, kind=kind):
                cur.execute(
                    "INSERT OR REPLACE INTO chunks(id, path, heading, text, tokens) VALUES (?,?,?,?,?)",
                    (ch.id, ch.path, ch.heading, ch.text, ch.tokens),
                )
                cur.execute("INSERT INTO chunks_fts(id, text) VALUES (?, ?)", (ch.id, ch.text))
                count += 1
        cur.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('signature', ?)",
            (self._signature(story),),
        )
        self.conn.commit()
        return count

    def ensure(self, story: Story) -> None:
        row = self.conn.execute("SELECT value FROM meta WHERE key='signature'").fetchone()
        current = self._signature(story)
        if row is None or row["value"] != current:
            self.rebuild(story)

    def _bm25(self, tokens: list[str], limit: int, exclude: set[str]) -> list[ChunkHit]:
        match = " OR ".join(f'"{w}"' for w in tokens)
        fetch = max(limit * 3, 30)
        rows = self.conn.execute(
            "SELECT c.*, bm25(chunks_fts) AS rank FROM chunks_fts "
            "JOIN chunks c ON c.id = chunks_fts.id WHERE chunks_fts MATCH ? "
            "ORDER BY rank LIMIT ?",
            (match, fetch + len(exclude)),
        ).fetchall()
        hits: list[ChunkHit] = []
        for row in rows:
            if row["path"] in exclude:
                continue
            chunk = Chunk(row["id"], row["path"], row["heading"], row["text"], row["tokens"])
            hits.append(ChunkHit(chunk, -float(row["rank"])))
        hits.sort(key=lambda h: (-h.score, h.chunk.id))
        return hits[: max(limit * 3, 30)]

    def _read_chunks(self) -> dict[str, Chunk]:
        rows = self.conn.execute("SELECT * FROM chunks").fetchall()
        return {
            r["id"]: Chunk(r["id"], r["path"], r["heading"], r["text"], r["tokens"]) for r in rows
        }

    def _ensure_vectors(self, embedder: Callable[[list[str]], list[list[float]]], model: str) -> None:
        chunks = self._read_chunks()
        have = {r["id"] for r in self.conn.execute("SELECT id FROM vectors WHERE model=?", (model,))}
        missing = [c for cid, c in chunks.items() if cid not in have]
        if not missing:
            return
        for start in range(0, len(missing), 32):
            batch = missing[start:start + 32]
            texts = [f"{c.heading}\n{c.text}" for c in batch]
            vectors = embedder(texts)
            cur = self.conn.cursor()
            for c, vec in zip(batch, vectors):
                cur.execute(
                    "INSERT OR REPLACE INTO vectors(id, model, vec) VALUES (?,?,?)",
                    (c.id, model, array("f", [float(x) for x in vec]).tobytes()),
                )
            self.conn.commit()

    def _semantic(self, tokens: list[str] | None, query: str, embedder: Callable[[list[str]], list[list[float]]],
                  model: str, limit: int, exclude: set[str]) -> list[ChunkHit]:
        self._ensure_vectors(embedder, model)
        query_vec = embedder([query])[0]
        qn = math.sqrt(sum(x * x for x in query_vec)) or 1.0
        chunks = self._read_chunks()
        rows = self.conn.execute("SELECT id, vec FROM vectors WHERE model=?", (model,)).fetchall()
        scored: list[ChunkHit] = []
        for row in rows:
            cid = row["id"]
            chunk = chunks.get(cid)
            if chunk is None or chunk.path in exclude:
                continue
            vec = array("f")
            vec.frombytes(row["vec"])
            if len(vec) != len(query_vec):
                continue
            dot = sum(a * b for a, b in zip(vec, query_vec))
            norm = math.sqrt(sum(a * a for a in vec)) or 1.0
            cos = dot / (norm * qn)
            if cos > 0:
                scored.append(ChunkHit(chunk, cos))
        scored.sort(key=lambda h: (-h.score, h.chunk.id))
        return scored[: max(limit * 3, 30)]

    def search(self, query: str, *, exclude: set[str] | None = None, limit: int = 10,
               embedder: Callable[[list[str]], list[list[float]]] | None = None,
               embed_model: str = "") -> list[ChunkHit]:
        self.last_warning = None
        exclude_set = set(exclude or ())
        tokens = [w for w in words(query) if w not in VI_STOPWORDS][:30]
        if not tokens:
            return []
        bm_hits = self._bm25(tokens, limit, exclude_set)
        sem_hits: list[ChunkHit] | None = None
        if embedder is not None and embed_model:
            try:
                sem_hits = self._semantic(tokens, query, embedder, embed_model, limit, exclude_set)
            except Exception as e:  # noqa: BLE001 - fallback an toàn theo spec
                self.last_warning = f"Bỏ qua tìm kiếm ngữ nghĩa: {e}"
                sem_hits = None
        if sem_hits is None:
            return bm_hits[:limit]
        scores: dict[str, float] = {}
        chunks: dict[str, Chunk] = {}
        for rank, hit in enumerate(bm_hits, start=1):
            scores[hit.chunk.id] = scores.get(hit.chunk.id, 0.0) + 1.0 / (60 + rank)
            chunks[hit.chunk.id] = hit.chunk
        for rank, hit in enumerate(sem_hits, start=1):
            scores[hit.chunk.id] = scores.get(hit.chunk.id, 0.0) + 1.0 / (60 + rank)
            chunks[hit.chunk.id] = hit.chunk
        fused = [ChunkHit(chunks[cid], score) for cid, score in scores.items()]
        fused.sort(key=lambda h: (-h.score, h.chunk.id))
        return fused[:limit]
