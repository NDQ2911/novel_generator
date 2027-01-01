from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError


@dataclass
class ModelRef:
    provider: str
    name: str
    temperature: float = 0.7
    top_p: float = 0.95
    stream: bool = False


@dataclass
class ProviderCfg:
    base_url: str
    api_key_env: str = ""


@dataclass
class BudgetCfg:
    context_tokens: int = 12000
    index_tokens: int = 1500
    retrieval_tokens: int = 2500
    lookup_max_files: int = 5
    lookup_tokens: int = 3000


@dataclass
class LimitsCfg:
    max_api_calls_per_command: int = 6
    timeout_seconds: int = 180
    max_retries: int = 2


@dataclass
class Config:
    root: Path
    story_dir: Path
    cache_dir: Path
    language: str
    budget: BudgetCfg
    limits: LimitsCfg
    providers: dict[str, ProviderCfg]
    models: dict[str, ModelRef]
    check_auto: bool
    config_path: Path
    check_style_tells: bool = True
    stale_thread_chapters: int = 15

    def require_model(self, role: str) -> ModelRef:
        if role not in self.models:
            raise ConfigError(
                f"Thiếu model '{role}' trong {self.config_path}. Hãy khai báo trong bảng [model]."
            )
        return self.models[role]

    def provider_for(self, model: ModelRef) -> ProviderCfg:
        if model.provider not in self.providers:
            raise ConfigError(
                f"Provider '{model.provider}' của model '{model.name}' chưa được khai báo trong "
                f"{self.config_path} (bảng [provider.{model.provider}])."
            )
        return self.providers[model.provider]


def _table(data: dict, key: str, config_path: Path) -> dict:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"Bảng [{key}] trong {config_path} phải là bảng cấu hình.")
    return value


