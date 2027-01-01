"""Test SSE helper: StreamContext, format_sse, error_payload, model_response, huỷ stream."""

from __future__ import annotations

import json
import threading
import time

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from conftest import setup_basic_story  # noqa: E402

from novelharness.checks import run_check  # noqa: E402
from novelharness.errors import (  # noqa: E402
    ConflictError,
    HarnessError,
    NotFoundError,
    ProviderError,
)
from novelharness.frontmatter import Doc, write_doc  # noqa: E402
from novelharness.server.deps import error_body, http_error  # noqa: E402
from novelharness.server.sse import (  # noqa: E402
    StreamCancelled,
    StreamContext,
    error_payload,
    format_sse,
    model_response,
)


def _make_app(lock: threading.Lock, work) -> FastAPI:
    """App nhỏ dùng model_response + cùng cách map lỗi như app thật."""
    app = FastAPI()

    @app.exception_handler(HarnessError)
    async def handle_harness_error(request: Request, exc: HarnessError) -> JSONResponse:
        status, body = http_error(exc)
        return JSONResponse(status_code=status, content=body)

    @app.exception_handler(Exception)
    async def handle_unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content=error_body(
                "loi_noi_bo",
                "Lỗi nội bộ server. Xem log server để biết chi tiết.",
                None,
            ),
        )

    @app.get("/work")
    async def work_route(request: Request):
        return await model_response(request, lock=lock, work=work)

    return app


