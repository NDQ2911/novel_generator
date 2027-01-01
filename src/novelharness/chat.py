"""Phiên chat AI trong ``story/ai/chats/<slug>.md`` kèm ngữ cảnh và ngân sách."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import Config
from .context import TRIM_SUFFIX, select_character_states, trim_to_budget
from .default_prompts import DEFAULT_PROMPTS
from .errors import FrontmatterError, HarnessError, NotFoundError, ValidationError
from .filetx import move_to_trash, write_file_safe
from .frontmatter import Doc, dump_text, parse_text, read_doc, slugify, write_doc
from .library import safe_story_path, validate_slug
from .prompts import CHAT_PROMPT, ensure_chat_prompt, load_prompt
from .state_files import parse_character_states
from .story import Story
from .textutil import normalize_text
from .tokens import CHARS_PER_TOKEN, estimate_tokens

CHAT_DIR = "ai/chats"
DEFAULT_CHAT_TITLE = "Cuộc trò chuyện mới"
PINNED_FILE_MAX_TOKENS = 1500
_FALLBACK_STATE_MAX_TOKENS = 800

_ROLE_HEADINGS = {
    "## Bạn": "user",
    "## Trợ lý": "assistant",
}
_HEADING_BY_ROLE = {
    "user": "## Bạn",
    "assistant": "## Trợ lý",
}
_DATE_LINE_RE = re.compile(r"^_([0-9]{4}-[0-9]{2}-[0-9]{2})_$")

_SLUG_PART = r"[a-z0-9][a-z0-9-]{0,63}"
_PINNED_PATTERNS = (
    re.compile(rf"bible/(?:characters|locations|items|factions)/{_SLUG_PART}\.md"),
    re.compile(r"chapters/ch-[0-9]{3}(?:\.draft)?\.md"),
    re.compile(rf"events/evt-{_SLUG_PART}\.md"),
    re.compile(rf"notes/{_SLUG_PART}\.md"),
)


@dataclass
class ChatTurn:
    role: str
    text: str
    date: str


@dataclass
class ChatSession:
    id: str
    title: str
    created: str
    updated: str
    model: str
    pinned: list[str]
    turns: list[ChatTurn]


# ---------------------------------------------------------------------------
# Parse / render
# ---------------------------------------------------------------------------

def _clean_title(raw: object, *, message: str = "Tiêu đề phiên chat không được để trống.") -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError(message)
    return raw.strip()


def _normalize_date(raw: object, default: str) -> str:
    if isinstance(raw, date):
        return raw.isoformat()
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return default


def _parse_pinned_meta(raw: object) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        return []
    return [item for item in raw if isinstance(item, str) and item.strip()]


def _parse_turns(body: str) -> list[ChatTurn]:
    blocks: list[tuple[str, list[str]]] = []
    role: str | None = None
    lines: list[str] = []
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    for line in normalized.split("\n"):
        heading_role = _ROLE_HEADINGS.get(line.rstrip())
        if heading_role is not None:
            if role is not None:
                blocks.append((role, lines))
            role = heading_role
            lines = []
        elif role is not None:
            lines.append(line)
    if role is not None:
        blocks.append((role, lines))

    turns: list[ChatTurn] = []
    for block_role, block_lines in blocks:
        while block_lines and not block_lines[0].strip():
            block_lines.pop(0)
        while block_lines and not block_lines[-1].strip():
            block_lines.pop()
        turn_date = ""
        if block_lines:
            match = _DATE_LINE_RE.match(block_lines[-1].strip())
            if match:
                turn_date = match.group(1)
                block_lines = block_lines[:-1]
                while block_lines and not block_lines[-1].strip():
                    block_lines.pop()
        turns.append(ChatTurn(role=block_role, text="\n".join(block_lines), date=turn_date))
    return turns


def parse_chat(text: str, *, chat_id: str) -> ChatSession:
    """Đọc một phiên chat từ markdown; ném lỗi nếu frontmatter/tiêu đề hỏng."""
    if not isinstance(text, str):
        raise ValidationError("Nội dung phiên chat phải là chuỗi.")
    doc = parse_text(text)
    meta = doc.meta
    title = _clean_title(
        meta.get("title"), message="Phiên chat phải có tiêu đề (title)."
    )
    today = date.today().isoformat()
    created = _normalize_date(meta.get("created"), today)
    updated = _normalize_date(meta.get("updated"), created)
    raw_model = meta.get("model")
    if isinstance(raw_model, str):
        model = raw_model
    elif raw_model is None:
        model = ""
    else:
        model = str(raw_model)
    return ChatSession(
        id=chat_id,
        title=title,
        created=created,
        updated=updated,
        model=model,
        pinned=_parse_pinned_meta(meta.get("pinned")),
        turns=_parse_turns(doc.body),
    )


def _chat_meta(session: ChatSession) -> dict:
    return {
        "title": session.title,
        "created": session.created,
        "updated": session.updated,
        "model": session.model,
        "pinned": list(session.pinned),
    }


def render_chat(session: ChatSession) -> str:
    """Kết xuất phiên chat thành markdown với đúng thứ tự key frontmatter."""
    parts: list[str] = []
    for turn in session.turns:
        heading = _HEADING_BY_ROLE.get(turn.role)
        if heading is None:
            raise ValidationError(f"Vai trò lượt chat không hợp lệ: {turn.role!r}.")
        block = heading
        if turn.text:
            block += "\n\n" + turn.text
        if turn.date:
            block += "\n\n_" + turn.date + "_"
        parts.append(block)
    body = "\n\n".join(parts)
    if body:
        body += "\n"
    return dump_text(Doc(_chat_meta(session), body))


# ---------------------------------------------------------------------------
# CRUD phiên chat
# ---------------------------------------------------------------------------

def _chats_dir(story: Story) -> Path:
    return story.root / CHAT_DIR


def _chat_path(story: Story, chat_id: str) -> Path:
    return _chats_dir(story) / f"{chat_id}.md"


def list_chats(story: Story) -> list[dict]:
    """Liệt kê phiên chat; bỏ qua file hỏng; sort updated desc, id asc."""
    chats_dir = _chats_dir(story)
    if not chats_dir.is_dir():
        return []
    try:
        entries = sorted(chats_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    result: list[dict] = []
    for path in entries:
        if not path.is_file():
            continue
        name = path.name
        if not name.endswith(".md"):
            continue
        chat_id = name[: -len(".md")]
        try:
            validate_slug(chat_id, what="id phiên chat")
        except ValidationError:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            session = parse_chat(text, chat_id=chat_id)
        except (HarnessError, ValueError):
            continue
        result.append(
            {
                "id": session.id,
                "title": session.title,
                "updated": session.updated,
                "model": session.model,
                "pinned": list(session.pinned),
                "turn_count": len(session.turns),
            }
        )
    result.sort(key=lambda item: item["id"])
    result.sort(key=lambda item: item["updated"], reverse=True)
    return result


def _unique_chat_id(story: Story, title: str) -> str:
    base = slugify(title)[:64].strip("-") or "cuoc-tro-chuyen"
    candidate = base
    i = 2
    while _chat_path(story, candidate).exists():
        suffix = f"-{i}"
        candidate = f"{base[: 64 - len(suffix)].rstrip('-')}{suffix}"
        i += 1
    return candidate


def create_chat(
    story: Story,
    cache_dir: Path,
    *,
    title: str = DEFAULT_CHAT_TITLE,
    model: str = "",
) -> ChatSession:
    """Tạo phiên chat mới trong ``story/ai/chats/<slug>.md``."""
    clean_title = _clean_title(title)
    if not isinstance(model, str):
        raise ValidationError("Tên model của phiên chat phải là chuỗi.")
    chat_id = _unique_chat_id(story, clean_title)
    today = date.today().isoformat()
    session = ChatSession(
        id=chat_id,
        title=clean_title,
        created=today,
        updated=today,
        model=model,
        pinned=[],
        turns=[],
    )
    write_doc(_chat_path(story, chat_id), Doc(_chat_meta(session), ""))
    return session


def read_chat(story: Story, chat_id: str) -> ChatSession:
    """Đọc một phiên chat theo id (đã kiểm tra slug an toàn)."""
    safe_id = validate_slug(chat_id, what="id phiên chat")
    path = _chat_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy phiên chat '{chat_id}'.")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise FrontmatterError(f"{path}: không đọc được file UTF-8: {exc}") from exc
    return parse_chat(text, chat_id=safe_id)


def update_chat(
    story: Story,
    cache_dir: Path,
    chat_id: str,
    *,
    title: str | None = None,
    pinned: list[str] | None = None,
) -> ChatSession:
    """Cập nhật tiêu đề/pinned của phiên chat; backup bản cũ trước khi ghi."""
    safe_id = validate_slug(chat_id, what="id phiên chat")
    existing = read_chat(story, safe_id)
    new_title = _clean_title(title) if title is not None else existing.title
    new_pinned = (
        validate_pinned(story, pinned) if pinned is not None else list(existing.pinned)
    )
    session = ChatSession(
        id=safe_id,
        title=new_title,
        created=existing.created,
        updated=date.today().isoformat(),
        model=existing.model,
        pinned=new_pinned,
        turns=[ChatTurn(turn.role, turn.text, turn.date) for turn in existing.turns],
    )
    write_file_safe(cache_dir, _chat_path(story, safe_id), render_chat(session))
    return session


def delete_chat(story: Story, cache_dir: Path, chat_id: str) -> Path:
    """Chuyển file phiên chat vào ``<cache_dir>/trash/`` và trả đường dẫn đích."""
    safe_id = validate_slug(chat_id, what="id phiên chat")
    path = _chat_path(story, safe_id)
    if not path.is_file():
        raise NotFoundError(f"Không tìm thấy phiên chat '{chat_id}'.")
    return move_to_trash(cache_dir, path)


# ---------------------------------------------------------------------------
# Validate pinned refs
# ---------------------------------------------------------------------------

def validate_pinned(story: Story, pinned: list[str]) -> list[str]:
    """Kiểm tra các đường dẫn được ghim; bỏ trùng giữ nguyên thứ tự."""
    if not isinstance(pinned, (list, tuple)):
        raise ValidationError("Danh sách ghim phải là một danh sách đường dẫn.")
    root = story.root.resolve()
    result: list[str] = []
    seen: set[str] = set()
    for ref in pinned:
        if not isinstance(ref, str) or not any(
            pattern.fullmatch(ref) for pattern in _PINNED_PATTERNS
        ):
            raise ValidationError(
                f"Đường dẫn ghim không hợp lệ: {ref!r}. Chỉ chấp nhận "
                "bible/characters|locations|items|factions/<slug>.md, "
                "chapters/ch-NNN.md, chapters/ch-NNN.draft.md, "
                "events/evt-<slug>.md hoặc notes/<slug>.md."
            )
        try:
            resolved = safe_story_path(root, ref)
        except ValidationError as exc:
            raise ValidationError(f"Đường dẫn ghim không hợp lệ: {ref!r}.") from exc
        if not resolved.is_relative_to(root):
            raise ValidationError(
                f"Đường dẫn ghim vượt ra ngoài thư mục truyện: {ref!r}."
            )
        if ref in seen:
            continue
        seen.add(ref)
        result.append(ref)
    return result


# ---------------------------------------------------------------------------
# Context builder
# ---------------------------------------------------------------------------

def _safe_read_body(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return read_doc(path).body.strip()
    except (HarnessError, OSError, UnicodeDecodeError):
        return ""


def _truncate_tokens(text: str, max_tokens: int) -> str:
    if not text or estimate_tokens(text) <= max_tokens:
        return text
    if max_tokens <= 0:
        return ""
    trimmed, _ = trim_to_budget(text, max_tokens)
    if trimmed:
        return trimmed
    max_chars = max(0, int(max_tokens * CHARS_PER_TOKEN))
    while max_chars > 0 and estimate_tokens(
        text[:max_chars] + TRIM_SUFFIX
    ) > max_tokens:
        max_chars -= 1
    if max_chars > 0:
        return text[:max_chars].rstrip() + TRIM_SUFFIX
    max_chars = int(max_tokens * CHARS_PER_TOKEN)
    while max_chars > 0 and estimate_tokens(text[:max_chars]) > max_tokens:
        max_chars -= 1
    return text[:max_chars].rstrip()


def _relevant_character_names(
    story: Story,
    pinned: list[str],
    raw_states: str,
    message: str,
) -> list[str]:
    names: list[str] = []

    def add(raw: object) -> None:
        if not isinstance(raw, str):
            return
        name = raw.strip()
        if name and name not in names:
            names.append(name)

    for ref in pinned:
        if not ref.startswith("bible/characters/"):
            continue
        path = story.root / ref
        if not path.is_file():
            continue
        try:
            doc = read_doc(path)
        except (HarnessError, OSError, UnicodeDecodeError):
            continue
        meta = doc.meta
        add(meta.get("name"))
        aliases = meta.get("aliases")
        if isinstance(aliases, str):
            add(aliases)
        elif isinstance(aliases, (list, tuple)):
            for alias in aliases:
                add(alias)
        if not isinstance(meta.get("name"), str) or not meta.get("name").strip():
            for line in doc.body.splitlines():
                if line.startswith("# "):
                    add(line[2:])
                    break

    normalized_message = normalize_text(message)
    if normalized_message and raw_states:
        for state_name in parse_character_states(raw_states):
            normalized_name = normalize_text(state_name)
            if normalized_name and normalized_name in normalized_message:
                add(state_name)
    return names


def _chat_prompt_text(cfg: Config) -> str:
    path = Path(cfg.root) / "prompts" / f"{CHAT_PROMPT}.md"
    if path.is_file():
        try:
            return path.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError):
            pass
    return DEFAULT_PROMPTS[CHAT_PROMPT].strip()


def build_chat_context(
    story: Story,
    cfg: Config,
    *,
    pinned: list[str],
    message: str,
    history: list[ChatTurn],
) -> tuple[str, list[ChatTurn]]:
    """Dựng ngữ cảnh chat và cắt lịch sử theo ngân sách token."""
    normalized_pinned = validate_pinned(story, pinned)

    sections: list[str] = []

    summary = _safe_read_body(story.resolve("state/summary.md"))
    if summary:
        sections.append("## Tóm tắt truyện\n\n" + summary)

    raw_states = _safe_read_body(story.resolve("state/character-states.md"))
    if raw_states:
        character_states = ""
        names = _relevant_character_names(story, normalized_pinned, raw_states, message)
        if names:
            selected = select_character_states(raw_states, names, whole_threshold=0)
            if selected.strip() and "### " in selected:
                character_states = selected.strip()
        if not character_states:
            character_states = _truncate_tokens(raw_states, _FALLBACK_STATE_MAX_TOKENS)
        if character_states:
            sections.append("## Trạng thái nhân vật\n\n" + character_states)

    pinned_parts: list[str] = []
    for ref in normalized_pinned:
        body = _safe_read_body(story.root / ref)
        if not body:
            continue
        body = _truncate_tokens(body, PINNED_FILE_MAX_TOKENS)
        if not body:
            continue
        pinned_parts.append(f"### {ref}\n\n{body}")
    if pinned_parts:
        sections.append("## Tệp được ghim\n\n" + "\n\n".join(pinned_parts))

    context_text = "\n\n".join(sections)

    total_budget = int(cfg.budget.context_tokens * 0.9)
    prompt_tokens = estimate_tokens(_chat_prompt_text(cfg))
    context_tokens = estimate_tokens(context_text)
    message_tokens = estimate_tokens(message)
    reserve = min(1500, total_budget // 4)
    remaining = (
        total_budget - prompt_tokens - context_tokens - message_tokens - reserve
    )

    kept_reversed: list[ChatTurn] = []
    for turn in reversed(list(history)):
        cost = estimate_tokens(turn.text)
        if cost <= remaining:
            kept_reversed.append(turn)
            remaining -= cost
        else:
            break
    return context_text, list(reversed(kept_reversed))


# ---------------------------------------------------------------------------
# Gửi tin nhắn
# ---------------------------------------------------------------------------

def send_chat_message(
    story: Story,
    cfg: Config,
    cache_dir: Path,
    chat_id: str,
    text: str,
    *,
    client,
    pinned: list[str] | None = None,
    stream_out=None,
    cancel_check=None,
) -> ChatSession:
    """Gọi model chat, chỉ ghi phiên khi thành công và không bị huỷ."""
    if not isinstance(text, str) or not text.strip():
        raise ValidationError("Tin nhắn không được để trống.")
    ensure_chat_prompt(cfg)
    session = read_chat(story, chat_id)
    if pinned is not None:
        effective_pinned = validate_pinned(story, pinned)
    else:
        effective_pinned = list(session.pinned)

    context_text, history = build_chat_context(
        story,
        cfg,
        pinned=effective_pinned,
        message=text,
        history=list(session.turns),
    )
    prompt = load_prompt(cfg.root, CHAT_PROMPT)
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": prompt + "\n\n<ngu_canh>\n" + context_text + "\n</ngu_canh>",
        },
        *({"role": turn.role, "content": turn.text} for turn in history),
        {"role": "user", "content": text},
    ]

    reply = client.chat(
        "chat", messages, max_tokens=1500, stream=None, on_delta=stream_out
    )

    today = date.today().isoformat()
    if session.title == DEFAULT_CHAT_TITLE and len(session.turns) == 0:
        new_title = text.strip()[:40]
    else:
        new_title = session.title
    new_turns = [
        *session.turns,
        ChatTurn("user", text, today),
        ChatTurn("assistant", reply.text.strip(), today),
    ]
    new_session = ChatSession(
        id=session.id,
        title=new_title,
        created=session.created,
        updated=today,
        model=cfg.require_model("chat").name,
        pinned=list(effective_pinned),
        turns=new_turns,
    )
    if cancel_check is not None:
        cancel_check()
    write_file_safe(
        cache_dir, _chat_path(story, session.id), render_chat(new_session)
    )
    return new_session
