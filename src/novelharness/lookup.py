"""Optional single lookup pass: let the lookup model request extra files."""
from __future__ import annotations

from dataclasses import replace

from .config import Config
from .context import (
    LookupOutcome,
    WriteContext,
    append_lookup_ref,
    render_lookup_message,
)
from .errors import ConfigError, JsonParseError, ProviderError
from .frontmatter import read_doc
from .index import collect_entries, render_index
from .jsonutil import extract_json
from .prompts import load_prompt
from .story import Story


def _failed(ctx: WriteContext, message: str) -> WriteContext:
    return replace(
        ctx,
        lookup_files=list(ctx.lookup_files),
        warnings=[*ctx.warnings, f"Bỏ qua lượt lookup: {message}"],
        lookup=LookupOutcome(warning=message),
    )


def apply_lookup(ctx: WriteContext, story: Story, cfg: Config, client) -> WriteContext:
    entries = collect_entries(story)
    loaded = set(ctx.all_sources) | {e.path for e in ctx.entities} | {r.path for r in ctx.retrieved}
    loaded |= {r.path for r in ctx.lookup_files}
    remaining = [e for e in entries if e.path not in loaded]
    index_text = render_index(remaining, cfg.budget.index_tokens)
    messages = [
        {"role": "system", "content": load_prompt(cfg.root, "lookup")},
        {
            "role": "user",
            "content": render_lookup_message(ctx, index_text, cfg.budget.lookup_max_files),
        },
    ]
    try:
        result = client.chat("lookup", messages, max_tokens=300, stream=False)
        data = extract_json(result.text)
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            return _failed(ctx, "phản hồi lookup không có trường 'files' dạng danh sách")
    except (JsonParseError, ProviderError, ConfigError) as e:
        return _failed(ctx, str(e))

    valid_paths = {e.path for e in entries}
    raw_files: list[str] = []
    rejected: list[str] = []
    for item in data["files"]:
        if not isinstance(item, str):
            rejected.append(str(item))
            continue
        rel = item.strip().replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        raw_files.append(rel)

    new_ctx = replace(
        ctx,
        lookup_files=list(ctx.lookup_files),
        warnings=list(ctx.warnings),
        all_sources=list(ctx.all_sources),
    )
    added_any = 0
    seen: set[str] = set()
    for rel in raw_files:
        if rel in seen or rel not in valid_paths or rel in loaded:
            rejected.append(rel)
            seen.add(rel)
            continue
        seen.add(rel)
        if added_any >= cfg.budget.lookup_max_files:
            break
        before = len(new_ctx.lookup_files)
        body = read_doc(story.resolve(rel)).body
        candidate = append_lookup_ref(
            new_ctx, rel, body, max_total_tokens=cfg.budget.lookup_tokens
        )
        if len(candidate.lookup_files) == before:
            break  # hết ngân sách token cho lookup
        new_ctx = candidate
        added_any += 1

    added = list(new_ctx.lookup_files)
    new_ctx.lookup = LookupOutcome(requested=raw_files, added=added, rejected=rejected, warning=None)
    return new_ctx
