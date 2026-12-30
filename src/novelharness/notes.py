"""Ghi chú tự do trong ``story/notes/<slug>.md``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .errors import ConflictError, FrontmatterError, HarnessError, NotFoundError, ValidationError
from .filetx import move_to_trash, write_file_safe
from .frontmatter import Doc, dump_text, parse_text, slugify, write_doc
from .library import validate_slug
from .story import Story


@dataclass
class Note:
    id: str
    title: str
    linked_characters: list[str]
    linked_chapters: list[int]
    linked_events: list[str]
    updated: str
    body: str


def _clean_title(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError("Ghi chú phải có tiêu đề (title).")
    return raw.strip()


def _normalize_links(raw: object, field: str, warnings: list[str]) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        warnings.append(f"Trường {field} phải là danh sách; đã bỏ qua.")
        return []
    links: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        value = item.strip()
        if value:
            links.append(value)
    return links


def _normalize_chapters(raw: object, warnings: list[str]) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        warnings.append("Trường linked_chapters phải là danh sách; đã bỏ qua.")
        return []
    chapters: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            warnings.append(f"Giá trị linked_chapters không hợp lệ {item!r}; đã bỏ qua.")
            continue
        if isinstance(item, int):
            chapters.append(item)
            continue
        if isinstance(item, str):
            try:
                chapters.append(int(item.strip()))
                continue
            except ValueError:
                pass
        warnings.append(f"Giá trị linked_chapters không hợp lệ {item!r}; đã bỏ qua.")
    return chapters


def _normalize_updated(raw: object) -> str:
    if isinstance(raw, date):
        return raw.isoformat()
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return date.today().isoformat()


def _normalize_body(raw: object) -> str:
    if raw is None:
        return ""
    return raw if isinstance(raw, str) else str(raw)


def parse_note(text: str, *, note_id: str) -> tuple[Note, list[str]]:
    """Đọc một ghi chú từ nội dung markdown; trả (note, warnings)."""
    doc = parse_text(text)
    meta = doc.meta
    warnings: list[str] = []

    title = _clean_title(meta.get("title"))
    linked_characters = _normalize_links(
        meta.get("linked_characters"), "linked_characters", warnings
    )
    linked_chapters = _normalize_chapters(meta.get("linked_chapters"), warnings)
    linked_events = _normalize_links(meta.get("linked_events"), "linked_events", warnings)
    updated = _normalize_updated(meta.get("updated"))

    note = Note(
        id=note_id,
        title=title,
        linked_characters=linked_characters,
        linked_chapters=linked_chapters,
        linked_events=linked_events,
        updated=updated,
        body=doc.body,
    )
    return note, warnings


def _note_meta(note: Note) -> dict:
    return {
        "title": note.title,
        "linked_characters": note.linked_characters,
        "linked_chapters": note.linked_chapters,
        "linked_events": note.linked_events,
        "updated": note.updated,
    }


def render_note(note: Note) -> str:
    """Kết xuất ghi chú thành markdown với đúng thứ tự key frontmatter."""
    return dump_text(Doc(_note_meta(note), note.body))


def _notes_dir(story: Story) -> Path:
    return story.root / "notes"


def _note_path(story: Story, note_id: str) -> Path:
    return _notes_dir(story) / f"{note_id}.md"


def _updated_sort_key(updated: str) -> str:
    try:
        value = datetime.fromisoformat(updated)
    except (TypeError, ValueError):
        return updated
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat(timespec="microseconds")


def list_notes(
    story: Story,
    *,
    character: str | None = None,
    chapter: int | None = None,
    event: str | None = None,
) -> tuple[list[Note], list[str]]:
    """Đọc toàn bộ ghi chú, bỏ qua file hỏng kèm cảnh báo, lọc theo liên kết."""
    notes_dir = _notes_dir(story)
    if not notes_dir.is_dir():
        return [], []
    warnings: list[str] = []
    notes: list[Note] = []
    try:
        entries = sorted(notes_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return [], [f"Không đọc được thư mục notes: {exc}"]
    for path in entries:
        if not path.is_file():
            continue
        name = path.name
        if not name.endswith(".md"):
            continue
        file_note_id = name[: -len(".md")]
        try:
            validate_slug(file_note_id, what="id ghi chú")
        except ValidationError:
            warnings.append(f"Bỏ qua file có id không hợp lệ: {name}")
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"{name}: không đọc được file: {exc}")
            continue
        try:
            note, note_warnings = parse_note(text, note_id=file_note_id)
        except HarnessError as exc:
            warnings.append(f"{name}: {exc}")
            continue
        warnings.extend(f"{name}: {message}" for message in note_warnings)
        notes.append(note)

    if character is not None:
        notes = [note for note in notes if character in note.linked_characters]
    if chapter is not None:
        notes = [note for note in notes if chapter in note.linked_chapters]
    if event is not None:
        notes = [note for note in notes if event in note.linked_events]

    notes.sort(key=lambda note: note.id)
    notes.sort(key=lambda note: _updated_sort_key(note.updated), reverse=True)
    return notes, warnings


def read_note(story: Story, note_id: str) -> Note:
    """Đọc một ghi chú theo id (đã kiểm tra slug an toàn)."""
    safe_id = validate_slug(note_id, what="id ghi chú")
    path = _note_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy ghi chú '{note_id}'.")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise FrontmatterError(f"{path}: không đọc được file UTF-8: {exc}") from exc
    note, _ = parse_note(text, note_id=safe_id)
    return note


def _unique_id(story: Story, title: str) -> str:
    base = slugify(title)[:64].strip("-") or "ghi-chu"
    candidate = base
    i = 2
    while _note_path(story, candidate).exists():
        suffix = f"-{i}"
        candidate = f"{base[: 64 - len(suffix)].rstrip('-')}{suffix}"
        i += 1
    return candidate


def create_note(story: Story, cache_dir: Path, payload: dict) -> Note:
    """Tạo ghi chú mới trong ``story/notes/<id>.md``."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu ghi chú phải là một object.")
    title = _clean_title(payload.get("title"))

    raw_id = payload.get("id")
    if raw_id is not None:
        note_id = validate_slug(raw_id, what="id ghi chú")
        if _note_path(story, note_id).exists():
            raise ConflictError(f"Ghi chú '{note_id}' đã tồn tại.")
    else:
        note_id = _unique_id(story, title)

    warnings: list[str] = []
    note = Note(
        id=note_id,
        title=title,
        linked_characters=_normalize_links(
            payload.get("linked_characters"), "linked_characters", warnings
        ),
        linked_chapters=_normalize_chapters(payload.get("linked_chapters"), warnings),
        linked_events=_normalize_links(payload.get("linked_events"), "linked_events", warnings),
        updated=date.today().isoformat(),
        body=_normalize_body(payload.get("body")),
    )
    write_doc(_note_path(story, note_id), Doc(_note_meta(note), note.body))
    return note


