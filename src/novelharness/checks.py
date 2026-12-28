from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Sequence

from .config import Config
from .context import load_beat, select_character_states
from .errors import ConfigError, HarnessError, JsonParseError, ProviderError
from .frontmatter import Doc, dump_text, read_doc, write_text_atomic
from .index import ENTITY_KINDS, IndexEntry, collect_entries
from .jsonutil import extract_json
from .matching import find_mentions
from .prompts import load_prompt
from .story import Story
from .textutil import VI_STOPWORDS, normalize_text, words
from .tokens import estimate_tokens
from .writer import count_words

CODE_KINDS = ("do_dai", "lap", "ten", "banned_word")
MODEL_KINDS = ("mau_thuan", "ten", "pov", "thieu_beat", "lap")


@dataclass
class Issue:
    source: str
    kind: str
    excerpt: str
    message: str
    suggestion: str = ""


@dataclass
class CheckResult:
    chapter: int
    conclusion: str
    issues: list[Issue]
    warnings: list[str]
    report_path: Path | None = None


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def _check_length(text: str, target_words: int) -> list[Issue]:
    w = count_words(text)
    if w < 0.75 * target_words or w > 1.25 * target_words:
        return [Issue("code", "do_dai", text[:80],
                      f"Độ dài {w} từ, lệch mục tiêu {target_words} từ quá 25%.")]
    return []


def _check_repetition(text: str) -> list[Issue]:
    orig = re.findall(r"\w+", text)
    norm = [normalize_text(t) for t in orig]

    def count_ngrams(n: int) -> dict[tuple[str, ...], list[int]]:
        counts: dict[tuple[str, ...], list[int]] = {}
        for i in range(0, len(norm) - n + 1):
            key = tuple(norm[i:i + n])
            if key[0] in VI_STOPWORDS or key[-1] in VI_STOPWORDS:
                continue
            counts.setdefault(key, []).append(i)
        return counts

    grams4 = count_ngrams(4)
    grams3 = count_ngrams(3)
    reported4 = {k: v for k, v in grams4.items() if len(v) >= 3}
    candidates: list[tuple[tuple[str, ...], list[int]]] = list(reported4.items())
    for key, positions in grams3.items():
        if len(positions) < 3:
            continue
        contained = any(key == g[1:] or key == g[:3] for g in reported4)
        if contained:
            continue
        candidates.append((key, positions))

    candidates.sort(key=lambda kv: (-len(kv[1]), kv[1][0], " ".join(kv[0])))
    issues: list[Issue] = []
    for key, positions in candidates[:5]:
        start = positions[0]
        display = " ".join(orig[start:start + len(key)])
        issues.append(Issue("code", "lap", display, f'Cụm "{display}" lặp {len(positions)} lần.'))
    return issues


def _windows(text: str, n: int) -> list[str]:
    if n == 1:
        return re.findall(r"\w+", text)
    tokens = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"\w+", text)]
    out: list[str] = []
    for i in range(0, len(tokens) - n + 1):
        span = tokens[i:i + n]
        ok = all(not text[span[k][1]:span[k + 1][0]].strip() for k in range(n - 1))
        if ok:
            out.append(text[span[0][0]:span[-1][1]])
    return out


def _check_names(text: str, entries: list[IndexEntry]) -> list[Issue]:
    entities = [e for e in entries if e.kind in ENTITY_KINDS]
    valid_raw = {name.casefold() for e in entities for name in [e.title, *e.aliases] if name}
    seen: dict[str, Issue] = {}
    for entry in entities:
        for name in [entry.title, *entry.aliases]:
            if not name:
                continue
            norm = normalize_text(name)
            if not norm:
                continue
            n = len(norm.split())
            for cand in _windows(text, n):
                cand_norm = normalize_text(cand)
                if not cand_norm or cand_norm in seen or cand.casefold() in valid_raw:
                    continue
                same_sounds = cand_norm == norm and cand.casefold() != name.casefold()
                near = len(norm) >= 6 and _levenshtein(cand_norm, norm) == 1
                if same_sounds or near:
                    seen[cand_norm] = Issue(
                        "code", "ten", cand,
                        f'Có thể viết sai tên "{name}" (gặp: "{cand}").')
    return list(seen.values())


