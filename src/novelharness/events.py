"""Mốc sự kiện có cấu trúc trong ``story/events/evt-<slug>.md``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, FrontmatterError, HarnessError, NotFoundError, ValidationError
from .filetx import move_to_trash, write_file_safe
from .frontmatter import Doc, dump_text, parse_text, slugify, write_doc
from .library import validate_slug
from .story import Story

IMPORTANCE_LEVELS = ("main", "supporting", "mentioned")
IMPORTANCE_LABELS = {"main": "Chính", "supporting": "Phụ", "mentioned": "Nhắc đến"}
_RANK = {"main": 3, "supporting": 2, "mentioned": 1}
_STATUSES = ("canon", "draft")


@dataclass
class EventParticipant:
    name: str
    importance: str = "mentioned"


@dataclass
class StoryEvent:
    id: str
    title: str
    chapter: int | None
    order: int
    time_label: str
    participants: list[EventParticipant]
    status: str
    body: str


def normalize_participants(raw: object) -> tuple[list[EventParticipant], list[str]]:
    """Chuẩn hoá danh sách người tham gia, gộp trùng tên theo mức quan trọng cao nhất."""
    warnings: list[str] = []
    participants: list[EventParticipant] = []
    index_by_name: dict[str, int] = {}
    if not isinstance(raw, (list, tuple)):
        return participants, warnings
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name:
            continue
        raw_importance = item.get("importance")
        if raw_importance is None:
            importance = "mentioned"
        elif isinstance(raw_importance, str) and raw_importance.strip() in _RANK:
            importance = raw_importance.strip()
        else:
            importance = "mentioned"
            warnings.append(
                f"Mức quan trọng không hợp lệ {raw_importance!r} của nhân vật '{name}'; "
                "đã chuẩn hoá thành 'mentioned'."
            )
        if name in index_by_name:
            existing = participants[index_by_name[name]]
            if _RANK[importance] > _RANK[existing.importance]:
                existing.importance = importance
            continue
        index_by_name[name] = len(participants)
        participants.append(EventParticipant(name=name, importance=importance))
    return participants, warnings


def _normalize_chapter(raw: object) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        try:
            value = int(raw.strip())
        except ValueError:
            return None
        return value if value > 0 else None
    return None


def _normalize_order(raw: object) -> int:
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            return 0
    return 0


def _normalize_status(raw: object, warnings: list[str]) -> str:
    if raw is None:
        return "canon"
    if isinstance(raw, str) and raw.strip() in _STATUSES:
        return raw.strip()
    warnings.append(
        f"Trạng thái sự kiện (status) không hợp lệ {raw!r}; đã chuẩn hoá thành 'canon'."
    )
    return "canon"


def _normalize_time_label(raw: object) -> str:
    if raw is None:
        return ""
    return str(raw).strip() if isinstance(raw, str) else str(raw)


def _normalize_body(raw: object) -> str:
    if raw is None:
        return ""
    return raw if isinstance(raw, str) else str(raw)


def _clean_title(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError("Sự kiện phải có tiêu đề (title).")
    return raw.strip()


def parse_event(text: str, *, event_id: str) -> tuple[StoryEvent, list[str]]:
    """Đọc một sự kiện từ nội dung markdown; trả (event, warnings)."""
    doc = parse_text(text)
    meta = doc.meta
    warnings: list[str] = []

    title = _clean_title(meta.get("title"))

    file_id = meta.get("id")
    if file_id != event_id:
        warnings.append(
            f"id trong file {file_id!r} không khớp tên file {event_id!r}; dùng {event_id!r}."
        )

    chapter = _normalize_chapter(meta.get("chapter"))
    order = _normalize_order(meta.get("order", 0))
    time_label = _normalize_time_label(meta.get("time_label"))
    participants, participant_warnings = normalize_participants(meta.get("participants"))
    warnings.extend(participant_warnings)
    status = _normalize_status(meta.get("status"), warnings)

    event = StoryEvent(
        id=event_id,
        title=title,
        chapter=chapter,
        order=order,
        time_label=time_label,
        participants=participants,
        status=status,
        body=doc.body,
    )
    return event, warnings


def _event_meta(event: StoryEvent) -> dict:
    return {
        "id": event.id,
        "title": event.title,
        "chapter": event.chapter,
        "order": event.order,
        "time_label": event.time_label,
        "participants": [
            {"name": participant.name, "importance": participant.importance}
            for participant in event.participants
        ],
        "status": event.status,
    }


def render_event(event: StoryEvent) -> str:
    """Kết xuất sự kiện thành markdown với đúng thứ tự key frontmatter."""
    return dump_text(Doc(_event_meta(event), event.body))


def _events_dir(story: Story) -> Path:
    return story.root / "events"


def _event_path(story: Story, event_id: str) -> Path:
    return _events_dir(story) / f"evt-{event_id}.md"


def list_events(story: Story) -> tuple[list[StoryEvent], list[str]]:
    """Đọc toàn bộ sự kiện, bỏ qua file hỏng kèm cảnh báo."""
    events_dir = _events_dir(story)
    if not events_dir.is_dir():
        return [], []
    warnings: list[str] = []
    events: list[StoryEvent] = []
    try:
        entries = sorted(events_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return [], [f"Không đọc được thư mục events: {exc}"]
    for path in entries:
        if not path.is_file():
            continue
        name = path.name
        if not name.endswith(".md"):
            continue
        if not name.startswith("evt-"):
            warnings.append(f"Bỏ qua file không đúng dạng evt-<slug>.md: {name}")
            continue
        file_event_id = name[len("evt-"):-len(".md")]
        try:
            validate_slug(file_event_id, what="id sự kiện")
        except ValidationError:
            warnings.append(f"Bỏ qua file có id không hợp lệ: {name}")
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"{name}: không đọc được file: {exc}")
            continue
        try:
            event, event_warnings = parse_event(text, event_id=file_event_id)
        except HarnessError as exc:
            warnings.append(f"{name}: {exc}")
            continue
        warnings.extend(f"{name}: {message}" for message in event_warnings)
        events.append(event)
    events.sort(
        key=lambda event: (
            event.chapter is None,
            event.chapter or 0,
            event.order,
            f"evt-{event.id}.md",
        )
    )
    return events, warnings


def read_event(story: Story, event_id: str) -> StoryEvent:
    """Đọc một sự kiện theo id (đã kiểm tra slug an toàn)."""
    safe_id = validate_slug(event_id, what="id sự kiện")
    path = _event_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy sự kiện '{event_id}'.")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise FrontmatterError(f"{path}: không đọc được file UTF-8: {exc}") from exc
    event, _ = parse_event(text, event_id=safe_id)
    return event


def _unique_id(story: Story, title: str) -> str:
    base = slugify(title)[:64].strip("-") or "su-kien"
    candidate = base
    i = 2
    while _event_path(story, candidate).exists():
        suffix = f"-{i}"
        candidate = f"{base[: 64 - len(suffix)].rstrip('-')}{suffix}"
        i += 1
    return candidate


def create_event(
    story: Story, cache_dir: Path, payload: dict
) -> tuple[StoryEvent, list[str]]:
    """Tạo sự kiện mới trong ``story/events/evt-<id>.md``."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu sự kiện phải là một object.")
    title = _clean_title(payload.get("title"))
    warnings: list[str] = []

    raw_id = payload.get("id")
    if raw_id is not None:
        event_id = validate_slug(raw_id, what="id sự kiện")
        if _event_path(story, event_id).exists():
            raise ConflictError(f"Sự kiện '{event_id}' đã tồn tại.")
    else:
        event_id = _unique_id(story, title)

    participants, participant_warnings = normalize_participants(payload.get("participants"))
    warnings.extend(participant_warnings)
    event = StoryEvent(
        id=event_id,
        title=title,
        chapter=_normalize_chapter(payload.get("chapter")),
        order=_normalize_order(payload.get("order", 0)),
        time_label=_normalize_time_label(payload.get("time_label")),
        participants=participants,
        status=_normalize_status(payload.get("status"), warnings),
        body=_normalize_body(payload.get("body")),
    )
    write_doc(_event_path(story, event_id), Doc(_event_meta(event), event.body))
    return event, warnings


