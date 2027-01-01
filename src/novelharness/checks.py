from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Sequence

from .config import Config
from .context import load_beat, select_character_states, tail_text
from .errors import ConfigError, HarnessError, JsonParseError, ProviderError
from .frontmatter import Doc, dump_text, read_doc, write_text_atomic
from .index import ENTITY_KINDS, IndexEntry, collect_entries
from .jsonutil import extract_json
from .matching import find_mentions
from .prompts import load_prompt
from .state_files import stale_thread_warnings
from .story import Story
from .textutil import VI_STOPWORDS, normalize_text, words
from .tokens import estimate_tokens
from .writer import count_words

CODE_KINDS = (
    "do_dai", "lap", "ten", "banned_word", "dinh_dang", "meta", "placeholder",
)
MODEL_KINDS = (
    "mau_thuan", "ten", "pov", "thieu_beat", "lap",
    "nhan_thuc", "thoi_gian", "vat_pham",
)
READER_KINDS = ("kho_hieu", "roi_ram", "lac_nhip", "khac")

_META_PATTERNS = (
    r"\btrong chương này\b",
    r"\bchương tiếp theo\b",
    r"\bhết chương\b",
    r"\btóm tắt chương\b",
    r"(?m)^\s*tóm tắt\s*:",
    r"\b(?:lưu ý|ghi chú)\s*:\s*(?:đây|chương|người đọc)\b",
)
_HEDGE_RE = re.compile(r"\b(?:như thể|dường như|có vẻ như|một cách)\b", re.IGNORECASE)
_TECH_RE = re.compile(r"\b(?:prompt|token|json|llm|chatgpt|api)\b", re.IGNORECASE)
_CONTRASTIVE_RES = (
    re.compile(r"\bkhông phải\b[^.!?;\n]{0,100}?\bmà\s+(?:là|còn)\b", re.IGNORECASE),
    re.compile(r"\bkhông chỉ\b[^.!?;\n]{0,100}?\bmà\s+còn\b", re.IGNORECASE),
)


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


_RAW_COMMON_WORDS = (
    "minh ban toi ho no chung anh em chi ong ba co chu bac con cha me thay an uong di "
    "dung nam nhin noi lam ben canh tren duoi truoc sau trong ngoai nha phong cua troi "
    "dat nuoc lua nguoi chuyen dieu cai chiec viec luc khi sang chieu dem ngay thang tuan "
    "gio phut that nay kia the sao nao ai gi khong duoc da dang vua moi rat qua cung nhung "
    "hay hoac neu vi nen lai roi tai bi theo mot hai bon bay tam chin muoi den ve ra vao "
    "len xuong"
)
_COMMON_WORDS = frozenset(normalize_text(w) for w in _RAW_COMMON_WORDS.split())


def _name_like(candidate: str) -> bool:
    tokens = candidate.split()
    return bool(tokens) and all(tok[:1].isupper() for tok in tokens)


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
                if not _name_like(cand):
                    continue
                if cand_norm in _COMMON_WORDS or cand_norm in VI_STOPWORDS:
                    continue
                same_sounds = cand_norm == norm and cand.casefold() != name.casefold()
                near = len(norm) >= 6 and _levenshtein(cand_norm, norm) == 1
                if near:
                    cand_tokens = cand_norm.split()
                    norm_tokens = norm.split()
                    if len(cand_tokens) != len(norm_tokens):
                        near = False
                    else:
                        for cand_tok, norm_tok in zip(cand_tokens, norm_tokens):
                            if cand_tok != norm_tok and cand_tok in _COMMON_WORDS and cand_tok not in norm_tokens:
                                near = False
                                break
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


def _excerpt(text: str, start: int, end: int) -> str:
    return text[max(0, start - 25):min(len(text), end + 25)].replace("\n", " ").strip()


