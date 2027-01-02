"""Test các route AI: write/check/rewrite/beats/suggest/finalize (SSE + JSON)."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from conftest import write_beat  # noqa: E402
from fakes import FakeLLM  # noqa: E402

from novelharness.checks import CheckResult, Issue, render_report  # noqa: E402
from novelharness.errors import ProviderError  # noqa: E402
from novelharness.finalize import STATE_FILES  # noqa: E402
from novelharness.frontmatter import Doc, read_doc, write_doc  # noqa: E402
from novelharness.library import Library  # noqa: E402
from novelharness.providers import ChatResult  # noqa: E402
from novelharness.retrieval import SearchIndex  # noqa: E402
from novelharness.server.app import create_app  # noqa: E402
from novelharness.story import Story  # noqa: E402

CHAPTER_TEXT = (
    "Lâm Thanh mở ngăn kéo và thấy lá thư. Chìa khóa cũ rơi ra. Cô về phòng trọ."
)
STATE_OK = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư trong ngăn kéo.",
    "su_kien": ["Lâm Thanh phát hiện lá thư không tem"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [
        {"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}
    ],
    "thuc_the_moi": [
        {"type": "item", "ten": "Chìa khóa cũ", "bi_danh": ["chìa khóa"], "mo_ta": "Chìa khóa đồng"},
        {"type": "location", "ten": "Phòng trọ", "bi_danh": [], "mo_ta": "Phòng trọ cũ"},
    ],
    "moc_thoi_gian": ["Đêm mưa, Lâm Thanh về phòng trọ"],
    "bang_chung": ["Lâm Thanh mở ngăn kéo"],
}


class Factory:
    """client_factory giả: trả cùng một FakeLLM và ghi lại label được gọi."""

    def __init__(self, fake):
        self.fake = fake
        self.labels: list[str] = []

    def __call__(self, cfg, label):
        self.labels.append(label)
        return self.fake


class SlowFakeLLM:
    """FakeLLM chậm cho test huỷ SSE (gọi on_delta nhiều lần, ngủ nhẹ)."""

    def __init__(self, *, writer_chunks=(), delay=0.05, check_sleep=0.4,
                 check_reply='{"ket_luan":"ok","loi":[]}'):
        self.writer_chunks = list(writer_chunks)
        self.delay = delay
        self.check_sleep = check_sleep
        self.check_reply = check_reply
        self.calls: list[dict] = []

    def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
        self.calls.append(
            {"role": role, "messages": messages, "max_tokens": max_tokens, "stream": stream}
        )
        if role == "writer":
            for chunk in self.writer_chunks:
                if on_delta is not None:
                    on_delta(chunk)
                time.sleep(self.delay)
            return ChatResult(
                text="".join(self.writer_chunks), finish_reason="stop", usage={"total_tokens": 1}
            )
        if role == "check":
            time.sleep(self.check_sleep)
            return ChatResult(text=self.check_reply, finish_reason="stop", usage={})
        raise AssertionError(f"SlowFakeLLM không có phản hồi cho {role}")


class DeltaThenWaitLLM:
    """Emit đúng một delta cuối rồi giữ chat mở tới khi test cho phép trả về."""

    def __init__(self, text="Bản cuối."):
        self.text = text
        self.proceed = threading.Event()
        self.calls: list[dict] = []

    def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
        self.calls.append(
            {"role": role, "messages": messages, "max_tokens": max_tokens, "stream": stream}
        )
        if on_delta is not None:
            on_delta(self.text)
        self.proceed.wait(timeout=2.0)
        return ChatResult(
            text=self.text, finish_reason="stop", usage={"total_tokens": 1}
        )


@contextmanager
def _server(base_dir, fake=None, factory=None):
    library_root = base_dir / "library"
    library = Library(str(library_root))
    card = library.create_story("Truyện Thử", "Tiền đề")
    token = "test-token"
    app = create_app(
        library=library_root,
        token=token,
        home=base_dir / "home",
        client_factory=factory if factory is not None else (Factory(fake) if fake else None),
    )
    headers = {"X-Novel-Token": token}
    with TestClient(app) as client:
        project = library_root / card.slug
        story = Story(project / "story")
        yield SimpleNamespace(
            app=app,
            client=client,
            library=library,
            library_root=library_root,
            project=project,
            story=story,
            slug=card.slug,
            token=token,
            headers=headers,
            services=app.state.services,
            base=f"/api/stories/{card.slug}",
            factory=getattr(app.state.services, "client_factory", None),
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
    """Mở SSE, đọc tới event đầu tiên (hoặc event chỉ định) rồi đóng ngay."""
    seen = None
    with env.client.stream(
        "POST", url, headers={**env.headers, "Accept": "text/event-stream"}, json=body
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


def _setup_chapter(env, n=1, *, target=2200, draft_text=CHAPTER_TEXT):
    write_beat(
        env.project,
        n,
        "Lá thư",
        "Lâm Thanh",
        [],
        "1. Lâm Thanh mở ngăn kéo.\n2. Cô tìm thấy lá thư.",
        target=target,
    )
    story = Story(env.story.root)
    if draft_text is not None:
        write_doc(
            story.draft(n),
            Doc(
                {
                    "chapter": n,
                    "title": "Lá thư",
                    "pov": "Lâm Thanh",
                    "status": "draft",
                    "words": len(draft_text.split()),
                    "sources": ["bible/style.md", "bible/premise.md"],
                },
                draft_text + "\n",
            ),
        )
    return story


def _story_files(story: Story) -> dict[str, bytes]:
    return {
        path.relative_to(story.root).as_posix(): path.read_bytes()
        for path in sorted(story.root.rglob("*"))
        if path.is_file()
    }


def _has_key(obj, key: str) -> bool:
    if isinstance(obj, dict):
        return key in obj or any(_has_key(v, key) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_key(v, key) for v in obj)
    return False


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------


def test_write_json_lookup_off_writes_draft_no_report(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        fake.queue("writer", "Trời mưa. Lâm Thanh ra bến cảng.\n")
        resp = env.client.post(
            f"{env.base}/chapters/1/write",
            headers=env.headers,
            json={"lookup": "off"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "chapter", "draft_path", "warnings", "usage",
            "finish_reason", "truncated", "sources",
        }
        assert data["chapter"] == 1
        assert data["draft_path"] == "chapters/ch-001.draft.md"
        assert data["finish_reason"] == "stop"
        assert data["truncated"] is False
        assert data["usage"] == {"total_tokens": 1}
        assert isinstance(data["warnings"], list)
        assert isinstance(data["sources"], list) and "bible/style.md" in data["sources"]
        draft_doc = read_doc(story.draft(1))
        assert draft_doc.body.strip() == "Trời mưa. Lâm Thanh ra bến cảng."
        assert draft_doc.meta["status"] == "draft"
        assert draft_doc.meta["sources"] == data["sources"]
        # Không có report, không gọi check.
        assert not story.report(1).exists()
        roles = [c["role"] for c in fake.calls]
        assert roles == ["writer"]
        assert "lookup" not in roles


def test_write_default_lookup_auto_calls_lookup_role(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        fake.queue("lookup", '{"files": []}')
        fake.queue("writer", "Nội dung chương.")
        resp = env.client.post(
            f"{env.base}/chapters/1/write", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        assert [c["role"] for c in fake.calls] == ["lookup", "writer"]


def test_write_target_words_overrides_max_tokens_without_touching_beat(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env, target=1200)
        beat_before = story.beats(1).read_bytes()
        fake.queue("writer", "Bản mặc định.")
        resp = env.client.post(
            f"{env.base}/chapters/1/write",
            headers=env.headers,
            json={"lookup": "off"},
        )
        assert resp.status_code == 200, resp.text
        default_max = fake.calls[-1]["max_tokens"]
        assert default_max == 1200 * 3 + 200

        fake.queue("writer", "Bản ngắn.")
        resp = env.client.post(
            f"{env.base}/chapters/1/write",
            headers=env.headers,
            json={"lookup": "off", "target_words": 500},
        )
        assert resp.status_code == 200, resp.text
        call = fake.calls[-1]
        assert call["max_tokens"] == 500 * 3 + 200
        assert default_max != call["max_tokens"]
        assert "Khoảng 500 từ" in call["messages"][1]["content"]
        assert story.beats(1).read_bytes() == beat_before


def test_write_sse_streams_progress_delta_done_and_writes_draft(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        fake.queue("writer", "Trời mưa lất phất.")
        resp = env.client.post(
            f"{env.base}/chapters/1/write",
            headers={**env.headers, "Accept": "text/event-stream"},
            json={"lookup": "off"},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"
        events = _sse_events(resp.text)
        names = [name for name, _ in events]
        assert names == ["progress", "delta", "done"]
        assert events[0][1] == {"message": "Đang dựng ngữ cảnh..."}
        assert events[1][1] == {"text": "Trời mưa lất phất."}
        done = events[2][1]
        assert done["chapter"] == 1
        assert done["draft_path"] == "chapters/ch-001.draft.md"
        assert read_doc(story.draft(1)).body.strip() == "Trời mưa lất phất."
        assert env.services.locks.lock_for(env.slug).locked() is False


def test_write_cancel_sse_keeps_old_draft_releases_lock_and_retries(tmp_path):
    slow = SlowFakeLLM(writer_chunks=["Phần ", "một ", "phần hai ", "phần ba"], delay=0.15)
    with _server(tmp_path, slow) as env:
        story = _setup_chapter(env, draft_text="Nháp cũ giữ nguyên.")
        old_bytes = story.draft(1).read_bytes()
        url = f"{env.base}/chapters/1/write"

        first = _stream_first_event(env, url, {"lookup": "off"}, wanted="delta")
        assert first == "delta"

        assert _wait_unlocked(env)
        assert story.draft(1).read_bytes() == old_bytes
        assert env.services.locks.lock_for(env.slug).locked() is False

        # Gọi lại được sau khi nhả khoá.
        resp = env.client.post(url, headers=env.headers, json={"lookup": "off"})
        assert resp.status_code == 200, resp.text
        assert read_doc(story.draft(1)).body.strip() == "Phần một phần hai phần ba"


def test_write_cancel_after_final_delta_keeps_old_draft_and_no_backup(tmp_path):
    fake = DeltaThenWaitLLM("Bản cuối không được ghi.")
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env, draft_text="Nháp cũ giữ nguyên.")
        old_bytes = story.draft(1).read_bytes()
        history = env.project / ".harness" / "history"
        history_before = sorted(p.name for p in history.iterdir()) if history.exists() else []

        first = _stream_first_event(
            env, f"{env.base}/chapters/1/write", {"lookup": "off"}, wanted="delta"
        )
        assert first == "delta"
        fake.proceed.set()
        assert _wait_unlocked(env)
        assert story.draft(1).read_bytes() == old_bytes
        history_after = sorted(p.name for p in history.iterdir()) if history.exists() else []
        assert history_after == history_before
        assert not story.report(1).exists()


def test_write_missing_beat_returns_json_error_not_sse(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        resp = env.client.post(
            f"{env.base}/chapters/9/write",
            headers=env.headers,
            json={"lookup": "off"},
        )
        assert resp.status_code in (400, 422), resp.text
        assert resp.headers["content-type"].startswith("application/json")
        assert "event-stream" not in resp.headers["content-type"]
        body = resp.json()
        assert set(body) == {"error"}
        assert body["error"]["code"] in ("loi_harness", "du_lieu_khong_hop_le")
        assert not env.story.draft(9).exists()


@pytest.mark.parametrize("body", [
    {"lookup": "maybe"},
    {"lookup": 123},
    {"target_words": True},
    {"target_words": "500"},
    {"target_words": 1.5},
    {"target_words": 0},
    {"target_words": -5},
])
def test_write_invalid_body_returns_422(tmp_path, body):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/write", headers=env.headers, json=body
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


# ---------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------


def test_check_json_without_reader_returns_conclusion_issues_sources(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        fake.queue(
            "check",
            '{"ket_luan":"can_sua","loi":[{"loai":"mau_thuan","trich_doan":"ngăn kéo",'
            '"van_de":"Mâu thuẫn thử","goi_y":"Sửa lại"}]}',
        )
        resp = env.client.post(
            f"{env.base}/chapters/1/check", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "chapter", "conclusion", "issues", "warnings", "context_sources"
        }
        assert data["chapter"] == 1
        assert data["conclusion"] == "can_sua"
        assert any(
            i["source"] == "model" and i["message"] == "Mâu thuẫn thử"
            for i in data["issues"]
        )
        assert isinstance(data["warnings"], list)
        assert data["context_sources"] == ["bible/style.md", "bible/premise.md"]
        assert story.report(1).exists()
        assert [c["role"] for c in fake.calls] == ["check"]


def test_check_reader_true_calls_reader_role(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        fake.queue(
            "check",
            '{"ket_luan":"ok","loi":[]}',
        )
        fake.queue(
            "reader",
            '{"ket_luan":"can_sua","loi":[{"loai":"kho_hieu","trich_doan":"lá thư",'
            '"van_de":"Khó hiểu thử","goi_y":"Rõ hơn"}]}',
        )
        resp = env.client.post(
            f"{env.base}/chapters/1/check",
            headers=env.headers,
            json={"reader": True},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert any(
            i["source"] == "reader" and i["message"] == "Khó hiểu thử"
            for i in data["issues"]
        )
        assert [c["role"] for c in fake.calls] == ["check", "reader"]


def test_check_provider_error_still_200_with_warning(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        fake.queue("check", ProviderError("hỏng kết nối"))
        resp = env.client.post(
            f"{env.base}/chapters/1/check", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert any(
            "Bỏ qua kiểm tra bằng model" in w and "hỏng kết nối" in w
            for w in data["warnings"]
        )
        assert story.report(1).exists()


@pytest.mark.parametrize("existing_report", [False, True])
def test_check_cancel_sse_does_not_write_or_overwrite_report(tmp_path, existing_report):
    slow = SlowFakeLLM(check_sleep=0.4)
    with _server(tmp_path, slow) as env:
        story = _setup_chapter(env)
        if existing_report:
            story.report(1).write_text("báo cáo cũ\n", encoding="utf-8")
        before = story.report(1).read_bytes() if existing_report else None

        first = _stream_first_event(
            env, f"{env.base}/chapters/1/check", {}, wanted="progress"
        )
        assert first == "progress"
        assert _wait_unlocked(env)
        if existing_report:
            assert story.report(1).read_bytes() == before
        else:
            assert not story.report(1).exists()
        assert env.services.locks.lock_for(env.slug).locked() is False


@pytest.mark.parametrize("body", [{"reader": "yes"}, {"reader": 1}, {"reader": 0}])
def test_check_invalid_reader_returns_422(tmp_path, body):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/check", headers=env.headers, json=body
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


# ---------------------------------------------------------------------------
# Rewrite
# ---------------------------------------------------------------------------


def _write_error_report(story: Story, chapter: int = 1) -> None:
    report = CheckResult(
        chapter,
        "can_sua",
        [Issue("model", "mau_thuan", "ngăn kéo", "Sai canon", "Sửa lại")],
        [],
    )
    story.report(chapter).write_text(
        render_report(report, ["bible/style.md"]), encoding="utf-8"
    )


def test_rewrite_mode_errors_with_report_changes_draft_and_backs_up(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        _write_error_report(story)
        fake.queue("writer", "Bản viết lại theo lỗi.")
        resp = env.client.post(
            f"{env.base}/chapters/1/rewrite", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "rewritten", "chapter", "draft_path", "warnings", "usage",
            "finish_reason", "truncated", "sources",
        }
        assert data["rewritten"] is True
        assert data["chapter"] == 1
        assert data["draft_path"] == "chapters/ch-001.draft.md"
        assert read_doc(story.draft(1)).body.strip() == "Bản viết lại theo lỗi."
        history = env.project / ".harness" / "history"
        assert history.is_dir()
        backups = [p for p in history.iterdir() if p.name.endswith("-ch-001.draft.md")]
        assert backups
        assert [c["role"] for c in fake.calls] == ["writer"]


def test_rewrite_mode_errors_without_issues_returns_not_rewritten(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        story.report(1).write_text(
            render_report(CheckResult(1, "ok", [], []), ["bible/style.md"]),
            encoding="utf-8",
        )
        resp = env.client.post(
            f"{env.base}/chapters/1/rewrite", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "rewritten": False,
            "warnings": [
                "Không có lỗi cần viết lại. Dùng mode 'force' nếu muốn viết lại cưỡng bức."
            ],
        }
        assert fake.calls == []


def test_rewrite_mode_force_without_report_rewrites(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        # target_words = 5 => draft 5 từ không bị lỗi độ dài; check trả ok => issues rỗng.
        story = _setup_chapter(env, target=5, draft_text="Lâm Thanh ra bến cảng.")
        assert not story.report(1).exists()
        fake.queue("check", '{"ket_luan":"ok","loi":[]}')
        fake.queue("writer", "Bản cưỡng bức.")
        resp = env.client.post(
            f"{env.base}/chapters/1/rewrite",
            headers=env.headers,
            json={"mode": "force"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["rewritten"] is True
        assert read_doc(story.draft(1)).body.strip() == "Bản cưỡng bức."
        assert [c["role"] for c in fake.calls] == ["check", "writer"]


@pytest.mark.parametrize("body", [{"mode": "bad"}, {"mode": 1}])
def test_rewrite_invalid_mode_returns_422(tmp_path, body):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/rewrite", headers=env.headers, json=body
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


def test_rewrite_sse_streams_delta_and_done(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        _write_error_report(story)
        fake.queue("writer", "Bản SSE mới.")
        resp = env.client.post(
            f"{env.base}/chapters/1/rewrite",
            headers={**env.headers, "Accept": "text/event-stream"},
            json={"mode": "errors"},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(resp.text)
        assert [e for e, _ in events] == ["delta", "done"]
        assert events[0][1] == {"text": "Bản SSE mới."}
        assert events[1][1]["rewritten"] is True
        assert events[1][1]["chapter"] == 1
        assert read_doc(story.draft(1)).body.strip() == "Bản SSE mới."


def test_rewrite_cancel_after_final_delta_keeps_old_draft_and_no_backup(tmp_path):
    fake = DeltaThenWaitLLM("Bản viết lại không được ghi.")
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env, draft_text="Nháp cũ giữ nguyên.")
        _write_error_report(story)
        old_draft = story.draft(1).read_bytes()
        old_report = story.report(1).read_bytes()
        history = env.project / ".harness" / "history"
        history_before = sorted(p.name for p in history.iterdir()) if history.exists() else []

        first = _stream_first_event(
            env, f"{env.base}/chapters/1/rewrite", {"mode": "errors"}, wanted="delta"
        )
        assert first == "delta"
        fake.proceed.set()
        assert _wait_unlocked(env)
        assert story.draft(1).read_bytes() == old_draft
        assert story.report(1).read_bytes() == old_report
        history_after = sorted(p.name for p in history.iterdir()) if history.exists() else []
        assert history_after == history_before


# ---------------------------------------------------------------------------
# Beats suggest + AI suggest
# ---------------------------------------------------------------------------


def test_beats_suggest_sse_and_json_return_text_without_creating_file(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = Story(env.story.root)
        url = f"{env.base}/outline/chapters/5/beats/suggest"
        raw = "1. Beat một.\n2. Beat hai."
        fake.queue("writer", raw)
        resp = env.client.post(
            url,
            headers={**env.headers, "Accept": "text/event-stream"},
            json={"arc": 1},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(resp.text)
        assert [e for e, _ in events] == ["delta", "done"]
        assert events[0][1] == {"text": raw}
        assert events[1][1] == {"chapter": 5, "text": raw, "arc": 1}
        assert not story.beats(5).exists()

        fake.queue("writer", raw)
        resp = env.client.post(url, headers=env.headers, json={"arc": 1})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"chapter": 5, "text": raw, "arc": 1}
        assert not story.beats(5).exists()
        assert [c["role"] for c in fake.calls] == ["writer", "writer"]


@pytest.mark.parametrize("body", [{"arc": 0}, {"arc": -1}, {"arc": "1"}, {"arc": True}, {"arc": 1.5}])
def test_beats_suggest_invalid_arc_returns_422(tmp_path, body):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        resp = env.client.post(
            f"{env.base}/outline/chapters/5/beats/suggest",
            headers=env.headers,
            json=body,
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


def test_ai_suggest_returns_draft_without_writing_files(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = Story(env.story.root)
        before = _story_files(story)
        fake.queue(
            "chat",
            json.dumps(
                {
                    "name": "Mai",
                    "aliases": ["M"],
                    "status": "draft",
                    "description": "Bạn mới",
                    "tinh_cach": "",
                    "dac_diem": [],
                    "body": "Mai xuất hiện.",
                },
                ensure_ascii=False,
            ),
        )
        resp = env.client.post(
            f"{env.base}/ai/suggest",
            headers=env.headers,
            json={"kind": "character", "instruction": "Tạo nhân vật", "chapter": 2},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"kind", "draft", "warnings"}
        assert data["kind"] == "character"
        assert data["draft"]["name"] == "Mai"
        assert data["draft"]["status"] == "draft"
        assert data["warnings"] == []
        assert _story_files(story) == before
        assert env.factory.labels == ["suggest-character"]
        assert [c["role"] for c in fake.calls] == ["chat"]


@pytest.mark.parametrize("payload", [
    {},
    {"kind": 123},
    {"kind": "unknown"},
])
def test_ai_suggest_invalid_kind_returns_422(tmp_path, payload):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        resp = env.client.post(
            f"{env.base}/ai/suggest", headers=env.headers, json=payload
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


@pytest.mark.parametrize("kind", ["../../../../escaped", "a:b", "x" * 300])
def test_ai_suggest_invalid_kind_has_no_runlog_side_effects(tmp_path, kind):
    with _server(tmp_path) as env:
        resp = env.client.post(
            f"{env.base}/ai/suggest",
            headers=env.headers,
            json={"kind": kind},
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        runs = env.project / ".harness" / "runs"
        assert not runs.exists() or not any(runs.iterdir())
        assert not (env.project / "escaped").exists()
        assert not (tmp_path / "escaped").exists()


# ---------------------------------------------------------------------------
# Finalize
# ---------------------------------------------------------------------------


def _queue_preview(fake):
    fake.queue("summary", "Tóm tắt chương 1.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))


def test_finalize_preview_json_and_sse_payload_no_new_text_no_story_writes(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        before = _story_files(story)
        _queue_preview(fake)
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "chapter", "summary", "events", "new_threads", "close_threads",
            "milestones", "patches", "warnings", "state_only", "skip_state",
        }
        assert data["chapter"] == 1
        assert data["summary"] == STATE_OK["tom_tat"]
        assert data["events"] == STATE_OK["su_kien"]
        assert data["new_threads"] == ["Ai gửi lá thư?"]
        assert data["close_threads"] == []
        assert data["milestones"] == STATE_OK["moc_thoi_gian"]
        assert data["state_only"] is False and data["skip_state"] is False
        assert data["patches"]
        for patch in data["patches"]:
            assert set(patch) == {
                "patch_id", "group", "path", "description",
                "diff", "evidence", "warnings",
            }
            assert isinstance(patch["patch_id"], str) and patch["patch_id"]
            assert isinstance(patch["diff"], str) and patch["diff"]
            assert patch["evidence"] == STATE_OK["bang_chung"]
            assert patch["warnings"] == data["warnings"]
        assert not _has_key(data, "new_text")
        assert _story_files(story) == before

        # SSE mode trả cùng payload trong event done.
        _queue_preview(fake)
        resp_sse = env.client.post(
            f"{env.base}/chapters/1/finalize/preview",
            headers={**env.headers, "Accept": "text/event-stream"},
            json={},
        )
        assert resp_sse.status_code == 200
        assert resp_sse.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(resp_sse.text)
        assert [e for e, _ in events] == ["done"]
        done = events[0][1]
        assert set(done) == set(data)
        assert done["patches"]
        assert not _has_key(done, "new_text")
        assert _story_files(story) == before
        assert fake.calls[-1]["role"] == "state"


def test_finalize_preview_skip_state_does_not_create_client_and_commit_matches(tmp_path):
    fake = FakeLLM()
    factory = Factory(fake)
    with _server(tmp_path, factory=factory) as env:
        story = _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/preview",
            headers=env.headers,
            json={"skip_state": True},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["skip_state"] is True and data["state_only"] is False
        assert data["patches"] == []
        assert factory.labels == []
        assert fake.calls == []

        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"skip_state": True},
        )
        assert resp.status_code == 200, resp.text
        result = resp.json()
        assert result["chapter"] == 1
        assert result["chapter_path"] == "chapters/ch-001.md"
        assert result["applied"] == [] and result["rejected"] == []
        assert result["pending"] == {"1": list(STATE_FILES)}
        assert story.chapter(1).exists() and not story.draft(1).exists()


def test_finalize_preview_invalid_skip_state_returns_422(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/preview",
            headers=env.headers,
            json={"skip_state": "yes"},
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert fake.calls == []


def test_finalize_commit_subset_applies_selected_and_leaves_rest_pending(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        _queue_preview(fake)
        preview_resp = env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        )
        assert preview_resp.status_code == 200, preview_resp.text
        preview = preview_resp.json()
        patch_ids = [p["patch_id"] for p in preview["patches"]]
        assert "tom_tat:0" in patch_ids and len(patch_ids) >= 2
        threads_before = story.resolve("state/threads.md").read_bytes()

        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"accept_patch_ids": ["tom_tat:0"]},
        )
        assert resp.status_code == 200, resp.text
        result = resp.json()
        assert set(result) == {
            "chapter", "chapter_path", "applied", "rejected", "warnings", "pending"
        }
        assert result["chapter"] == 1
        assert result["chapter_path"] == "chapters/ch-001.md"
        assert result["applied"] == ["state/summary.md"]
        assert "state/threads.md" in result["rejected"]
        assert result["pending"] == {"1": result["rejected"]}
        assert result["warnings"] == preview["warnings"]
        assert "### Chương 1" in story.resolve("state/summary.md").read_text("utf-8")
        assert story.resolve("state/threads.md").read_bytes() == threads_before
        assert story.chapter(1).exists() and not story.draft(1).exists()


def test_finalize_commit_missing_preview_returns_409(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit", headers=env.headers, json={}
        )
        err = _assert_error(resp, 409, "xung_dot")
        assert "Chưa có bản xem trước finalize cho chương 1" in err["detail"]


def test_finalize_commit_skip_state_mismatch_returns_422(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        _queue_preview(fake)
        assert env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        ).status_code == 200
        before = _story_files(story)
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"skip_state": True},
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert _story_files(story) == before
        assert story.draft(1).exists() and not story.chapter(1).exists()


def test_finalize_commit_after_draft_edit_returns_409(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        _queue_preview(fake)
        assert env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        ).status_code == 200
        draft_path = story.draft(1)
        draft_path.write_text(draft_path.read_text("utf-8") + "Sửa nháp sau preview.\n", "utf-8")
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit", headers=env.headers, json={}
        )
        _assert_error(resp, 409, "xung_dot")
        assert story.draft(1).exists() and not story.chapter(1).exists()


def test_finalize_state_only_flow_and_mismatch_commit(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        story = _setup_chapter(env)
        write_doc(
            story.resolve("state/character-states.md"),
            Doc(
                {},
                "# Trạng thái nhân vật\n\n### Lâm Thanh\n- Vị trí: Bến Cảng\n"
                "- Tình trạng: tỉnh\n- Đang giữ: bút\n- Quan hệ: —\n"
                "- Mục tiêu: tìm thư\n- Thông tin đã biết: —\n"
                "- Cập nhật đến chương: 0\n",
            ),
        )
        _queue_preview(fake)
        preview_resp = env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        )
        assert preview_resp.status_code == 200, preview_resp.text
        first_commit = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"accept_patch_ids": ["tom_tat:0", "threads:0"]},
        )
        assert first_commit.status_code == 200, first_commit.text
        pending_paths = list(first_commit.json()["rejected"])
        assert pending_paths

        # Tạo lại draft sentinel để chứng minh state-only không đụng chương/nháp.
        write_doc(story.draft(1), Doc({"chapter": 1, "status": "draft"}, "Nháp giữ nguyên.\n"))
        chapter_before = story.chapter(1).read_bytes()
        beat_before = story.beats(1).read_bytes()
        draft_before = story.draft(1).read_bytes()

        state_resp = env.client.post(
            f"{env.base}/chapters/1/finalize/state-only", headers=env.headers
        )
        assert state_resp.status_code == 200, state_resp.text
        state_preview = state_resp.json()
        assert state_preview["state_only"] is True
        assert state_preview["skip_state"] is False
        assert set(p["path"] for p in state_preview["patches"]) == set(pending_paths)
        assert not _has_key(state_preview, "new_text")
        assert story.chapter(1).read_bytes() == chapter_before
        assert story.draft(1).read_bytes() == draft_before

        # Commit thường sau state-only → 422 do state_only lệch record.
        mismatch = env.client.post(
            f"{env.base}/chapters/1/finalize/commit", headers=env.headers, json={}
        )
        _assert_error(mismatch, 422, "du_lieu_khong_hop_le")

        # Commit state-only áp toàn bộ patch state, giữ nguyên chương/nháp/beat.
        commit_resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"state_only": True},
        )
        assert commit_resp.status_code == 200, commit_resp.text
        result = commit_resp.json()
        assert set(result["applied"]) == set(pending_paths)
        assert result["rejected"] == []
        assert result["pending"] == {}
        assert story.chapter(1).read_bytes() == chapter_before
        assert story.beats(1).read_bytes() == beat_before
        assert story.draft(1).read_bytes() == draft_before
        assert "Vị trí: Phòng trọ" in story.resolve("state/character-states.md").read_text("utf-8")


def test_finalize_commit_invalid_accept_ids_returns_422(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        _queue_preview(fake)
        assert env.client.post(
            f"{env.base}/chapters/1/finalize/preview", headers=env.headers, json={}
        ).status_code == 200
        resp = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"accept_patch_ids": "tom_tat:0"},
        )
        _assert_error(resp, 422, "du_lieu_khong_hop_le")
        resp2 = env.client.post(
            f"{env.base}/chapters/1/finalize/commit",
            headers=env.headers,
            json={"accept_patch_ids": ["khong_ton_tai"]},
        )
        _assert_error(resp2, 422, "du_lieu_khong_hop_le")
        assert env.story.draft(1).exists()


# ---------------------------------------------------------------------------
# Khoá + token
# ---------------------------------------------------------------------------


def test_lock_held_by_other_thread_returns_409_for_ai_and_commit(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        lock = env.services.locks.lock_for(env.slug)
        assert lock.acquire()
        try:
            resp = env.client.post(
                f"{env.base}/chapters/1/write",
                headers=env.headers,
                json={"lookup": "off"},
            )
            err = _assert_error(resp, 409, "xung_dot")
            assert "tác vụ AI khác" in err["detail"]

            resp_commit = env.client.post(
                f"{env.base}/chapters/1/finalize/commit",
                headers=env.headers,
                json={},
            )
            _assert_error(resp_commit, 409, "xung_dot")
            assert lock.locked() is True
            assert fake.calls == []
        finally:
            lock.release()
        assert _wait_unlocked(env)


def test_missing_token_returns_401(tmp_path):
    fake = FakeLLM()
    with _server(tmp_path, fake) as env:
        _setup_chapter(env)
        resp = env.client.post(
            f"{env.base}/chapters/1/write", json={"lookup": "off"}
        )
        _assert_error(resp, 401, "khong_duoc_phep")
        resp_commit = env.client.post(
            f"{env.base}/chapters/1/finalize/commit", json={}
        )
        _assert_error(resp_commit, 401, "khong_duoc_phep")


# ---------------------------------------------------------------------------
# SearchIndex đa luồng
# ---------------------------------------------------------------------------


def test_search_index_concurrent_ensure_search_rebuild(tmp_path):
    with _server(tmp_path) as env:
        story = _setup_chapter(env)
        idx = SearchIndex(env.project / ".harness" / "search.sqlite")
        idx.rebuild(story)
        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def searcher():
            barrier.wait()
            try:
                for _ in range(120):
                    hits = idx.search("Lâm Thanh", scope="all", limit=3)
                    assert hits
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def ensurer():
            barrier.wait()
            try:
                for _ in range(80):
                    idx.ensure(story)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def rebuilder():
            barrier.wait()
            try:
                for _ in range(25):
                    idx.rebuild(story)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [
            threading.Thread(target=searcher),
            threading.Thread(target=searcher),
            threading.Thread(target=ensurer),
            threading.Thread(target=rebuilder),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        try:
            assert all(not thread.is_alive() for thread in threads)
            assert errors == []
            assert idx.search("Lâm Thanh", scope="all", limit=3)
        finally:
            idx.close()
