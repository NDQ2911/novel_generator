"""Pure helpers that update the author-owned state markdown files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

STATE_FIELDS = (
    "Vị trí",
    "Tình trạng",
    "Đang giữ",
    "Quan hệ",
    "Mục tiêu",
    "Thông tin đã biết",
)
MAX_RECENT_CHAPTERS = 5

_CHAPTER_MARKER_PREFIX = "- Cập nhật đến chương:"
_TIMELINE_START = "<!-- harness:moc-thoi-gian -->"
_TIMELINE_END = "<!-- /harness -->"


def _single_line(value: str) -> str:
    return str(value).replace("\r\n", " ").replace("\n", " ").strip()


# ---------------------------------------------------------------------------
# character-states.md
# ---------------------------------------------------------------------------

def _section_bounds(lines: list[str], heading: str) -> tuple[int, int] | None:
    start = None
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].strip().startswith("### "):
            end = j
            break
    return start, end


def _touch_chapter_marker(lines: list[str], heading: str, chapter: int) -> None:
    bounds = _section_bounds(lines, heading)
    if bounds is None:
        return
    start, end = bounds
    for i in range(start + 1, end):
        if lines[i].strip().startswith(_CHAPTER_MARKER_PREFIX):
            lines[i] = f"- Cập nhật đến chương: {chapter}"
            return
    # Insert at the end of the section, before trailing blank lines.
    insert_at = end
    while insert_at > start + 1 and lines[insert_at - 1].strip() == "":
        insert_at -= 1
    lines.insert(insert_at, f"- Cập nhật đến chương: {chapter}")


@dataclass
class CharacterState:
    name: str
    fields: dict[str, str]
    updated_chapter: int


def _chapter_marker_value(line: str) -> int:
    stripped = line.strip()
    if not stripped.startswith(_CHAPTER_MARKER_PREFIX):
        return 0
    raw = stripped[len(_CHAPTER_MARKER_PREFIX):].strip()
    try:
        return int(raw)
    except ValueError:
        return 0


def parse_character_states(text: str) -> dict[str, CharacterState]:
    """Parse character sections in file order, filling missing fields with '—'."""
    lines = text.split("\n")
    states: dict[str, CharacterState] = {}
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("### "):
            continue
        name = stripped[4:].strip()
        if not name or name in states:
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            if lines[j].strip().startswith("### "):
                end = j
                break
        fields = {field_name: "—" for field_name in STATE_FIELDS}
        updated = 0
        marker_seen = False
        for raw in lines[i + 1:end]:
            body = raw.strip()
            for field_name in STATE_FIELDS:
                prefix = f"- {field_name}:"
                if body.startswith(prefix):
                    fields[field_name] = body[len(prefix):].strip()
                    break
            if not marker_seen and body.startswith(_CHAPTER_MARKER_PREFIX):
                updated = _chapter_marker_value(body)
                marker_seen = True
        states[name] = CharacterState(name=name, fields=fields, updated_chapter=updated)
    return states


def _new_character_section(
    name: str, values: dict[str, str], chapter: int
) -> str:
    clean = {
        key: _single_line(value)
        for key, value in values.items()
        if key in STATE_FIELDS
    }
    lines = [f"### {name}"]
    for field_name in STATE_FIELDS:
        lines.append(f"- {field_name}: {clean.get(field_name, '—')}")
    lines.append(f"- Cập nhật đến chương: {chapter}")
    return "\n".join(lines)


def _append_character_section(
    text: str, name: str, values: dict[str, str], chapter: int
) -> str:
    section = _new_character_section(name, values, chapter)
    prefix = text.rstrip("\n")
    if prefix:
        return prefix + "\n\n" + section + "\n"
    return section + "\n"


def ensure_character_state(text: str, name: str, *, chapter: int) -> str:
    heading = f"### {name}"
    if _section_bounds(text.split("\n"), heading) is not None:
        return text
    return _append_character_section(text, name, {}, chapter)


def _character_insert_index(lines: list[str], start: int, end: int) -> int:
    for i in range(start + 1, end):
        if lines[i].strip().startswith(_CHAPTER_MARKER_PREFIX):
            return i
    insert_at = end
    while insert_at > start + 1 and lines[insert_at - 1].strip() == "":
        insert_at -= 1
    return insert_at


def upsert_character_state(
    text: str, name: str, values: dict[str, str], *, chapter: int
) -> str:
    heading = f"### {name}"
    lines = text.split("\n")
    if _section_bounds(lines, heading) is None:
        return _append_character_section(text, name, values, chapter)

    for field_name in STATE_FIELDS:
        if field_name not in values:
            continue
        bounds = _section_bounds(lines, heading)
        if bounds is None:
            break
        start, end = bounds
        prefix = f"- {field_name}:"
        new_line = f"- {field_name}: {_single_line(values[field_name])}"
        replaced = False
        for i in range(start + 1, end):
            if lines[i].strip().startswith(prefix):
                lines[i] = new_line
                replaced = True
                break
        if not replaced:
            lines.insert(_character_insert_index(lines, start, end), new_line)

    bounds = _section_bounds(lines, heading)
    if bounds is not None:
        start, end = bounds
        marker_idx = None
        old_marker = 0
        for i in range(start + 1, end):
            if lines[i].strip().startswith(_CHAPTER_MARKER_PREFIX):
                marker_idx = i
                old_marker = _chapter_marker_value(lines[i])
                break
        new_marker = max(old_marker, chapter)
        marker_line = f"- Cập nhật đến chương: {new_marker}"
        if marker_idx is not None:
            lines[marker_idx] = marker_line
        else:
            lines.insert(_character_insert_index(lines, start, end), marker_line)
    return "\n".join(lines)


def rename_character_state(
    text: str, old_name: str, new_name: str
) -> tuple[str, bool]:
    lines = text.split("\n")
    old_heading = f"### {old_name}"
    if _section_bounds(lines, old_heading) is None:
        return text, False
    if _section_bounds(lines, f"### {new_name}") is not None:
        return text, False
    for i, line in enumerate(lines):
        if line.strip() == old_heading:
            lines[i] = f"### {new_name}"
            break
    return "\n".join(lines), True


def remove_character_state(text: str, name: str) -> tuple[str, bool]:
    lines = text.split("\n")
    bounds = _section_bounds(lines, f"### {name}")
    if bounds is None:
        return text, False
    start, end = bounds
    removed_at_end = end == len(lines)
    del lines[start:end]
    if removed_at_end:
        while len(lines) >= 2 and lines[-1] == "" and lines[-2] == "":
            lines.pop()
    return "\n".join(lines), True


def apply_character_state_patch(
    text: str, updates: list[tuple[str, str, str]], chapter: int
) -> tuple[str, list[str]]:
    """Replace only the named fields of existing character sections."""
    if not updates:
        return text, []
    lines = text.split("\n")
    warnings: list[str] = []
    applied = False
    for name, field_name, value in updates:
        heading = f"### {name}"
        bounds = _section_bounds(lines, heading)
        if bounds is None:
            warnings.append(f"Nhân vật '{name}' chưa có mục trong character-states.md")
            continue
        if field_name not in STATE_FIELDS:
            warnings.append(f"Trường không hợp lệ: {field_name}")
            continue
        start, end = bounds
        prefix = f"- {field_name}:"
        replaced = False
        for i in range(start + 1, end):
            if lines[i].strip().startswith(prefix):
                lines[i] = f"- {field_name}: {_single_line(value)}"
                replaced = True
                break
        if not replaced:
            warnings.append(f"Thiếu trường '{field_name}' của '{name}'")
            continue
        applied = True
        _touch_chapter_marker(lines, heading, chapter)
    if not applied:
        return text, warnings
    return "\n".join(lines), warnings


# ---------------------------------------------------------------------------
# threads.md
# ---------------------------------------------------------------------------

@dataclass
class ThreadItem:
    thread_id: str
    text: str
    opened_chapter: int
    closed_chapter: int | None = None
    han_chuong: int | None = None


_THREAD_HEAD_RE = re.compile(r"^- \[( |x)\] (T\d+) \| (.+?) \| mở ở chương (\d+)(.*)$")
_THREAD_CLOSED_RE = re.compile(r"^đóng ở chương (\d+)$")
_THREAD_DEADLINE_RE = re.compile(r"^(?:hạn chương|han[_ ]chuong)\s*:?\s*(\d+)$", re.IGNORECASE)


def _parse_thread_line(raw: str) -> ThreadItem | None:
    m = _THREAD_HEAD_RE.match(raw.strip())
    if not m:
        return None
    closed: int | None = None
    deadline: int | None = None
    tail = m.group(5).strip()
    if tail:
        if not tail.startswith("|"):
            return None
        tail = tail[1:].strip()
        for segment in tail.split("|"):
            part = segment.strip()
            if not part:
                return None
            cm = _THREAD_CLOSED_RE.match(part)
            if cm and closed is None:
                closed = int(cm.group(1))
                continue
            dm = _THREAD_DEADLINE_RE.match(part)
            if dm and deadline is None:
                deadline = int(dm.group(1))
                continue
            return None
    return ThreadItem(
        thread_id=m.group(2),
        text=m.group(3),
        opened_chapter=int(m.group(4)),
        closed_chapter=closed,
        han_chuong=deadline,
    )


def parse_threads(text: str) -> list[ThreadItem]:
    items: list[ThreadItem] = []
    for raw in text.split("\n"):
        item = _parse_thread_line(raw)
        if item is not None:
            items.append(item)
    return items


def _render_thread(item: ThreadItem) -> str:
    box = "x" if item.closed_chapter is not None else " "
    line = f"- [{box}] {item.thread_id} | {item.text} | mở ở chương {item.opened_chapter}"
    if item.closed_chapter is not None:
        line += f" | đóng ở chương {item.closed_chapter}"
    if item.han_chuong is not None:
        line += f" | hạn chương {item.han_chuong}"
    return line


def render_threads(items: list[ThreadItem]) -> str:
    return "\n".join(_render_thread(item) for item in items)


def next_thread_id(items: list[ThreadItem]) -> str:
    highest = 0
    for item in items:
        m = re.fullmatch(r"T(\d+)", item.thread_id)
        if m:
            highest = max(highest, int(m.group(1)))
    return f"T{highest + 1}"


def thread_issues(
    item: ThreadItem, *, current_chapter: int, threshold: int
) -> list[str]:
    """Cảnh báo quá hạn / mở quá lâu cho một mối dây."""
    if threshold < 1 or item.closed_chapter is not None:
        return []
    warnings: list[str] = []
    if item.han_chuong is not None and current_chapter > item.han_chuong:
        warnings.append(
            f"Mối dây {item.thread_id} đã quá hạn chương {item.han_chuong} "
            f"(hiện chương {current_chapter}) — {item.text}"
        )
    age = current_chapter - item.opened_chapter
    if age >= threshold:
        warnings.append(
            f"Mối dây {item.thread_id} mở quá lâu: {age} chương kể từ chương "
            f"{item.opened_chapter} (ngưỡng {threshold}) — {item.text}"
        )
    return warnings


def stale_thread_warnings(text: str, *, current_chapter: int, threshold: int) -> list[str]:
    """Cảnh báo các mối dây còn mở đã kéo dài ít nhất ``threshold`` chương."""
    if threshold < 1:
        return []
    warnings: list[str] = []
    for item in parse_threads(text):
        warnings.extend(
            thread_issues(item, current_chapter=current_chapter, threshold=threshold)
        )
    return warnings


def patch_thread(
    text: str,
    thread_id: str,
    *,
    current_chapter: int,
    closed: bool | None = None,
    set_deadline: bool = False,
    han_chuong: int | None = None,
) -> tuple[str, list[str]]:
    """Đóng/mở hoặc đổi hạn một mối dây trong threads.md."""
    lines = text.split("\n")
    found_idx: int | None = None
    item: ThreadItem | None = None
    for i, raw in enumerate(lines):
        parsed = _parse_thread_line(raw)
        if parsed is not None and parsed.thread_id == thread_id:
            found_idx = i
            item = parsed
            break
    if item is None or found_idx is None:
        return text, [f"Không tìm thấy mối dây {thread_id}."]
    if closed is None and not set_deadline:
        return text, []

    new_closed = item.closed_chapter
    if closed is True:
        if new_closed is None:
            new_closed = current_chapter
    elif closed is False:
        new_closed = None

    new_deadline = item.han_chuong
    if set_deadline:
        new_deadline = han_chuong

    desired = ThreadItem(
        item.thread_id,
        item.text,
        item.opened_chapter,
        new_closed,
        new_deadline,
    )
    new_line = _render_thread(desired)
    if new_line == lines[found_idx].strip():
        return text, []
    lines[found_idx] = new_line
    return "\n".join(lines), []


def add_threads_and_close(
    text: str, chapter: int, new_texts: list[str], close_ids: list[str]
) -> tuple[str, list[str], list[str]]:
    lines = text.split("\n")
    warnings: list[str] = []

    for tid in close_ids:
        found = None
        for i, raw in enumerate(lines):
            item = _parse_thread_line(raw)
            if item is not None and item.thread_id == tid:
                found = (i, raw.strip(), item)
                break
        if found is None:
            warnings.append(f"Không tìm thấy mối dây {tid}.")
            continue
        i, raw_line, item = found
        if item.closed_chapter is not None or raw_line.startswith("- [x] "):
            warnings.append(f"Mối dây {tid} đã đóng.")
            continue
        lines[i] = _render_thread(
            ThreadItem(item.thread_id, item.text, item.opened_chapter, chapter, item.han_chuong)
        )

    opened: list[str] = []
    existing = parse_threads("\n".join(lines))
    for raw_text in new_texts:
        clean = re.sub(r"\s+", " ", str(raw_text).strip()).replace("|", "/")
        if any(t.text == clean and t.opened_chapter == chapter for t in existing):
            continue
        tid = next_thread_id(parse_threads("\n".join(lines)))
        line = f"- [ ] {tid} | {clean} | mở ở chương {chapter}"
        if lines and lines[-1] == "":
            lines.insert(len(lines) - 1, line)
        else:
            lines.append(line)
        existing.append(ThreadItem(tid, clean, chapter))
        opened.append(tid)

    return "\n".join(lines), opened, warnings


# ---------------------------------------------------------------------------
# summary.md
# ---------------------------------------------------------------------------

@dataclass
class SummaryDoc:
    condensed: str
    condensed_through: int
    recent: list[tuple[int, str]] = field(default_factory=list)


_CONDENSED_RE = re.compile(r"^## Tóm tắt cô đọng \(đến chương (\d+)\)$")


def parse_summary(text: str) -> SummaryDoc:
    lines = text.split("\n")
    condensed = ""
    through = 0
    recent: list[tuple[int, str]] = []

    for i, line in enumerate(lines):
        stripped = line.strip()
        m = _CONDENSED_RE.match(stripped)
        if m:
            through = int(m.group(1))
            body: list[str] = []
            for j in range(i + 1, len(lines)):
                if lines[j].strip().startswith("## "):
                    break
                body.append(lines[j])
            value = "\n".join(body).strip()
            condensed = "" if value == "(chưa có)" else value
            break

    # Recent chapters: everything after "## Các chương gần đây"
    start = None
    for i, line in enumerate(lines):
        if line.strip() == "## Các chương gần đây":
            start = i + 1
            break
    if start is not None:
        current_n: int | None = None
        current_body: list[str] = []
        chapter_re = re.compile(r"^### Chương (\d+)$")

        def flush() -> None:
            if current_n is not None:
                recent.append((current_n, "\n".join(current_body).strip()))

        for line in lines[start:]:
            stripped = line.strip()
            if stripped.startswith("## "):
                break
            cm = chapter_re.match(stripped)
            if cm:
                flush()
                current_n = int(cm.group(1))
                current_body = []
            elif current_n is not None:
                current_body.append(line)
        flush()

    return SummaryDoc(condensed=condensed, condensed_through=through, recent=recent)


def render_summary(doc: SummaryDoc) -> str:
    lines = [
        "# Tóm tắt truyện",
        "",
        f"## Tóm tắt cô đọng (đến chương {doc.condensed_through})",
        doc.condensed if doc.condensed else "(chưa có)",
        "",
        "## Các chương gần đây",
    ]
    for n, text in doc.recent:
        lines.append(f"### Chương {n}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# timeline.md and changelog.md
# ---------------------------------------------------------------------------

def add_timeline_milestones(text: str, chapter: int, milestones: list[str]) -> str:
    if not milestones:
        return text
    new_lines = [f"- [Chương {chapter}] {_single_line(m)}" for m in milestones]
    lines = text.split("\n")
    start = end = None
    for i, line in enumerate(lines):
        if _TIMELINE_START in line and start is None:
            start = i
        if _TIMELINE_END in line and end is None:
            end = i
    if start is not None and end is not None and start < end:
        chapter_prefix = f"- [Chương {chapter}] "
        kept = [line for line in lines[start + 1:end] if not line.strip().startswith(chapter_prefix)]
        lines[start + 1:end] = [*kept, *new_lines]
        return "\n".join(lines)
    prefix = text.rstrip("\n")
    block = "\n\n" + _TIMELINE_START + "\n" + "\n".join(new_lines) + "\n" + _TIMELINE_END + "\n"
    return prefix + block


def append_changelog(text: str, chapter: int, bullets: list[str]) -> str:
    if not bullets:
        return text
    heading = f"## Chương {chapter}"
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            break
    if start is not None:
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if lines[j].strip().startswith("## "):
                end = j
                break
        section = [heading, *(f"- {_single_line(b)}" for b in bullets), ""]
        return "\n".join(lines[:start] + section + lines[end:])
    return (
        text.rstrip("\n")
        + f"\n\n{heading}\n"
        + "".join(f"- {_single_line(b)}\n" for b in bullets)
    )