def update_note(story: Story, cache_dir: Path, note_id: str, payload: dict) -> Note:
    """Cập nhật ghi chú: giữ nguyên field vắng mặt, backup bản cũ trước khi ghi."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu ghi chú phải là một object.")
    safe_id = validate_slug(note_id, what="id ghi chú")
    existing = read_note(story, safe_id)
    warnings: list[str] = []

    title = _clean_title(payload["title"]) if "title" in payload else existing.title
    if "linked_characters" in payload:
        linked_characters = _normalize_links(
            payload["linked_characters"], "linked_characters", warnings
        )
    else:
        linked_characters = existing.linked_characters
    if "linked_chapters" in payload:
        linked_chapters = _normalize_chapters(payload["linked_chapters"], warnings)
    else:
        linked_chapters = existing.linked_chapters
    if "linked_events" in payload:
        linked_events = _normalize_links(payload["linked_events"], "linked_events", warnings)
    else:
        linked_events = existing.linked_events
    body = _normalize_body(payload["body"]) if "body" in payload else existing.body

    updated = Note(
        id=safe_id,
        title=title,
        linked_characters=linked_characters,
        linked_chapters=linked_chapters,
        linked_events=linked_events,
        updated=date.today().isoformat(),
        body=body,
    )
    write_file_safe(cache_dir, _note_path(story, safe_id), render_note(updated))
    return updated


def delete_note(story: Story, cache_dir: Path, note_id: str) -> Path:
    """Chuyển file ghi chú vào ``<cache_dir>/trash/`` và trả đường dẫn đích."""
    safe_id = validate_slug(note_id, what="id ghi chú")
    path = _note_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy ghi chú '{note_id}'.")
    return move_to_trash(cache_dir, path)
