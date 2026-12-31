"""Route dữ liệu truyện: entities, states, threads, events, notes."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder

from ..entities import (
    ENTITY_DIRS,
    STATE_REL,
    EntityRecord,
    character_events,
    character_notes,
    character_state,
    create_entity,
    delete_entity,
    get_entity,
    list_entities,
    update_entity,
)
from ..errors import HarnessError, ValidationError
from ..events import (
    StoryEvent,
    create_event,
    current_position,
    delete_event,
    list_events,
    read_event,
    update_event,
)
from ..frontmatter import read_doc
from ..filetx import restore_files, snapshot_files, write_file_safe
from ..library import validate_slug
from ..notes import (
    Note,
    create_note,
    delete_note,
    list_notes,
    read_note,
    update_note,
)
from ..state_files import (
    STATE_FIELDS,
    parse_character_states,
    parse_threads,
    patch_thread,
    stale_thread_warnings,
    thread_issues,
    upsert_character_state,
)
from ..story import Story
from .deps import ServerState

router = APIRouter(prefix="/api")

_STATE_DEFAULT_TEXT = "# Trạng thái nhân vật\n\n"
_THREADS_REL = "state/threads.md"


def _services(request: Request) -> ServerState:
    return request.app.state.services


def _state_path(story: Story):
    return story.root / STATE_REL


def _threads_path(story: Story):
    return story.root / _THREADS_REL


def _read_body(path, default: str = "") -> str:
    if not path.is_file():
        return default
    return read_doc(path).body


def _entity_payload(story: Story, record: EntityRecord) -> dict:
    state = character_state(story, record.name) if record.type == "character" else None
    return {
        "slug": record.slug,
        "type": record.type,
        "name": record.name,
        "meta": jsonable_encoder(record.meta),
        "body": record.body,
        "state": asdict(state) if state is not None else None,
        "warnings": [],
    }


def _event_dict(event: StoryEvent) -> dict:
    return {**asdict(event), "path": f"events/evt-{event.id}.md"}


def _note_dict(note: Note) -> dict:
    return {**asdict(note), "path": f"notes/{note.id}.md"}


def _thread_dict(
    item, *, current_chapter: int, threshold: int
) -> dict:
    return {
        **asdict(item),
        "warnings": thread_issues(
            item, current_chapter=current_chapter, threshold=threshold
        ),
    }


def _entity_scan_warnings(story: Story, type: str | None) -> list[str]:
    kinds = [type] if type is not None else list(ENTITY_DIRS)
    warnings: list[str] = []
    for kind in kinds:
        directory = story.root / ENTITY_DIRS[kind]
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            warnings.append(f"{ENTITY_DIRS[kind]}: {exc}")
            continue
        for path in entries:
            if not path.is_file() or path.suffix.casefold() != ".md":
                continue
            if path.name.casefold() == "index.md":
                continue
            try:
                validate_slug(path.stem, what="slug thực thể")
                read_doc(path)
            except (HarnessError, OSError, UnicodeDecodeError) as exc:
                warnings.append(f"{path.name}: {exc}")
    return warnings


def _character_known_names(story: Story) -> set[str]:
    known: set[str] = set()
    for record in list_entities(story, type="character"):
        name = record.name.strip()
        if name:
            known.add(name.casefold())
        aliases = record.meta.get("aliases")
        if isinstance(aliases, str):
            alias = aliases.strip()
            if alias:
                known.add(alias.casefold())
        elif isinstance(aliases, (list, tuple)):
            for alias in aliases:
                if isinstance(alias, str) and alias.strip():
                    known.add(alias.strip().casefold())
    return known


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/entities")
def get_entities(
    story_id: str, request: Request, type: str | None = None
) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    records = list_entities(story, type=type)
    return {
        "entities": [_entity_payload(story, record) for record in records],
        "warnings": _entity_scan_warnings(story, type),
    }


@router.post("/stories/{story_id}/entities", status_code=201)
def create_entity_route(
    story_id: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        record, warnings = create_entity(story, cfg, payload)
    return {"entity": _entity_payload(story, record), "warnings": warnings}


@router.get("/stories/{story_id}/entities/{slug}")
def get_entity_detail(
    story_id: str, slug: str, request: Request
) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    record = get_entity(story, slug)
    state = (
        character_state(story, record.name) if record.type == "character" else None
    )
    if record.type == "character":
        events = character_events(story, record.name, record.meta.get("aliases"))
        notes = [_note_dict(note) for note in character_notes(story, record.name)]
    else:
        events = []
        notes = []
    return {
        "slug": record.slug,
        "type": record.type,
        "name": record.name,
        "meta": jsonable_encoder(record.meta),
        "body": record.body,
        "state": asdict(state) if state is not None else None,
        "events": events,
        "notes": notes,
    }


@router.put("/stories/{story_id}/entities/{slug}")
def update_entity_route(
    story_id: str, slug: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        record, warnings = update_entity(story, cfg, slug, payload)
    return {"entity": _entity_payload(story, record), "warnings": warnings}


@router.delete("/stories/{story_id}/entities/{slug}")
def delete_entity_route(
    story_id: str, slug: str, request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        trashed, warnings = delete_entity(story, cfg, slug)
    return {"slug": slug, "trashed_to": str(trashed), "warnings": warnings}


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/states")
def get_states(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    path = _state_path(story)
    if not path.is_file():
        return {"states": [], "warnings": []}
    try:
        text = read_doc(path).body
        states = parse_character_states(text)
    except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
        return {"states": [], "warnings": [f"{STATE_REL}: {exc}"]}
    return {"states": [asdict(state) for state in states.values()], "warnings": []}


@router.put("/stories/{story_id}/states/{name}")
def put_state(
    story_id: str, name: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)

    clean_name = name.strip()
    if not clean_name or "\n" in clean_name or "\r" in clean_name:
        raise ValidationError("Tên nhân vật không hợp lệ.")
    values = payload.get("values")
    if not isinstance(values, dict):
        raise ValidationError("Thiếu hoặc sai 'values' (phải là object).")
    for field, value in values.items():
        if field not in STATE_FIELDS:
            raise ValidationError(
                f"Trường trạng thái không hợp lệ: {field!r} "
                f"(chỉ nhận {', '.join(STATE_FIELDS)})."
            )
        if not isinstance(value, str):
            raise ValidationError(f"Giá trị của trường '{field}' phải là chuỗi.")

    path = _state_path(story)
    with services.locks.hold(story_id):
        snapshot = snapshot_files([path])
        try:
            try:
                base_text = _read_body(path, _STATE_DEFAULT_TEXT)
            except (HarnessError, OSError, UnicodeDecodeError) as exc:
                raise ValidationError(
                    f"File trạng thái hỏng hoặc không đọc được: {exc}"
                ) from exc
            chapter = story.latest_official_chapter()
            new_text = upsert_character_state(
                base_text, clean_name, values, chapter=chapter
            )
            write_file_safe(cfg.cache_dir, path, new_text)
            try:
                written = read_doc(path).body
                states = parse_character_states(written)
            except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
                raise ValidationError(
                    f"Không đọc lại được trạng thái sau khi ghi: {exc}"
                ) from exc
            updated = states.get(clean_name)
            if updated is None:
                raise ValidationError(
                    f"Không ghi được trạng thái cho nhân vật '{clean_name}'."
                )
        except BaseException:
            restore_files(snapshot)
            raise
    return asdict(updated)


@router.get("/stories/{story_id}/state-docs")
def get_state_docs(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)

    def _raw(rel: str) -> str:
        path = story.root / rel
        if not path.is_file():
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    return {
        "summary": _raw("state/summary.md"),
        "changelog": _raw("state/changelog.md"),
    }


# ---------------------------------------------------------------------------
# Threads
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/threads")
def get_threads(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    path = _threads_path(story)
    current = story.latest_official_chapter()
    threshold = cfg.stale_thread_chapters
    try:
        body = _read_body(path, "")
        items = parse_threads(body)
        warnings = stale_thread_warnings(
            body, current_chapter=current, threshold=threshold
        )
    except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
        return {
            "current_chapter": current,
            "threads": [],
            "warnings": [f"{_THREADS_REL}: {exc}"],
        }
    return {
        "current_chapter": current,
        "threads": [
            _thread_dict(item, current_chapter=current, threshold=threshold)
            for item in items
        ],
        "warnings": warnings,
    }


@router.patch("/stories/{story_id}/threads/{tid}")
def patch_thread_route(
    story_id: str, tid: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)

    has_deadline = "han_chuong" in payload
    han_chuong = payload.get("han_chuong")
    if has_deadline and han_chuong is not None:
        if (
            isinstance(han_chuong, bool)
            or not isinstance(han_chuong, int)
            or han_chuong < 0
        ):
            raise ValidationError(
                "'han_chuong' phải là số nguyên >= 0 hoặc null."
            )
    closed = payload.get("closed")
    if "closed" in payload and closed is not None and not isinstance(closed, bool):
        raise ValidationError("'closed' phải là kiểu boolean.")

    path = _threads_path(story)
    with services.locks.hold(story_id):
        snapshot = snapshot_files([path])
        try:
            try:
                old_body = _read_body(path, "")
                current = story.latest_official_chapter()
                items = parse_threads(old_body)
            except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
                raise ValidationError(
                    f"File mối dây hỏng hoặc không đọc được: {exc}"
                ) from exc
            if not any(item.thread_id == tid for item in items):
                return {
                    "thread": None,
                    "warnings": [f"Không tìm thấy mối dây {tid}."],
                }
            new_text, patch_warnings = patch_thread(
                old_body,
                tid,
                current_chapter=current,
                closed=closed,
                set_deadline=has_deadline,
                han_chuong=han_chuong if has_deadline else None,
            )
            write_file_safe(cfg.cache_dir, path, new_text)
            try:
                written = read_doc(path).body
                updated = next(
                    (item for item in parse_threads(written) if item.thread_id == tid),
                    None,
                )
            except (HarnessError, OSError, UnicodeDecodeError, ValueError) as exc:
                raise ValidationError(
                    f"Không đọc lại được mối dây sau khi ghi: {exc}"
                ) from exc
            if updated is None:
                raise ValidationError(f"Không cập nhật được mối dây {tid}.")
        except BaseException:
            restore_files(snapshot)
            raise
        threshold = cfg.stale_thread_chapters
        thread = _thread_dict(
            updated, current_chapter=current, threshold=threshold
        )
        return {
            "thread": thread,
            "warnings": [*patch_warnings, *thread["warnings"]],
        }


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/events")
def get_events(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    events, warnings = list_events(story)
    return {
        "events": [_event_dict(event) for event in events],
        "position": current_position(story),
        "warnings": warnings,
    }


@router.post("/stories/{story_id}/events", status_code=201)
def create_event_route(
    story_id: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        event, warnings = create_event(story, cfg.cache_dir, payload)
    return {"event": _event_dict(event), "warnings": warnings}


@router.get("/stories/{story_id}/events/{event_id}")
def get_event_detail(
    story_id: str, event_id: str, request: Request
) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    event = read_event(story, event_id)
    notes, _warnings = list_notes(story, event=event.id)
    known = _character_known_names(story)
    unresolved = [
        participant.name
        for participant in event.participants
        if participant.name.strip().casefold() not in known
    ]
    return {
        **_event_dict(event),
        "notes": [_note_dict(note) for note in notes],
        "unresolved_participants": unresolved,
    }


@router.put("/stories/{story_id}/events/{event_id}")
def update_event_route(
    story_id: str, event_id: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        event, warnings = update_event(story, cfg.cache_dir, event_id, payload)
    return {"event": _event_dict(event), "warnings": warnings}


@router.delete("/stories/{story_id}/events/{event_id}")
def delete_event_route(
    story_id: str, event_id: str, request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        trashed = delete_event(story, cfg.cache_dir, event_id)
    return {"event_id": event_id, "trashed_to": str(trashed)}


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/notes")
def get_notes(
    story_id: str,
    request: Request,
    character: str | None = None,
    chapter: int | None = None,
    event: str | None = None,
) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    notes, warnings = list_notes(
        story, character=character, chapter=chapter, event=event
    )
    return {
        "notes": [_note_dict(note) for note in notes],
        "warnings": warnings,
    }


@router.post("/stories/{story_id}/notes", status_code=201)
def create_note_route(
    story_id: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        note = create_note(story, cfg.cache_dir, payload)
    return {"note": _note_dict(note)}


@router.get("/stories/{story_id}/notes/{note_id}")
def get_note_detail(
    story_id: str, note_id: str, request: Request
) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    note = read_note(story, note_id)
    return _note_dict(note)


@router.put("/stories/{story_id}/notes/{note_id}")
def update_note_route(
    story_id: str, note_id: str, payload: dict[str, Any], request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        note = update_note(story, cfg.cache_dir, note_id, payload)
    return {"note": _note_dict(note)}


@router.delete("/stories/{story_id}/notes/{note_id}")
def delete_note_route(
    story_id: str, note_id: str, request: Request
) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    with services.locks.hold(story_id):
        trashed = delete_note(story, cfg.cache_dir, note_id)
    return {"note_id": note_id, "trashed_to": str(trashed)}
