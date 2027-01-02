"""Route AI: write, check, rewrite, beats suggest, AI suggest, finalize."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Any

from fastapi import APIRouter, Body, Request

from ..beats import generate_beats_text
from ..checks import run_check
from ..errors import ConflictError, HarnessError, ValidationError
from ..finalize import (
    commit_finalize,
    load_pending,
    load_preview_record,
    prepare_finalize,
)
from ..frontmatter import read_doc
from ..providers import LLMClient
from ..rewrite import rewrite_chapter
from ..runs import RunLog
from ..story import Story
from ..suggest import SUGGEST_KINDS, suggest_ai
from ..writer import write_chapter
from .deps import ServerState
from .sse import StreamContext, model_response

router = APIRouter(prefix="/api")


def _services(request: Request) -> ServerState:
    return request.app.state.services


def _client(state: ServerState, cfg, slug: str, label: str):
    """Tạo client model: ưu tiên client_factory (test/bơm ngoài), fallback LLMClient."""
    factory = state.client_factory
    if factory is not None:
        return factory(cfg, label)
    return LLMClient(cfg, runlog=RunLog(cfg.cache_dir, label))


def _search(state: ServerState, slug: str, cfg, story: Story):
    idx = state.search_cache.get(slug, cfg)
    idx.ensure(story)
    return idx


def _require_positive(n: int) -> None:
    if n <= 0:
        raise ValidationError("Số chương phải là số nguyên dương.")


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValidationError("Thân yêu cầu phải là một object JSON.")
    return payload


def _optional_bool(body: dict[str, Any], key: str, default: bool = False) -> bool:
    value = body.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValidationError(f"'{key}' phải là kiểu boolean.")
    return value


def _optional_positive_int(body: dict[str, Any], key: str) -> int | None:
    value = body.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError(f"'{key}' phải là số nguyên > 0.")
    return value


def _preview_payload(preview) -> dict:
    return {
        "chapter": preview.chapter,
        "summary": preview.summary,
        "events": list(preview.events),
        "new_threads": list(preview.new_threads),
        "close_threads": list(preview.close_threads),
        "milestones": list(preview.milestones),
        "patches": [
            {
                "patch_id": patch.patch_id,
                "group": patch.group,
                "path": patch.path,
                "description": patch.description,
                "diff": patch.diff,
                "evidence": list(patch.evidence),
                "warnings": list(patch.warnings),
            }
            for patch in preview.patches
        ],
        "warnings": list(preview.warnings),
        "state_only": preview.state_only,
        "skip_state": preview.skip_state,
    }


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/chapters/{n}/write")
async def write_chapter_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    _require_positive(n)
    body = _body(payload)
    lookup = body.get("lookup", "auto")
    if lookup not in ("auto", "off"):
        raise ValidationError("'lookup' chỉ được là 'auto' hoặc 'off'.")
    target_words = _optional_positive_int(body, "target_words")
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"write-ch{n}")
        ctx.progress("Đang dựng ngữ cảnh...")
        res = write_chapter(
            story,
            cfg,
            n,
            client=client,
            lookup=lookup,
            search=_search(services, story_id, cfg, story),
            stream_out=ctx.delta,
            target_words=target_words,
            cancel_check=ctx.check_cancel,
        )
        return {
            "chapter": n,
            "draft_path": story.rel(res.draft_path),
            "warnings": res.warnings,
            "usage": res.usage,
            "finish_reason": res.finish_reason,
            "truncated": res.truncated,
            "sources": list(res.context.all_sources),
        }

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/chapters/{n}/check")
async def check_chapter_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    _require_positive(n)
    body = _body(payload)
    reader = _optional_bool(body, "reader", False)
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"check-ch{n}")
        ctx.progress("Đang kiểm tra chương...")
        res = run_check(
            story,
            cfg,
            n,
            client=client,
            search=_search(services, story_id, cfg, story),
            reader=reader,
            cancel_check=ctx.check_cancel,
        )
        sources: list[str] = []
        report_path = story.report(n)
        if report_path.is_file():
            try:
                raw = read_doc(report_path).meta.get("context_sources")
            except (HarnessError, OSError, UnicodeDecodeError, ValueError):
                raw = None
            if isinstance(raw, list):
                sources = [item for item in raw if isinstance(item, str)]
        return {
            "chapter": n,
            "conclusion": res.conclusion,
            "issues": [asdict(issue) for issue in res.issues],
            "warnings": res.warnings,
            "context_sources": sources,
        }

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# Rewrite
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/chapters/{n}/rewrite")
async def rewrite_chapter_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    _require_positive(n)
    body = _body(payload)
    mode = body.get("mode", "errors")
    if mode not in ("errors", "force"):
        raise ValidationError("'mode' chỉ được là 'errors' hoặc 'force'.")
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"rewrite-ch{n}")
        res = rewrite_chapter(
            story,
            cfg,
            n,
            client=client,
            force=(mode == "force"),
            search=_search(services, story_id, cfg, story),
            stream_out=ctx.delta,
            cancel_check=ctx.check_cancel,
        )
        if res is None:
            return {
                "rewritten": False,
                "warnings": [
                    "Không có lỗi cần viết lại. Dùng mode 'force' nếu muốn viết lại cưỡng bức."
                ],
            }
        return {
            "rewritten": True,
            "chapter": n,
            "draft_path": story.rel(res.draft_path),
            "warnings": res.warnings,
            "usage": res.usage,
            "finish_reason": res.finish_reason,
            "truncated": res.truncated,
            "sources": list(res.context.all_sources),
        }

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# Beats suggest
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/outline/chapters/{n}/beats/suggest")
async def suggest_beats_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    _require_positive(n)
    body = _body(payload)
    arc = _optional_positive_int(body, "arc")
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"beats-ch{n}")
        text = generate_beats_text(
            story, cfg, n, client=client, arc=arc, stream_out=ctx.delta
        )
        return {"chapter": n, "text": text, "arc": arc}

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# AI suggest
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/ai/suggest")
async def ai_suggest_route(
    story_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    body = _body(payload)
    raw_kind = body.get("kind")
    if not isinstance(raw_kind, str):
        raise ValidationError("Thiếu hoặc sai 'kind' (phải là chuỗi).")
    kind = raw_kind
    if kind not in SUGGEST_KINDS:
        raise ValidationError(
            f"Loại đề xuất không hợp lệ: {kind!r} "
            f"(chỉ nhận {', '.join(SUGGEST_KINDS)})."
        )
    rest = {key: value for key, value in body.items() if key != "kind"}
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"suggest-{kind}")
        return suggest_ai(
            story, cfg, kind, rest, client=client, stream_out=ctx.delta
        )

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# Finalize
# ---------------------------------------------------------------------------


@router.post("/stories/{story_id}/chapters/{n}/finalize/preview")
async def finalize_preview_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
):
    _require_positive(n)
    body = _body(payload)
    skip_state = _optional_bool(body, "skip_state", False)
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = (
            None
            if skip_state
            else _client(services, cfg, story_id, f"finalize-ch{n}")
        )
        preview = prepare_finalize(
            story,
            cfg,
            n,
            client=client,
            skip_state=skip_state,
            today=date.today().isoformat(),
            cancel_check=ctx.check_cancel,
        )
        return _preview_payload(preview)

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


@router.post("/stories/{story_id}/chapters/{n}/finalize/state-only")
async def finalize_state_only_route(story_id: str, n: int, request: Request):
    _require_positive(n)
    services = _services(request)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"finalize-state-ch{n}")
        preview = prepare_finalize(
            story,
            cfg,
            n,
            client=client,
            state_only=True,
            today=date.today().isoformat(),
            cancel_check=ctx.check_cancel,
        )
        return _preview_payload(preview)

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


@router.post("/stories/{story_id}/chapters/{n}/finalize/commit")
def finalize_commit_route(
    story_id: str,
    n: int,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict:
    _require_positive(n)
    body = _body(payload)
    accept_patch_ids = body.get("accept_patch_ids")
    if accept_patch_ids is not None and (
        not isinstance(accept_patch_ids, list)
        or not all(isinstance(item, str) for item in accept_patch_ids)
    ):
        raise ValidationError("'accept_patch_ids' phải là danh sách chuỗi.")
    skip_state = _optional_bool(body, "skip_state", False)
    state_only = _optional_bool(body, "state_only", False)
    services = _services(request)

    if not services.locks.try_acquire(story_id):
        raise ConflictError(
            "Truyện đang có tác vụ AI khác chạy. Hãy đợi hoặc huỷ tác vụ đó."
        )
    try:
        story, cfg = services.library.open_story(story_id)
        record = load_preview_record(cfg.cache_dir, n)
        if record is None:
            raise ConflictError(
                f"Chưa có bản xem trước finalize cho chương {n}. "
                "Hãy xem trước trước khi chốt."
            )
        if bool(skip_state) != bool(record.get("skip_state", False)) or bool(
            state_only
        ) != bool(record.get("state_only", False)):
            raise ValidationError(
                "Tham số skip_state/state_only không khớp với bản xem trước. "
                "Hãy xem trước lại."
            )
        res = commit_finalize(
            story,
            cfg,
            n,
            accept_patch_ids=accept_patch_ids,
            preview=None,
            search=_search(services, story_id, cfg, story),
            today=date.today().isoformat(),
        )
        return {
            "chapter": n,
            "chapter_path": story.rel(res.chapter_path),
            "applied": res.applied,
            "rejected": res.rejected,
            "warnings": res.warnings,
            "pending": load_pending(cfg.cache_dir),
        }
    finally:
        services.locks.release(story_id)
