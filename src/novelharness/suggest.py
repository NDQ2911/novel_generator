"""Đề xuất AI có cấu trúc cho nhân vật/sự kiện/ghi chú/beat (không ghi file)."""

from __future__ import annotations

import json

from .beats import _previous_chapter_text
from .config import Config
from .context import TRIM_SUFFIX, trim_to_budget
from .entities import list_entities
from .errors import HarnessError, JsonParseError, ValidationError
from .events import normalize_participants
from .frontmatter import read_doc
from .jsonutil import extract_json
from .story import Story
from .tokens import CHARS_PER_TOKEN, estimate_tokens

SUGGEST_KINDS = ("character", "event", "beat", "note")

_PREMISE_MAX_TOKENS = 500
_SUMMARY_MAX_TOKENS = 600
_EVENT_CHAPTER_MAX_TOKENS = 900
_BEAT_ARC_MAX_TOKENS = 700
_BEAT_PREV_MAX_TOKENS = 500
_INSTRUCTION_MAX_TOKENS = 250
_CURRENT_MAX_TOKENS = 800
_MAX_CHARACTER_NAMES = 80

_SCHEMAS = {
    "character": (
        '{"name": "Tên nhân vật", "aliases": [], "status": "draft", '
        '"description": "", "tinh_cach": "", "dac_diem": [], "body": ""}'
    ),
    "event": (
        '{"title": "Tiêu đề sự kiện", "chapter": 1, "order": 0, "time_label": "", '
        '"participants": [{"name": "Tên nhân vật", "importance": "main"}], '
        '"status": "draft", "body": ""}'
    ),
    "note": (
        '{"title": "Tiêu đề ghi chú", "linked_characters": [], '
        '"linked_chapters": [], "linked_events": [], "body": ""}'
    ),
    "beat": '{"body": "1. ...\\n2. ...\\n3. ...\\n4. ...\\n5. ..."}',
}

_KIND_LABELS = {
    "character": "hồ sơ nhân vật mới",
    "event": "mốc sự kiện mới",
    "note": "ghi chú mới",
    "beat": "danh sách beat cho chương",
}

_KIND_HINTS = {
    "character": (
        'Giữ name ngắn gọn và không trùng nhân vật hiện có; aliases và dac_diem '
        'là mảng chuỗi; status đặt "draft".'
    ),
    "event": (
        "chapter là số nguyên dương hoặc null; order là số nguyên; participants là "
        'mảng object {"name", "importance"} với importance thuộc main/supporting/mentioned; '
        'status luôn là "draft".'
    ),
    "note": (
        "linked_characters và linked_events là mảng chuỗi; linked_chapters là mảng "
        "số nguyên."
    ),
    "beat": (
        'body gồm 5–10 dòng, mỗi dòng bắt đầu bằng "1. ", "2. ", … đánh số liên tiếp; '
        "không thêm tiêu đề hay giải thích."
    ),
}

_SYSTEM_PROMPT = (
    "Bạn là trợ lý biên tập truyện tiếng Việt. Dựa trên ngữ cảnh được cung cấp, hãy "
    "đề xuất nội dung mới bám sát premise, tóm tắt và nhân vật hiện có, không mâu "
    "thuẫn với dữ kiện đã có.\n"
    "Chỉ trả về đúng một JSON hợp lệ (không bọc khối mã markdown, không giải thích "
    "thêm) với đúng các khoá được yêu cầu."
)


# ---------------------------------------------------------------------------
# Helpers (chỉ đọc, không ghi file)
# ---------------------------------------------------------------------------

def _bounded(text: str, max_tokens: int) -> str:
    if not text or estimate_tokens(text) <= max_tokens:
        return text
    if max_tokens <= 0:
        return ""
    trimmed, _ = trim_to_budget(text, max_tokens)
    if trimmed:
        return trimmed
    max_chars = max(0, int(max_tokens * CHARS_PER_TOKEN))
    while max_chars > 0 and estimate_tokens(
        text[:max_chars] + TRIM_SUFFIX
    ) > max_tokens:
        max_chars -= 1
    if max_chars > 0:
        return text[:max_chars].rstrip() + TRIM_SUFFIX
    return ""


def _optional_body(story: Story, rel: str) -> str:
    path = story.resolve(rel)
    if not path.is_file():
        return ""
    try:
        return read_doc(path).body.strip()
    except (HarnessError, OSError, UnicodeDecodeError):
        return ""


