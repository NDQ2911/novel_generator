"""File runtime app-local để ứng dụng Flutter đọc port/token của server."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..frontmatter import write_text_atomic

RUNTIME_FILENAME = "runtime.json"


def app_home() -> Path:
    """Thư mục app-local: env NOVEL_HARNESS_HOME, else %LOCALAPPDATA%\\NovelHarness, else ~/.novelharness."""
    env = os.environ.get("NOVEL_HARNESS_HOME", "").strip()
    if env:
        path = Path(env).expanduser()
    else:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        if local:
            path = Path(local) / "NovelHarness"
        else:
            path = Path.home() / ".novelharness"
    path.mkdir(parents=True, exist_ok=True)
    return path


def runtime_path(home: Path | str | None = None) -> Path:
    """Đường dẫn runtime.json trong home (mặc định app_home())."""
    base = Path(home).expanduser() if home is not None else app_home()
    return base / RUNTIME_FILENAME


def write_runtime(
    *,
    port: int,
    token: str,
    library: Path | str,
    home: Path | str | None = None,
) -> Path:
    """Ghi runtime.json nguyên tử (UTF-8) và trả đường dẫn file."""
    path = runtime_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "port": int(port),
        "token": str(token),
        "library": str(Path(library).expanduser().resolve()),
        "version": __version__,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return path


def read_runtime(home: Path | str | None = None) -> dict | None:
    """Đọc runtime.json; thiếu/hỏng/không phải JSON object → None."""
    path = runtime_path(home)
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data
