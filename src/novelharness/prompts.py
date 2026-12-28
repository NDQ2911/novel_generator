from __future__ import annotations

from pathlib import Path

from .errors import ConfigError


def load_prompt(root: Path, name: str) -> str:
    path = Path(root) / "prompts" / f"{name}.md"
    if not path.exists():
        raise ConfigError(
            f"Thiếu prompt '{name}': {path}. Hãy chạy `novel init` để tạo bộ prompt mặc định."
        )
    return path.read_text(encoding="utf-8-sig").strip()
