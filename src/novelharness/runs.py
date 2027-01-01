from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config
    from .providers import ChatResult

_SECRET_ENV_SUFFIXES = ("_API_KEY", "_TOKEN")
_SECRET_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
)


def mask_secrets(
    text: str,
    cfg: Config | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Che các giá trị secret trong text trước khi trả ra ngoài/ghi log."""
    source = os.environ if env is None else env
    provider_envs: set[str] = set()
    if cfg is not None:
        for provider in cfg.providers.values():
            if provider.api_key_env:
                provider_envs.add(provider.api_key_env)

    values: set[str] = set()
    for key, value in source.items():
        if key in provider_envs or key.endswith(_SECRET_ENV_SUFFIXES):
            if isinstance(value, str) and len(value) >= 6:
                values.add(value)

    masked = text
    for value in sorted(values, key=len, reverse=True):
        masked = masked.replace(value, "***")
    for pattern, replacement in _SECRET_PATTERNS:
        masked = pattern.sub(replacement, masked)
    return masked


class RunLog:
    def __init__(self, cache_dir: Path, label: str):
        self.cache_dir = Path(cache_dir)
        runs = self.cache_dir / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}-{label}"
        d = runs / base
        i = 2
        while d.exists():
            d = runs / f"{base}-{i}"
            i += 1
        d.mkdir(parents=True)
        self.dir = d
        self._counts: dict[str, int] = {}

    def _name(self, role: str) -> str:
        n = self._counts.get(role, 0) + 1
        self._counts[role] = n
        return role if n == 1 else f"{role}.{n}"

    def _write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def record_chat(self, role: str, request: dict, result: ChatResult) -> None:
        name = self._name(role)
        self._write(
            self.dir / f"{name}.request.json",
            json.dumps(request, ensure_ascii=False, indent=2),
        )
        self._write(self.dir / f"{name}.response.md", result.text)
        self._write(
            self.dir / f"{name}.usage.json",
            json.dumps(
                {"usage": result.usage, "finish_reason": result.finish_reason},
                ensure_ascii=False,
                indent=2,
            ),
        )

    def save(self, name: str, text: str) -> Path:
        return self._write(self.dir / name, text)


def backup_file(cache_dir: Path, src: Path) -> Path | None:
    """Copy src into <cache_dir>/history/ with a timestamped, unique name."""
    src = Path(src)
    if not src.exists():
        return None
    history = Path(cache_dir) / "history"
    history.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    stamp = f"{now.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}"
    target = history / f"{stamp}-{src.name}"
    i = 2
    while target.exists():
        target = history / f"{stamp}-{i}-{src.name}"
        i += 1
    shutil.copy2(src, target)
    return target
