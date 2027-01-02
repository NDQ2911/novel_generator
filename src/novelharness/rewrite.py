"""One-shot chapter rewrite using the current canon files."""

from __future__ import annotations

from datetime import date
from typing import Callable

from .checks import Issue, read_report, run_check
from .config import Config
from .context import append_lookup_ref, build_base_context, render_user_message
from .errors import HarnessError, ProviderError
from .frontmatter import Doc, read_doc, write_doc
from .prompts import load_prompt
from .providers import LLMClient
from .retrieval import SearchIndex
from .runs import backup_file
from .story import Story
from .writer import WriteResult, count_words

TRUNCATION_WARNING = "Chương có thể bị cắt vì chạm trần token đầu ra (finish_reason=length)."


def _safe_source_path(story: Story, rel: object):
    if not isinstance(rel, str) or not rel.strip():
        return None
    if "\\" in rel or ":" in rel or rel.startswith("/"):
        return None
    if ".." in rel.split("/"):
        return None
    if not (rel.startswith("bible/") or rel.startswith("outline/")):
        return None
    path = story.resolve(rel)
    try:
        resolved = path.resolve()
        root = story.root.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_relative_to(root):
        return None
    return path


def _format_issues(issues: list[Issue]) -> str:
    lines = []
    for issue in issues:
        line = f'- [{issue.source}/{issue.kind}] {issue.message} | trích: "{issue.excerpt}"'
        if issue.suggestion:
            line += f" | gợi ý: {issue.suggestion}"
        lines.append(line)
    return "\n".join(lines)


def rewrite_chapter(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client: LLMClient,
    issues: list[Issue] | None = None,
    force: bool = False,
    search: SearchIndex | None = None,
    embedder=None,
    stream_out=None,
    cancel_check: Callable[[], None] | None = None,
) -> WriteResult | None:
    draft = story.draft(chapter)
    if not draft.exists():
        raise HarnessError(f"Chưa có bản nháp chương {chapter}: {story.rel(draft)}")
    draft_doc = read_doc(draft)

    if issues is None:
        report_path = story.report(chapter)
        if report_path.exists():
            issues = read_report(report_path).issues
        else:
            issues = run_check(story, cfg, chapter, client=client, search=search).issues
    if not issues and not force:
        return None

    ctx = build_base_context(story, cfg, chapter, search=search, embedder=embedder)

    report_path = story.report(chapter)
    if report_path.exists():
        sources = read_doc(report_path).meta.get("context_sources", []) or []
    else:
        sources = draft_doc.meta.get("sources", []) or []

    for rel in sources:
        if not isinstance(rel, str):
            continue
        if rel in ctx.all_sources:
            continue
        path = _safe_source_path(story, rel)
        if path is None:
            ctx.warnings.append(f"Bỏ qua nguồn không hợp lệ: {rel}")
            continue
        if not path.exists():
            ctx.warnings.append(f"Không tìm thấy file nguồn cũ: {rel}")
            continue
        if not path.is_file():
            ctx.warnings.append(f"Bỏ qua nguồn không hợp lệ: {rel}")
            continue
        ctx = append_lookup_ref(ctx, rel, read_doc(path).body, max_total_tokens=cfg.budget.lookup_tokens)

    system = load_prompt(cfg.root, "rewrite")
    user = (
        render_user_message(ctx, cfg.language)
        + f"\n<ban_nhap>\n{draft_doc.body.strip()}\n</ban_nhap>"
        + f"\n<loi_can_sua>\n{_format_issues(list(issues))}\n</loi_can_sua>"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    result = client.chat(
        "writer",
        messages,
        max_tokens=ctx.beat.target_words * 3 + 200,
        stream=None,
        on_delta=stream_out,
    )
    text = (result.text or "").strip()
    if not text:
        raise ProviderError("Phản hồi rỗng hoặc bị chặn")

    if cancel_check is not None:
        cancel_check()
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
        warnings.append(TRUNCATION_WARNING)
    return WriteResult(
        chapter=chapter,
        draft_path=draft,
        context=ctx,
        finish_reason=result.finish_reason,
        usage=dict(result.usage or {}),
        warnings=warnings,
        truncated=truncated,
    )
