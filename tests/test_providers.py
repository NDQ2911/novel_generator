import json, httpx, pytest
from novelharness.runs import RunLog
from novelharness.providers import LLMClient, ChatResult
from novelharness.errors import ProviderError, BudgetExceededError

MSG = [{"role": "user", "content": "Viết chương 1"}]

def _cfg(cfg):
    cfg.providers["gemini"].api_key_env = "GEMINI_API_KEY"
    return cfg

def _client(project, cfg, handler, monkeypatch, sleep=None, with_log=True):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    log = RunLog(project / ".harness", "unit") if with_log else None
    return LLMClient(_cfg(cfg), runlog=log, transport=httpx.MockTransport(handler), sleep=sleep or (lambda s: None))

def test_chat_request_payload_and_runlog_redaction(project, cfg, monkeypatch):
    seen = {}
    def handler(req):
        seen["url"] = str(req.url); seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Xin chào"}, "finish_reason": "stop"}], "usage": {"total_tokens": 5}})
    c = _client(project, cfg, handler, monkeypatch)
    r = c.chat("writer", MSG, max_tokens=100)
    assert r == ChatResult("Xin chào", "stop", {"total_tokens": 5})
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["auth"] == "Bearer test-key" and seen["body"]["model"] == "gemini-2.5-flash" and seen["body"]["max_tokens"] == 100
    assert c.calls == 1
    assert (c.runlog.dir / "writer.request.json").exists() and (c.runlog.dir / "writer.response.md").read_text("utf-8") == "Xin chào"
    assert "test-key" not in "".join(p.read_text("utf-8") for p in c.runlog.dir.iterdir())

def test_retry_honors_retry_after_then_succeeds(project, cfg, monkeypatch):
    sleeps, responses = [], iter([httpx.Response(429, headers={"Retry-After": "0.5"}), httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})])
    c = _client(project, cfg, lambda req: next(responses), monkeypatch, sleep=sleeps.append)
    assert c.chat("writer", MSG).text == "ok" and sleeps == [0.5] and c.calls == 1

def test_retry_exhausted_and_4xx_not_retried(project, cfg, monkeypatch):
    sleeps = []
    c = _client(project, cfg, lambda req: httpx.Response(500), monkeypatch, sleep=sleeps.append)
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)
    assert sleeps == [1, 2]
    def h401(req): raise AssertionError("không được retry 401")
    c2 = _client(project, cfg, lambda req: httpx.Response(401, json={"error": "bad key"}), monkeypatch, sleep=lambda s: h401(None))
    with pytest.raises(ProviderError):
        c2.chat("writer", MSG)

def test_budget_blocks_before_http(project, cfg, monkeypatch):
    hits = []
    def handler(req):
        hits.append(1); return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    cfg.limits.max_api_calls_per_command = 1
    c = _client(project, cfg, handler, monkeypatch)
    c.chat("writer", MSG)
    with pytest.raises(BudgetExceededError):
        c.chat("writer", MSG)
    assert len(hits) == 1

def test_empty_content_raises_and_missing_key_raises(project, cfg, monkeypatch):
    c = _client(project, cfg, lambda req: httpx.Response(200, json={"choices": [{"message": {"content": None}}]}), monkeypatch)
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)

def test_streaming_calls_on_delta(project, cfg, monkeypatch):
    sse = b'data: {"choices":[{"delta":{"content":"Xin "}}]}\n\ndata: {"choices":[{"delta":{"content":"ch\\u00e0o"},"finish_reason":"stop"}],"usage":{"total_tokens":3}}\n\ndata: [DONE]\n\n'
    c = _client(project, cfg, lambda req: httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"}), monkeypatch)
    deltas = []
    r = c.chat("writer", MSG, stream=True, on_delta=deltas.append)
    assert deltas == ["Xin ", "chào"] and r.text == "Xin chào" and r.finish_reason == "stop"

def test_embed(project, cfg, monkeypatch):
    seen = {}
    def handler(req):
        seen["url"] = str(req.url); seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
    c = _client(project, cfg, handler, monkeypatch)
    assert c.embed("embed", ["xin chào"]) == [[0.1, 0.2]]
    assert seen["url"].endswith("/embeddings") and seen["body"]["model"] == "bge-m3"
    assert c.calls == 0
