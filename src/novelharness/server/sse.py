"""Helper SSE cho các endpoint gọi model: StreamContext, format, khoá + worker + huỷ."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Callable

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..errors import ConflictError, HarnessError
from .deps import error_body, http_error


class StreamCancelled(Exception):
    """Tín hiệu huỷ stream (client đóng kết nối giữa chừng)."""


class StreamContext:
    """Ngữ cảnh một tác vụ AI: nhận tín hiệu huỷ và phát event SSE (nếu có)."""

    def __init__(self, emit: Callable[[str, dict], None] | None = None) -> None:
        self._emit = emit
        self._cancel = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def check_cancel(self) -> None:
        if self._cancel.is_set():
            raise StreamCancelled("Stream đã bị huỷ.")

    def progress(self, message: str) -> None:
        if self._emit is not None:
            self._emit("progress", {"message": message})

    def delta(self, text: str) -> None:
        self.check_cancel()
        if self._emit is not None:
            self._emit("delta", {"text": text})


def format_sse(event: str, data: object) -> str:
    """Định dạng một event SSE (unicode giữ nguyên, không escape ASCII)."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def error_payload(exc: Exception) -> tuple[int, dict]:
    """Dịch exception thành (HTTP status, error body) chuẩn của server.

    Lỗi harness dùng chung bảng map với app; lỗi lạ chỉ trả 500 generic,
    không lộ message nội bộ.
    """
    if isinstance(exc, HarnessError):
        return http_error(exc)
    return (
        500,
        error_body(
            "loi_noi_bo",
            "Lỗi nội bộ server. Xem log server để biết chi tiết.",
            None,
        ),
    )


class _SSEStreamingResponse(StreamingResponse):
    """StreamingResponse luôn báo huỷ ctx khi stream dừng (kể cả bị ngắt giữa chừng)."""

    def __init__(self, content, *, ctx: StreamContext, **kwargs) -> None:
        super().__init__(content, **kwargs)
        self._ctx = ctx

    async def stream_response(self, send) -> None:
        try:
            await super().stream_response(send)
        finally:
            self._ctx.cancel()


async def model_response(
    request: Request,
    *,
    lock: threading.Lock,
    work: Callable[[StreamContext], dict],
) -> Response:
    """Chạy ``work`` dưới khoá truyện, trả JSON hoặc SSE tuỳ header Accept."""
    sse = "text/event-stream" in request.headers.get("accept", "").lower()
    if not lock.acquire(blocking=False):
        raise ConflictError(
            "Truyện đang có tác vụ AI khác chạy. Hãy đợi hoặc huỷ tác vụ đó."
        )

    if not sse:
        def _run_json() -> dict:
            ctx = StreamContext(None)
            try:
                return work(ctx)
            finally:
                lock.release()

        result = await run_in_threadpool(_run_json)
        return JSONResponse(content=jsonable_encoder(result))

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()

    def _put(event: str, data: object) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, (event, data))
        except RuntimeError:
            # Event loop đã đóng (client ngắt / server tắt): bỏ qua event.
            pass

    ctx = StreamContext(lambda event, data: _put(event, data))

    def _worker() -> None:
        try:
            result = work(ctx)
            if not ctx.cancelled:
                ctx.check_cancel()
                _put("done", result)
        except StreamCancelled:
            pass
        except Exception as exc:
            _, payload = error_payload(exc)
            _put("error", payload)
        finally:
            lock.release()
            _put("__end__", None)

    thread = threading.Thread(target=_worker, daemon=True)
    try:
        thread.start()
    except BaseException:
        lock.release()
        raise

    async def gen():
        try:
            while True:
                event, data = await queue.get()
                if event == "__end__":
                    break
                yield format_sse(event, data)
        finally:
            ctx.cancel()

    return _SSEStreamingResponse(
        gen(),
        ctx=ctx,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