def _cfg_int(tbl: dict, key: str, default: int, config_path: Path) -> int:
    if key not in tbl:
        return default
    value = tbl[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(
            f"Giá trị '{key}' trong {config_path} phải là số nguyên (nhận được {value!r})."
        )
    return value


def _cfg_bool(tbl: dict, key: str, default: bool, config_path: Path) -> bool:
    if key not in tbl:
        return default
    value = tbl[key]
    if not isinstance(value, bool):
        raise ConfigError(
            f"Giá trị '{key}' trong {config_path} phải là true/false (nhận được {value!r})."
        )
    return value


def _cfg_float(tbl: dict, key: str, default: float, config_path: Path) -> float:
    if key not in tbl:
        return default
    value = tbl[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(
            f"Giá trị '{key}' trong {config_path} phải là số thực (nhận được {value!r})."
        )
    return float(value)


def _build_model(role: str, tbl: dict, providers: dict[str, ProviderCfg], config_path: Path) -> ModelRef:
    if not isinstance(tbl, dict):
        raise ConfigError(f"Model '{role}' trong {config_path} phải là bảng cấu hình.")
    provider = tbl.get("provider")
    name = tbl.get("name")
    if not provider or not name:
        raise ConfigError(f"Model '{role}' trong {config_path} cần có đủ 'provider' và 'name'.")
    if provider not in providers:
        raise ConfigError(
            f"Provider '{provider}' của model '{role}' chưa được khai báo trong bảng "
            f"[provider.{provider}] của {config_path}."
        )
    if role == "embed":
        return ModelRef(provider=str(provider), name=str(name))
    return ModelRef(
        provider=str(provider),
        name=str(name),
        temperature=_cfg_float(tbl, "temperature", 0.7, config_path),
        top_p=_cfg_float(tbl, "top_p", 0.95, config_path),
        stream=bool(tbl.get("stream", False)),
    )


def load_config(root: Path | None = None) -> Config:
    root = Path(root) if root is not None else Path.cwd()
    config_path = root / "config.toml"
    if not config_path.exists():
        raise ConfigError(
            f"Chưa có {config_path}. Hãy chạy `novel init` để khởi tạo dự án (hoặc kiểm tra --root)."
        )
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config.toml không hợp lệ ({config_path}): {exc}") from exc

    story_tbl = _table(data, "story", config_path)
    story_dir = root / str(story_tbl.get("dir", "story"))
    language = str(story_tbl.get("language", "vi"))

    budget_tbl = _table(data, "budget", config_path)
    budget = BudgetCfg(
        context_tokens=_cfg_int(budget_tbl, "context_tokens", 12000, config_path),
        index_tokens=_cfg_int(budget_tbl, "index_tokens", 1500, config_path),
        retrieval_tokens=_cfg_int(budget_tbl, "retrieval_tokens", 2500, config_path),
        lookup_max_files=_cfg_int(budget_tbl, "lookup_max_files", 5, config_path),
        lookup_tokens=_cfg_int(budget_tbl, "lookup_tokens", 3000, config_path),
    )

    limits_tbl = _table(data, "limits", config_path)
    limits = LimitsCfg(
        max_api_calls_per_command=_cfg_int(limits_tbl, "max_api_calls_per_command", 6, config_path),
        timeout_seconds=_cfg_int(limits_tbl, "timeout_seconds", 180, config_path),
        max_retries=_cfg_int(limits_tbl, "max_retries", 2, config_path),
    )

    providers: dict[str, ProviderCfg] = {}
    for pname, ptbl in _table(data, "provider", config_path).items():
        if not isinstance(ptbl, dict) or not ptbl.get("base_url"):
            raise ConfigError(
                f"Provider '{pname}' trong {config_path} cần có 'base_url'."
            )
        providers[pname] = ProviderCfg(
            base_url=str(ptbl["base_url"]),
            api_key_env=str(ptbl.get("api_key_env", "")),
        )

    models: dict[str, ModelRef] = {}
    for role, tbl in _table(data, "model", config_path).items():
        models[role] = _build_model(role, tbl, providers, config_path)
    if "writer" not in models:
        raise ConfigError(f"Thiếu model 'writer' trong bảng [model] của {config_path}.")
    # Tương thích ngược: config cũ chưa có model 'reader' thì dùng chung model check.
    if "reader" not in models and "check" in models:
        check_ref = models["check"]
        models["reader"] = ModelRef(
            provider=check_ref.provider,
            name=check_ref.name,
            temperature=check_ref.temperature,
            top_p=check_ref.top_p,
            stream=check_ref.stream,
        )
    # Tương thích ngược: config cũ chưa có model 'chat' thì fallback sang writer.
    if "chat" not in models:
        writer_ref = models["writer"]
        models["chat"] = ModelRef(
            provider=writer_ref.provider,
            name=writer_ref.name,
            temperature=writer_ref.temperature,
            top_p=writer_ref.top_p,
            stream=writer_ref.stream,
        )

    check_tbl = _table(data, "check", config_path)
    check_auto = _cfg_bool(check_tbl, "auto", True, config_path)
    check_style_tells = _cfg_bool(check_tbl, "style_tells", True, config_path)
    stale_thread_chapters = _cfg_int(check_tbl, "stale_thread_chapters", 15, config_path)
    if stale_thread_chapters < 1:
        raise ConfigError(
            f"Giá trị 'stale_thread_chapters' trong {config_path} phải >= 1 "
            f"(nhận được {stale_thread_chapters!r})."
        )

    return Config(
        root=root,
        story_dir=story_dir,
        cache_dir=root / ".harness",
        language=language,
        budget=budget,
        limits=limits,
        providers=providers,
        models=models,
        check_auto=check_auto,
        config_path=config_path,
        check_style_tells=check_style_tells,
        stale_thread_chapters=stale_thread_chapters,
    )


def load_dotenv(root: Path) -> None:
    """Nạp các cặp KEY=VALUE từ `<root>/.env` vào os.environ (không ghi đè biến đã có)."""
    path = root / ".env"
    if not path.is_file():
        return
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)