def _character_names(story: Story) -> list[str]:
    try:
        records = list_entities(story, type="character")
    except HarnessError:
        records = []
    names: list[str] = []
    for record in records:
        name = record.name.strip()
        if name and name not in names:
            names.append(name)
        if len(names) >= _MAX_CHARACTER_NAMES:
            break
    return names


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


def _text(raw: object) -> str:
    return raw if isinstance(raw, str) else ""


def _string_list(raw: object, field: str, warnings: list[str]) -> list[str]:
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


def _chapter_links(raw: object, warnings: list[str]) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items: list[object] = list(raw)
    elif isinstance(raw, (int, str)) and not isinstance(raw, bool):
        items = [raw]
    else:
        warnings.append("Trường linked_chapters phải là danh sách; đã bỏ qua.")
        return []
    chapters: list[int] = []
    for item in items:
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


def _event_chapter_text(story: Story, chapter: int | None) -> str:
    if chapter is None:
        return ""
    for path in (story.draft(chapter), story.chapter(chapter), story.beats(chapter)):
        if not path.is_file():
            continue
        try:
            body = read_doc(path).body.strip()
        except (HarnessError, OSError, UnicodeDecodeError):
            continue
        if body:
            return _bounded(body, _EVENT_CHAPTER_MAX_TOKENS)
    return ""


def _arc_text(story: Story) -> str:
    arcs_dir = story.root / "outline" / "arcs"
    if not arcs_dir.is_dir():
        return ""
    parts: list[str] = []
    for path in sorted(arcs_dir.glob("*.md")):
        if not path.is_file():
            continue
        try:
            body = read_doc(path).body.strip()
        except (HarnessError, OSError, UnicodeDecodeError):
            continue
        if body:
            parts.append(body)
    return _bounded("\n\n".join(parts), _BEAT_ARC_MAX_TOKENS)


# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------

def _validate_payload(payload: object) -> tuple[str, int | None, dict | None]:
    if not isinstance(payload, dict):
        raise ValidationError("Dữ liệu đề xuất phải là một object.")
    raw_instruction = payload.get("instruction")
    instruction = raw_instruction.strip() if isinstance(raw_instruction, str) else ""
    chapter = _normalize_chapter(payload.get("chapter"))
    raw_current = payload.get("current")
    current = (
        raw_current
        if isinstance(raw_current, dict) and raw_current
        else None
    )
    return instruction, chapter, current


def _build_user_message(
    story: Story,
    kind: str,
    *,
    instruction: str,
    chapter: int | None,
    current: dict | None,
) -> str:
    blocks: list[str] = []

    premise = _bounded(
        _optional_body(story, "bible/premise.md"), _PREMISE_MAX_TOKENS
    )
    if premise:
        blocks.append(f"<tien_de>\n{premise}\n</tien_de>")

    summary = _bounded(
        _optional_body(story, "state/summary.md"), _SUMMARY_MAX_TOKENS
    )
    if summary:
        blocks.append(f"<tom_tat_truyen>\n{summary}\n</tom_tat_truyen>")

    names = _character_names(story)
    if names:
        names_text = "\n".join(f"- {name}" for name in names)
        blocks.append(f"<nhan_vat_hien_co>\n{names_text}\n</nhan_vat_hien_co>")

    if kind == "event":
        chapter_text = _event_chapter_text(story, chapter)
        if chapter_text:
            blocks.append(f"<noi_dung_chuong>\n{chapter_text}\n</noi_dung_chuong>")
    elif kind == "beat":
        arc_text = _arc_text(story)
        if arc_text:
            blocks.append(f"<outline_arc>\n{arc_text}\n</outline_arc>")
        if chapter is not None:
            try:
                prev = _previous_chapter_text(story, chapter)
            except (HarnessError, OSError, UnicodeDecodeError):
                prev = ""
            prev = _bounded(prev, _BEAT_PREV_MAX_TOKENS)
            if prev:
                blocks.append(f"<doan_truoc>\n{prev}\n</doan_truoc>")

    if instruction:
        blocks.append(
            f"<chi_dan>\n{_bounded(instruction, _INSTRUCTION_MAX_TOKENS)}\n</chi_dan>"
        )

    if current is not None:
        try:
            current_text = json.dumps(
                current, ensure_ascii=False, default=str, indent=2
            )
        except (TypeError, ValueError):
            current_text = ""
        if current_text:
            blocks.append(
                "<goi_y_hien_tai>\n"
                f"{_bounded(current_text, _CURRENT_MAX_TOKENS)}\n"
                "</goi_y_hien_tai>"
            )

    request = (
        f"Hãy đề xuất {_KIND_LABELS[kind]} dưới dạng đúng một JSON hợp lệ, chỉ gồm "
        f"các khoá: {_SCHEMAS[kind]}. {_KIND_HINTS[kind]} Không thêm giải thích, "
        "không bọc trong khối mã markdown."
    )
    blocks.append(f"<yeu_cau>\n{request}\n</yeu_cau>")
    return "\n\n".join(blocks)


