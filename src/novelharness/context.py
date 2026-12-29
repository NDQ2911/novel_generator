"""Deterministic base context builder, budget trimming and prompt rendering."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from .config import Config
from .errors import ContextBudgetError, HarnessError
from .frontmatter import normalize_text, read_doc
from .index import ENTITY_KINDS, IndexEntry, collect_entries
from .matching import find_by_name, find_mentions
from .retrieval import SearchIndex
from .state_files import stale_thread_warnings
from .story import Story
from .tokens import effective_budget, estimate_tokens

TRIM_SUFFIX = "\n…(còn tiếp, chưa nạp hết)"


@dataclass
class ChunkRef:
    path: str
    heading: str | None
    text: str
    tokens: int
    reason: str


@dataclass
class LookupOutcome:
    requested: list[str] = field(default_factory=list)
    added: list[ChunkRef] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    warning: str | None = None


@dataclass
class BeatInfo:
    chapter: int
    title: str
    pov: str
    target_words: int
    arc: int | None
    entities: list[str]
    status: str
    body: str


@dataclass
class WriteContext:
    chapter: int
    beat: BeatInfo
    style: str
    rules: str
    premise: str
    state_summary: str
    state_threads: str
    character_states: str
    entities: list[ChunkRef] = field(default_factory=list)
    retrieved: list[ChunkRef] = field(default_factory=list)
    lookup_files: list[ChunkRef] = field(default_factory=list)
    previous_tail: str = ""
    previous_path: str | None = None
    warnings: list[str] = field(default_factory=list)
    all_sources: list[str] = field(default_factory=list)
    lookup: LookupOutcome | None = None
    total_tokens: int = 0
    language: str = "vi"


def _beat_int(story: Story, path: Path, meta: dict, key: str, default):
    raw = meta.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        raise HarnessError(f"Giá trị '{key}' trong {story.rel(path)} phải là số nguyên: {raw!r}")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            pass
    raise HarnessError(f"Giá trị '{key}' trong {story.rel(path)} phải là số nguyên: {raw!r}")


def load_beat(story: Story, chapter: int) -> BeatInfo:
    path = story.beats(chapter)
    if not path.exists():
        raise HarnessError(f"Chưa có file beat cho chương {chapter}: {story.rel(path)}")
    doc = read_doc(path)
    body = doc.body.strip()
    if not body:
        raise HarnessError(f"Beat chương {chapter} đang rỗng: {story.rel(path)}")
    meta = doc.meta
    arc = _beat_int(story, path, meta, "arc", None)
    target_words = _beat_int(story, path, meta, "target_words", 2000)
    entities_raw = meta.get("entities")
    if isinstance(entities_raw, str):
        entities = [entities_raw.strip()] if entities_raw.strip() else []
    elif isinstance(entities_raw, list):
        entities = [x.strip() for x in entities_raw if isinstance(x, str) and x.strip()]
    else:
        entities = []
    return BeatInfo(
        chapter=chapter,
        title=str(meta.get("title") or ""),
        pov=str(meta.get("pov") or ""),
        target_words=target_words,
        arc=arc,
        entities=entities,
        status=str(meta.get("status") or "planned"),
        body=body,
    )


def tail_text(text: str, max_tokens: int = 700) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    kept_rev: list[str] = []
    budget = max_tokens
    for para in reversed(paras):
        pt = estimate_tokens(para)
        if pt <= budget:
            kept_rev.append(para)
            budget -= pt
            continue
        if budget > 0:
            take: list[str] = []
            used = 0
            for word in reversed(para.split()):
                wt = estimate_tokens(word)
                if used + wt > budget:
                    break
                take.append(word)
                used += wt
            if take:
                kept_rev.append(" ".join(reversed(take)))
        break
    return "\n\n".join(reversed(kept_rev)).strip()


def select_character_states(text: str, names: list[str], *, whole_threshold: int = 800) -> str:
    if not text or not text.strip():
        return ""
    if whole_threshold > 0 and estimate_tokens(text) <= whole_threshold:
        return text
    lines = text.split("\n")
    heading_idx = [i for i, line in enumerate(lines) if line.startswith("### ")]
    if not heading_idx:
        return text
    wanted = {normalize_text(n).strip() for n in names if n and n.strip()}
    out = list(lines[: heading_idx[0]])
    for k, start in enumerate(heading_idx):
        end = heading_idx[k + 1] if k + 1 < len(heading_idx) else len(lines)
        section_name = lines[start][4:].strip()
        if normalize_text(section_name).strip() in wanted:
            out.extend(lines[start:end])
    return "\n".join(out) if out else ""


def trim_to_budget(text: str, max_tokens: int) -> tuple[str, int]:
    if not text:
        return "", 0
    if estimate_tokens(text) <= max_tokens:
        return text, estimate_tokens(text)
    if max_tokens <= 0:
        return "", 0
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    kept: list[str] = []
    for para in paras:
        candidate = "\n\n".join([*kept, para]) + TRIM_SUFFIX
        if estimate_tokens(candidate) <= max_tokens:
            kept.append(para)
        else:
            break
    if not kept:
        return "", 0
    out = "\n\n".join(kept) + TRIM_SUFFIX
    return out, estimate_tokens(out)


def append_lookup_ref(ctx: WriteContext, rel: str, body: str, *, max_total_tokens: int) -> WriteContext:
    used = sum(r.tokens for r in ctx.lookup_files)
    if used >= max_total_tokens:
        return ctx
    text, tokens = trim_to_budget(body, max_total_tokens - used)
    if not text:
        return ctx
    ref = ChunkRef(rel, None, text, tokens, "lookup")
    all_sources = list(ctx.all_sources)
    if rel not in all_sources:
        all_sources.append(rel)
    new_ctx = replace(ctx, lookup_files=[*ctx.lookup_files, ref], all_sources=all_sources)
    new_ctx.total_tokens = estimate_tokens(render_user_message(new_ctx, new_ctx.language))
    return new_ctx


def _read_optional(story: Story, rel: str) -> str:
    path = story.resolve(rel)
    if not path.exists():
        return ""
    return read_doc(path).body.strip()


def _refresh_sources(ctx: WriteContext) -> WriteContext:
    sources: list[str] = []

    def add(rel: str | None, present: bool) -> None:
        if rel and present and rel not in sources:
            sources.append(rel)

    add("bible/style.md", bool(ctx.style))
    add("bible/rules.md", bool(ctx.rules))
    add("bible/premise.md", bool(ctx.premise))
    add("state/summary.md", bool(ctx.state_summary))
    add("state/threads.md", bool(ctx.state_threads))
    add("state/character-states.md", bool(ctx.character_states))
    for ref in ctx.entities:
        add(ref.path, bool(ref.text))
    add(ctx.previous_path, bool(ctx.previous_tail))
    for ref in ctx.retrieved:
        add(ref.path, bool(ref.text))
    for ref in ctx.lookup_files:
        add(ref.path, bool(ref.text))
    ctx.all_sources = sources
    ctx.total_tokens = estimate_tokens(render_user_message(ctx, ctx.language))
    return ctx


def build_base_context(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    search: SearchIndex | None = None,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
) -> WriteContext:
    beat = load_beat(story, chapter)
    entries = collect_entries(story)
    entities_by_path: dict[str, IndexEntry] = {e.path: e for e in entries if e.kind in ENTITY_KINDS}

    style_path = story.resolve("bible/style.md")
    if not style_path.exists():
        raise HarnessError("Thiếu file văn phong: bible/style.md")
    style = read_doc(style_path).body.strip()
    rules = _read_optional(story, "bible/rules.md")
    premise = _read_optional(story, "bible/premise.md")
    raw_summary = _read_optional(story, "state/summary.md")
    raw_threads = _read_optional(story, "state/threads.md")
    raw_states = _read_optional(story, "state/character-states.md")

    relevant: list[tuple[IndexEntry, str]] = []
    seen: set[str] = set()

    def add_entries(paths: list[str], reason: str) -> None:
        for path in paths:
            if path in seen or path not in entities_by_path:
                continue
            seen.add(path)
            relevant.append((entities_by_path[path], reason))

    if beat.pov:
        add_entries(find_by_name(beat.pov, entries), "pov")
    for name in beat.entities:
        add_entries(find_by_name(name, entries), "explicit")
    add_entries(find_mentions(beat.body, entries), "beat")

    def names_of(items: list[tuple[IndexEntry, str]]) -> list[str]:
        out: list[str] = []
        for entry, _ in items:
            for name in [entry.title, *entry.aliases]:
                if name and name not in out:
                    out.append(name)
        return out

    state_names = names_of(relevant)
    pov_explicit_names = names_of([(e, r) for e, r in relevant if r in ("pov", "explicit")])

    # Ruling Task 6: always filter character-states to the characters relevant to
    # this chapter (test_build_context_blocks_entities_and_retrieval expects the
    # unrelated "Người Khác" section to be absent even though the file is short).
    character_states = select_character_states(raw_states, state_names, whole_threshold=0)

    entity_refs: list[ChunkRef] = []
    for entry, reason in relevant:
        body = read_doc(story.resolve(entry.path)).body.strip()
        entity_refs.append(ChunkRef(entry.path, None, body, estimate_tokens(body), reason))

    previous_tail = ""
    previous_path: str | None = None
    if chapter > 1:
        prev_file = story.chapter(chapter - 1)
        if prev_file.exists():
            previous_tail = tail_text(read_doc(prev_file).body.strip(), 700)
            previous_path = story.rel(prev_file)

    retrieved: list[ChunkRef] = []
    warnings: list[str] = stale_thread_warnings(
        raw_threads, current_chapter=chapter, threshold=cfg.stale_thread_chapters
    )
    if search is not None:
        search.ensure(story)
        query = "\n".join([beat.body, " ".join(state_names), previous_tail])
        embed_model = ""
        if "embed" in cfg.models and embedder is not None:
            embed_model = cfg.models["embed"].name
        exclude = {ref.path for ref in entity_refs} | {
            "bible/style.md", "bible/rules.md", "bible/premise.md",
            "state/summary.md", "state/threads.md", "state/character-states.md",
        }
        if previous_path:
            exclude.add(previous_path)
        hits = search.search(
            query, exclude=exclude, limit=30, embedder=embedder, embed_model=embed_model
        )
        used_tokens = 0
        for hit in hits:
            if used_tokens + hit.chunk.tokens > cfg.budget.retrieval_tokens:
                continue
            retrieved.append(
                ChunkRef(hit.chunk.path, hit.chunk.heading, hit.chunk.text,
                         hit.chunk.tokens, "search")
            )
            used_tokens += hit.chunk.tokens
        if search.last_warning:
            warnings.append(search.last_warning)

    ctx = WriteContext(
        chapter=chapter,
        beat=beat,
        style=style,
        rules=rules,
        premise=premise,
        state_summary=raw_summary,
        state_threads=raw_threads,
        character_states=character_states,
        entities=entity_refs,
        retrieved=retrieved,
        lookup_files=[],
        previous_tail=previous_tail,
        previous_path=previous_path,
        warnings=warnings,
        all_sources=[],
        lookup=None,
        total_tokens=0,
        language=cfg.language,
    )

    limit = effective_budget(cfg.budget.context_tokens)
    ctx = _refresh_sources(ctx)
    if ctx.total_tokens > limit:
        trimmed_retrieved = list(ctx.retrieved)
        while trimmed_retrieved and ctx.total_tokens > limit:
            trimmed_retrieved.pop()
            ctx.retrieved = trimmed_retrieved
            ctx = _refresh_sources(ctx)
        trimmed_entities = list(ctx.entities)
        while trimmed_entities and ctx.total_tokens > limit:
            trimmed_entities.pop()
            ctx.entities = trimmed_entities
            ctx = _refresh_sources(ctx)
        if ctx.total_tokens > limit:
            narrowed = select_character_states(raw_states, pov_explicit_names, whole_threshold=0)
            if narrowed != ctx.character_states:
                ctx.character_states = narrowed
                ctx = _refresh_sources(ctx)
        for attr in ("premise", "state_threads", "state_summary"):
            if ctx.total_tokens <= limit:
                break
            if getattr(ctx, attr):
                setattr(ctx, attr, "")
                ctx = _refresh_sources(ctx)
        if ctx.total_tokens > limit:
            raise ContextBudgetError(
                f"Ngữ cảnh tối thiểu vượt ngân sách: {ctx.total_tokens} > {limit} token "
                f"(context_tokens={cfg.budget.context_tokens}). Hãy tăng budget.context_tokens "
                "hoặc rút gọn beat/style/rules/chương trước."
            )
    return ctx


def _ref_source(ref: ChunkRef) -> str:
    return ref.path + (f"#{ref.heading}" if ref.heading else "")


def render_user_message(ctx: WriteContext, language: str = "vi") -> str:
    blocks: list[str] = []
    if ctx.style:
        blocks.append(f"<van_phong>\n{ctx.style}\n</van_phong>")
    if ctx.rules:
        blocks.append(f"<quy_tac>\n{ctx.rules}\n</quy_tac>")
    if ctx.premise:
        blocks.append(f"<tien_de>\n{ctx.premise}\n</tien_de>")

    state_parts: list[str] = []
    if ctx.state_summary:
        state_parts.append(f"<!-- nguồn: state/summary.md -->\n{ctx.state_summary}")
    if ctx.state_threads:
        state_parts.append(f"<!-- nguồn: state/threads.md -->\n{ctx.state_threads}")
    if ctx.character_states:
        state_parts.append(f"<!-- nguồn: state/character-states.md -->\n{ctx.character_states}")
    if state_parts:
        blocks.append("<trang_thai>\n" + "\n\n".join(state_parts) + "\n</trang_thai>")

    if ctx.entities:
        body = "\n\n".join(f"<!-- nguồn: {r.path} -->\n{r.text}" for r in ctx.entities)
        blocks.append(f"<nhan_vat>\n{body}\n</nhan_vat>")

    blocks.append(f"<beat>\n{ctx.beat.body}\n</beat>")

    refs = [*ctx.retrieved, *ctx.lookup_files]
    if refs:
        parts = [f"<!-- nguồn: {_ref_source(r)} -->\n{r.text}" for r in refs]
        blocks.append("<tai_lieu_tim_duoc>\n" + "\n\n".join(parts) + "\n</tai_lieu_tim_duoc>")

    if ctx.previous_tail:
        blocks.append(f"<doan_truoc>\n{ctx.previous_tail}\n</doan_truoc>")

    title_part = f": {ctx.beat.title}" if ctx.beat.title else ""
    pov = ctx.beat.pov or "theo beat"
    blocks.append(
        "<yeu_cau>\n"
        f"Viết chương {ctx.chapter}{title_part}. POV: {pov}. Khoảng {ctx.beat.target_words} từ. "
        f"Ngôn ngữ: {language}. Chỉ viết đúng các beat đã cho; không thêm sự kiện trọng đại ngoài beat; "
        "chỉ dùng thông tin trong hồ sơ; không giải thích hay ghi chú ngoài truyện.\n"
        "</yeu_cau>"
    )
    return "\n\n".join(blocks)


def render_lookup_message(ctx: WriteContext, index_text: str, max_files: int) -> str:
    loaded = "\n".join(f"- {p}" for p in ctx.all_sources) or "- (không có)"
    return (
        f"<da_nap>\n{loaded}\n</da_nap>\n\n"
        f"<beat>\n{ctx.beat.body}\n</beat>\n\n"
        f"<muc_luc>\n{index_text}\n</muc_luc>\n\n"
        "Trả về đúng một JSON dạng {\"files\": [\"đường_dẫn\", ...]} gồm tối đa "
        f"{max_files} đường dẫn có trong mục lục còn thiếu để viết chương; "
        "nếu đủ thông tin trả {\"files\": []}."
    )


def render_context_summary(ctx: WriteContext, cfg: Config) -> str:
    effective = effective_budget(cfg.budget.context_tokens)
    lines = [
        f"Chương {ctx.chapter} — {ctx.beat.title} "
        f"(POV: {ctx.beat.pov}, ~{ctx.beat.target_words} từ, beat: {ctx.beat.status})",
        f"Ngân sách: {ctx.total_tokens}/{cfg.budget.context_tokens} token (hiệu dụng {effective})",
    ]

    def line(reason: str, label: str, tokens: int) -> None:
        lines.append(f"- [{reason}] {label}: {tokens} token")

    if ctx.style:
        line("style", "bible/style.md", estimate_tokens(ctx.style))
    if ctx.rules:
        line("rules", "bible/rules.md", estimate_tokens(ctx.rules))
    if ctx.premise:
        line("premise", "bible/premise.md", estimate_tokens(ctx.premise))
    if ctx.state_summary:
        line("state", "state/summary.md", estimate_tokens(ctx.state_summary))
    if ctx.state_threads:
        line("state", "state/threads.md", estimate_tokens(ctx.state_threads))
    if ctx.character_states:
        line("state", "state/character-states.md", estimate_tokens(ctx.character_states))
    for ref in ctx.entities:
        line(ref.reason, ref.path, ref.tokens)
    for ref in ctx.retrieved:
        line(ref.reason, _ref_source(ref), ref.tokens)
    for ref in ctx.lookup_files:
        line(ref.reason, ref.path, ref.tokens)
    if ctx.previous_tail and ctx.previous_path:
        line("previous", ctx.previous_path, estimate_tokens(ctx.previous_tail))
    for warning in ctx.warnings:
        lines.append(f"Cảnh báo: {warning}")
    return "\n".join(lines)