def update_event(
    story: Story, cache_dir: Path, event_id: str, payload: dict
) -> tuple[StoryEvent, list[str]]:
    """Cập nhật sự kiện: giữ nguyên field vắng mặt, backup bản cũ trước khi ghi."""
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu sự kiện phải là một object.")
    safe_id = validate_slug(event_id, what="id sự kiện")
    existing = read_event(story, safe_id)
    warnings: list[str] = []

    title = _clean_title(payload["title"]) if "title" in payload else existing.title
    chapter = (
        _normalize_chapter(payload["chapter"])
        if "chapter" in payload
        else existing.chapter
    )
    order = _normalize_order(payload["order"]) if "order" in payload else existing.order
    time_label = (
        _normalize_time_label(payload["time_label"])
        if "time_label" in payload
        else existing.time_label
    )
    if "participants" in payload:
        participants, participant_warnings = normalize_participants(payload["participants"])
        warnings.extend(participant_warnings)
    else:
        participants = existing.participants
    if "status" in payload:
        status = _normalize_status(payload["status"], warnings)
    else:
        status = existing.status
    body = _normalize_body(payload["body"]) if "body" in payload else existing.body

    updated = StoryEvent(
        id=safe_id,
        title=title,
        chapter=chapter,
        order=order,
        time_label=time_label,
        participants=participants,
        status=status,
        body=body,
    )
    write_file_safe(cache_dir, _event_path(story, safe_id), render_event(updated))
    return updated, warnings


def delete_event(story: Story, cache_dir: Path, event_id: str) -> Path:
    """Chuyển file sự kiện vào ``<cache_dir>/trash/`` và trả đường dẫn đích."""
    safe_id = validate_slug(event_id, what="id sự kiện")
    path = _event_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy sự kiện '{event_id}'.")
    return move_to_trash(cache_dir, path)


def current_position(story: Story) -> dict:
    """Vị trí chương hiện tại kèm chú thích nếu có nháp mới hơn chương chính thức."""
    current_chapter = story.latest_official_chapter()
    latest_draft = story.latest_draft_chapter()
    if latest_draft > current_chapter:
        draft_chapter: int | None = latest_draft
        note = f"Có nháp chương {latest_draft} mới hơn chương chính thức {current_chapter}."
    else:
        draft_chapter = None
        note = ""
    return {
        "current_chapter": current_chapter,
        "draft_chapter": draft_chapter,
        "note": note,
    }
