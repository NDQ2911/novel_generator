"""Route cốt truyện/chương: outline, beats, chapters, draft, report, pending, search."""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder

from ..checks import CheckResult, read_report
from ..errors import HarnessError, NotFoundError, ValidationError
from ..filetx import write_file_safe
from ..finalize import load_pending
from ..frontmatter import Doc, dump_text, read_doc
from ..index import rebuild_index
from ..library import validate_slug
from ..notes import list_notes
from ..retrieval import result_item
from ..story import Story
from ..writer import count_words
from .deps import ServerState

router = APIRouter(prefix="/api")

_BEAT_FILE_RE = re.compile(r"^ch-(\d{3,})\.beats\.md$")
_OFFICIAL_FILE_RE = re.compile(r"^ch-(\d{3,})\.md$")
_DRAFT_FILE_RE = re.compile(r"^ch-(\d{3,})\.draft\.md$")


def _services(request: Request) -> ServerState:
    return request.app.state.services


def _require_positive(n: int) -> None:
    if n <= 0:
        raise ValidationError("Số chương phải là số nguyên dương.")


def _beat_rel(n: int) -> str:
    return f"outline/chapters/ch-{n:03d}.beats.md"


def _official_rel(n: int) -> str:
    return f"chapters/ch-{n:03d}.md"


def _draft_rel(n: int) -> str:
    return f"chapters/ch-{n:03d}.draft.md"


def _default_beat_meta(n: int) -> dict[str, Any]:
    return {
        "chapter": n,
        "title": "",
        "pov": "",
        "target_words": 2000,
        "status": "planned",
    }


def _iter_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    try:
        return sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError:
        return []


def _scan_chapter_files(story: Story) -> tuple[set[int], set[int], set[int]]:
    """Quét số chương có beat / chính thức / nháp; bỏ qua file tên không hợp lệ."""
    beats: set[int] = set()
    official: set[int] = set()
    drafts: set[int] = set()
    for path in _iter_files(story.root / "outline" / "chapters"):
        if not path.is_file():
            continue
        match = _BEAT_FILE_RE.match(path.name)
        if match and int(match.group(1)) > 0:
            beats.add(int(match.group(1)))
    for path in _iter_files(story.root / "chapters"):
        if not path.is_file():
            continue
        match = _OFFICIAL_FILE_RE.match(path.name)
        if match and int(match.group(1)) > 0:
            official.add(int(match.group(1)))
            continue
        match = _DRAFT_FILE_RE.match(path.name)
        if match and int(match.group(1)) > 0:
            drafts.add(int(match.group(1)))
    return beats, official, drafts


def _try_read_doc(path: Path) -> Doc | None:
    if not path.is_file():
        return None
    try:
        return read_doc(path)
    except (HarnessError, OSError, UnicodeDecodeError, ValueError):
        return None


def _read_doc_or_validation(path: Path, label: str) -> Doc:
    try:
        return read_doc(path)
    except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValidationError(f"{label} hỏng hoặc không đọc được: {exc}") from exc


def _doc_title(doc: Doc | None) -> str | None:
    if doc is None:
        return None
    raw = doc.meta.get("title")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _outline_title(n: int, beat_doc: Doc | None, final_doc: Doc | None) -> str:
    return _doc_title(beat_doc) or _doc_title(final_doc) or f"Chương {n}"


def _chapter_title(
    n: int,
    beat_doc: Doc | None,
    official_doc: Doc | None,
    draft_doc: Doc | None,
) -> str:
    return (
        _doc_title(beat_doc)
        or _doc_title(official_doc)
        or _doc_title(draft_doc)
        or f"Chương {n}"
    )


def _pending_sort_key(key: str) -> tuple[int, int, str]:
    if key.isascii() and key.isdigit():
        try:
            return (0, int(key), key)
        except ValueError:
            pass
    return (1, 0, key)


# ---------------------------------------------------------------------------
# Outline: arcs
# ---------------------------------------------------------------------------


def _arc_payload(slug: str, doc: Doc) -> dict:
    meta = jsonable_encoder(doc.meta)
    raw_title = meta.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else slug
    return {
        "slug": slug,
        "title": title,
        "meta": meta,
        "body": doc.body,
        "path": f"outline/arcs/{slug}.md",
    }


def _list_arcs(story: Story) -> tuple[list[dict], set[str]]:
    arcs: list[dict] = []
    arc_dir = story.root / "outline" / "arcs"
    for path in _iter_files(arc_dir):
        if not path.is_file() or path.suffix.casefold() != ".md":
            continue
        slug = path.stem
        try:
            validate_slug(slug, what="slug arc")
        except ValidationError:
            continue
        doc = _try_read_doc(path)
        if doc is None:
            continue
        arcs.append(_arc_payload(slug, doc))
    return arcs, {arc["slug"] for arc in arcs}


