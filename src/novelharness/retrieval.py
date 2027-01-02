"""Chunking and local hybrid retrieval (SQLite FTS5 BM25 + optional embeddings)."""
from __future__ import annotations

import functools
import hashlib
import math
import re
import sqlite3
import threading
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .errors import ValidationError
from .frontmatter import parse_text, read_doc
from .story import Story
from .textutil import VI_STOPWORDS, normalize_text, words
from .tokens import estimate_tokens

SCHEMA_VERSION = 2
MAX_CHUNK_TOKENS = 500
HARD_CHUNK_LIMIT = 600
HEADING_RE = re.compile(r"^#{2,6}\s+(.+)$", re.MULTILINE)
CHAPTER_RE = re.compile(r"^chapters/ch-\d{3}\.md$")

_ARC_RE = re.compile(r"^outline/arcs/[^/]+\.md$")
_BEATS_RE = re.compile(r"^outline/chapters/[^/]+\.beats\.md$")
_CHAPTER_OFFICIAL_RE = re.compile(r"^chapters/ch-(\d{3,})\.md$")
_CHAPTER_DRAFT_RE = re.compile(r"^chapters/ch-(\d{3,})\.draft\.md$")
_EVENT_RE = re.compile(r"^events/[^/]+\.md$")
_NOTE_RE = re.compile(r"^notes/[^/]+\.md$")
_STATE_RE = re.compile(r"^state/[^/]+\.md$")
_CHAT_RE = re.compile(r"^ai/chats/[^/]+\.md$")


@dataclass
class Chunk:
    id: str
    path: str
    heading: str
    text: str
    tokens: int
    kind: str = "doc"
    is_canon: bool = True


@dataclass
class ChunkHit:
    chunk: Chunk
    score: float


@dataclass
class SearchFile:
    rel: str
    kind: str
    is_canon: bool
    chunk_kind: str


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


def is_pipeline_canon(rel: str, kind: str) -> bool:
    """Chunk thuộc tập canon mà pipeline viết/viết lại được phép dùng."""
    return kind in {"bible", "arc", "chapter"} and rel != "bible/timeline.md"


def _decode_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("utf-8-sig", errors="replace")


def _fallback_body(text: str) -> str:
    """Bỏ khối frontmatter hỏng một cách thô để vẫn index được phần thân."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[i + 1:])
    return text


def _body_from_text(text: str) -> str:
    try:
        return parse_text(text).body
    except Exception:
        return _fallback_body(text)


def _event_is_canon(path: Path) -> bool:
    try:
        doc = read_doc(path)
    except Exception:
        return False
    return doc.meta.get("status") == "canon"


def _classify_all(rel: str, path: Path) -> SearchFile:
    if rel.startswith("bible/"):
        return SearchFile(rel, "bible", True, "doc")
    if _ARC_RE.match(rel):
        return SearchFile(rel, "arc", True, "doc")
    if _BEATS_RE.match(rel):
        return SearchFile(rel, "beats", False, "doc")
    match = _CHAPTER_OFFICIAL_RE.match(rel)
    if match and int(match.group(1)) > 0:
        return SearchFile(rel, "chapter", True, "chapter")
    match = _CHAPTER_DRAFT_RE.match(rel)
    if match and int(match.group(1)) > 0:
        return SearchFile(rel, "draft", False, "chapter")
    if _EVENT_RE.match(rel):
        return SearchFile(rel, "event", _event_is_canon(path), "doc")
    if _NOTE_RE.match(rel):
        return SearchFile(rel, "note", False, "doc")
    if _STATE_RE.match(rel):
        return SearchFile(rel, "state", False, "doc")
    if _CHAT_RE.match(rel):
        return SearchFile(rel, "chat", False, "doc")
    return SearchFile(rel, "doc", False, "doc")


def iter_scope_files(story: Story, scope: str = "canon") -> list[SearchFile]:
    if scope not in ("canon", "all"):
        raise ValidationError(f"Phạm vi tìm kiếm không hợp lệ: {scope}")
    root = story.root
    if not root.exists():
        return []
    result: list[SearchFile] = []
    for path in root.rglob("*.md"):
        if not path.is_file():
            continue
        rel = story.rel(path)
        if rel == "index.md" or rel.endswith(".report.md"):
            continue
        if scope == "all":
            result.append(_classify_all(rel, path))
            continue
        if rel == "bible/timeline.md":
            continue
        if rel.startswith("bible/"):
            result.append(SearchFile(rel, "bible", True, "doc"))
        elif _ARC_RE.match(rel):
            result.append(SearchFile(rel, "arc", True, "doc"))
        else:
            match = _CHAPTER_OFFICIAL_RE.match(rel)
            if match and int(match.group(1)) > 0:
                result.append(SearchFile(rel, "chapter", True, "chapter"))
    result.sort(key=lambda item: item.rel)
    return result


def iter_indexable_files(story: Story) -> list[tuple[str, str]]:
    return [(item.rel, item.chunk_kind) for item in iter_scope_files(story, "canon")]


def _result_title(chunk: Chunk) -> str:
    heading = (chunk.heading or "").strip()
    if heading:
        return heading
    for line in chunk.text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        cleaned = stripped.lstrip("#").strip()
        if cleaned:
            return cleaned
    return Path(chunk.path).stem


def _snippet(text: str, query: str, width: int = 240) -> str:
    flat = " ".join(text.split())
    if not flat:
        return ""
    folded = flat.lower()
    position = -1
    for token in re.findall(r"\w+", query.lower()):
        found = folded.find(token)
        if found >= 0:
            position = found
            break
    start = 0 if position < 0 else max(0, position - 70)
    end = min(len(flat), start + width)
    if end - start < width:
        start = max(0, end - width)
    snippet = flat[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(flat):
        snippet = snippet + "…"
    return snippet


def result_item(hit: ChunkHit, *, query: str) -> dict:
    chunk = hit.chunk
    return {
        "path": chunk.path,
        "title": _result_title(chunk),
        "kind": chunk.kind,
        "snippet": _snippet(chunk.text, query),
        "score": round(float(hit.score), 4),
        "is_canon": bool(chunk.is_canon),
    }


_SCHEMA_SQL = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE files(
    path TEXT PRIMARY KEY,
    mtime_ns INTEGER,
    size INTEGER,
    hash TEXT,
    kind TEXT,
    is_canon INTEGER
);
CREATE TABLE chunks(
    id TEXT PRIMARY KEY,
    path TEXT,
    heading TEXT,
    text TEXT,
    tokens INTEGER,
    kind TEXT,
    is_canon INTEGER
);
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    id UNINDEXED, text, tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE vectors(
    id TEXT, model TEXT, vec BLOB, PRIMARY KEY(id, model)
);
"""


