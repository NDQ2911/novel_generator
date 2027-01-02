"""Chapter writing pipeline: context -> optional lookup -> writer -> draft."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from .config import Config
from .context import WriteContext, build_base_context, render_user_message
from .errors import ProviderError
from .frontmatter import Doc, write_doc
from .lookup import apply_lookup
from .prompts import load_prompt
from .retrieval import SearchIndex
from .runs import backup_file
from .story import Story


@dataclass
class WriteResult:
    chapter: int
    draft_path: Path
    context: WriteContext
    finish_reason: str | None
    usage: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False


def count_words(text: str) -> int:
    return len(text.split())


def write_chapter(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client,
    lookup: str = "auto",
    search: SearchIndex | None = None,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
    stream_out: Callable[[str], None] | None = None,
    target_words: int | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> WriteResult:
    if lookup not in ("auto", "off"):
        raise ValueError(f"Giá trị lookup không hợp lệ: {lookup!r} (chỉ 'auto' hoặc 'off')")
    ctx = build_base_context(story, cfg, chapter, search=search, embedder=embedder)
    if lookup == "auto":
        ctx = apply_lookup(ctx, story, cfg, client)
    if target_words is not None:
        ctx.beat.target_words = target_words

    system = load_prompt(cfg.root, "write")
    user = render_user_message(ctx, cfg.language)
    runlog = getattr(client, "runlog", None)
    if runlog is not None:
        runlog.save("context.md", user)

    max_tokens = ctx.beat.target_words * 3 + 200
    result = client.chat(
        "writer",
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        max_tokens=max_tokens,
        stream=None,
        on_delta=stream_out,
    )
    text = (result.text or "").strip()
    if not text:
        raise ProviderError("Model viết trả phản hồi rỗng; giữ nguyên bản nháp cũ (nếu có).")

    if cancel_check is not None:
        cancel_check()
    draft = story.draft(chapter)
    backup_file(cfg.cache_dir, draft)
    meta = {
        "chapter": chapter,
        "title": ctx.beat.title,
        "pov": ctx.beat.pov,
        "status": "draft",
        "words": count_words(text),
        "generated": date.today().isoformat(),
        "sources": list(ctx.all_sources),
    }
    write_doc(draft, Doc(meta, text + "\n"))

    truncated = result.finish_reason == "length"
    warnings = list(ctx.warnings)
    if truncated:
        warnings.append(
            "Chương có thể bị cắt vì chạm trần token đầu ra (finish_reason=length)."
        )
    return WriteResult(
        chapter=chapter,
        draft_path=draft,
        context=ctx,
        finish_reason=result.finish_reason,
        usage=dict(result.usage or {}),
        warnings=warnings,
        truncated=truncated,
    )
