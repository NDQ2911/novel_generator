"""Test route chat, lịch sử run, settings và doctor của truyện."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from fakes import FakeLLM  # noqa: E402
from novelharness.config import load_config  # noqa: E402
from novelharness.errors import ProviderError  # noqa: E402
from novelharness.frontmatter import Doc, write_doc  # noqa: E402
from novelharness.library import Library  # noqa: E402
from novelharness.prompts import SERVER_PROMPT_NAMES, ensure_chat_prompt  # noqa: E402
from novelharness.providers import ChatResult  # noqa: E402
from novelharness.runs import RunLog  # noqa: E402
from novelharness.server.app import create_app  # noqa: E402
from novelharness.story import Story  # noqa: E402

TRUNC_NOTE = "…(đã cắt)"


class Factory:
    def __init__(self, fake):
        self.fake = fake
        self.labels: list[str] = []

    def __call__(self, cfg, label):
        self.labels.append(label)
        return self.fake


class RunLogFactory:
    """Factory trả FakeLLM nhưng ghi RunLog thật giống LLMClient."""

    def __init__(self):
        self.fake = FakeLLM()
        self.labels: list[str] = []

    def __call__(self, cfg, label):
        self.labels.append(label)
        runlog = RunLog(cfg.cache_dir, label)
        fake = self.fake

        class Client:
            def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
                result = fake.chat(
                    role,
                    messages,
                    max_tokens=max_tokens,
                    stream=stream,
                    on_delta=on_delta,
                )
                runlog.record_chat(
                    role,
                    {
                        "url": "https://provider.invalid/v1/chat/completions",
                        "payload": {"model": "test-model", "messages": messages},
                    },
                    result,
                )
                return result

        return Client()


class SlowChatLLM:
    def __init__(self, chunks, delay=0.15):
        self.chunks = list(chunks)
        self.delay = delay
        self.calls: list[dict] = []

    def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
        self.calls.append(
            {
                "role": role,
                "messages": messages,
                "max_tokens": max_tokens,
                "stream": stream,
            }
        )
        for chunk in self.chunks:
            if on_delta is not None:
                on_delta(chunk)
            time.sleep(self.delay)
        return ChatResult(
            text="".join(self.chunks), finish_reason="stop", usage={"total_tokens": 1}
        )


@contextmanager
def _server(base_dir, *, fake=None, factory=None, probe=None):
    library_root = base_dir / "library"
    library = Library(str(library_root))
    card = library.create_story("Truyện Thử", "Tiền đề")
    token = "test-token"
    client_factory = factory if factory is not None else (Factory(fake) if fake else None)
    app = create_app(
        library=library_root,
        token=token,
        home=base_dir / "home",
        client_factory=client_factory,
        ollama_probe=probe,
    )
    headers = {"X-Novel-Token": token}
    with TestClient(app) as client:
        project = library_root / card.slug
        cfg = load_config(project)
        yield SimpleNamespace(
            app=app,
            client=client,
            library=library,
            library_root=library_root,
            project=project,
            story=Story(project / "story"),
            cfg=cfg,
            slug=card.slug,
            token=token,
            headers=headers,
            services=app.state.services,
            base=f"/api/stories/{card.slug}",
            factory=client_factory,
        )


def _sse_events(text: str) -> list[tuple[str, object]]:
    events: list[tuple[str, object]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        event = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].lstrip())
        if event:
            events.append((event, json.loads("\n".join(data_lines))))
    return events


def _stream_first_event(env, url: str, body: dict, wanted: str | None = None):
    seen = None
    with env.client.stream(
        "POST",
        url,
        headers={**env.headers, "Accept": "text/event-stream"},
        json=body,
    ) as resp:
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line.split(":", 1)[1].strip()
                if wanted is None or name == wanted:
                    seen = name
                    break
    return seen


def _wait_unlocked(env, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    lock = env.services.locks.lock_for(env.slug)
    while time.monotonic() < deadline and lock.locked():
        time.sleep(0.01)
    return not lock.locked()


def _assert_error(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert set(err) == {"code", "message", "detail"}
    assert err["code"] == code
    return err


def _create_chat(env, title: str = "Phiên thử") -> dict:
    resp = env.client.post(
        f"{env.base}/chats", headers=env.headers, json={"title": title}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _chat_file(env, chat_id: str) -> Path:
    return env.story.root / "ai" / "chats" / f"{chat_id}.md"


# ---------------------------------------------------------------------------
# Chats CRUD
# ---------------------------------------------------------------------------


def test_chats_crud_and_pinned_validation(tmp_path):
    with _server(tmp_path) as env:
        resp = env.client.get(f"{env.base}/chats", headers=env.headers)
        assert resp.status_code == 200
        assert resp.json() == {"chats": []}

        created_resp = env.client.post(
            f"{env.base}/chats", headers=env.headers, json={}
        )
        assert created_resp.status_code == 201, created_resp.text
        created = created_resp.json()
        assert set(created) == {
            "id", "title", "created", "updated", "model", "pinned", "turns"
        }
        assert created["title"] == "Cuộc trò chuyện mới"
        assert created["pinned"] == []
        assert created["turns"] == []
        chat_id = created["id"]
        assert _chat_file(env, chat_id).is_file()

        listing = env.client.get(f"{env.base}/chats", headers=env.headers).json()
        assert len(listing["chats"]) == 1
        item = listing["chats"][0]
        assert set(item) == {"id", "title", "updated", "model", "pinned", "turn_count"}
        assert item["id"] == chat_id
        assert item["turn_count"] == 0

        fetched = env.client.get(
            f"{env.base}/chats/{chat_id}", headers=env.headers
        )
        assert fetched.status_code == 200
        assert fetched.json() == created

        # Tệp ghim hợp lệ
        write_doc(
            env.story.root / "bible" / "characters" / "lam-thanh.md",
            Doc({"type": "character", "name": "Lâm Thanh"}, "Nội dung."),
        )
        updated = env.client.put(
            f"{env.base}/chats/{chat_id}",
            headers=env.headers,
            json={
                "title": "Phân tích mới",
                "pinned": ["bible/characters/lam-thanh.md"],
            },
        )
        assert updated.status_code == 200, updated.text
        data = updated.json()
        assert data["id"] == chat_id
        assert data["title"] == "Phân tích mới"
        assert data["pinned"] == ["bible/characters/lam-thanh.md"]
        assert data["created"] == created["created"]
        assert data["turns"] == []

        # Ghim sai → 422, không đổi file
        before = _chat_file(env, chat_id).read_bytes()
        for bad_pin in (
            ["../config.toml"],
            ["bible/characters/Bad.md"],
            ["config.toml"],
            [123],
            "not-a-list",
        ):
            bad = env.client.put(
                f"{env.base}/chats/{chat_id}",
                headers=env.headers,
                json={"pinned": bad_pin},
            )
            _assert_error(bad, 422, "du_lieu_khong_hop_le")
        assert _chat_file(env, chat_id).read_bytes() == before

        # Cập nhật chat không tồn tại → 404
        missing = env.client.put(
            f"{env.base}/chats/khong-ton-tai",
            headers=env.headers,
            json={"title": "X"},
        )
        _assert_error(missing, 404, "khong_tim_thay")

        # Tạo trùng tên → id khác
        second = env.client.post(
            f"{env.base}/chats",
            headers=env.headers,
            json={"title": "Phân tích mới"},
        )
        assert second.status_code == 201
        assert second.json()["id"] != chat_id

        # Xoá
        deleted = env.client.delete(
            f"{env.base}/chats/{chat_id}", headers=env.headers
        )
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": chat_id}
        assert not _chat_file(env, chat_id).exists()
        _assert_error(
            env.client.get(f"{env.base}/chats/{chat_id}", headers=env.headers),
            404,
            "khong_tim_thay",
        )
        _assert_error(
            env.client.delete(f"{env.base}/chats/{chat_id}", headers=env.headers),
            404,
            "khong_tim_thay",
        )


def test_chats_invalid_inputs_and_traversal(tmp_path):
    with _server(tmp_path) as env:
        for payload in ([1, 2], "x", 10, {"title": 123}, {"title": ""}, {"title": "   "}):
            resp = env.client.post(
                f"{env.base}/chats", headers=env.headers, json=payload
            )
            _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert not (env.story.root / "ai" / "chats").exists()

        created = _create_chat(env)
        chat_id = created["id"]
        for payload in (
            {"title": 123},
            {"title": ""},
            {"pinned": "x"},
            {"pinned": [None]},
        ):
            resp = env.client.put(
                f"{env.base}/chats/{chat_id}", headers=env.headers, json=payload
            )
            _assert_error(resp, 422, "du_lieu_khong_hop_le")

        for path in (
            f"{env.base}/chats/Bad_ID",
            f"{env.base}/chats/%2e%2e",
            f"{env.base}/chats/..%2Fx",
        ):
            _assert_error(
                env.client.get(path, headers=env.headers),
                422,
                "du_lieu_khong_hop_le",
            )
        _assert_error(
            env.client.delete(f"{env.base}/chats/Bad_ID", headers=env.headers),
            422,
            "du_lieu_khong_hop_le",
        )
        _assert_error(
            env.client.put(
                f"{env.base}/chats/Bad_ID", headers=env.headers, json={"title": "X"}
            ),
            422,
            "du_lieu_khong_hop_le",
        )
        runs = env.project / ".harness" / "runs"
        assert not runs.exists() or not any(runs.iterdir())


# ---------------------------------------------------------------------------
# Chat messages
# ---------------------------------------------------------------------------


def test_chat_message_json_writes_session_search_and_run_log(tmp_path):
    factory = RunLogFactory()
    with _server(tmp_path, factory=factory) as env:
        chat = _create_chat(env, "Phân tích")
        chat_id = chat["id"]
        factory.fake.queue("chat", "Trả lời độc đáo chatkeywordqzx.")
        resp = env.client.post(
            f"{env.base}/chats/{chat_id}/messages",
            headers=env.headers,
            json={"text": "Hãy phân tích chatkeywordqzx"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"chat", "reply", "model"}
        assert data["reply"] == "Trả lời độc đáo chatkeywordqzx."
        assert data["model"] == env.cfg.require_model("chat").name
        turns = data["chat"]["turns"]
        assert [(t["role"], t["text"]) for t in turns] == [
            ("user", "Hãy phân tích chatkeywordqzx"),
            ("assistant", "Trả lời độc đáo chatkeywordqzx."),
        ]
        assert all(set(t) == {"role", "text", "date"} for t in turns)
        assert _chat_file(env, chat_id).is_file()
        assert "chatkeywordqzx" in _chat_file(env, chat_id).read_text("utf-8")
        assert factory.labels == [f"chat-{chat_id}"]
        assert [c["role"] for c in factory.fake.calls] == ["chat"]

        # Search: chat là non-canon nên chỉ thấy khi include_noncanon=true
        found = env.client.get(
            f"{env.base}/search",
            headers=env.headers,
            params={"q": "chatkeywordqzx", "include_noncanon": "true"},
        )
        assert found.status_code == 200, found.text
        paths = [r["path"] for r in found.json()["results"]]
        assert f"ai/chats/{chat_id}.md" in paths

        hidden = env.client.get(
            f"{env.base}/search",
            headers=env.headers,
            params={"q": "chatkeywordqzx", "include_noncanon": "false"},
        )
        assert hidden.status_code == 200
        assert f"ai/chats/{chat_id}.md" not in [
            r["path"] for r in hidden.json()["results"]
        ]

        # Run log thật do route chat tạo
        runs = env.client.get(f"{env.base}/runs", headers=env.headers)
        assert runs.status_code == 200, runs.text
        run_list = runs.json()["runs"]
        assert len(run_list) == 1
        run = run_list[0]
        assert run["label"] == f"chat-{chat_id}"
        assert run["successful"] is True
        assert run["total_tokens"] == 1
        assert run["roles"] == [
            {"role": "chat", "finish_reason": "stop", "usage": {"total_tokens": 1}}
        ]
        detail = env.client.get(
            f"{env.base}/runs/{run['run_id']}", headers=env.headers
        )
        assert detail.status_code == 200
        names = [f["name"] for f in detail.json()["files"]]
        assert names == sorted(names)
        assert "chat.request.json" in names and "chat.response.md" in names


def test_chat_message_sse_delta_done(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake=fake) as env:
        chat = _create_chat(env)
        chat_id = chat["id"]
        fake.queue("chat", "Phản hồi SSE.")
        resp = env.client.post(
            f"{env.base}/chats/{chat_id}/messages",
            headers={**env.headers, "Accept": "text/event-stream"},
            json={"text": "Xin chào"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(resp.text)
        assert [name for name, _ in events] == ["delta", "done"]
        assert events[0][1] == {"text": "Phản hồi SSE."}
        done = events[1][1]
        assert set(done) == {"chat", "reply", "model"}
        assert done["reply"] == "Phản hồi SSE."
        assert len(done["chat"]["turns"]) == 2
        assert len(env.client.get(f"{env.base}/chats/{chat_id}", headers=env.headers).json()["turns"]) == 2
        assert env.services.locks.lock_for(env.slug).locked() is False


def test_chat_message_sse_cancel_keeps_chat_unchanged_and_releases_lock(tmp_path):
    slow = SlowChatLLM(["Phần ", "một ", "hai ", "ba "], delay=0.15)
    with _server(tmp_path, fake=slow) as env:
        chat = _create_chat(env)
        chat_id = chat["id"]
        before = _chat_file(env, chat_id).read_bytes()
        url = f"{env.base}/chats/{chat_id}/messages"
        first = _stream_first_event(env, url, {"text": "Xin chào"}, wanted="delta")
        assert first == "delta"
        assert _wait_unlocked(env)
        assert _chat_file(env, chat_id).read_bytes() == before
        fetched = env.client.get(f"{env.base}/chats/{chat_id}", headers=env.headers)
        assert fetched.json()["turns"] == []
        assert env.services.locks.lock_for(env.slug).locked() is False


def test_chat_message_provider_error_json_and_sse_keeps_chat(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake=fake) as env:
        chat = _create_chat(env)
        chat_id = chat["id"]
        before = _chat_file(env, chat_id).read_bytes()
        url = f"{env.base}/chats/{chat_id}/messages"

        fake.queue("chat", ProviderError("hỏng kết nối JSON"))
        resp = env.client.post(url, headers=env.headers, json={"text": "Xin chào"})
        _assert_error(resp, 502, "provider_loi")
        assert "hỏng kết nối JSON" in resp.json()["error"]["detail"]
        assert _chat_file(env, chat_id).read_bytes() == before

        fake.queue("chat", ProviderError("hỏng kết nối SSE"))
        resp_sse = env.client.post(
            url,
            headers={**env.headers, "Accept": "text/event-stream"},
            json={"text": "Xin chào"},
        )
        assert resp_sse.status_code == 200
        events = _sse_events(resp_sse.text)
        assert [name for name, _ in events] == ["error"]
        assert events[0][1]["error"]["code"] == "provider_loi"
        assert "hỏng kết nối SSE" in events[0][1]["error"]["detail"]
        assert _chat_file(env, chat_id).read_bytes() == before
        assert env.client.get(f"{env.base}/chats/{chat_id}", headers=env.headers).json()["turns"] == []


def test_chat_message_invalid_input_and_missing_chat_no_side_effects(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake=fake) as env:
        chat = _create_chat(env)
        chat_id = chat["id"]
        before = _chat_file(env, chat_id).read_bytes()
        url = f"{env.base}/chats/{chat_id}/messages"

        for payload in (
            {},
            {"text": ""},
            {"text": "   "},
            {"text": 123},
            {"text": "ok", "pinned": "x"},
            {"text": "ok", "pinned": [1]},
            {"text": "ok", "pinned": ["../config.toml"]},
            [1, 2],
        ):
            resp = env.client.post(url, headers=env.headers, json=payload)
            _assert_error(resp, 422, "du_lieu_khong_hop_le")

        # Chat không tồn tại → 404 trước khi gọi model
        _assert_error(
            env.client.post(
                f"{env.base}/chats/khong-ton-tai/messages",
                headers=env.headers,
                json={"text": "Xin chào"},
            ),
            404,
            "khong_tim_thay",
        )
        # Chat id sai/traversal → 422
        for bad_id in ("Bad_ID", "%2e%2e", "..%2Fx"):
            _assert_error(
                env.client.post(
                    f"{env.base}/chats/{bad_id}/messages",
                    headers=env.headers,
                    json={"text": "Xin chào"},
                ),
                422,
                "du_lieu_khong_hop_le",
            )

        assert fake.calls == []
        assert env.factory.labels == []
        assert _chat_file(env, chat_id).read_bytes() == before
        runs = env.project / ".harness" / "runs"
        assert not runs.exists() or not any(runs.iterdir())

    # Không có client_factory: validate trước model_response nên không tạo RunLog
    with _server(tmp_path / "no_factory") as env:
        chat = _create_chat(env)
        resp = env.client.post(
            f"{env.base}/chats/{chat['id']}/messages",
            headers=env.headers,
            json={"text": "Xin chào", "pinned": ["../config.toml"]},
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        runs = env.project / ".harness" / "runs"
        assert not runs.exists() or not any(runs.iterdir())


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def _mk_run_dir(runs_dir: Path, name: str, files: dict[str, str | bytes]) -> Path:
    d = runs_dir / name
    d.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        target = d / filename
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    return d


def test_runs_list_sorting_roles_totals_ignored_and_corrupt(tmp_path):
    with _server(tmp_path) as env:
        runs_dir = env.project / ".harness" / "runs"
        cfg = env.cfg
        rl_chat = RunLog(cfg.cache_dir, "chat-phan-tich")
        rl_chat.record_chat(
            "chat",
            {"messages": [{"role": "user", "content": "Xin chào"}]},
            ChatResult("Trả lời", "stop", {"total_tokens": 7}),
        )
        rl_write = RunLog(cfg.cache_dir, "write-ch1")
        rl_write.record_chat(
            "writer",
            {"messages": []},
            ChatResult("Văn bản", "stop", {"total_tokens": 5}),
        )
        rl_write.record_chat(
            "lookup",
            {"messages": []},
            ChatResult("{}", "stop", {"total_tokens": 3}),
        )
        rl_bare = RunLog(cfg.cache_dir, "bare-usage")
        rl_bare.save("writer.response.md", "ok")
        rl_bare.save(
            "writer.usage.json",
            json.dumps({"usage": {"tokens": 11}, "finish_reason": "stop"}),
        )

        _mk_run_dir(
            runs_dir,
            "20250101-010203-chat-loi",
            {"chat.response.md": "Lỗi", "chat.error.txt": "boom"},
        )
        _mk_run_dir(runs_dir, "20250101-010204-empty", {})
        _mk_run_dir(
            runs_dir,
            "20259999-999999-bad-date",
            {
                "writer.response.md": "abc",
                "writer.usage.json": json.dumps(
                    {"usage": {"total_tokens": 4}, "finish_reason": "length"}
                ),
            },
        )
        _mk_run_dir(
            runs_dir,
            "20250101-010205-corrupt",
            {"chat.response.md": "ok", "chat.usage.json": "{bad json"},
        )
        _mk_run_dir(runs_dir, "not-a-run", {"chat.response.md": "x"})
        (runs_dir / "20250101-010206-stray.txt").write_text("stray", encoding="utf-8")

        resp = env.client.get(f"{env.base}/runs", headers=env.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"runs", "warnings"}
        assert isinstance(data["warnings"], list) and data["warnings"]
        runs = data["runs"]
        by_id = {r["run_id"]: r for r in runs}
        ids = [r["run_id"] for r in runs]
        assert ids == sorted(ids, reverse=True)
        for run in runs:
            assert set(run) == {
                "run_id", "label", "created", "successful", "total_tokens", "roles"
            }
        assert "not-a-run" not in ids
        assert "20250101-010206-stray.txt" not in ids
        assert not any(run_id == "not-a-run" for run_id in ids)
        assert all(len(run_id.split("-", 2)[0]) == 8 for run_id in ids)

        chat_run = by_id[rl_chat.dir.name]
        assert chat_run["label"] == "chat-phan-tich"
        assert chat_run["successful"] is True
        assert chat_run["total_tokens"] == 7
        assert chat_run["created"].startswith(
            f"{rl_chat.dir.name[:4]}-{rl_chat.dir.name[4:6]}-{rl_chat.dir.name[6:8]}T"
        )
        assert chat_run["roles"] == [
            {"role": "chat", "finish_reason": "stop", "usage": {"total_tokens": 7}}
        ]

        write_run = by_id[rl_write.dir.name]
        assert write_run["label"] == "write-ch1"
        assert write_run["successful"] is True
        assert write_run["total_tokens"] == 8
        assert write_run["roles"] == [
            {"role": "lookup", "finish_reason": "stop", "usage": {"total_tokens": 3}},
            {"role": "writer", "finish_reason": "stop", "usage": {"total_tokens": 5}},
        ]

        bare_run = by_id[rl_bare.dir.name]
        assert bare_run["total_tokens"] == 11
        assert bare_run["successful"] is True

        error_run = by_id["20250101-010203-chat-loi"]
        assert error_run["successful"] is False
        assert error_run["total_tokens"] == 0
        assert error_run["label"] == "chat-loi"

        empty_run = by_id["20250101-010204-empty"]
        assert empty_run["successful"] is False
        assert empty_run["total_tokens"] == 0
        assert empty_run["roles"] == []

        bad_date = by_id["20259999-999999-bad-date"]
        assert bad_date["created"] == "20259999-999999"
        assert bad_date["label"] == "bad-date"
        assert bad_date["successful"] is True
        assert bad_date["total_tokens"] == 4
        assert bad_date["roles"] == [
            {"role": "writer", "finish_reason": "length", "usage": {"total_tokens": 4}}
        ]

        corrupt = by_id["20250101-010205-corrupt"]
        assert corrupt["successful"] is True
        assert corrupt["total_tokens"] == 0
        assert any("corrupt" in w or "usage" in w for w in data["warnings"])


def test_runs_read_error_produces_warning_without_crashing(tmp_path, monkeypatch):
    with _server(tmp_path) as env:
        rl = RunLog(env.cfg.cache_dir, "chat-read-error")
        rl.record_chat(
            "chat",
            {"messages": []},
            ChatResult("ok", "stop", {"total_tokens": 2}),
        )
        original = Path.read_text

        def boom(self, *args, **kwargs):
            if self.name.endswith(".usage.json"):
                raise OSError("không đọc được file")
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", boom)
        resp = env.client.get(f"{env.base}/runs", headers=env.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        run = data["runs"][0]
        assert run["run_id"] == rl.dir.name
        assert run["successful"] is True
        assert run["total_tokens"] == 0
        assert data["warnings"]


def test_run_detail_masks_secrets_sorts_truncates_and_handles_bad_utf8(
    tmp_path, monkeypatch
):
    secret_env = "super-secret-env-value-987654"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret_env)
    with _server(tmp_path) as env:
        rl = RunLog(env.cfg.cache_dir, "chat-secret")
        rl.record_chat(
            "chat",
            {"messages": [{"role": "user", "content": "Xin chào"}]},
            ChatResult("Trả lời", "stop", {"total_tokens": 2}),
        )
        rl.save(
            "secret.request.json",
            json.dumps(
                {
                    "env_key": secret_env,
                    "sk": "sk-abcdefgh12345678",
                    "bearer": "Bearer abcdefgh1234",
                }
            ),
        )

        resp = env.client.get(
            f"{env.base}/runs/{rl.dir.name}", headers=env.headers
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"run_id", "files"}
        assert data["run_id"] == rl.dir.name
        names = [f["name"] for f in data["files"]]
        assert names == sorted(names)
        assert "secret.request.json" in names
        for file in data["files"]:
            assert set(file) == {"name", "content"}
            assert secret_env not in file["content"]
            assert "sk-abcdefgh12345678" not in file["content"]
            assert "Bearer abcdefgh1234" not in file["content"]
        secret_file = next(f for f in data["files"] if f["name"] == "secret.request.json")
        assert "***" in secret_file["content"]

        # Cắt 200k + ghi chú; decode lỗi thay thế ký tự, không sập
        large_dir = _mk_run_dir(
            env.project / ".harness" / "runs",
            "20250101-010208-large",
            {
                "big.response.md": "a" * 250_000,
                "bad.response.md": b"\xff\xfeabc",
            },
        )
        assert large_dir.is_dir()
        large = env.client.get(
            f"{env.base}/runs/20250101-010208-large", headers=env.headers
        )
        assert large.status_code == 200, large.text
        files = {f["name"]: f["content"] for f in large.json()["files"]}
        assert list(files) == ["bad.response.md", "big.response.md"]
        assert files["big.response.md"].endswith(TRUNC_NOTE)
        assert len(files["big.response.md"]) == 200_000 + len(TRUNC_NOTE)
        assert "abc" in files["bad.response.md"]

        # run_id sai/thiếu/traversal
        for bad_url in (
            f"{env.base}/runs/bad-id",
            f"{env.base}/runs/..%2Fx",
            f"{env.base}/runs/%2e%2e%2fx",
        ):
            resp_bad = env.client.get(bad_url, headers=env.headers)
            assert resp_bad.status_code in (404, 422), resp_bad.text
            assert resp_bad.headers["content-type"].startswith("application/json")
            assert set(resp_bad.json()) == {"error"}
        _assert_error(
            env.client.get(
                f"{env.base}/runs/20200101-000000-khong-ton-tai",
                headers=env.headers,
            ),
            404,
            "khong_tim_thay",
        )


# ---------------------------------------------------------------------------
# Settings / Doctor
# ---------------------------------------------------------------------------


def test_story_settings_hides_key_values_and_lists_models_providers_prompts(
    tmp_path, monkeypatch
):
    secret = "gemini-secret-value-should-never-leak"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with _server(tmp_path) as env:
        resp = env.client.get(f"{env.base}/settings", headers=env.headers)
        assert resp.status_code == 200, resp.text
        assert secret not in resp.text
        data = resp.json()
        assert set(data) == {
            "slug", "name", "directory", "models", "providers", "prompts"
        }
        assert data["slug"] == env.slug
        assert data["name"] == "Truyện Thử"
        assert data["directory"] == str(env.story.root)
        assert secret not in json.dumps(data, ensure_ascii=False)

        models = data["models"]
        assert models
        for model in models:
            assert set(model) == {"role", "provider", "name"}
        roles = {m["role"] for m in models}
        assert {"writer", "chat"} <= roles
        writer_model = next(m for m in models if m["role"] == "writer")
        assert writer_model == {
            "role": "writer",
            "provider": "gemini",
            "name": "gemini-2.5-flash",
        }

        providers = data["providers"]
        assert all(
            set(p) == {"name", "base_url", "api_key_env", "key_present"}
            for p in providers
        )
        by_name = {p["name"]: p for p in providers}
        assert by_name["gemini"]["key_present"] is True
        assert by_name["openrouter"]["key_present"] is False
        assert by_name["ollama"]["key_present"] is True
        assert by_name["gemini"]["api_key_env"] == "GEMINI_API_KEY"
        assert secret not in json.dumps(providers, ensure_ascii=False)

        prompts = data["prompts"]
        assert len(prompts) == 9
        assert [p["name"] for p in prompts] == list(SERVER_PROMPT_NAMES)
        assert all(set(p) == {"name", "present"} and p["present"] for p in prompts)

        # Xoá prompt chat → settings + doctor báo thiếu
        (env.project / "prompts" / "chat.md").unlink()
        after = env.client.get(f"{env.base}/settings", headers=env.headers).json()
        chat_prompt = next(p for p in after["prompts"] if p["name"] == "chat")
        assert chat_prompt["present"] is False


def test_story_doctor_uses_injected_probe_and_prompt_state(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret-value-doctor")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    probed: list[str] = []

    def probe(url: str) -> str:
        probed.append(url)
        return "ok"

    with _server(tmp_path, probe=probe) as env:
        (env.project / "prompts" / "chat.md").unlink()
        resp = env.client.get(f"{env.base}/doctor", headers=env.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"ok", "prompts", "models", "providers"}
        assert data["ok"] is False
        assert len(data["prompts"]) == 9
        chat_prompt = next(p for p in data["prompts"] if p["name"] == "chat")
        assert chat_prompt == {"name": "chat", "present": False}
        ollama = next(p for p in data["providers"] if p["name"] == "ollama")
        assert ollama["status"] == "ok"
        assert ollama["key_present"] is True
        assert probed == ["http://localhost:11434/v1"]
        assert all(
            set(p) == {"role", "provider", "name", "api_key_env", "key_present"}
            for p in data["models"]
        )
        assert all(
            set(p) == {"name", "base_url", "api_key_env", "key_present", "status"}
            for p in data["providers"]
        )

        # Tạo lại prompt chat → doctor ok với probe thành công
        story, cfg = env.services.library.open_story(env.slug)
        assert story.root == env.story.root
        ensure_chat_prompt(cfg)
        ok_data = env.client.get(f"{env.base}/doctor", headers=env.headers).json()
        assert ok_data["ok"] is True
        assert all(p["present"] for p in ok_data["prompts"])

        # Probe thất bại → ollama lỗi, doctor ok=False
        env.services.ollama_probe = lambda url: "không kết nối được (test)"
        bad_data = env.client.get(f"{env.base}/doctor", headers=env.headers).json()
        assert bad_data["ok"] is False
        ollama_bad = next(p for p in bad_data["providers"] if p["name"] == "ollama")
        assert "không kết nối được" in ollama_bad["status"]


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def test_new_routes_require_token(tmp_path):
    with _server(tmp_path) as env:
        chat = _create_chat(env)
        chat_id = chat["id"]
        requests = [
            ("GET", f"{env.base}/chats", None),
            ("POST", f"{env.base}/chats", {}),
            ("GET", f"{env.base}/chats/{chat_id}", None),
            ("PUT", f"{env.base}/chats/{chat_id}", {"title": "X"}),
            ("DELETE", f"{env.base}/chats/{chat_id}", None),
            ("POST", f"{env.base}/chats/{chat_id}/messages", {"text": "Xin chào"}),
            ("GET", f"{env.base}/runs", None),
            ("GET", f"{env.base}/runs/20250101-010203-x", None),
            ("GET", f"{env.base}/settings", None),
            ("GET", f"{env.base}/doctor", None),
        ]
        for method, url, body in requests:
            kwargs = {"json": body} if body is not None else {}
            resp = env.client.request(method, url, **kwargs)
            _assert_error(resp, 401, "khong_duoc_phep")
        assert env.client.get("/health").status_code == 200