def check_ai_tells(text: str) -> tuple[list[Issue], list[str]]:
    """Phát hiện dấu vết văn bản máy/markdown lọt vào truyện.

    Trả về ``(issues, warnings)``: lỗi cứng (markdown, câu meta, placeholder)
    và cảnh báo heuristic văn phong (không tự kích hoạt viết lại).
    """
    issues: list[Issue] = []

    def add(kind: str, match: re.Match[str], message: str, suggestion: str = "") -> None:
        issues.append(
            Issue("code", kind, _excerpt(text, match.start(), match.end()), message, suggestion)
        )

    md_pattern = re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__")
    for match in md_pattern.finditer(text):
        add("dinh_dang", match, "Có cú pháp markdown in đậm lọt vào văn xuôi.")
    for match in re.finditer(r"(?m)^\s{0,3}#{1,6}\s+\S", text):
        add("dinh_dang", match, "Có tiêu đề markdown lọt vào văn xuôi.")
    for match in re.finditer(r"(?m)^\s{0,3}[-*+]\s+\S", text):
        add("dinh_dang", match, "Có dòng gạch đầu dòng markdown lọt vào văn xuôi.")
    for match in re.finditer(r"\[[^\[\]\n]{1,80}\]", text):
        # Bỏ qua cú pháp link markdown; phần còn lại là placeholder/bracket lọt truyện.
        if match.end() < len(text) and text[match.end()] == "(":
            continue
        add("placeholder", match, "Có chỗ giữ chỗ trong ngoặc vuông chưa được thay.")
    for pattern in _META_PATTERNS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            add("meta", match, "Có câu văn meta/chú thích ngoài truyện lọt vào chương.")

    warnings: list[str] = []
    contrastive = sum(len(rx.findall(text)) for rx in _CONTRASTIVE_RES)
    if contrastive >= 2:
        warnings.append(
            "Mẫu văn phong máy: lặp cấu trúc 'không phải… mà là' / "
            f"'không chỉ… mà còn' ({contrastive} lần)."
        )
    hedges = len(_HEDGE_RE.findall(text))
    if hedges >= 4:
        warnings.append(
            f"Mẫu văn phong máy: dùng dày đặc 'như thể/dường như/có vẻ như/một cách' ({hedges} lần)."
        )
    tech_terms = _TECH_RE.findall(text)
    if tech_terms:
        warnings.append(
            "Có từ kỹ thuật lọt vào văn xuôi: " + ", ".join(sorted({t.lower() for t in tech_terms}))
        )
    return issues, warnings


