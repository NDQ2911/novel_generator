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

from .errors import NotFoundError, ValidationError

if TYPE_CHECKING:
    from .config import Config
    from .providers import ChatResult

RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[A-Za-z0-9_.-]+$")
MAX_RUN_FILE_CHARS = 200_000
_TRUNC_NOTE = "…(đã cắt)"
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


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _usage_tokens(usage: object) -> int | float:
    if _is_number(usage):
        return usage  # type: ignore[return-value]
    if not isinstance(usage, dict):
        return 0
    for key in ("total_tokens", "tokens"):
        value = usage.get(key)
        if _is_number(value):
            return value  # type: ignore[return-value]
    for first, second in (
        ("prompt_tokens", "completion_tokens"),
        ("input_tokens", "output_tokens"),
    ):
        a = usage.get(first)
        b = usage.get(second)
        if _is_number(a) and _is_number(b):
            return a + b  # type: ignore[operator]
    return 0


def _role_from_file_base(base: str) -> str:
    """``writer`` / ``writer.2`` (tên file RunLog) → tên role gốc."""
    stripped = re.sub(r"\.\d+$", "", base)
    return stripped or base


def _is_response_or_usage_file(name: str) -> bool:
    lower = name.casefold()
    return lower.endswith("response.md") or lower.endswith("usage.json")


def _parse_created(run_id: str) -> str:
    stamp = run_id[:15]
    try:
        return datetime.strptime(stamp, "%Y%m%d-%H%M%S").isoformat()
    except ValueError:
        return stamp


def _summarize_run(run_id: str, run_dir: Path, warnings: list[str] | None) -> dict:
    try:
        files = sorted(
            (entry for entry in run_dir.iterdir() if entry.is_file()),
            key=lambda p: p.name,
        )
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"{run_id}: {exc}")
        files = []

    has_response_or_usage = any(_is_response_or_usage_file(p.name) for p in files)
    has_error = any("error" in p.name.casefold() for p in files)

    total_tokens: int | float = 0
    roles: list[dict] = []
    usage_bases: set[str] = set()
    for path in files:
        lower = path.name.casefold()
        if not lower.endswith(".usage.json"):
            continue
        base = path.name[: -len(".usage.json")]
        usage_bases.add(base)
        finish_reason = None
        usage: object = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            if warnings is not None:
                warnings.append(f"{run_id}/{path.name}: {exc}")
            data = None
        if isinstance(data, dict):
            finish_reason = data.get("finish_reason")
            if "usage" in data:
                usage = data.get("usage")
                total_tokens += _usage_tokens(usage)
            else:
                # Chấp nhận file usage viết trực tiếp dạng {"total_tokens": N}.
                total_tokens += _usage_tokens(data)
                usage = {}
        elif data is not None and warnings is not None:
            warnings.append(f"{run_id}/{path.name}: dữ liệu usage không phải object")
        roles.append(
            {
                "role": _role_from_file_base(base),
                "finish_reason": finish_reason,
                "usage": usage,
            }
        )

    for path in files:
        lower = path.name.casefold()
        if not lower.endswith(".response.md"):
            continue
        base = path.name[: -len(".response.md")]
        if base in usage_bases:
            continue
        roles.append(
            {
                "role": _role_from_file_base(base),
                "finish_reason": None,
                "usage": {},
            }
        )

    return {
        "run_id": run_id,
        "label": run_id[16:],
        "created": _parse_created(run_id),
        "successful": bool(has_response_or_usage and not has_error),
        "total_tokens": total_tokens,
        "roles": roles,
    }


def list_runs(
    cache_dir: Path, *, warnings: list[str] | None = None
) -> list[dict]:
    """Quét ``<cache_dir>/runs/*/``; bỏ qua file lạ/dir sai regex; sort mới nhất trước."""
    runs_dir = Path(cache_dir) / "runs"
    if not runs_dir.is_dir():
        return []
    try:
        entries = sorted(runs_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"runs: {exc}")
        return []
    try:
        runs_root = runs_dir.resolve()
    except OSError:
        runs_root = runs_dir

    runs: list[dict] = []
    for entry in entries:
        if not RUN_ID_RE.fullmatch(entry.name):
            continue
        try:
            if not entry.is_dir():
                continue
            if not entry.resolve().is_relative_to(runs_root):
                continue
        except OSError as exc:
            if warnings is not None:
                warnings.append(f"{entry.name}: {exc}")
            continue
        runs.append(_summarize_run(entry.name, entry, warnings))
    runs.sort(key=lambda item: item["run_id"], reverse=True)
    return runs


def read_run(
    cache_dir: Path, run_id: str, cfg: Config | None = None
) -> dict:
    """Đọc chi tiết một run: file sort theo tên, cắt 200k ký tự, che secret."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ValidationError(f"Mã run không hợp lệ: {run_id!r}.")
    runs_dir = Path(cache_dir) / "runs"
    try:
        runs_root = runs_dir.resolve()
    except OSError as exc:
        raise NotFoundError(f"Không tìm thấy run '{run_id}'.") from exc
    target = runs_dir / run_id
    try:
        resolved = target.resolve()
    except OSError as exc:
        raise NotFoundError(f"Không tìm thấy run '{run_id}'.") from exc
    if not resolved.is_relative_to(runs_root) or not resolved.is_dir():
        raise NotFoundError(f"Không tìm thấy run '{run_id}'.")
    try:
        entries = sorted(resolved.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise NotFoundError(f"Không đọc được run '{run_id}': {exc}") from exc

    files: list[dict] = []
    for entry in entries:
        try:
            if not entry.is_file():
                continue
            if not entry.resolve().is_relative_to(resolved):
                continue
        except OSError:
            continue
        try:
            raw = entry.read_bytes()
        except OSError:
            continue
        content = mask_secrets(raw.decode("utf-8", errors="replace"), cfg)
        if len(content) > MAX_RUN_FILE_CHARS:
            content = content[:MAX_RUN_FILE_CHARS] + _TRUNC_NOTE
        files.append({"name": entry.name, "content": content})
    return {"run_id": run_id, "files": files}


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
