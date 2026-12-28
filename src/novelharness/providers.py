from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

from .config import Config
from .errors import BudgetExceededError, ProviderError
from .runs import RunLog


@dataclass
class ChatResult:
    text: str
    finish_reason: str | None = None
    usage: dict = field(default_factory=dict)


def _retry_after(resp: httpx.Response | None, default: float) -> float:
    if resp is not None:
        value = resp.headers.get("Retry-After")
        if value:
            try:
                return float(value)
            except ValueError:
                pass
    return default


class LLMClient:
    def __init__(
        self,
        cfg: Config,
        *,
        runlog: RunLog | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cfg = cfg
        self.runlog = runlog
        self._sleep = sleep
        self.calls = 0
        self._http = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(cfg.limits.timeout_seconds),
        )

    # -- helpers ---------------------------------------------------------
    def _headers(self, provider_name: str, api_key_env: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key_env:
            key = os.environ.get(api_key_env, "")
            if not key:
                raise ProviderError(
                    f"Thiếu biến môi trường {api_key_env} cho provider {provider_name}."
                )
            headers["Authorization"] = f"Bearer {key}"
        return headers

    @staticmethod
    def _endpoint(base_url: str, suffix: str) -> str:
        return base_url.rstrip("/") + suffix

    @staticmethod
    def _retryable_status(status: int) -> bool:
        return status == 429 or status >= 500

    @staticmethod
    def _status_error(provider_name: str, status: int, body: str) -> ProviderError:
        snippet = (body or "").strip()[:200]
        return ProviderError(
            f"Provider {provider_name} trả lỗi HTTP {status}: {snippet}"
        )

    # -- chat ------------------------------------------------------------
    def chat(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        stream: bool | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> ChatResult:
        model = self.cfg.require_model(role)
        provider = self.cfg.provider_for(model)
        if self.calls >= self.cfg.limits.max_api_calls_per_command:
            raise BudgetExceededError(
                f"Đã chạm trần {self.cfg.limits.max_api_calls_per_command} lời gọi model "
                f"trong một lệnh."
            )
        self.calls += 1
        headers = self._headers(model.provider, provider.api_key_env)
        use_stream = model.stream if stream is None else stream
        payload: dict = {
            "model": model.name,
            "messages": messages,
            "temperature": model.temperature,
            "top_p": model.top_p,
            "stream": use_stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        url = self._endpoint(provider.base_url, "/chat/completions")
        if use_stream:
            result = self._chat_stream(url, payload, headers, model.provider, on_delta)
        else:
            result = self._chat_plain(url, payload, headers, model.provider)
        if self.runlog is not None:
            self.runlog.record_chat(role, {"url": url, "payload": payload}, result)
        return result

    def _chat_plain(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str],
        provider_name: str,
    ) -> ChatResult:
        max_retries = self.cfg.limits.max_retries
        attempt = 0
        while True:
            try:
                resp = self._http.post(url, json=payload, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt < max_retries:
                    self._sleep(2 ** attempt)
                    attempt += 1
                    continue
                raise ProviderError(
                    f"Không gọi được provider {provider_name}: {e}"
                ) from e
            if resp.status_code == 200:
                break
            if self._retryable_status(resp.status_code) and attempt < max_retries:
                delay = _retry_after(resp, 2 ** attempt)
                self._sleep(delay)
                attempt += 1
                continue
            raise self._status_error(provider_name, resp.status_code, resp.text)
        try:
            data = resp.json()
        except ValueError as e:
            raise ProviderError(f"Provider trả JSON không hợp lệ: {e}") from e
        return self._parse_plain_data(data)

    @staticmethod
    def _parse_plain_data(data: dict) -> ChatResult:
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("Phản hồi rỗng hoặc bị chặn")
        choice = choices[0]
        content = (choice.get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("Phản hồi rỗng hoặc bị chặn")
        return ChatResult(
            text=content,
            finish_reason=choice.get("finish_reason"),
            usage=data.get("usage") or {},
        )

    def _chat_stream(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str],
        provider_name: str,
        on_delta: Callable[[str], None] | None,
    ) -> ChatResult:
        max_retries = self.cfg.limits.max_retries
        attempt = 0
        while True:
            try:
                ctx = self._http.stream("POST", url, json=payload, headers=headers)
                resp = ctx.__enter__()
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt < max_retries:
                    self._sleep(2 ** attempt)
                    attempt += 1
                    continue
                raise ProviderError(
                    f"Không gọi được provider {provider_name}: {e}"
                ) from e
            if resp.status_code == 200:
                break
            retryable = self._retryable_status(resp.status_code)
            retry_after = _retry_after(resp, 2 ** attempt)
            try:
                body = resp.read().decode("utf-8", "replace")
            finally:
                ctx.__exit__(None, None, None)
            if retryable and attempt < max_retries:
                self._sleep(retry_after)
                attempt += 1
                continue
            raise self._status_error(provider_name, resp.status_code, body)

        # Một số provider trả JSON thường dù yêu cầu stream (hoặc bỏ qua stream).
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" not in ctype:
            try:
                raw = resp.read().decode("utf-8", "replace")
            finally:
                ctx.__exit__(None, None, None)
            try:
                data = json.loads(raw)
            except ValueError as e:
                raise ProviderError(f"Provider trả JSON không hợp lệ: {e}") from e
            return self._parse_plain_data(data)

        parts: list[str] = []
        finish_reason: str | None = None
        usage: dict = {}
        try:
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = (choice.get("delta") or {}).get("content")
                if delta:
                    parts.append(delta)
                    if on_delta is not None:
                        on_delta(delta)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise ProviderError(
                f"Lỗi khi đọc stream từ provider {provider_name}: {e}"
            ) from e
        finally:
            ctx.__exit__(None, None, None)

        text = "".join(parts)
        if not text.strip():
            raise ProviderError("Phản hồi rỗng hoặc bị chặn")
        return ChatResult(text=text, finish_reason=finish_reason, usage=usage)

    # -- embeddings ------------------------------------------------------
    def embed(self, role: str, texts: list[str]) -> list[list[float]]:
        model = self.cfg.require_model(role)
        provider = self.cfg.provider_for(model)
        headers = self._headers(model.provider, provider.api_key_env)
        payload = {"model": model.name, "input": texts}
        url = self._endpoint(provider.base_url, "/embeddings")
        max_retries = self.cfg.limits.max_retries
        attempt = 0
        while True:
            try:
                resp = self._http.post(url, json=payload, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt < max_retries:
                    self._sleep(2 ** attempt)
                    attempt += 1
                    continue
                raise ProviderError(
                    f"Không gọi được provider {model.provider}: {e}"
                ) from e
            if resp.status_code == 200:
                break
            if self._retryable_status(resp.status_code) and attempt < max_retries:
                delay = _retry_after(resp, 2 ** attempt)
                self._sleep(delay)
                attempt += 1
                continue
            raise self._status_error(model.provider, resp.status_code, resp.text)
        try:
            data = resp.json()
        except ValueError as e:
            raise ProviderError(f"Provider trả JSON không hợp lệ: {e}") from e
        items = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        return [list(item.get("embedding") or []) for item in items]
