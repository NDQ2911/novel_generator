from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .default_prompts import DEFAULT_PROMPTS
from .errors import ConfigError
from .frontmatter import write_text_atomic

if TYPE_CHECKING:
    from .config import Config

CHAT_PROMPT = "chat"
CORE_PROMPT_NAMES = (
    "write", "lookup", "check", "reader", "rewrite", "summarize", "state-update", "beats",
)
SERVER_PROMPT_NAMES = (*CORE_PROMPT_NAMES, CHAT_PROMPT)


def load_prompt(root: Path, name: str) -> str:
    path = Path(root) / "prompts" / f"{name}.md"
    if not path.exists():
        raise ConfigError(
            f"Thiếu prompt '{name}': {path}. Hãy chạy `novel init` để tạo bộ prompt mặc định."
        )
    return path.read_text(encoding="utf-8-sig").strip()


def ensure_chat_prompt(cfg: Config) -> Path:
    """Tạo prompts/chat.md từ prompt mặc định nếu chưa có; không ghi đè nếu đã tồn tại."""
    path = Path(cfg.root) / "prompts" / f"{CHAT_PROMPT}.md"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, DEFAULT_PROMPTS[CHAT_PROMPT].rstrip() + "\n")
    return path