def _system_prompt(kind: str) -> str:
    return (
        f"{_SYSTEM_PROMPT}\n"
        f"Cấu trúc JSON cho {kind}: {_SCHEMAS[kind]}\n"
        f"{_KIND_HINTS[kind]}"
    )


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

def _required_text(data: dict, key: str, message: str) -> str:
    raw = data.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise JsonParseError(message)
    return raw.strip()


def _normalize_character(data: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    name = _required_text(
        data, "name", "Phản hồi đề xuất nhân vật thiếu tên (name) hợp lệ."
    )
    raw_status = data.get("status")
    status = (
        raw_status.strip()
        if isinstance(raw_status, str) and raw_status.strip()
        else "draft"
    )
    draft = {
        "name": name,
        "aliases": _string_list(data.get("aliases"), "aliases", warnings),
        "status": status,
        "description": _text(data.get("description")),
        "tinh_cach": _text(data.get("tinh_cach")),
        "dac_diem": _string_list(data.get("dac_diem"), "dac_diem", warnings),
        "body": _text(data.get("body")),
    }
    return draft, warnings


def _normalize_event(data: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    title = _required_text(
        data, "title", "Phản hồi đề xuất sự kiện thiếu tiêu đề (title) hợp lệ."
    )
    raw_time_label = data.get("time_label")
    time_label = raw_time_label.strip() if isinstance(raw_time_label, str) else ""
    participants_raw, participant_warnings = normalize_participants(
        data.get("participants")
    )
    warnings.extend(participant_warnings)
    draft = {
        "title": title,
        "chapter": _normalize_chapter(data.get("chapter")),
        "order": _normalize_order(data.get("order")),
        "time_label": time_label,
        "participants": [
            {"name": participant.name, "importance": participant.importance}
            for participant in participants_raw
        ],
        # AI không được tự tạo canon: đề xuất sự kiện luôn là bản nháp.
        "status": "draft",
        "body": _text(data.get("body")),
    }
    return draft, warnings


def _normalize_note(data: dict) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    title = _required_text(
        data, "title", "Phản hồi đề xuất ghi chú thiếu tiêu đề (title) hợp lệ."
    )
    draft = {
        "title": title,
        "linked_characters": _string_list(
            data.get("linked_characters"), "linked_characters", warnings
        ),
        "linked_chapters": _chapter_links(data.get("linked_chapters"), warnings),
        "linked_events": _string_list(
            data.get("linked_events"), "linked_events", warnings
        ),
        "body": _text(data.get("body")),
    }
    return draft, warnings


def _normalize_beat(data: dict) -> tuple[dict, list[str]]:
    body = _required_text(
        data, "body", "Phản hồi đề xuất beat thiếu nội dung (body) hợp lệ."
    )
    return {"body": body}, []


_NORMALIZERS = {
    "character": _normalize_character,
    "event": _normalize_event,
    "note": _normalize_note,
    "beat": _normalize_beat,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def suggest_ai(
    story: Story,
    cfg: Config,
    kind: str,
    payload: dict,
    *,
    client,
    stream_out=None,
) -> dict:
    """Gọi model đề xuất một đối tượng có cấu trúc; không ghi bất kỳ file nào."""
    if not isinstance(kind, str) or kind not in SUGGEST_KINDS:
        raise ValidationError(
            f"Loại đề xuất không hợp lệ: {kind!r} "
            f"(chỉ nhận {', '.join(SUGGEST_KINDS)})."
        )
    instruction, chapter, current = _validate_payload(payload)

    user = _build_user_message(
        story,
        kind,
        instruction=instruction,
        chapter=chapter,
        current=current,
    )
    messages = [
        {"role": "system", "content": _system_prompt(kind)},
        {"role": "user", "content": user},
    ]
    result = client.chat(
        "chat", messages, max_tokens=1200, stream=None, on_delta=stream_out
    )
    data = extract_json(result.text)
    if not isinstance(data, dict):
        raise JsonParseError(
            "Phản hồi đề xuất không đúng cấu trúc JSON yêu cầu (cần một object)."
        )
    draft, warnings = _NORMALIZERS[kind](data)
    return {"kind": kind, "draft": draft, "warnings": warnings}