def _locked(method):
    """Serialize access to one shared SQLite connection across request threads."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class SearchIndex:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # SearchIndex is cached in SearchCache and used from FastAPI threadpool /
        # SSE worker threads; SQLite serialized mode (threadsafety=3) allows this,
        # and every connection-touching method is guarded by self._lock.
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.last_warning: str | None = None
        self._init_schema()

    @_locked
    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        version: str | None = None
        try:
            row = cur.execute(
                "SELECT value FROM meta WHERE key='schema_version'"
            ).fetchone()
            version = row[0] if row else None
        except sqlite3.OperationalError:
            version = None
        if version == str(SCHEMA_VERSION):
            return
        # Schema cũ (hoặc DB rác): cache xoá được -> bỏ toàn bộ bảng rồi tạo lại.
        cur.execute("DROP TABLE IF EXISTS chunks_fts")
        remaining = [
            r[0]
            for r in cur.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        for name in remaining:
            cur.execute(f'DROP TABLE IF EXISTS "{name}"')
        cur.executescript(_SCHEMA_SQL)
        cur.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self.conn.commit()

    @_locked
    def close(self) -> None:
        self.conn.close()

    @_locked
    def _delete_path(self, cur: sqlite3.Cursor, path: str) -> None:
        ids = [r[0] for r in cur.execute(
            "SELECT id FROM chunks WHERE path=?", (path,)
        ).fetchall()]
        for cid in ids:
            cur.execute("DELETE FROM chunks_fts WHERE id=?", (cid,))
            cur.execute("DELETE FROM vectors WHERE id=?", (cid,))
        cur.execute("DELETE FROM chunks WHERE path=?", (path,))
        cur.execute("DELETE FROM files WHERE path=?", (path,))

    @_locked
    def rebuild(self, story: Story) -> int:
        cur = self.conn.cursor()
        cur.execute("DELETE FROM chunks")
        cur.execute("DELETE FROM chunks_fts")
        cur.execute("DELETE FROM vectors")
        cur.execute("DELETE FROM files")
        self.conn.commit()
        self.ensure(story)
        row = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()
        return int(row[0]) if row is not None else 0

    @_locked
    def ensure(self, story: Story) -> int:
        scope_files = iter_scope_files(story, "all")
        current = {item.rel: item for item in scope_files}
        existing = {
            r["path"]: r
            for r in self.conn.execute(
                "SELECT path, mtime_ns, size, hash FROM files"
            ).fetchall()
        }
        cur = self.conn.cursor()
        changed = 0

        for path in sorted(set(existing) - set(current)):
            self._delete_path(cur, path)
            changed += 1

        for rel in sorted(current):
            item = current[rel]
            full = story.resolve(rel)
            try:
                st = full.stat()
                raw = full.read_bytes()
            except OSError:
                if rel in existing:
                    self._delete_path(cur, rel)
                    changed += 1
                continue
            text = _decode_text(raw)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            row = existing.get(rel)
            if (
                row is not None
                and row["mtime_ns"] == st.st_mtime_ns
                and row["size"] == st.st_size
                and row["hash"] == digest
            ):
                continue
            self._delete_path(cur, rel)
            body = _body_from_text(text)
            for ch in chunk_text(rel, body, kind=item.chunk_kind):
                ch.kind = item.kind
                ch.is_canon = item.is_canon
                cur.execute(
                    "INSERT OR REPLACE INTO chunks"
                    "(id, path, heading, text, tokens, kind, is_canon) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        ch.id, ch.path, ch.heading, ch.text, ch.tokens,
                        ch.kind, 1 if ch.is_canon else 0,
                    ),
                )
                cur.execute(
                    "INSERT INTO chunks_fts(id, text) VALUES (?, ?)",
                    (ch.id, ch.text),
                )
            cur.execute(
                "INSERT OR REPLACE INTO files"
                "(path, mtime_ns, size, hash, kind, is_canon) "
                "VALUES (?,?,?,?,?,?)",
                (
                    rel, st.st_mtime_ns, st.st_size, digest,
                    item.kind, 1 if item.is_canon else 0,
                ),
            )
            changed += 1

        self.conn.commit()
        return changed

    @staticmethod
    def _scope_filter(scope: str, canon_only: bool) -> str:
        clauses: list[str] = []
        if scope == "canon":
            clauses.append(
                "c.kind IN ('bible','arc','chapter') AND c.path != 'bible/timeline.md'"
            )
        if canon_only:
            clauses.append("c.is_canon = 1")
        if not clauses:
            return ""
        return " AND " + " AND ".join(clauses)

    @staticmethod
    def _chunk_allowed(chunk: Chunk, scope: str, canon_only: bool) -> bool:
        if scope == "canon" and not is_pipeline_canon(chunk.path, chunk.kind):
            return False
        if canon_only and not chunk.is_canon:
            return False
        return True

    @_locked
    def _bm25(self, tokens: list[str], limit: int, exclude: set[str], *,
              scope: str = "canon", canon_only: bool = False) -> list[ChunkHit]:
        match = " OR ".join(f'"{w}"' for w in tokens)
        fetch = max(limit * 3, 30)
        extra = self._scope_filter(scope, canon_only)
        rows = self.conn.execute(
            "SELECT c.*, bm25(chunks_fts) AS rank FROM chunks_fts "
            "JOIN chunks c ON c.id = chunks_fts.id "
            f"WHERE chunks_fts MATCH ?{extra} "
            "ORDER BY rank LIMIT ?",
            (match, fetch + len(exclude)),
        ).fetchall()
        hits: list[ChunkHit] = []
        for row in rows:
            if row["path"] in exclude:
                continue
            chunk = Chunk(
                row["id"], row["path"], row["heading"], row["text"], row["tokens"],
                row["kind"], bool(row["is_canon"]),
            )
            hits.append(ChunkHit(chunk, -float(row["rank"])))
        hits.sort(key=lambda h: (-h.score, h.chunk.id))
        return hits[: max(limit * 3, 30)]

    @_locked
    def _read_chunks(self) -> dict[str, Chunk]:
        rows = self.conn.execute("SELECT * FROM chunks").fetchall()
        return {
            r["id"]: Chunk(
                r["id"], r["path"], r["heading"], r["text"], r["tokens"],
                r["kind"], bool(r["is_canon"]),
            )
            for r in rows
        }

    @_locked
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

    @_locked
    def _semantic(self, tokens: list[str] | None, query: str, embedder: Callable[[list[str]], list[list[float]]],
                  model: str, limit: int, exclude: set[str], *,
                  scope: str = "canon", canon_only: bool = False) -> list[ChunkHit]:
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
            if not self._chunk_allowed(chunk, scope, canon_only):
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

    @_locked
    def search(self, query: str, *, exclude: set[str] | None = None, limit: int = 10,
               embedder: Callable[[list[str]], list[list[float]]] | None = None,
               embed_model: str = "", scope: str = "canon",
               canon_only: bool = False) -> list[ChunkHit]:
        if scope not in ("canon", "all"):
            raise ValidationError(f"Phạm vi tìm kiếm không hợp lệ: {scope}")
        self.last_warning = None
        exclude_set = set(exclude or ())
        tokens = [w for w in words(query) if w not in VI_STOPWORDS][:30]
        if not tokens:
            return []
        bm_hits = self._bm25(
            tokens, limit, exclude_set, scope=scope, canon_only=canon_only
        )
        sem_hits: list[ChunkHit] | None = None
        if embedder is not None and embed_model:
            try:
                sem_hits = self._semantic(
                    tokens, query, embedder, embed_model, limit, exclude_set,
                    scope=scope, canon_only=canon_only,
                )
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
