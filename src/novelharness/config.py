from __future__ import annotations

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
        temperature=float(tbl.get("temperature", 0.7)),
        top_p=float(tbl.get("top_p", 0.95)),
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

    story_tbl = data.get("story", {}) or {}
    story_dir = root / str(story_tbl.get("dir", "story"))
    language = str(story_tbl.get("language", "vi"))

    budget_tbl = data.get("budget", {}) or {}
    budget = BudgetCfg(
        context_tokens=int(budget_tbl.get("context_tokens", 12000)),
        index_tokens=int(budget_tbl.get("index_tokens", 1500)),
        retrieval_tokens=int(budget_tbl.get("retrieval_tokens", 2500)),
        lookup_max_files=int(budget_tbl.get("lookup_max_files", 5)),
        lookup_tokens=int(budget_tbl.get("lookup_tokens", 3000)),
    )

    limits_tbl = data.get("limits", {}) or {}
    limits = LimitsCfg(
        max_api_calls_per_command=int(limits_tbl.get("max_api_calls_per_command", 6)),
        timeout_seconds=int(limits_tbl.get("timeout_seconds", 180)),
        max_retries=int(limits_tbl.get("max_retries", 2)),
    )

    providers: dict[str, ProviderCfg] = {}
    for pname, ptbl in (data.get("provider", {}) or {}).items():
        if not isinstance(ptbl, dict) or not ptbl.get("base_url"):
            raise ConfigError(
                f"Provider '{pname}' trong {config_path} cần có 'base_url'."
            )
        providers[pname] = ProviderCfg(
            base_url=str(ptbl["base_url"]),
            api_key_env=str(ptbl.get("api_key_env", "")),
        )

    models: dict[str, ModelRef] = {}
    for role, tbl in (data.get("model", {}) or {}).items():
        models[role] = _build_model(role, tbl, providers, config_path)
    if "writer" not in models:
        raise ConfigError(f"Thiếu model 'writer' trong bảng [model] của {config_path}.")

    check_tbl = data.get("check", {}) or {}
    check_auto = bool(check_tbl.get("auto", True))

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
    )
