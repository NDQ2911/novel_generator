"""CRUD thực thể trong ``story/bible/`` và vòng đời state nhân vật."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import ConflictError, HarnessError, NotFoundError, ValidationError
from .events import list_events
from .filetx import move_to_trash, restore_files, snapshot_files, write_file_safe
from .frontmatter import Doc, dump_text, read_doc, slugify, write_doc
from .index import rebuild_index
from .library import validate_slug
from .notes import Note, list_notes
from .state_files import (
    CharacterState,
    ensure_character_state,
    parse_character_states,
    remove_character_state,
    rename_character_state,
)
from .story import Story

ENTITY_DIRS = {
    "character": "bible/characters",
    "location": "bible/locations",
    "item": "bible/items",
    "faction": "bible/factions",
}
STATE_REL = "state/character-states.md"
_MAX_SLUG = 64
_IMPORTANCE_RANK = {"main": 3, "supporting": 2, "mentioned": 1}


@dataclass
class EntityRecord:
    slug: str
    type: str
    name: str
    meta: dict
    body: str


# ---------------------------------------------------------------------------
# Validation / normalization helpers
# ---------------------------------------------------------------------------

def _validate_type(raw: object) -> str:
    if not isinstance(raw, str) or raw not in ENTITY_DIRS:
        raise ValidationError(
            f"Loại thực thể không hợp lệ: {raw!r} "
            f"(chỉ nhận {', '.join(ENTITY_DIRS)})."
        )
    return raw


def _clean_name(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError("Thực thể phải có tên (name).")
    return raw.strip()


def _normalize_string_list(
    raw: object, field: str, warnings: list[str]
) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        value = raw.strip()
        return [value] if value else []
    if isinstance(raw, (list, tuple)):
        items: list[str] = []
        for item in raw:
            if isinstance(item, str):
                value = item.strip()
                if value:
                    items.append(value)
        return items
    warnings.append(f"Trường {field} phải là danh sách chuỗi; đã bỏ qua.")
    return []


def _normalize_string_value(raw: object, default: str = "") -> str:
    if raw is None:
        return default
    if isinstance(raw, str):
        return raw
    return str(raw)


def _normalize_status(raw: object) -> str:
    """Giữ nguyên chuỗi status tuỳ ý; chỉ mặc định 'draft' khi vắng mặt."""
    if raw is None:
        return "draft"
    if isinstance(raw, str):
        return raw
    return str(raw)


def _record_from_doc(path: Path, doc: Doc, dir_type: str) -> EntityRecord:
    meta = doc.meta
    raw_type = meta.get("type")
    kind = raw_type if isinstance(raw_type, str) and raw_type in ENTITY_DIRS else dir_type
    raw_name = meta.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        name = raw_name.strip()
    else:
        name = path.stem
    return EntityRecord(slug=path.stem, type=kind, name=name, meta=meta, body=doc.body)


def _find_entity_path(story: Story, slug: str) -> tuple[Path, str] | None:
    if slug == "index":
        return None
    for dir_type, rel in ENTITY_DIRS.items():
        path = story.root / rel / f"{slug}.md"
        if path.is_file():
            return path, dir_type
    return None


def _slug_taken(story: Story, slug: str) -> bool:
    if slug == "index":
        return True
    return any(
        (story.root / rel / f"{slug}.md").exists() for rel in ENTITY_DIRS.values()
    )


def _unique_slug(story: Story, name: str) -> str:
    base = slugify(name)[:_MAX_SLUG].strip("-") or "thuc-the"
    candidate = base
    i = 2
    while _slug_taken(story, candidate):
        suffix = f"-{i}"
        candidate = f"{base[: _MAX_SLUG - len(suffix)].rstrip('-')}{suffix}"
        i += 1
    return candidate


def _ensure_unique_name(
    story: Story, kind: str, name: str, *, exclude_slug: str | None = None
) -> None:
    target = name.strip().casefold()
    for record in list_entities(story, type=kind):
        if exclude_slug is not None and record.slug == exclude_slug:
            continue
        if record.name.strip().casefold() == target:
            raise ConflictError(f"Đã có thực thể loại '{kind}' với tên '{name}'.")


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def list_entities(story: Story, *, type: str | None = None) -> list[EntityRecord]:
    """Quét thực thể trong 4 thư mục (hoặc 1 loại); bỏ index.md và file hỏng."""
    if type is not None:
        kinds = [_validate_type(type)]
    else:
        kinds = list(ENTITY_DIRS)

    records: list[EntityRecord] = []
    for dir_type in kinds:
        directory = story.root / ENTITY_DIRS[dir_type]
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for path in entries:
            if not path.is_file() or not path.name.endswith(".md"):
                continue
            if path.name.casefold() == "index.md":
                continue
            try:
                validate_slug(path.stem, what="slug thực thể")
                doc = read_doc(path)
            except (HarnessError, OSError, UnicodeDecodeError):
                continue
            records.append(_record_from_doc(path, doc, dir_type))

    records.sort(key=lambda record: (record.type, record.name.lower(), record.slug))
    return records


def get_entity(story: Story, slug: str) -> EntityRecord:
    """Đọc một thực thể theo slug (đã kiểm tra slug an toàn)."""
    safe_slug = validate_slug(slug, what="slug thực thể")
    found = _find_entity_path(story, safe_slug)
    if found is None:
        raise NotFoundError(f"Không tìm thấy thực thể '{slug}'.")
    path, dir_type = found
    return _record_from_doc(path, read_doc(path), dir_type)


# ---------------------------------------------------------------------------
# Create / update / delete
# ---------------------------------------------------------------------------

def create_entity(
    story: Story, cfg: Config, payload: dict
) -> tuple[EntityRecord, list[str]]:
    """Tạo thực thể mới; nhân vật tự có mục state trong character-states.md."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu thực thể phải là một object.")
    kind = _validate_type(payload.get("type"))
    name = _clean_name(payload.get("name"))
    _ensure_unique_name(story, kind, name)

    warnings: list[str] = []
    slug = _unique_slug(story, name)
    meta: dict = {
        "type": kind,
        "name": name,
        "aliases": _normalize_string_list(payload.get("aliases"), "aliases", warnings),
        "status": _normalize_status(payload.get("status")),
        "description": _normalize_string_value(payload.get("description"), ""),
    }
    if kind == "character":
        meta["tinh_cach"] = _normalize_string_value(payload.get("tinh_cach"), "")
        meta["dac_diem"] = _normalize_string_list(
            payload.get("dac_diem"), "dac_diem", warnings
        )
    if "body" in payload and payload["body"] is not None:
        raw_body = payload["body"]
        body = raw_body if isinstance(raw_body, str) else str(raw_body)
    else:
        body = f"# {name}\n"

    entity_path = story.root / ENTITY_DIRS[kind] / f"{slug}.md"
    if kind == "character":
        state_path = story.root / STATE_REL
        snapshot = snapshot_files([entity_path, state_path])
        try:
            write_doc(entity_path, Doc(meta, body))
            state_text = (
                state_path.read_text(encoding="utf-8-sig") if state_path.is_file() else ""
            )
            new_state = ensure_character_state(
                state_text, name, chapter=story.latest_official_chapter()
            )
            write_file_safe(cfg.cache_dir, state_path, new_state)
        except BaseException:
            restore_files(snapshot)
            raise
    else:
        write_doc(entity_path, Doc(meta, body))

    rebuild_index(story, cfg)
    return EntityRecord(slug=slug, type=kind, name=name, meta=meta, body=body), warnings