def deterministic_checks(text: str, *, target_words: int, entries: list[IndexEntry],
                         banned_words: Sequence[str] = (), style_tells: bool = True) -> list[Issue]:
    issues: list[Issue] = []
    issues.extend(_check_length(text, target_words))
    issues.extend(_check_repetition(text))
    issues.extend(_check_names(text, entries))
    issues.extend(_check_banned(text, banned_words))
    if style_tells:
        issues.extend(check_ai_tells(text)[0])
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
    raw_threads = ""
    if story.resolve("state/threads.md").exists():
        raw_threads = read_doc(story.resolve("state/threads.md")).body.strip()
    raw_timeline = ""
    if story.resolve("bible/timeline.md").exists():
        raw_timeline = read_doc(story.resolve("bible/timeline.md")).body.strip()
    mentioned_paths = find_mentions(draft_text, entries)
    by_path = {e.path: e for e in entries}
    mentioned = [by_path[p] for p in mentioned_paths if p in by_path]
    state_names = [name for e in mentioned for name in [e.title, *e.aliases] if name]
    states = select_character_states(raw_states, state_names)

    state_parts = []
    if summary_body:
        state_parts.append(f"<!-- nguồn: state/summary.md -->\n{tail_text(summary_body, 700)}")
    if raw_threads:
        state_parts.append(f"<!-- nguồn: state/threads.md -->\n{tail_text(raw_threads, 500)}")
    if states:
        state_parts.append(f"<!-- nguồn: state/character-states.md -->\n{tail_text(states, 900)}")
    state_text = "\n\n".join(state_parts) if state_parts else "(không có)"

    timeline_text = ""
    if raw_timeline:
        timeline_text = (
            "<!-- nguồn: bible/timeline.md -->\n" + tail_text(raw_timeline, 500)
        )

    previous_text = ""
    previous_source = ""
    if chapter > 1:
        prev_file = story.chapter(chapter - 1)
        if prev_file.exists():
            prev_body = read_doc(prev_file).body.strip()
            if prev_body:
                previous_text = tail_text(prev_body, 500)
                previous_source = story.rel(prev_file)

    if mentioned:
        dossiers = []
        for e in mentioned:
            aliases = f" ({', '.join(e.aliases)})" if e.aliases else ""
            dossiers.append(f"- {e.title}{aliases}: {e.description}")
        dossier_text = "\n".join(dossiers)
    else:
        dossier_text = "(không có)"

    extra_blocks = []
    if timeline_text:
        extra_blocks.append(f"<dong_thoi_gian>\n{timeline_text}\n</dong_thoi_gian>")
    if previous_text:
        extra_blocks.append(
            f"<doan_truoc>\n<!-- nguồn: {previous_source} -->\n{previous_text}\n</doan_truoc>"
        )
    extra_text = "\n\n".join(extra_blocks)
    if extra_text:
        extra_text += "\n\n"

    return (
        f"<quy_tac>\n{rules_doc.body.strip()}\n\n{style_doc.body.strip()}\n</quy_tac>\n\n"
        f"<beat>\n{beat.body.strip()}\n</beat>\n\n"
        f"<trang_thai>\n{state_text}\n</trang_thai>\n\n"
        f"<ho_so>\n{dossier_text}\n</ho_so>\n\n"
        f"{extra_text}"
        f"<chuong_nhap>\n{draft_text.strip()}\n</chuong_nhap>\n\n"
        "Kiểm tra chương nháp theo quy tắc trên (gồm cả nhận thức nhân vật, dòng thời gian, "
        "vật phẩm và mối dây) và trả về đúng JSON theo hệ thống."
    )


def build_reader_message(story: Story, chapter: int, draft_text: str) -> str:
    """Ngữ cảnh cho reader audit: chỉ tóm tắt, đuôi chương trước và bản nháp."""
    summary_body = ""
    if story.resolve("state/summary.md").exists():
        summary_body = read_doc(story.resolve("state/summary.md")).body.strip()
    summary_text = tail_text(summary_body, 700) if summary_body else "(không có)"

    previous_text = "(không có)"
    if chapter > 1:
        prev_file = story.chapter(chapter - 1)
        if prev_file.exists():
            prev_body = read_doc(prev_file).body.strip()
            if prev_body:
                previous_text = (
                    f"<!-- nguồn: {story.rel(prev_file)} -->\n"
                    + tail_text(prev_body, 700)
                )
    return (
        f"<tom_tat_truyen>\n{summary_text}\n</tom_tat_truyen>\n\n"
        f"<doan_truoc>\n{previous_text}\n</doan_truoc>\n\n"
        f"<chuong_nhap>\n{draft_text.strip()}\n</chuong_nhap>\n\n"
        "Đọc chương nháp như một độc giả chưa biết trước điều gì ngoài tóm tắt và đoạn "
        "trước; chỉ ra chỗ khó hiểu, rối rắm hoặc lạc nhịp và trả về đúng JSON theo hệ thống."
    )


