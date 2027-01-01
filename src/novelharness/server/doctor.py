"""Doctor cho từng truyện: prompt, model/key và kết nối provider không cần key."""

from __future__ import annotations

import os
from typing import Callable

import httpx

from ..config import Config
from ..prompts import SERVER_PROMPT_NAMES
from ..story import Story


def probe_ollama(base_url: str) -> str:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/models", timeout=3)
        if resp.status_code >= 400:
            return f"không kết nối được (HTTP {resp.status_code})"
        return "ok"
    except Exception as exc:  # noqa: BLE001 - chỉ báo trạng thái kết nối
        return f"không kết nối được ({exc})"


def story_doctor(
    story: Story,
    cfg: Config,
    *,
    probe: Callable[[str], str] = probe_ollama,
) -> dict:
    prompts = [
        {
            "name": name,
            "present": (cfg.root / "prompts" / f"{name}.md").exists(),
        }
        for name in SERVER_PROMPT_NAMES
    ]

    models: list[dict] = []
    for role, ref in cfg.models.items():
        provider = cfg.providers.get(ref.provider)
        api_key_env = provider.api_key_env if provider is not None else ""
        if provider is None:
            key_present = False
        elif api_key_env:
            key_present = bool(os.environ.get(api_key_env))
        else:
            key_present = True
        models.append(
            {
                "role": role,
                "provider": ref.provider,
                "name": ref.name,
                "api_key_env": api_key_env,
                "key_present": key_present,
            }
        )

    providers: list[dict] = []
    for name, provider in cfg.providers.items():
        api_key_env = provider.api_key_env
        if api_key_env:
            key_present = bool(os.environ.get(api_key_env))
            status = "key_ok" if key_present else "key_missing"
        else:
            key_present = True
            status = probe(provider.base_url)
        providers.append(
            {
                "name": name,
                "base_url": provider.base_url,
                "api_key_env": api_key_env,
                "key_present": key_present,
                "status": status,
            }
        )

    prompts_ok = all(p["present"] for p in prompts)

    writer_provider = None
    writer = cfg.models.get("writer")
    if writer is not None:
        writer_provider = cfg.providers.get(writer.provider)
    if writer is None or writer_provider is None:
        writer_key_ok = False
    elif writer_provider.api_key_env:
        writer_key_ok = bool(os.environ.get(writer_provider.api_key_env))
    else:
        writer_key_ok = True

    providers_ok = all(
        p["status"] == "ok" for p in providers if not p["api_key_env"]
    )
    return {
        "ok": prompts_ok and writer_key_ok and providers_ok,
        "prompts": prompts,
        "models": models,
        "providers": providers,
    }
