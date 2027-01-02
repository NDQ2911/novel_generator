"""Nhà máy tạo ứng dụng FastAPI cục bộ cho novelharness."""

from __future__ import annotations

import re
import secrets
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from .. import __version__
from ..config import Config
from ..errors import HarnessError, ValidationError
from ..library import Library
from .deps import LockManager, SearchCache, ServerState, error_body, http_error
from .routes_ai import router as ai_router
from .routes_chat import router as chat_router
from .routes_core import router as core_router
from .routes_data import router as data_router
from .routes_story import router as story_router
from .runtime import app_home

# Path chứa mã hoá nguy hiểm (%2f '/', %5c '\', %2e '.') — không route hợp lệ nào cần.
_DANGEROUS_ENCODED_PATH_RE = re.compile(rb"%(?:2f|5c|2e)", re.IGNORECASE)


class _EncodedPathGuardMiddleware:
    """Từ chối path có mã hoá traversal (%2f/%5c/%2e) bằng 422 JSON trước khi routing.

    Starlette không khớp route khi path param chứa dấu '/' mã hoá (sẽ thành 404),
    nên chặn sớm để mọi mưu toan path traversal nhận 422 nhất quán.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raw_path = scope.get("raw_path") or b""
            if _DANGEROUS_ENCODED_PATH_RE.search(raw_path):
                status, body = http_error(
                    ValidationError("Đường dẫn chứa ký tự mã hoá không được phép.")
                )
                response = JSONResponse(status_code=status, content=body)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class _TokenAuthMiddleware:
    """Mọi HTTP request trừ đúng GET /health phải có X-Novel-Token khớp token."""

    def __init__(self, app: ASGIApp, *, token: str) -> None:
        self.app = app
        self._token = token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not (
            scope.get("method") == "GET" and scope.get("path") == "/health"
        ):
            provided = b""
            for key, value in scope.get("headers") or []:
                if key.lower() == b"x-novel-token":
                    provided = value
                    break
            if not provided or not secrets.compare_digest(provided, self._token):
                response = JSONResponse(
                    status_code=401,
                    content=error_body("khong_duoc_phep", "Thiếu hoặc sai token."),
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _log_unhandled(home: Path, request: Request, exc: Exception) -> None:
    """Ghi traceback + method/path + timestamp vào home/logs/server.log (không ghi header/env)."""
    try:
        log_dir = Path(home) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        method = str(request.method).replace("\r", " ").replace("\n", " ")
        path = str(request.url.path).replace("\r", "\\r").replace("\n", "\\n")
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with (log_dir / "server.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {method} {path}\n{tb}\n")
    except Exception:  # noqa: BLE001 - ghi log lỗi không được thay thế response 500
        pass


def create_app(
    *,
    library: Path | str,
    token: str,
    home: Path | None = None,
    client_factory: Callable[[Config, str], object] | None = None,
    ollama_probe: Callable[[str], str] | None = None,
) -> FastAPI:
    home_dir = Path(home).expanduser() if home is not None else app_home()
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / "logs").mkdir(parents=True, exist_ok=True)

    services = ServerState(
        library=Library(library),
        token=token,
        home=home_dir,
        client_factory=client_factory,
        ollama_probe=ollama_probe,
        locks=LockManager(),
        search_cache=SearchCache(),
    )

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services

    # Guard path mã hoá ở trong, auth ở ngoài (auth chạy trước).
    app.add_middleware(_EncodedPathGuardMiddleware)
    app.add_middleware(_TokenAuthMiddleware, token=token)

    @app.exception_handler(HarnessError)
    async def handle_harness_error(request: Request, exc: HarnessError) -> JSONResponse:
        status, body = http_error(exc)
        return JSONResponse(status_code=status, content=body)

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_body(
                "yeu_cau_khong_hop_le",
                "Yêu cầu không hợp lệ.",
                jsonable_encoder(exc.errors()),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if exc.status_code == 404:
            code, message = "khong_tim_thay", "Không tìm thấy."
        elif exc.status_code == 405:
            code, message = "phuong_thuc_khong_hop_le", "Phương thức không được phép."
        else:
            code, message = "loi_http", "Lỗi HTTP."
        raw_detail = getattr(exc, "detail", None)
        detail = str(raw_detail) if raw_detail not in (None, "") else message
        headers = getattr(exc, "headers", None)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, message, detail),
            headers=headers,
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        _log_unhandled(home_dir, request, exc)
        return JSONResponse(
            status_code=500,
            content=error_body(
                "loi_noi_bo",
                "Lỗi nội bộ server. Xem log server để biết chi tiết.",
                None,
            ),
        )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    app.include_router(core_router)
    app.include_router(data_router)
    app.include_router(story_router)
    app.include_router(ai_router)
    app.include_router(chat_router)
    app.router.add_event_handler("shutdown", services.search_cache.close_all)
    return app
