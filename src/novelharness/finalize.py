"""Two-phase chapter finalization: state proposal, diff confirmation, and commit."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from .config import Config
from .context import load_beat
from .errors import (
    ConfigError,
    HarnessError,
    JsonParseError,
    ProviderError,
    StateProposalError,
)
from .frontmatter import Doc, dump_text, read_doc, slugify, write_doc, write_text_atomic
from .index import ENTITY_KINDS, rebuild_index
from .jsonutil import extract_json
from .prompts import load_prompt
from .runs import backup_file
from .state_files import (
    MAX_RECENT_CHAPTERS,
    SummaryDoc,
    add_threads_and_close,
    add_timeline_milestones,
    append_changelog,
    apply_character_state_patch,
    parse_summary,
    parse_threads,
    render_summary,
)
from .story import Story
from .writer import count_words

STATE_FILES = [
    "state/summary.md",
    "state/threads.md",
    "state/character-states.md",
    "state/changelog.md",
    "bible/timeline.md",
]

GROUPS = ("tom_tat", "threads", "trang_thai", "timeline", "changelog", "thuc_the_moi")

_ENTITY_FOLDERS = {
    "character": "characters",
    "location": "locations",
    "item": "items",
    "faction": "factions",
}


@dataclass
class NewEntity:
    type: str
    ten: str
    bi_danh: list[str]
    mo_ta: str


@dataclass
class StateProposal:
    chapter: int
    summary: str
    events: list[str]
    new_threads: list[str]
    close_threads: list[str]
    state_updates: list[tuple[str, str, str]]
    new_entities: list[NewEntity]
    milestones: list[str]
    evidence: list[str] = field(default_factory=list)


@dataclass
class FilePatch:
    group: str
    path: str
    old_text: str | None
    new_text: str
    description: str
    evidence: list[str] = field(default_factory=list)


@dataclass
class FinalizeResult:
    chapter: int
    chapter_path: Path
    applied: list[str]
    rejected: list[str]
    warnings: list[str]


def _read_optional(story: Story, rel: str) -> str:
    path = story.resolve(rel)
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def parse_state_json(raw: str, chapter: int) -> StateProposal:
    data = extract_json(raw)
    if not isinstance(data, dict):
        raise JsonParseError("JSON phải là một đối tượng")
    summary = data.get("tom_tat")
    if not isinstance(summary, str) or not summary.strip():
        raise JsonParseError("Thiếu trường 'tom_tat' dạng chuỗi khác rỗng")

    def _str_list(key: str) -> list[str]:
        items = data.get(key)
        if not isinstance(items, list):
            return []
        return [x.strip() for x in items if isinstance(x, str) and x.strip()]

    events = _str_list("su_kien")
    milestones = _str_list("moc_thoi_gian")
    close_threads = _str_list("day_dong")

    new_threads: list[str] = []
    raw_threads = data.get("day_moi")
    if isinstance(raw_threads, list):
        for item in raw_threads:
            if isinstance(item, str) and item.strip():
                new_threads.append(item.strip())
            elif isinstance(item, dict):
                desc = item.get("mo_ta")
                if isinstance(desc, str) and desc.strip():
                    new_threads.append(desc.strip())

    state_updates: list[tuple[str, str, str]] = []
    raw_updates = data.get("trang_thai_thay_doi")
    if isinstance(raw_updates, list):
        for item in raw_updates:
            if not isinstance(item, dict):
                continue
            nv = item.get("nhan_vat")
            truong = item.get("truong")
            gt = item.get("gia_tri_moi")
            if isinstance(nv, str) and nv.strip() and isinstance(truong, str) and truong.strip() and isinstance(gt, str):
                state_updates.append((nv.strip(), truong.strip(), gt.strip()))

    new_entities: list[NewEntity] = []
    raw_entities = data.get("thuc_the_moi")
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if not isinstance(item, dict):
                continue
            etype = item.get("type")
            ten = item.get("ten")
            if etype not in ENTITY_KINDS or not isinstance(ten, str) or not ten.strip():
                continue
            raw_aliases = item.get("bi_danh")
            aliases = [a.strip() for a in raw_aliases if isinstance(a, str) and a.strip()] if isinstance(raw_aliases, list) else []
            mo_ta = item.get("mo_ta")
            new_entities.append(NewEntity(etype, ten.strip(), aliases, mo_ta.strip() if isinstance(mo_ta, str) else ""))

    raw_evidence = data.get("bang_chung")
    if isinstance(raw_evidence, str):
        evidence = [raw_evidence.strip()] if raw_evidence.strip() else []
    elif isinstance(raw_evidence, list):
        evidence = [x.strip() for x in raw_evidence if isinstance(x, str) and x.strip()]
    else:
        evidence = []

    return StateProposal(
        chapter=chapter,
        summary=summary.strip(),
        events=events,
        new_threads=new_threads,
        close_threads=close_threads,
        state_updates=state_updates,
        new_entities=new_entities,
        milestones=milestones,
        evidence=evidence,
    )


def generate_summary(story: Story, cfg: Config, chapter: int, chapter_text: str, *, client) -> str:
    system = load_prompt(cfg.root, "summarize")
    user = (
        f'<chuong so="{chapter}">\n{chapter_text}\n</chuong>\n'
        "Hãy tóm tắt chương này trong 80–150 từ."
    )
    result = client.chat(
        "summary",
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=400,
        stream=False,
    )
    text = (result.text or "").strip()
    if not text:
        raise ProviderError("Model tóm tắt trả nội dung rỗng.")
    return text


def generate_state_proposal(
    story: Story,
    cfg: Config,
    chapter: int,
    chapter_text: str,
    summary_text: str,
    *,
    client,
) -> StateProposal:
    beat = load_beat(story, chapter)
    threads = _read_optional(story, "state/threads.md")
    char_states = _read_optional(story, "state/character-states.md")
    story_summary = _read_optional(story, "state/summary.md")
    user = "\n\n".join([
        f"<tom_tat_chuong>\n{summary_text}\n</tom_tat_chuong>",
        f'<chuong so="{chapter}">\n{chapter_text}\n</chuong>',
        f"<beat>\n{beat.body}\n</beat>",
        f"<threads_hien_tai>\n{threads}\n</threads_hien_tai>",
        f"<trang_thai_nhan_vat_hien_tai>\n{char_states}\n</trang_thai_nhan_vat_hien_tai>",
        f"<tom_tat_truyen_hien_tai>\n{story_summary}\n</tom_tat_truyen_hien_tai>",
    ])
    system = load_prompt(cfg.root, "state-update")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

    raw = ""
    for attempt in range(2):
        result = client.chat("state", messages, max_tokens=1500, stream=False)
        raw = (result.text or "")
        try:
            return parse_state_json(raw, chapter)
        except JsonParseError as exc:
            if attempt == 0:
                messages = messages + [
                    {"role": "assistant", "content": raw},
                    {
                        "role": "user",
                        "content": "Lần trước trả về không đúng JSON. Hãy trả lại đúng một JSON hợp lệ, không giải thích.",
                    },
                ]
                continue
            raise StateProposalError(f"Model state trả JSON không hợp lệ: {exc}", raw=raw) from exc
    raise StateProposalError("Model state trả JSON không hợp lệ.", raw=raw)


def _find_excerpt(text: str, name: str) -> str | None:
    candidates = [name] + sorted(name.split(), key=len, reverse=True)
    for needle in candidates:
        if not needle.strip():
            continue
        match = re.search(re.escape(needle), text, flags=re.IGNORECASE)
        if match:
            start = max(0, match.start() - 120)
            end = min(len(text), match.end() + 120)
            return text[start:end].replace("\n", " ").strip()
    return None


def _condense_summary(cfg: Config, doc: SummaryDoc, overflow: list[tuple[int, str]], client) -> str | None:
    if client is None:
        return None
    system = load_prompt(cfg.root, "summarize")
    user = "\n\n".join([
        f"<tom_tat_co_dong>\n{doc.condensed or '(chưa có)'}\n</tom_tat_co_dong>",
        "<cac_tom_tat_can_nen>\n"
        + "\n".join(f"### Chương {n}\n{t}" for n, t in overflow)
        + "\n</cac_tom_tat_can_nen>",
        "Hãy nén: viết một đoạn tóm tắt cô đọng mới (≤150 từ) gộp bản cũ và các tóm tắt trên. Chỉ trả về đoạn văn.",
    ])
    try:
        result = client.chat(
            "summary",
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=300,
            stream=False,
        )
    except (ProviderError, ConfigError):
        return None
    text = (result.text or "").strip()
    return text or None


def build_patches(
    story: Story,
    cfg: Config,
    chapter: int,
    proposal: StateProposal,
    chapter_text: str,
    *,
    client=None,
    today: str | None = None,
) -> tuple[list[FilePatch], list[str]]:
    today = today or date.today().isoformat()
    warns: list[str] = []
    patches: list[FilePatch] = []
    chapter_norm = re.sub(r"\s+", " ", chapter_text).strip().casefold()
    for quote in proposal.evidence:
        q = re.sub(r"\s+", " ", quote).strip()
        if q and q.casefold() not in chapter_norm:
            warns.append(f'Bằng chứng không tìm thấy trong chương: "{q}"')

    # 1. summary.md
    cur = _read_optional(story, "state/summary.md")
    doc = parse_summary(cur)
    doc.recent = [(n, t) for n, t in doc.recent if n != chapter]
    doc.recent.append((chapter, proposal.summary))
    doc.recent.sort(key=lambda item: item[0])
    if len(doc.recent) > MAX_RECENT_CHAPTERS:
        overflow = doc.recent[:-MAX_RECENT_CHAPTERS]
        doc.recent = doc.recent[-MAX_RECENT_CHAPTERS:]
        doc.condensed_through = max(doc.condensed_through, max(n for n, _ in overflow))
        new_condensed = _condense_summary(cfg, doc, overflow, client)
        if new_condensed is None:
            doc.condensed = (doc.condensed + " " + " ".join(t for _, t in overflow)).strip()
            warns.append("Không nén được tóm tắt cô đọng bằng model; đã nối thô các tóm tắt cũ.")
        else:
            doc.condensed = new_condensed
    new_text = render_summary(doc)
    if new_text != cur:
        patches.append(
            FilePatch("tom_tat", "state/summary.md", cur, new_text, f"Tóm tắt cuộn (thêm chương {chapter})")
        )

    # 2. threads.md
    cur = _read_optional(story, "state/threads.md")
    open_before = {t.thread_id for t in parse_threads(cur) if t.closed_chapter is None}
    new_text, opened_ids, tw = add_threads_and_close(
        cur, chapter, proposal.new_threads, proposal.close_threads
    )
    warns.extend(tw)
    if new_text != cur:
        patches.append(FilePatch("threads", "state/threads.md", cur, new_text, "Mối dây (mở/đóng)"))
    closed_ok: list[str] = []
    for tid in proposal.close_threads:
        if tid in open_before and tid not in closed_ok:
            closed_ok.append(tid)

    # 3. character-states.md
    cur = _read_optional(story, "state/character-states.md")
    new_text, sw = apply_character_state_patch(cur, proposal.state_updates, chapter)
    warns.extend(sw)
    if new_text != cur:
        patches.append(
            FilePatch("trang_thai", "state/character-states.md", cur, new_text, "Trạng thái nhân vật")
        )

    # 4. timeline.md
    cur = _read_optional(story, "bible/timeline.md")
    new_text = add_timeline_milestones(cur, chapter, proposal.milestones)
    if new_text != cur:
        patches.append(FilePatch("timeline", "bible/timeline.md", cur, new_text, "Mốc thời gian"))

    # 5. new entity stubs (not written yet, collected for order and changelog)
    stub_patches: list[FilePatch] = []
    created_names: list[str] = []
    for entity in proposal.new_entities:
        folder = _ENTITY_FOLDERS[entity.type]
        path = f"bible/{folder}/{slugify(entity.ten)}.md"
        if story.resolve(path).exists() or any(p.path == path for p in stub_patches):
            warns.append(f"Thực thể đã tồn tại, bỏ qua: {path}")
            continue
        excerpt = _find_excerpt(chapter_text, entity.ten) or entity.mo_ta
        meta = {
            "type": entity.type,
            "name": entity.ten,
            "aliases": entity.bi_danh,
            "status": "draft",
            "description": entity.mo_ta,
            "updated": today,
            "chapter": chapter,
        }
        body = f"# {entity.ten}\n\n(Trích chương {chapter}: …{excerpt[:300]}…)\n"
        stub_patches.append(
            FilePatch(
                "thuc_the_moi",
                path,
                None,
                dump_text(Doc(meta, body)),
                f"Tạo thực thể mới: {entity.ten}",
            )
        )
        created_names.append(entity.ten)

    # 6. changelog.md
    bullets: list[str] = list(proposal.events)
    for tid, text in zip(opened_ids, proposal.new_threads):
        bullets.append(f"Mở mối dây {tid}: {text.strip()}")
    for tid in closed_ok:
        bullets.append(f"Đóng mối dây {tid}")
    for nv, truong, gt in proposal.state_updates:
        bullets.append(f"Cập nhật {nv}.{truong}: {gt}")
    for ten in created_names:
        bullets.append(f"Thực thể mới: {ten}")
    for milestone in proposal.milestones:
        bullets.append(f"Mốc thời gian: {milestone}")
    if bullets:
        cur = _read_optional(story, "state/changelog.md")
        new_text = append_changelog(cur, chapter, bullets)
        patches.append(
            FilePatch("changelog", "state/changelog.md", cur, new_text, f"Biên niên chương {chapter}")
        )

    patches.extend(stub_patches)
    if proposal.evidence:
        evidence = list(proposal.evidence)
        for patch in patches:
            patch.evidence = evidence
    return patches, warns


def render_patch_diff(patch: FilePatch) -> str:
    old = [] if patch.old_text is None else patch.old_text.splitlines()
    new = patch.new_text.splitlines()
    header = f"[{patch.group}] {patch.description} — {patch.path}"
    lines = [header]
    for quote in patch.evidence:
        lines.append(f'  Bằng chứng: "{quote}"')
    fromfile = "/dev/null" if patch.old_text is None else f"a/{patch.path}"
    diff = list(
        difflib.unified_diff(
            old,
            new,
            fromfile=fromfile,
            tofile=f"b/{patch.path}",
            lineterm="",
        )
    )
    return "\n".join([*lines, *diff])


def _pending_path(cache_dir: Path) -> Path:
    return cache_dir / "state-pending.json"


def _proposal_to_dict(proposal: StateProposal) -> dict:
    return {
        "chapter": proposal.chapter,
        "summary": proposal.summary,
        "events": list(proposal.events),
        "new_threads": list(proposal.new_threads),
        "close_threads": list(proposal.close_threads),
        "state_updates": [list(item) for item in proposal.state_updates],
        "new_entities": [
            {
                "type": entity.type,
                "ten": entity.ten,
                "bi_danh": list(entity.bi_danh),
                "mo_ta": entity.mo_ta,
            }
            for entity in proposal.new_entities
        ],
        "milestones": list(proposal.milestones),
        "bang_chung": list(proposal.evidence),
    }


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _proposal_from_dict(data: dict, chapter: int) -> StateProposal:
    raw_summary = data.get("summary")
    summary = raw_summary if isinstance(raw_summary, str) else ""
    state_updates: list[tuple[str, str, str]] = []
    raw_updates = data.get("state_updates")
    if isinstance(raw_updates, list):
        for item in raw_updates:
            if isinstance(item, (list, tuple)) and len(item) == 3 and all(isinstance(x, str) for x in item):
                state_updates.append((item[0], item[1], item[2]))
    new_entities: list[NewEntity] = []
    raw_entities = data.get("new_entities")
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if not isinstance(item, dict):
                continue
            etype = item.get("type")
            ten = item.get("ten")
            if etype not in ENTITY_KINDS or not isinstance(ten, str):
                continue
            mo_ta = item.get("mo_ta")
            new_entities.append(
                NewEntity(str(etype), ten, _str_list(item.get("bi_danh")), mo_ta if isinstance(mo_ta, str) else "")
            )
    return StateProposal(
        chapter=chapter,
        summary=summary.strip(),
        events=_str_list(data.get("events")),
        new_threads=_str_list(data.get("new_threads")),
        close_threads=_str_list(data.get("close_threads")),
        state_updates=state_updates,
        new_entities=new_entities,
        milestones=_str_list(data.get("milestones")),
        evidence=_str_list(data.get("bang_chung")),
    )


def _load_pending_raw(cache_dir: Path) -> dict[str, dict]:
    path = _pending_path(cache_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for key, value in data.items():
        if isinstance(value, list):
            paths = [str(x) for x in value if isinstance(x, str) and x.strip()]
            proposal = None
        elif isinstance(value, dict):
            raw_paths = value.get("paths")
            if not isinstance(raw_paths, list):
                continue
            paths = [str(x) for x in raw_paths if isinstance(x, str) and x.strip()]
            raw_proposal = value.get("proposal")
            proposal = raw_proposal if isinstance(raw_proposal, dict) else None
        else:
            continue
        if not paths:
            continue
        out[str(key)] = {"paths": paths, "proposal": proposal}
    return out


def load_pending(cache_dir: Path) -> dict[str, list[str]]:
    raw = _load_pending_raw(cache_dir)
    return {key: list(entry["paths"]) for key, entry in raw.items()}


def save_pending(cache_dir: Path, data: dict) -> None:
    normalized: dict[str, dict] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            raw_paths = value.get("paths")
            paths = (
                [str(x) for x in raw_paths if isinstance(x, str) and x.strip()]
                if isinstance(raw_paths, list)
                else []
            )
            raw_proposal = value.get("proposal")
            proposal = raw_proposal if isinstance(raw_proposal, dict) else None
        elif isinstance(value, (list, tuple)):
            paths = [str(x) for x in value if isinstance(x, str) and x.strip()]
            proposal = None
        else:
            continue
        if not paths:
            continue
        normalized[str(key)] = {"paths": paths, "proposal": proposal}
    write_text_atomic(_pending_path(cache_dir), json.dumps(normalized, ensure_ascii=False, indent=2) + "\n")


def pending_warning(cache_dir: Path) -> str | None:
    pending = load_pending(cache_dir)
    if not pending:
        return None
    parts = []
    for key in sorted(pending, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0, x)):
        parts.append(f"chương {key}: {', '.join(pending[key])}")
    return (
        "Có cập nhật trạng thái chưa áp dụng — "
        + "; ".join(parts)
        + ". Chạy 'novel finalize --chapter N --state-only' để cập nhật."
    )


def _write_patch(cfg: Config, story: Story, patch: FilePatch) -> None:
    target = story.resolve(patch.path)
    if target.exists():
        backup_file(cfg.cache_dir, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(target, patch.new_text)


def _snapshot_files(paths: list[Path]) -> dict[Path, bytes | None]:
    snapshot: dict[Path, bytes | None] = {}
    for path in paths:
        if path in snapshot:
            continue
        snapshot[path] = path.read_bytes() if path.exists() else None
    return snapshot


def _restore_files(snapshot: dict[Path, bytes | None]) -> None:
    for path, data in snapshot.items():
        if data is None:
            if path.exists():
                path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _finalize_state_only(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client=None,
    yes: bool = False,
    confirm: Callable[[FilePatch], bool] | None = None,
    out: Callable[[str], None] = print,
    today: str,
    search=None,
) -> FinalizeResult:
    chapter_path = story.chapter(chapter)
    if not chapter_path.exists():
        raise HarnessError(f"Chưa có chương chính thức {chapter}: {story.rel(chapter_path)}")
    chapter_text = read_doc(chapter_path).body.strip()

    raw = _load_pending_raw(cfg.cache_dir)
    entry = raw.get(str(chapter))
    if entry is None:
        return FinalizeResult(
            chapter,
            chapter_path,
            [],
            [],
            [f"Không có state nào đang chờ cho chương {chapter}."],
        )

    pending_paths = list(entry["paths"])
    snapshot = entry.get("proposal")
    proposal_dict_for_pending = snapshot

    if snapshot is not None:
        proposal = _proposal_from_dict(snapshot, chapter)
        patches, warns = build_patches(
            story, cfg, chapter, proposal, chapter_text, client=client, today=today
        )
        pending_set = set(pending_paths)
        patches = [patch for patch in patches if patch.path in pending_set]
    else:
        if client is None:
            raise ConfigError("Cần client model cho --state-only khi chưa có đề xuất state đã lưu.")
        summary_text = generate_summary(story, cfg, chapter, chapter_text, client=client)
        proposal = generate_state_proposal(
            story,
            cfg,
            chapter,
            chapter_text=chapter_text,
            summary_text=summary_text,
            client=client,
        )
        patches, warns = build_patches(
            story, cfg, chapter, proposal, chapter_text, client=client, today=today
        )
        proposal_dict_for_pending = _proposal_to_dict(proposal)
        if set(pending_paths) != set(STATE_FILES):
            pending_set = set(pending_paths)
            patches = [patch for patch in patches if patch.path in pending_set]

    accepted: list[FilePatch] = []
    rejected: list[FilePatch] = []
    for patch in patches:
        out(render_patch_diff(patch))
        ok = yes or (confirm is not None and bool(confirm(patch)))
        (accepted if ok else rejected).append(patch)

    accepted_paths = [p.path for p in accepted]
    rejected_paths = [p.path for p in rejected]
    raw = _load_pending_raw(cfg.cache_dir)
    if rejected_paths:
        raw[str(chapter)] = {"paths": rejected_paths, "proposal": proposal_dict_for_pending}
    else:
        raw.pop(str(chapter), None)
    snapshot = _snapshot_files(
        [
            _pending_path(cfg.cache_dir),
            story.index_md,
            *[story.resolve(p.path) for p in accepted],
        ]
    )
    try:
        for patch in accepted:
            _write_patch(cfg, story, patch)
        save_pending(cfg.cache_dir, raw)
        rebuild_index(story, cfg)
        if search is not None:
            search.rebuild(story)
    except BaseException:
        _restore_files(snapshot)
        raise
    return FinalizeResult(chapter, chapter_path, accepted_paths, rejected_paths, warns)


def finalize_chapter(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client=None,
    yes: bool = False,
    skip_state: bool = False,
    state_only: bool = False,
    confirm: Callable[[FilePatch], bool] | None = None,
    out: Callable[[str], None] = print,
    today: str | None = None,
    search=None,
) -> FinalizeResult:
    if skip_state and state_only:
        raise HarnessError("Không thể dùng đồng thời --skip-state và --state-only.")
    today = today or date.today().isoformat()

    if state_only:
        return _finalize_state_only(
            story,
            cfg,
            chapter,
            client=client,
            yes=yes,
            confirm=confirm,
            out=out,
            today=today,
            search=search,
        )

    draft_path = story.draft(chapter)
    if not draft_path.exists():
        raise HarnessError(f"Chưa có bản nháp chương {chapter}: {story.rel(draft_path)}")
    draft_doc = read_doc(draft_path)
    chapter_text = draft_doc.body.strip()

    beat = load_beat(story, chapter)

    accepted: list[FilePatch] = []
    rejected: list[FilePatch] = []
    warns: list[str] = []

    # Phase A: propose state and collect confirmation; nothing is written yet.
    proposal: StateProposal | None = None
    if not skip_state:
        if client is None:
            raise ConfigError("Cần client model cho finalize (trừ --skip-state).")
        summary_text = generate_summary(story, cfg, chapter, chapter_text, client=client)
        proposal = generate_state_proposal(
            story,
            cfg,
            chapter,
            chapter_text=chapter_text,
            summary_text=summary_text,
            client=client,
        )
        patches, warns = build_patches(
            story, cfg, chapter, proposal, chapter_text, client=client, today=today
        )
        for patch in patches:
            out(render_patch_diff(patch))
            ok = yes or (confirm is not None and bool(confirm(patch)))
            (accepted if ok else rejected).append(patch)

    accepted_paths = [p.path for p in accepted]
    rejected_paths = [p.path for p in rejected]
    warns = list(warns)

    # Phase B: write.
    chapter_path = story.chapter(chapter)
    if chapter_path.exists():
        backup_file(cfg.cache_dir, chapter_path)

    meta = {
        "chapter": chapter,
        "title": beat.title,
        "pov": beat.pov,
        "words": count_words(chapter_text),
        "status": "final",
        "finalized": today,
    }
    if draft_doc is not None and draft_doc.meta.get("sources"):
        meta["sources"] = list(draft_doc.meta["sources"])
    beat_path = story.beats(chapter)
    beat_doc = read_doc(beat_path)
    beat_meta = dict(beat_doc.meta)
    beat_meta["status"] = "final"

    raw_pending = _load_pending_raw(cfg.cache_dir)
    if skip_state:
        raw_pending[str(chapter)] = {"paths": list(STATE_FILES), "proposal": None}
    elif rejected_paths:
        raw_pending[str(chapter)] = {
            "paths": rejected_paths,
            "proposal": _proposal_to_dict(proposal) if proposal is not None else None,
        }
    else:
        raw_pending.pop(str(chapter), None)

    draft_path = story.draft(chapter)
    snapshot = _snapshot_files(
        [
            chapter_path,
            beat_path,
            draft_path,
            _pending_path(cfg.cache_dir),
            story.index_md,
            *[story.resolve(p.path) for p in accepted],
        ]
    )
    try:
        write_doc(chapter_path, Doc(meta, chapter_text + "\n"))
        write_doc(beat_path, Doc(beat_meta, beat_doc.body))
        for patch in accepted:
            _write_patch(cfg, story, patch)
        save_pending(cfg.cache_dir, raw_pending)
        rebuild_index(story, cfg)
        if search is not None:
            search.rebuild(story)
        # Chỉ xoá nháp sau khi mọi file và index đã ghi thành công.
        draft_path.unlink(missing_ok=True)
    except BaseException:
        _restore_files(snapshot)
        raise
    return FinalizeResult(chapter, chapter_path, accepted_paths, rejected_paths, warns)
