from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Config
from .frontmatter import read_doc, write_text_atomic
from .story import Story
from .tokens import estimate_tokens

ENTITY_KINDS = {"character", "location", "item", "faction"}
_CORE_ORDER = ("premise", "world", "style", "rules", "timeline")
_CORE_TITLES = {
    "premise": "Tiền đề",
    "world": "Thế giới",
    "style": "Văn phong",
    "rules": "Quy tắc",
    "timeline": "Dòng thời gian",
}
_CHAPTER_RE = re.compile(r"^ch-(\d{3})\.md$")


@dataclass
class IndexEntry:
    path: str
    kind: str
    title: str
    aliases: list[str]
    description: str
    chapter: int | None = None


def _first_line(body: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def _collect_bible(story: Story) -> tuple[list[IndexEntry], list[IndexEntry]]:
    core: list[IndexEntry] = []
    entities: list[IndexEntry] = []
    bible = story.root / "bible"
    if not bible.exists():
        return core, entities
    for path in sorted(bible.rglob("*.md"), key=lambda p: p.relative_to(story.root).as_posix()):
        rel = path.relative_to(story.root).as_posix()
        parts = Path(rel).parts
        is_top = len(parts) == 2 and rel.startswith("bible/")
        stem = path.stem
        doc = read_doc(path)
        meta = doc.meta
        if is_top and stem in _CORE_ORDER:
            core.append(
                IndexEntry(
                    path=rel,
                    kind="core",
                    title=str(meta.get("name") or _CORE_TITLES[stem]),
                    aliases=[],
                    description=str(meta.get("description") or ""),
                )
            )
            continue
        kind = meta.get("type")
        if kind not in ENTITY_KINDS:
            continue
        raw_aliases = meta.get("aliases")
        if isinstance(raw_aliases, str):
            aliases = [raw_aliases]
        elif isinstance(raw_aliases, list):
            aliases = [a for a in raw_aliases if isinstance(a, str) and a.strip()]
        else:
            aliases = []
        entities.append(
            IndexEntry(
                path=rel,
                kind=str(kind),
                title=str(meta.get("name") or stem),
                aliases=aliases,
                description=str(meta.get("description") or ""),
            )
        )
    order = {name: i for i, name in enumerate(_CORE_ORDER)}
    core.sort(key=lambda e: order.get(Path(e.path).stem, len(order)))
    entities.sort(key=lambda e: e.path)
    return core, entities


def _collect_arcs(story: Story) -> list[IndexEntry]:
    arcs: list[IndexEntry] = []
    arc_dir = story.root / "outline" / "arcs"
    if not arc_dir.exists():
        return arcs
    for path in sorted(arc_dir.glob("*.md"), key=lambda p: p.as_posix()):
        rel = path.relative_to(story.root).as_posix()
        doc = read_doc(path)
        meta = doc.meta
        description = str(meta.get("description") or _first_line(doc.body))
        arcs.append(
            IndexEntry(
                path=rel,
                kind="arc",
                title=str(meta.get("title") or path.stem),
                aliases=[],
                description=description,
            )
        )
    return arcs


def _collect_chapters(story: Story) -> list[IndexEntry]:
    chapters: list[IndexEntry] = []
    chapter_dir = story.root / "chapters"
    if not chapter_dir.exists():
        return chapters
    for path in sorted(chapter_dir.glob("*.md"), key=lambda p: p.name):
        match = _CHAPTER_RE.match(path.name)
        if not match:
            continue
        rel = path.relative_to(story.root).as_posix()
        doc = read_doc(path)
        meta = doc.meta
        try:
            n = int(meta.get("chapter", int(match.group(1))))
        except (TypeError, ValueError):
            n = int(match.group(1))
        description = meta.get("summary")
        if not description:
            description = _first_line(doc.body)[:120]
        chapters.append(
            IndexEntry(
                path=rel,
                kind="chapter",
                title=str(meta.get("title") or f"Chương {n}"),
                aliases=[],
                description=str(description),
                chapter=n,
            )
        )
    chapters.sort(key=lambda e: (e.chapter if e.chapter is not None else 0, e.path))
    return chapters


def collect_entries(story: Story) -> list[IndexEntry]:
    core, entities = _collect_bible(story)
    arcs = _collect_arcs(story)
    chapters = _collect_chapters(story)
    return core + entities + arcs + chapters


def _render_line(entry: IndexEntry, *, with_description: bool) -> str:
    title = entry.title
    if entry.kind == "chapter" and entry.chapter is not None:
        prefix = f"Chương {entry.chapter}"
        if not title.startswith(prefix):
            title = f"{prefix}: {title}"
    line = f"- {entry.path} — {title}"
    if entry.aliases:
        line += f" ({', '.join(entry.aliases)})"
    if with_description and entry.description:
        line += f": {entry.description}"
    return line


def _render_lines(entries: list[IndexEntry], *, with_description: bool) -> str:
    lines = [_render_line(e, with_description=with_description) for e in entries]
    return "\n".join(lines) + ("\n" if lines else "")


def render_index(entries: list[IndexEntry], max_tokens: int) -> str:
    if not entries:
        return ""
    text = _render_lines(entries, with_description=True)
    if estimate_tokens(text) <= max_tokens:
        return text
    text = _render_lines(entries, with_description=False)
    if estimate_tokens(text) <= max_tokens:
        return text
    chapters = [e for e in entries if e.kind == "chapter"]
    if len(chapters) > 30:
        keep = {id(e) for e in sorted(chapters, key=lambda e: e.chapter or 0)[-30:]}
        trimmed = [e for e in entries if e.kind != "chapter" or id(e) in keep]
        text = _render_lines(trimmed, with_description=False)
    return text


def rebuild_index(story: Story, cfg: Config) -> str:
    entries = collect_entries(story)
    text = render_index(entries, cfg.budget.index_tokens)
    write_text_atomic(story.index_md, text)
    cache_path = cfg.cache_dir / "index.json"
    payload = json.dumps([asdict(e) for e in entries], ensure_ascii=False, indent=2)
    write_text_atomic(cache_path, payload + "\n")
    return text
