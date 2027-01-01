"""Optional beat suggestion command."""

from __future__ import annotations

import re
from pathlib import Path

from .config import Config
from .context import tail_text
from .errors import HarnessError, ProviderError
from .frontmatter import Doc, read_doc, write_doc
from .prompts import load_prompt
from .story import Story


def _previous_chapter_text(story: Story, chapter: int) -> str:
    best: tuple[int, Path] | None = None
    for path in (story.root / "chapters").glob("ch-[0-9][0-9][0-9].md"):
        m = re.fullmatch(r"ch-(\d{3})\.md", path.name)
        if not m:
            continue
        n = int(m.group(1))
        if n < chapter and (best is None or n > best[0]):
            best = (n, path)
    if best is None:
        return ""
    return tail_text(read_doc(best[1]).body, 500)


def generate_beats_text(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client,
    arc: int | None = None,
    stream_out=None,
) -> str:
    """Gọi model đề xuất beat cho chương, trả text đã strip; không ghi file."""
    arcs_dir = story.root / "outline" / "arcs"
    if arc is not None:
        arc_files = [arcs_dir / f"arc-{arc:02d}.md"]
        arc_files = [f for f in arc_files if f.exists()]
    else:
        arc_files = sorted(arcs_dir.glob("*.md"))
    if not arc_files:
        raise HarnessError(f"Chưa có outline arc trong outline/arcs/ cho chương {chapter}.")
    arc_text = "\n\n".join(read_doc(f).body.strip() for f in arc_files)

    summary_path = story.resolve("state/summary.md")
    summary_text = read_doc(summary_path).body.strip() if summary_path.exists() else ""
    prev = _previous_chapter_text(story, chapter)

    blocks: list[str] = [f"<outline_arc>\n{arc_text}\n</outline_arc>"]
    if summary_text:
        blocks.append(f"<tom_tat_truyen>\n{summary_text}\n</tom_tat_truyen>")
    if prev:
        blocks.append(f"<doan_truoc>\n{prev}\n</doan_truoc>")
    blocks.append(
        f"<yeu_cau>\nĐề xuất 5–10 beat cho chương {chapter}. Mỗi beat một dòng bắt đầu bằng "
        '"1. ", "2. ", … Chỉ trả về danh sách beat, không tiêu đề, không giải thích.\n</yeu_cau>'
    )
    user = "\n\n".join(blocks)
    messages = [
        {"role": "system", "content": load_prompt(cfg.root, "beats")},
        {"role": "user", "content": user},
    ]
    result = client.chat("writer", messages, max_tokens=800, stream=None, on_delta=stream_out)
    text = (result.text or "").strip()
    if not text:
        raise ProviderError("Phản hồi rỗng hoặc bị chặn")
    return text


def suggest_beats(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client,
    arc: int | None = None,
    stream_out=None,
) -> Path:
    target = story.beats(chapter)
    if target.exists():
        raise HarnessError(f"File beat đã tồn tại, không ghi đè: {story.rel(target)}")

    text = generate_beats_text(
        story, cfg, chapter, client=client, arc=arc, stream_out=stream_out
    )

    meta: dict = {
        "chapter": chapter,
        "title": "",
        "pov": "",
        "target_words": 2000,
        "status": "planned",
    }
    if arc is not None:
        meta["arc"] = arc
    write_doc(target, Doc(meta, text + "\n"))
    return target