def _check_banned(text: str, banned_words: Sequence[str]) -> list[Issue]:
    issues: list[Issue] = []
    for term in banned_words:
        if not isinstance(term, str) or not term.strip():
            continue
        m = re.search(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", text, flags=re.IGNORECASE)
        if m:
            start, end = m.start(), m.end()
            excerpt = text[max(0, start - 20):min(len(text), end + 20)]
            issues.append(Issue("code", "banned_word", excerpt,
                                f'Dùng từ/cụm bị cấm: "{term.strip()}".'))
    return issues


def deterministic_checks(text: str, *, target_words: int, entries: list[IndexEntry],
                         banned_words: Sequence[str] = ()) -> list[Issue]:
    issues: list[Issue] = []
    issues.extend(_check_length(text, target_words))
    issues.extend(_check_repetition(text))
    issues.extend(_check_names(text, entries))
    issues.extend(_check_banned(text, banned_words))
    return issues


def build_check_message(story: Story, chapter: int, draft_text: str, entries: list[IndexEntry]) -> str:
    rules_doc = read_doc(story.resolve("bible/rules.md"))
    style_doc = read_doc(story.resolve("bible/style.md"))
    beat = load_beat(story, chapter)

    summary_body = ""
    if story.resolve("state/summary.md").exists():
        summary_body = read_doc(story.resolve("state/summary.md")).body.strip()
    raw_states = ""
    if story.resolve("state/character-states.md").exists():
        raw_states = read_doc(story.resolve("state/character-states.md")).body.strip()
    mentioned_paths = find_mentions(draft_text, entries)
    by_path = {e.path: e for e in entries}
    mentioned = [by_path[p] for p in mentioned_paths if p in by_path]
    state_names = [name for e in mentioned for name in [e.title, *e.aliases] if name]
    states = select_character_states(raw_states, state_names)

    state_parts = []
    if summary_body:
        state_parts.append(f"<!-- nguồn: state/summary.md -->\n{summary_body}")
    if states:
        state_parts.append(f"<!-- nguồn: state/character-states.md -->\n{states}")
    state_text = "\n\n".join(state_parts) if state_parts else "(không có)"

    if mentioned:
        dossiers = []
        for e in mentioned:
            aliases = f" ({', '.join(e.aliases)})" if e.aliases else ""
            dossiers.append(f"- {e.title}{aliases}: {e.description}")
        dossier_text = "\n".join(dossiers)
    else:
        dossier_text = "(không có)"

    return (
        f"<quy_tac>\n{rules_doc.body.strip()}\n\n{style_doc.body.strip()}\n</quy_tac>\n\n"
        f"<beat>\n{beat.body.strip()}\n</beat>\n\n"
        f"<trang_thai>\n{state_text}\n</trang_thai>\n\n"
        f"<ho_so>\n{dossier_text}\n</ho_so>\n\n"
        f"<chuong_nhap>\n{draft_text.strip()}\n</chuong_nhap>\n\n"
        "Kiểm tra chương nháp theo quy tắc trên và trả về đúng JSON theo hệ thống."
    )


def run_check(story: Story, cfg: Config, chapter: int, *, client=None, search=None) -> CheckResult:
    draft_path = story.draft(chapter)
    if not draft_path.exists():
        raise HarnessError(f"Chưa có bản nháp chương {chapter}: {story.rel(draft_path)}")
    beat = load_beat(story, chapter)
    entries = collect_entries(story)
    draft_doc = read_doc(draft_path)
    draft_text = draft_doc.body.strip()
    style_meta = read_doc(story.resolve("bible/style.md")).meta
    banned = style_meta.get("banned_words") or []
    issues = deterministic_checks(draft_text, target_words=beat.target_words,
                                  entries=entries, banned_words=banned)
    warnings: list[str] = []

    if client is None:
        warnings.append("Bỏ qua kiểm tra bằng model: không có client.")
    else:
        try:
            cfg.require_model("check")
            messages = [
                {"role": "system", "content": load_prompt(cfg.root, "check")},
                {"role": "user", "content": build_check_message(story, chapter, draft_text, entries)},
            ]
            result = client.chat("check", messages, max_tokens=800, stream=False)
            data = extract_json(result.text)
            if not isinstance(data, dict) or data.get("ket_luan") not in {"ok", "can_sua"} \
                    or not isinstance(data.get("loi"), list):
                raise JsonParseError("Phản hồi kiểm tra không đúng cấu trúc JSON yêu cầu.")
            for item in data["loi"][:8]:
                if not isinstance(item, dict):
                    continue
                loai = item.get("loai")
                kind = loai if loai in MODEL_KINDS else "khac"
                issues.append(Issue("model", kind, str(item.get("trich_doan", ""))[:200],
                                    str(item.get("van_de", "")), str(item.get("goi_y", ""))))
        except (JsonParseError, ProviderError, ConfigError) as e:
            warnings.append(f"Bỏ qua kiểm tra bằng model: {e}")

    conclusion = "can_sua" if issues else "ok"
    result_obj = CheckResult(chapter, conclusion, issues, warnings)
    sources = list(draft_doc.meta.get("sources") or [])
    report_path = story.report(chapter)
    write_text_atomic(report_path, render_report(result_obj, sources))
    result_obj.report_path = report_path
    return result_obj


def render_report(result: CheckResult, context_sources: list[str]) -> str:
    meta = {
        "chapter": result.chapter,
        "checked": date.today().isoformat(),
        "conclusion": result.conclusion,
        "context_sources": list(context_sources),
        "issues": [asdict(i) for i in result.issues],
        "warnings": list(result.warnings),
    }
    lines = [f"# Báo cáo kiểm tra chương {result.chapter}", ""]
    label = "**CẦN SỬA**" if result.conclusion == "can_sua" else "**ỔN**"
    lines += [f"Kết luận: {label}", ""]
    lines.append(f"## Lỗi ({len(result.issues)})")
    lines.append("")
    for idx, issue in enumerate(result.issues, 1):
        lines.append(f"### {idx}. [{issue.source}/{issue.kind}] {issue.message}")
        if issue.excerpt:
            lines.append(f"- Trích đoạn: {issue.excerpt}")
        if issue.suggestion:
            lines.append(f"- Gợi ý: {issue.suggestion}")
        lines.append("")
    lines.append("## Cảnh báo")
    lines.append("")
    if result.warnings:
        lines.extend(f"- {w}" for w in result.warnings)
    else:
        lines.append("- (không có)")
    body = "\n".join(lines).rstrip("\n") + "\n"
    return dump_text(Doc(meta, body))


def read_report(path: Path) -> CheckResult:
    doc = read_doc(path)
    meta = doc.meta
    issues = [Issue(**d) for d in (meta.get("issues") or [])]
    return CheckResult(
        chapter=int(meta.get("chapter")),
        conclusion=str(meta.get("conclusion")),
        issues=issues,
        warnings=list(meta.get("warnings") or []),
        report_path=path,
    )
