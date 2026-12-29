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


_THREAD_RE = re.compile(
    r"^- \[( |x)\] (T\d+) \| (.+?) \| mở ở chương (\d+)(?: \| đóng ở chương (\d+))?$"
)


def parse_threads(text: str) -> list[ThreadItem]:
    items: list[ThreadItem] = []
    for raw in text.split("\n"):
        m = _THREAD_RE.match(raw.strip())
        if not m:
            continue
        items.append(
            ThreadItem(
                thread_id=m.group(2),
                text=m.group(3),
                opened_chapter=int(m.group(4)),
                closed_chapter=int(m.group(5)) if m.group(5) else None,
            )
        )
    return items


def _render_thread(item: ThreadItem) -> str:
    box = "x" if item.closed_chapter is not None else " "
    line = f"- [{box}] {item.thread_id} | {item.text} | mở ở chương {item.opened_chapter}"
    if item.closed_chapter is not None:
        line += f" | đóng ở chương {item.closed_chapter}"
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


def stale_thread_warnings(text: str, *, current_chapter: int, threshold: int) -> list[str]:
    """Cảnh báo các mối dây còn mở đã kéo dài ít nhất ``threshold`` chương."""
    if threshold < 1:
        return []
    warnings: list[str] = []
    for item in parse_threads(text):
        if item.closed_chapter is not None:
            continue
        age = current_chapter - item.opened_chapter
        if age >= threshold:
            warnings.append(
                f"Mối dây {item.thread_id} mở quá lâu: {age} chương kể từ chương "
                f"{item.opened_chapter} (ngưỡng {threshold}) — {item.text}"
            )
    return warnings


def add_threads_and_close(
    text: str, chapter: int, new_texts: list[str], close_ids: list[str]
) -> tuple[str, list[str], list[str]]:
    lines = text.split("\n")
    warnings: list[str] = []

    for tid in close_ids:
        found = None
        for i, raw in enumerate(lines):
            m = _THREAD_RE.match(raw.strip())
            if m and m.group(2) == tid:
                found = (i, m)
                break
        if found is None:
            warnings.append(f"Không tìm thấy mối dây {tid}.")
            continue
        i, m = found
        if m.group(1) == "x":
            warnings.append(f"Mối dây {tid} đã đóng.")
            continue
        lines[i] = (
            f"- [x] {tid} | {m.group(3)} | mở ở chương {m.group(4)} | đóng ở chương {chapter}"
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