def run_check(
    story: Story,
    cfg: Config,
    chapter: int,
    *,
    client=None,
    search=None,
    reader: bool = False,
    cancel_check: Callable[[], None] | None = None,
) -> CheckResult:
    draft_path = story.draft(chapter)
    if not draft_path.exists():
        raise HarnessError(f"Chưa có bản nháp chương {chapter}: {story.rel(draft_path)}")
    beat = load_beat(story, chapter)
    entries = collect_entries(story)
    draft_doc = read_doc(draft_path)
    draft_text = draft_doc.body.strip()
    style_meta = read_doc(story.resolve("bible/style.md")).meta
    raw_banned = style_meta.get("banned_words")
    if isinstance(raw_banned, str):
        banned = [raw_banned]
    elif isinstance(raw_banned, list):
        banned = [x for x in raw_banned if isinstance(x, str) and x.strip()]
    else:
        banned = []
    issues = deterministic_checks(
        draft_text,
        target_words=beat.target_words,
        entries=entries,
        banned_words=banned,
        style_tells=cfg.check_style_tells,
    )
    warnings: list[str] = []
    if cfg.check_style_tells:
        warnings.extend(check_ai_tells(draft_text)[1])
    threads_path = story.resolve("state/threads.md")
    if threads_path.exists():
        raw_threads = read_doc(threads_path).body.strip()
        warnings.extend(
            stale_thread_warnings(
                raw_threads,
                current_chapter=chapter,
                threshold=cfg.stale_thread_chapters,
            )
        )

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

    if reader:
        if client is None:
            warnings.append("Bỏ qua kiểm tra độc giả: không có client.")
        else:
            try:
                cfg.require_model("reader")
                messages = [
                    {"role": "system", "content": load_prompt(cfg.root, "reader")},
                    {"role": "user", "content": build_reader_message(story, chapter, draft_text)},
                ]
                result = client.chat("reader", messages, max_tokens=800, stream=False)
                data = extract_json(result.text)
                if not isinstance(data, dict) or data.get("ket_luan") not in {"ok", "can_sua"} \
                        or not isinstance(data.get("loi"), list):
                    raise JsonParseError("Phản hồi độc giả không đúng cấu trúc JSON yêu cầu.")
                for item in data["loi"][:5]:
                    if not isinstance(item, dict):
                        continue
                    loai = item.get("loai")
                    kind = loai if loai in READER_KINDS else "khac"
                    issues.append(Issue("reader", kind, str(item.get("trich_doan", ""))[:200],
                                        str(item.get("van_de", "")), str(item.get("goi_y", ""))))
            except (JsonParseError, ProviderError, ConfigError) as e:
                warnings.append(f"Bỏ qua kiểm tra độc giả: {e}")

    conclusion = "can_sua" if issues else "ok"
    result_obj = CheckResult(chapter, conclusion, issues, warnings)
    sources = list(draft_doc.meta.get("sources") or [])
    report_path = story.report(chapter)
    if cancel_check is not None:
        cancel_check()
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
    issues: list[Issue] = []
    raw_issues = meta.get("issues")
    if isinstance(raw_issues, list):
        for item in raw_issues:
            if not isinstance(item, dict):
                continue
            issues.append(
                Issue(
                    source=str(item.get("source", "") or ""),
                    kind=str(item.get("kind", "") or ""),
                    excerpt=str(item.get("excerpt", "") or ""),
                    message=str(item.get("message", "") or ""),
                    suggestion=str(item.get("suggestion", "") or ""),
                )
            )
    raw_chapter = meta.get("chapter")
    chapter: int | None = None
    if isinstance(raw_chapter, int) and not isinstance(raw_chapter, bool):
        chapter = raw_chapter
    elif isinstance(raw_chapter, str):
        try:
            chapter = int(raw_chapter.strip())
        except ValueError:
            chapter = None
    if chapter is None:
        match = re.search(r"ch-(\d+)\.report\.md$", path.name)
        chapter = int(match.group(1)) if match else 0
    raw_warnings = meta.get("warnings")
    warnings = [w for w in raw_warnings if isinstance(w, str)] if isinstance(raw_warnings, list) else []
    raw_conclusion = meta.get("conclusion")
    conclusion = str(raw_conclusion) if raw_conclusion is not None else ""
    return CheckResult(
        chapter=chapter,
        conclusion=conclusion,
        issues=issues,
        warnings=warnings,
        report_path=path,
    )