def _parse_sse(text: str) -> list[tuple[str, object]]:
    events: list[tuple[str, object]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        event = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data_lines.append(line[len("data: "):])
        events.append((event, json.loads("\n".join(data_lines))))
    return events


def _raiser(exc: BaseException):
    def _cb():
        raise exc

    return _cb


# ---------------------------------------------------------------------------
# StreamContext / format_sse / error_payload
# ---------------------------------------------------------------------------


def test_stream_context_progress_delta_and_cancel():
    events: list[tuple[str, dict]] = []
    ctx = StreamContext(lambda ev, data: events.append((ev, data)))
    assert ctx.cancelled is False
    ctx.progress("Đang dựng ngữ cảnh...")
    ctx.delta("Xin ")
    ctx.delta("chào")
    assert events == [
        ("progress", {"message": "Đang dựng ngữ cảnh..."}),
        ("delta", {"text": "Xin "}),
        ("delta", {"text": "chào"}),
    ]
    ctx.check_cancel()  # chưa huỷ thì không raise

    ctx.cancel()
    assert ctx.cancelled is True
    with pytest.raises(StreamCancelled):
        ctx.check_cancel()
    with pytest.raises(StreamCancelled):
        ctx.delta("sau khi huỷ")
    ctx.cancel()  # idempotent
    assert len(events) == 3


def test_stream_context_delta_without_emit_still_checks_cancel():
    ctx = StreamContext(None)
    ctx.progress("ok")
    ctx.delta("ok")
    ctx.cancel()
    with pytest.raises(StreamCancelled):
        ctx.delta("x")


def test_format_sse_exact_unicode_and_nested():
    data = {"text": "Xin chào 🌙", "nested": {"a": [1, None, True]}}
    out = format_sse("delta", data)
    assert out == (
        'event: delta\ndata: {"text": "Xin chào 🌙", "nested": {"a": [1, null, true]}}\n\n'
    )
    assert out == f"event: delta\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def test_error_payload_maps_harness_and_generic():
    assert error_payload(ProviderError("hỏng kết nối")) == (502, http_error(ProviderError("hỏng kết nối"))[1])
    status, body = error_payload(ProviderError("hỏng kết nối"))
    assert status == 502
    assert body["error"]["code"] == "provider_loi"

    status, body = error_payload(NotFoundError("không có"))
    assert status == 404 and body["error"]["code"] == "khong_tim_thay"

    status, body = error_payload(ConflictError("trùng"))
    assert status == 409 and body["error"]["code"] == "xung_dot"

    secret = "mật-khẩu-nội-bộ-123"
    status, body = error_payload(RuntimeError(secret))
    assert status == 500
    assert body == {
        "error": {
            "code": "loi_noi_bo",
            "message": "Lỗi nội bộ server. Xem log server để biết chi tiết.",
            "detail": None,
        }
    }
    assert secret not in json.dumps(body, ensure_ascii=False)


# ---------------------------------------------------------------------------
# model_response: JSON mode
# ---------------------------------------------------------------------------


def test_model_response_json_mode_returns_json_and_releases_lock():
    lock = threading.Lock()
    calls: list[str] = []

    def work(ctx: StreamContext) -> dict:
        calls.append("work")
        ctx.progress("Đang chạy...")
        ctx.delta("xin chào")
        return {"ok": True, "message": "Xin chào"}

    with TestClient(_make_app(lock, work)) as client:
        resp = client.get("/work")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert "event-stream" not in resp.headers["content-type"]
    assert resp.json() == {"ok": True, "message": "Xin chào"}
    assert calls == ["work"]
    assert lock.locked() is False


def test_model_response_json_mode_propagates_provider_error_and_releases_lock():
    lock = threading.Lock()
    calls: list[str] = []

    def work(ctx: StreamContext) -> dict:
        calls.append("work")
        raise ProviderError("provider hỏng")

    with TestClient(_make_app(lock, work), raise_server_exceptions=False) as client:
        resp = client.get("/work")

    assert resp.status_code == 502
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert body["error"]["code"] == "provider_loi"
    assert calls == ["work"]
    assert lock.locked() is False


def test_model_response_json_mode_generic_error_hides_internal_message():
    lock = threading.Lock()
    secret = "bí-mật-nội-bộ-xyz"

    def work(ctx: StreamContext) -> dict:
        raise ValueError(secret)

    with TestClient(_make_app(lock, work), raise_server_exceptions=False) as client:
        resp = client.get("/work")

    assert resp.status_code == 500
    body = resp.json()
    assert body == {
        "error": {
            "code": "loi_noi_bo",
            "message": "Lỗi nội bộ server. Xem log server để biết chi tiết.",
            "detail": None,
        }
    }
    assert secret not in resp.text
    assert lock.locked() is False


# ---------------------------------------------------------------------------
# model_response: SSE mode
# ---------------------------------------------------------------------------


def test_model_response_sse_streams_progress_deltas_done_in_order():
    lock = threading.Lock()
    calls: list[str] = []

    def work(ctx: StreamContext) -> dict:
        calls.append("work")
        ctx.progress("Đang dựng ngữ cảnh...")
        ctx.delta("Xin ")
        ctx.delta("chào")
        return {"chapter": 2, "ok": True}

    with TestClient(_make_app(lock, work)) as client:
        resp = client.get("/work", headers={"Accept": "text/event-stream"})

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    events = _parse_sse(resp.text)
    assert [ev for ev, _ in events] == ["progress", "delta", "delta", "done"]
    assert events[0][1] == {"message": "Đang dựng ngữ cảnh..."}
    assert events[1][1] == {"text": "Xin "}
    assert events[2][1] == {"text": "chào"}
    assert events[3][1] == {"chapter": 2, "ok": True}
    # Raw đúng format SSE, unicode không bị escape.
    assert 'event: delta\ndata: {"text": "Xin "}\n\n' in resp.text
    assert "chào" in resp.text
    assert calls == ["work"]
    assert lock.locked() is False


def test_model_response_sse_provider_error_emits_error_event():
    lock = threading.Lock()
    exc = ProviderError("provider hỏng")

    def work(ctx: StreamContext) -> dict:
        ctx.delta("phần đầu")
        raise exc

    with TestClient(_make_app(lock, work)) as client:
        resp = client.get("/work", headers={"Accept": "text/event-stream"})

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(resp.text)
    assert [ev for ev, _ in events] == ["delta", "error"]
    assert events[0][1] == {"text": "phần đầu"}
    status, payload = error_payload(exc)
    assert status == 502
    assert payload["error"]["code"] == "provider_loi"
    assert payload["error"]["message"] == "Nhà cung cấp model gặp lỗi."
    assert events[1][1] == payload
    assert lock.locked() is False


def test_model_response_sse_generic_error_hides_internal_message():
    lock = threading.Lock()
    secret = "bí-mật-nội-bộ-sse-999"

    def work(ctx: StreamContext) -> dict:
        raise ValueError(secret)

    with TestClient(_make_app(lock, work)) as client:
        resp = client.get("/work", headers={"Accept": "text/event-stream"})

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(resp.text)
    assert events == [
        (
            "error",
            {
                "error": {
                    "code": "loi_noi_bo",
                    "message": "Lỗi nội bộ server. Xem log server để biết chi tiết.",
                    "detail": None,
                }
            },
        )
    ]
    assert secret not in resp.text
    assert "ValueError" not in resp.text
    assert lock.locked() is False


def test_model_response_sse_self_cancel_is_silent_and_releases_lock():
    lock = threading.Lock()

    def work(ctx: StreamContext) -> dict:
        ctx.delta("xong")
        ctx.cancel()
        ctx.check_cancel()
        return {"ok": True}  # không bao giờ tới

    with TestClient(_make_app(lock, work)) as client:
        resp = client.get("/work", headers={"Accept": "text/event-stream"})

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert events == [("delta", {"text": "xong"})]
    assert lock.locked() is False


# ---------------------------------------------------------------------------
# Khoá đang giữ → 409 JSON (kể cả khi xin SSE)
# ---------------------------------------------------------------------------


def test_model_response_lock_held_returns_409_json_for_json_and_sse():
    lock = threading.Lock()
    assert lock.acquire()
    calls: list[str] = []

    def work(ctx: StreamContext) -> dict:
        calls.append("work")
        return {"ok": True}

    expected = {
        "error": {
            "code": "xung_dot",
            "message": "Dữ liệu bị xung đột.",
            "detail": "Truyện đang có tác vụ AI khác chạy. Hãy đợi hoặc huỷ tác vụ đó.",
        }
    }
    try:
        with TestClient(_make_app(lock, work)) as client:
            for headers in ({}, {"Accept": "text/event-stream"}):
                resp = client.get("/work", headers=headers)
                assert resp.status_code == 409
                assert resp.headers["content-type"].startswith("application/json")
                assert resp.json() == expected
                assert "event-stream" not in resp.headers["content-type"]
        assert calls == []
        # Không được nhả khoá của người đang giữ.
        assert lock.locked() is True
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# Huỷ stream: đóng kết nối → không ghi marker, nhả khoá
# ---------------------------------------------------------------------------


def test_sse_disconnect_cancels_work_without_writing_and_releases_lock(tmp_path):
    lock = threading.Lock()
    marker = tmp_path / "marker.txt"

    def work(ctx: StreamContext) -> dict:
        # ~0.4s nếu không bị huỷ; bị huỷ thì ctx.delta raise StreamCancelled ngay.
        for _ in range(80):
            ctx.delta("x")
            time.sleep(0.005)
        ctx.check_cancel()
        marker.write_text("đã ghi", encoding="utf-8")
        return {"ok": True}

    with TestClient(_make_app(lock, work)) as client:
        with client.stream(
            "GET", "/work", headers={"Accept": "text/event-stream"}
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            first = next(
                line for line in resp.iter_lines() if line.startswith("event:")
            )
            assert first == "event: delta"
        # Đã đóng kết nối giữa chừng.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and lock.locked():
            time.sleep(0.01)
        assert lock.locked() is False
        assert not marker.exists()
        # Gọi lại được ngay sau khi nhả khoá.
        resp2 = client.get("/work")
        assert resp2.status_code == 200
        # Lần gọi đầy đủ (không ngắt) mới ghi marker.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.01)
        assert marker.exists()
        assert lock.locked() is False


# ---------------------------------------------------------------------------
# checks.run_check: cancel_check trước khi ghi report
# ---------------------------------------------------------------------------


def test_run_check_default_and_successful_cancel_check_writes_report(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh mở ngăn kéo.\n"))
    result = run_check(story, cfg, 2)
    assert result.report_path == story.report(2)
    assert story.report(2).exists()

    # cancel_check không raise (mặc định None) vẫn ghi report như cũ.
    report_before = story.report(2).read_bytes()
    result2 = run_check(story, cfg, 2, cancel_check=lambda: None)
    assert result2.report_path == story.report(2)
    assert story.report(2).exists()
    assert story.report(2).read_bytes() != b""
    assert report_before != b""


def test_run_check_cancel_check_raise_keeps_existing_report(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh mở ngăn kéo.\n"))
    run_check(story, cfg, 2)
    before = story.report(2).read_bytes()

    with pytest.raises(StreamCancelled):
        run_check(story, cfg, 2, cancel_check=_raiser(StreamCancelled("huỷ stream")))

    assert story.report(2).read_bytes() == before


def test_run_check_cancel_check_raise_does_not_create_report(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh mở ngăn kéo.\n"))
    with pytest.raises(RuntimeError, match="huỷ stream"):
        run_check(story, cfg, 2, cancel_check=_raiser(RuntimeError("huỷ stream")))
    assert not story.report(2).exists()