def _beat_arc_slug(raw_arc: object, arc_slugs: set[str]) -> str | None:
    if isinstance(raw_arc, int) and not isinstance(raw_arc, bool):
        return f"arc-{raw_arc:02d}" if raw_arc > 0 else None
    if isinstance(raw_arc, str):
        candidate = raw_arc.strip()
        if candidate.casefold().endswith(".md"):
            candidate = candidate[:-3].strip()
        if candidate in arc_slugs:
            return candidate
    return None


@router.get("/stories/{story_id}/outline")
def get_outline(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    arcs, arc_slugs = _list_arcs(story)
    beat_numbers, official_numbers, draft_numbers = _scan_chapter_files(story)
    max_n = max(beat_numbers | official_numbers | draft_numbers, default=0)

    chapters: list[dict] = []
    planned = 0
    final = 0
    for n in range(1, max_n + 1):
        beat_doc = _try_read_doc(story.beats(n))
        has_final = story.chapter(n).is_file()
        has_draft = story.draft(n).is_file()
        final_doc = _try_read_doc(story.chapter(n)) if has_final else None

        status = "none"
        arc_slug = None
        if beat_doc is not None:
            planned += 1
            raw_status = beat_doc.meta.get("status")
            cleaned = raw_status.strip() if isinstance(raw_status, str) else ""
            status = cleaned if cleaned in ("planned", "final") else "planned"
            if status == "final":
                final += 1
            arc_slug = _beat_arc_slug(beat_doc.meta.get("arc"), arc_slugs)

        chapters.append(
            {
                "chapter": n,
                "title": _outline_title(n, beat_doc, final_doc),
                "status": status,
                "has_final": has_final,
                "has_draft": has_draft,
                "beat": (
                    {
                        "meta": jsonable_encoder(beat_doc.meta),
                        "body": beat_doc.body,
                        "path": _beat_rel(n),
                    }
                    if beat_doc is not None
                    else None
                ),
                "arc_slug": arc_slug,
            }
        )

    return {
        "arcs": arcs,
        "chapters": chapters,
        "progress": {"planned": planned, "final": final, "total": len(chapters)},
    }


@router.put("/stories/{story_id}/outline/arcs/{slug}")
def put_arc(
    story_id: str, slug: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    validate_slug(slug, what="slug arc")

    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValidationError("Tiêu đề arc không được để trống.")
    title = title.strip()
    body = payload.get("body")
    if not isinstance(body, str):
        raise ValidationError("Thiếu hoặc sai 'body' (phải là chuỗi).")
    raw_meta = payload.get("meta")
    if raw_meta is None:
        meta_payload: dict[str, Any] = {}
    elif isinstance(raw_meta, dict):
        meta_payload = raw_meta
    else:
        raise ValidationError("'meta' phải là một object.")

    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        path = story.root / "outline" / "arcs" / f"{slug}.md"
        old_meta: dict[str, Any] = {}
        if path.is_file():
            old_doc = _read_doc_or_validation(path, "File arc")
            old_meta = dict(old_doc.meta)
        new_meta = {**old_meta, "title": title, **meta_payload}
        new_doc = Doc(new_meta, body)
        write_file_safe(cfg.cache_dir, path, dump_text(new_doc))
        rebuild_index(story, cfg)
    return _arc_payload(slug, new_doc)


# ---------------------------------------------------------------------------
# Outline: beats
# ---------------------------------------------------------------------------


def _validate_beat_meta(meta: dict[str, Any]) -> None:
    if "target_words" in meta:
        value = meta["target_words"]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValidationError("'target_words' phải là số nguyên > 0.")
    if "status" in meta and meta["status"] not in ("planned", "final"):
        raise ValidationError("'status' chỉ được là 'planned' hoặc 'final'.")
    if "entities" in meta:
        entities = meta["entities"]
        if not isinstance(entities, list) or not all(
            isinstance(item, str) for item in entities
        ):
            raise ValidationError("'entities' phải là danh sách chuỗi.")


@router.get("/stories/{story_id}/outline/chapters/{n}/beats")
def get_beat(story_id: str, n: int, request: Request) -> dict:
    _require_positive(n)
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    path = story.beats(n)
    rel = _beat_rel(n)
    if not path.is_file():
        return {
            "chapter": n,
            "exists": False,
            "path": rel,
            "meta": _default_beat_meta(n),
            "body": "",
        }
    doc = _read_doc_or_validation(path, "File beat")
    return {
        "chapter": n,
        "exists": True,
        "path": rel,
        "meta": jsonable_encoder(doc.meta),
        "body": doc.body,
    }


@router.put("/stories/{story_id}/outline/chapters/{n}/beats")
def put_beat(
    story_id: str, n: int, payload: dict[str, Any], request: Request
) -> dict:
    _require_positive(n)
    services = _services(request)

    body = payload.get("body")
    if not isinstance(body, str):
        raise ValidationError("Thiếu hoặc sai 'body' (phải là chuỗi).")
    raw_meta = payload.get("meta")
    if raw_meta is None:
        meta_payload: dict[str, Any] = {}
    elif isinstance(raw_meta, dict):
        meta_payload = raw_meta
    else:
        raise ValidationError("'meta' phải là một object.")

    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        path = story.beats(n)
        if path.is_file():
            current = _read_doc_or_validation(path, "File beat")
            base_meta = dict(current.meta)
        else:
            base_meta = _default_beat_meta(n)
        new_meta = {**base_meta, **meta_payload, "chapter": n}
        _validate_beat_meta(new_meta)
        write_file_safe(cfg.cache_dir, path, dump_text(Doc(new_meta, body)))

    return {
        "chapter": n,
        "exists": True,
        "path": _beat_rel(n),
        "meta": jsonable_encoder(new_meta),
        "body": body,
    }


# ---------------------------------------------------------------------------
# Chapters
# ---------------------------------------------------------------------------


def _load_report(path: Path) -> tuple[CheckResult, dict] | None:
    if not path.is_file():
        return None
    try:
        doc = read_doc(path)
        report = read_report(path)
    except (HarnessError, OSError, UnicodeDecodeError, ValueError, TypeError):
        return None
    return report, doc.meta


def _report_conclusion(report: CheckResult) -> str | None:
    return report.conclusion if report.conclusion in ("ok", "can_sua") else None


def _report_payload(report: CheckResult, meta: dict) -> dict:
    raw_checked = meta.get("checked")
    if isinstance(raw_checked, str):
        checked = raw_checked if raw_checked.strip() else None
    elif isinstance(raw_checked, (date, datetime)):
        checked = raw_checked.isoformat()
    else:
        checked = None
    raw_sources = meta.get("context_sources")
    context_sources = (
        [item for item in raw_sources if isinstance(item, str)]
        if isinstance(raw_sources, list)
        else []
    )
    return {
        "checked": checked,
        "conclusion": _report_conclusion(report),
        "issues": [asdict(issue) for issue in report.issues],
        "warnings": list(report.warnings),
        "context_sources": context_sources,
    }


def _content_payload(doc: Doc | None, path: str) -> dict | None:
    if doc is None:
        return None
    return {
        "meta": jsonable_encoder(doc.meta),
        "body": doc.body,
        "words": count_words(doc.body),
        "path": path,
    }


@router.get("/stories/{story_id}/chapters")
def list_chapters(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    beat_numbers, official_numbers, draft_numbers = _scan_chapter_files(story)
    max_n = max(beat_numbers | official_numbers | draft_numbers, default=0)
    pending_map = load_pending(cfg.cache_dir)
    pending_keys = sorted(pending_map, key=_pending_sort_key)

    chapters: list[dict] = []
    for n in range(1, max_n + 1):
        beat_doc = _try_read_doc(story.beats(n))
        official_path = story.chapter(n)
        draft_path = story.draft(n)
        has_official = official_path.is_file()
        has_draft = draft_path.is_file()
        official_doc = _try_read_doc(official_path) if has_official else None
        draft_doc = _try_read_doc(draft_path) if has_draft else None

        if has_official:
            status = "final"
        elif has_draft:
            status = "draft"
        else:
            status = "none"

        if draft_doc is not None:
            words = count_words(draft_doc.body)
        elif official_doc is not None:
            words = count_words(official_doc.body)
        else:
            words = 0

        loaded_report = _load_report(story.report(n))
        chapters.append(
            {
                "chapter": n,
                "title": _chapter_title(n, beat_doc, official_doc, draft_doc),
                "has_draft": has_draft,
                "has_official": has_official,
                "status": status,
                "words": words,
                "has_report": loaded_report is not None,
                "report_conclusion": (
                    _report_conclusion(loaded_report[0]) if loaded_report else None
                ),
                "pending": str(n) in pending_map,
            }
        )

    return {"chapters": chapters, "max_chapter": max_n, "pending": pending_keys}


@router.get("/stories/{story_id}/chapters/{n}")
def get_chapter(story_id: str, n: int, request: Request) -> dict:
    _require_positive(n)
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    beat_doc = _try_read_doc(story.beats(n))
    official_path = story.chapter(n)
    draft_path = story.draft(n)
    official_doc = _try_read_doc(official_path) if official_path.is_file() else None
    draft_doc = _try_read_doc(draft_path) if draft_path.is_file() else None
    loaded_report = _load_report(story.report(n))
    note_items, _warnings = list_notes(story, chapter=n)
    pending_map = load_pending(cfg.cache_dir)

    return {
        "chapter": n,
        "title": _chapter_title(n, beat_doc, official_doc, draft_doc),
        "beat": (
            {"meta": jsonable_encoder(beat_doc.meta), "body": beat_doc.body}
            if beat_doc is not None
            else None
        ),
        "draft": _content_payload(draft_doc, _draft_rel(n)),
        "official": _content_payload(official_doc, _official_rel(n)),
        "report": _report_payload(*loaded_report) if loaded_report else None,
        "notes": [{**asdict(note), "path": f"notes/{note.id}.md"} for note in note_items],
        "pending": list(pending_map.get(str(n), [])),
    }


def _resolve_draft_title(
    n: int,
    raw_title: object,
    old_meta: dict[str, Any],
    beat_doc: Doc | None,
) -> str:
    if isinstance(raw_title, str) and raw_title.strip():
        return raw_title.strip()
    old_title = old_meta.get("title")
    if isinstance(old_title, str) and old_title.strip():
        return old_title.strip()
    beat_title = _doc_title(beat_doc)
    if beat_title:
        return beat_title
    return f"Chương {n}"


@router.put("/stories/{story_id}/chapters/{n}/draft")
def put_draft(
    story_id: str, n: int, payload: dict[str, Any], request: Request
) -> dict:
    _require_positive(n)
    services = _services(request)

    body = payload.get("body")
    if not isinstance(body, str):
        raise ValidationError("Thiếu hoặc sai 'body' (phải là chuỗi).")
    raw_title = payload.get("title")
    if raw_title is not None and not isinstance(raw_title, str):
        raise ValidationError("'title' phải là chuỗi.")

    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        path = story.draft(n)
        old_meta: dict[str, Any] = {}
        if path.is_file():
            old_doc = _read_doc_or_validation(path, "Bản nháp hiện có")
            old_meta = dict(old_doc.meta)
        beat_doc = _try_read_doc(story.beats(n))
        title = _resolve_draft_title(n, raw_title, old_meta, beat_doc)
        words = count_words(body)
        new_meta = {
            **old_meta,
            "chapter": n,
            "title": title,
            "status": "draft",
            "words": words,
        }
        write_file_safe(cfg.cache_dir, path, dump_text(Doc(new_meta, body)))

    return {
        "meta": jsonable_encoder(new_meta),
        "body": body,
        "words": words,
        "path": _draft_rel(n),
    }


@router.get("/stories/{story_id}/chapters/{n}/report")
def get_report(story_id: str, n: int, request: Request) -> dict:
    _require_positive(n)
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    loaded = _load_report(story.report(n))
    if loaded is None:
        raise NotFoundError(f"Không tìm thấy báo cáo kiểm tra cho chương {n}.")
    report, meta = loaded
    return _report_payload(report, meta)


@router.get("/stories/{story_id}/chapters/{n}/pending")
def get_pending(story_id: str, n: int, request: Request) -> dict:
    _require_positive(n)
    services = _services(request)
    _story, cfg = services.library.open_story(story_id)
    paths = load_pending(cfg.cache_dir).get(str(n), [])
    return {"chapter": n, "paths": list(paths)}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/search")
async def search_story(
    story_id: str,
    request: Request,
    q: str = "",
    limit: int = 10,
    include_noncanon: bool = True,
) -> dict:
    services = _services(request)
    if not q.strip():
        raise ValidationError("Thiếu từ khoá tìm kiếm (q).")
    limit = max(1, min(50, limit))
    story, cfg = services.library.open_story(story_id)
    idx = services.search_cache.get(story_id, cfg)
    idx.ensure(story)
    hits = idx.search(
        q, scope="all", canon_only=not include_noncanon, limit=limit
    )
    return {
        "results": [result_item(hit, query=q) for hit in hits],
        "warning": idx.last_warning,
    }


@router.post("/stories/{story_id}/search/reindex")
async def reindex_story(story_id: str, request: Request) -> dict:
    services = _services(request)
    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        idx = services.search_cache.get(story_id, cfg)
        chunks = idx.rebuild(story)
    return {"chunks": chunks}