def update_entity(
    story: Story, cfg: Config, slug: str, payload: dict
) -> tuple[EntityRecord, list[str]]:
    """Cập nhật thực thể: giữ key lạ, đồng bộ heading state khi đổi tên nhân vật."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu thực thể phải là một object.")
    safe_slug = validate_slug(slug, what="slug thực thể")
    found = _find_entity_path(story, safe_slug)
    if found is None:
        raise NotFoundError(f"Không tìm thấy thực thể '{slug}'.")
    entity_path, dir_type = found
    existing = _record_from_doc(entity_path, read_doc(entity_path), dir_type)
    kind = existing.type
    old_name = existing.name
    meta = dict(existing.meta)
    body = existing.body
    warnings: list[str] = []

    name_changed = False
    if "name" in payload:
        new_name = _clean_name(payload["name"])
        _ensure_unique_name(story, kind, new_name, exclude_slug=safe_slug)
        name_changed = new_name != old_name
        meta["name"] = new_name

    if "aliases" in payload:
        meta["aliases"] = _normalize_string_list(payload["aliases"], "aliases", warnings)
    if "status" in payload:
        meta["status"] = _normalize_status(payload["status"])
    if "description" in payload:
        meta["description"] = _normalize_string_value(payload["description"], "")
    if "tinh_cach" in payload:
        meta["tinh_cach"] = _normalize_string_value(payload["tinh_cach"], "")
    if "dac_diem" in payload:
        meta["dac_diem"] = _normalize_string_list(
            payload["dac_diem"], "dac_diem", warnings
        )
    if "body" in payload:
        raw_body = payload["body"]
        body = (
            ""
            if raw_body is None
            else (raw_body if isinstance(raw_body, str) else str(raw_body))
        )

    raw_meta_name = meta.get("name")
    if isinstance(raw_meta_name, str) and raw_meta_name.strip():
        record_name = raw_meta_name.strip()
    else:
        record_name = safe_slug

    if kind == "character" and name_changed:
        new_name = meta["name"]
        state_path = story.root / STATE_REL
        renamed_text = ""
        state_changed = False
        if state_path.is_file():
            state_text = state_path.read_text(encoding="utf-8-sig")
            states = parse_character_states(state_text)
            if old_name in states:
                if new_name in states:
                    raise ConflictError(
                        f"Nhân vật '{new_name}' đã có mục trong {STATE_REL}."
                    )
                renamed_text, ok = rename_character_state(
                    state_text, old_name, new_name
                )
                if not ok:
                    raise ConflictError(
                        f"Không đổi được tên mục state của nhân vật '{old_name}'."
                    )
                state_changed = True
        snapshot = snapshot_files([entity_path, state_path])
        try:
            write_file_safe(cfg.cache_dir, entity_path, dump_text(Doc(meta, body)))
            if state_changed:
                write_file_safe(cfg.cache_dir, state_path, renamed_text)
        except BaseException:
            restore_files(snapshot)
            raise
    else:
        write_file_safe(cfg.cache_dir, entity_path, dump_text(Doc(meta, body)))

    rebuild_index(story, cfg)
    record = EntityRecord(
        slug=safe_slug, type=kind, name=record_name, meta=meta, body=body
    )
    return record, warnings


def delete_entity(
    story: Story, cfg: Config, slug: str
) -> tuple[Path, list[str]]:
    """Chuyển thực thể vào trash; nhân vật xoá kèm mục state và cảnh báo tham chiếu."""
    safe_slug = validate_slug(slug, what="slug thực thể")
    found = _find_entity_path(story, safe_slug)
    if found is None:
        raise NotFoundError(f"Không tìm thấy thực thể '{slug}'.")
    entity_path, dir_type = found
    existing = _record_from_doc(entity_path, read_doc(entity_path), dir_type)
    kind = existing.type
    name = existing.name

    if kind != "character":
        trash_path = move_to_trash(cfg.cache_dir, entity_path)
        rebuild_index(story, cfg)
        return trash_path, []

    state_path = story.root / STATE_REL
    snapshot = snapshot_files([entity_path, state_path])
    moved_path: Path | None = None
    try:
        moved_path = move_to_trash(cfg.cache_dir, entity_path)
        if state_path.is_file():
            state_text = state_path.read_text(encoding="utf-8-sig")
            new_state, removed = remove_character_state(state_text, name)
            if removed:
                write_file_safe(cfg.cache_dir, state_path, new_state)
    except BaseException:
        restore_files(snapshot)
        if moved_path is not None:
            try:
                if moved_path.exists():
                    moved_path.unlink()
            except OSError:
                pass
        raise

    warnings = entity_references(story, name)
    rebuild_index(story, cfg)
    return moved_path, warnings


# ---------------------------------------------------------------------------
# References & character helpers
# ---------------------------------------------------------------------------

def _mentions(text: str, target: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(target) + r"(?!\w)"
    return re.search(pattern, text) is not None


def _beat_references(doc: Doc, target: str) -> bool:
    meta = doc.meta
    pov = meta.get("pov")
    if isinstance(pov, str) and pov.strip() == target:
        return True
    entities = meta.get("entities")
    if isinstance(entities, str):
        if entities.strip() == target:
            return True
    elif isinstance(entities, (list, tuple)):
        if any(isinstance(item, str) and item.strip() == target for item in entities):
            return True
    return _mentions(doc.body, target)


def entity_references(story: Story, name: str) -> list[str]:
    """Các đường dẫn tương đối còn nhắc tới tên (beats, events, notes, state)."""
    if not isinstance(name, str):
        return []
    target = name.strip()
    if not target:
        return []
    refs: set[str] = set()

    beats_dir = story.root / "outline" / "chapters"
    if beats_dir.is_dir():
        for path in sorted(beats_dir.glob("*.beats.md"), key=lambda p: p.name):
            if not path.is_file():
                continue
            try:
                doc = read_doc(path)
            except (HarnessError, OSError, UnicodeDecodeError):
                continue
            if _beat_references(doc, target):
                refs.add(path.relative_to(story.root).as_posix())

    events, _ = list_events(story)
    for event in events:
        if any(
            participant.name.strip() == target
            for participant in event.participants
        ):
            refs.add(f"events/evt-{event.id}.md")

    notes, _ = list_notes(story)
    for note in notes:
        if any(character.strip() == target for character in note.linked_characters):
            refs.add(f"notes/{note.id}.md")

    state_path = story.root / STATE_REL
    if state_path.is_file():
        try:
            state_text = state_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            state_text = ""
        if target in parse_character_states(state_text):
            refs.add(STATE_REL)

    return sorted(refs)


def character_state(story: Story, name: str) -> CharacterState | None:
    """Trả trạng thái hiện tại của nhân vật trong character-states.md (nếu có)."""
    state_path = story.root / STATE_REL
    if not state_path.is_file() or not isinstance(name, str):
        return None
    try:
        state_text = state_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    return parse_character_states(state_text).get(name.strip())


def _participant_names(name: str, aliases: list[str] | None) -> set[str]:
    names: set[str] = set()
    if isinstance(name, str) and name.strip():
        names.add(name.strip())
    if isinstance(aliases, str):
        if aliases.strip():
            names.add(aliases.strip())
    elif isinstance(aliases, (list, tuple)):
        for alias in aliases:
            if isinstance(alias, str) and alias.strip():
                names.add(alias.strip())
    return names


def character_events(
    story: Story, name: str, aliases: list[str] | None = None
) -> list[dict]:
    """Sự kiện có nhân vật tham gia (theo tên hoặc alias), giữ thứ tự sự kiện."""
    names = _participant_names(name, aliases)
    if not names:
        return []
    events, _ = list_events(story)
    results: list[dict] = []
    for event in events:
        matched = [
            participant
            for participant in event.participants
            if participant.name.strip() in names
        ]
        if not matched:
            continue
        best = max(
            matched,
            key=lambda participant: _IMPORTANCE_RANK.get(participant.importance, 0),
        )
        results.append({
            "id": event.id,
            "title": event.title,
            "chapter": event.chapter,
            "importance": best.importance,
        })
    return results


def character_notes(story: Story, name: str) -> list[Note]:
    """Ghi chú có liên kết tới nhân vật."""
    notes, _ = list_notes(story, character=name)
    return notes
