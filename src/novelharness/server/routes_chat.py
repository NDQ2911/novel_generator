"""Route chat AI, lịch sử run, settings và doctor của từng truyện."""

from __future__ import annotations

import os
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Body, Request

from ..chat import (
    ChatSession,
    create_chat,
    delete_chat,
    list_chats,
    read_chat,
    send_chat_message,
    update_chat,
    validate_pinned,
)
from ..errors import HarnessError, ValidationError
from ..frontmatter import read_doc
from ..library import validate_slug
from ..prompts import SERVER_PROMPT_NAMES
from ..runs import list_runs, read_run
from ..story import Story
from .deps import ServerState
from .doctor import probe_ollama, story_doctor
from .routes_ai import _body, _client, _services
from .sse import StreamContext, model_response

router = APIRouter(prefix="/api")


def _chat_payload(session: ChatSession) -> dict:
    return {
        "id": session.id,
        "title": session.title,
        "created": session.created,
        "updated": session.updated,
        "model": session.model,
        "pinned": list(session.pinned),
        "turns": [asdict(turn) for turn in session.turns],
    }


def _optional_title(body: dict[str, Any]) -> str | None:
    if "title" not in body or body["title"] is None:
        return None
    title = body["title"]
    if not isinstance(title, str):
        raise ValidationError("'title' phải là chuỗi.")
    return title


def _optional_pinned(body: dict[str, Any]) -> list[str] | None:
    if "pinned" not in body or body["pinned"] is None:
        return None
    pinned = body["pinned"]
    if not isinstance(pinned, list) or not all(isinstance(item, str) for item in pinned):
        raise ValidationError("'pinned' phải là danh sách chuỗi đường dẫn.")
    return pinned


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/chats")
def list_chats_route(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    return {"chats": list_chats(story)}


@router.post("/stories/{story_id}/chats", status_code=201)
def create_chat_route(
    story_id: str,
    request: Request,
    payload: Any = Body(default=None),
) -> dict:
    body = _body(payload)
    title = _optional_title(body)
    services = _services(request)
    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        if title is None:
            session = create_chat(story, cfg.cache_dir)
        else:
            session = create_chat(story, cfg.cache_dir, title=title)
    return _chat_payload(session)


@router.get("/stories/{story_id}/chats/{chat_id}")
def get_chat_route(story_id: str, chat_id: str, request: Request) -> dict:
    validate_slug(chat_id, what="id phiên chat")
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    return _chat_payload(read_chat(story, chat_id))


@router.put("/stories/{story_id}/chats/{chat_id}")
def update_chat_route(
    story_id: str,
    chat_id: str,
    request: Request,
    payload: Any = Body(default=None),
) -> dict:
    validate_slug(chat_id, what="id phiên chat")
    body = _body(payload)
    title = _optional_title(body)
    pinned = _optional_pinned(body)
    services = _services(request)
    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        if pinned is not None:
            validate_pinned(story, pinned)
        session = update_chat(
            story, cfg.cache_dir, chat_id, title=title, pinned=pinned
        )
    return _chat_payload(session)


@router.delete("/stories/{story_id}/chats/{chat_id}")
def delete_chat_route(story_id: str, chat_id: str, request: Request) -> dict:
    validate_slug(chat_id, what="id phiên chat")
    services = _services(request)
    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        delete_chat(story, cfg.cache_dir, chat_id)
    return {"deleted": chat_id}


@router.post("/stories/{story_id}/chats/{chat_id}/messages")
async def send_chat_message_route(
    story_id: str,
    chat_id: str,
    request: Request,
    payload: Any = Body(default=None),
):
    validate_slug(chat_id, what="id phiên chat")
    body = _body(payload)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValidationError("Tin nhắn không được để trống.")
    pinned = _optional_pinned(body)
    services: ServerState = _services(request)
    # Kiểm tra trước khi vào model_response/_client để không tạo run log hay gọi model.
    story_pre, _cfg_pre = services.library.open_story(story_id)
    if pinned is not None:
        validate_pinned(story_pre, pinned)
    read_chat(story_pre, chat_id)

    def work(ctx: StreamContext) -> dict:
        story, cfg = services.library.open_story(story_id)
        client = _client(services, cfg, story_id, f"chat-{chat_id}")
        session = send_chat_message(
            story,
            cfg,
            cfg.cache_dir,
            chat_id,
            text,
            client=client,
            pinned=pinned,
            stream_out=ctx.delta,
            cancel_check=ctx.check_cancel,
        )
        reply = ""
        if session.turns and session.turns[-1].role == "assistant":
            reply = session.turns[-1].text
        return {
            "chat": _chat_payload(session),
            "reply": reply,
            "model": session.model,
        }

    return await model_response(
        request, lock=services.locks.lock_for(story_id), work=work
    )


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/runs")
def list_runs_route(story_id: str, request: Request) -> dict:
    services = _services(request)
    _story, cfg = services.library.open_story(story_id)
    warnings: list[str] = []
    runs = list_runs(cfg.cache_dir, warnings=warnings)
    return {"runs": runs, "warnings": warnings}


@router.get("/stories/{story_id}/runs/{run_id}")
def get_run_route(story_id: str, run_id: str, request: Request) -> dict:
    services = _services(request)
    _story, cfg = services.library.open_story(story_id)
    return read_run(cfg.cache_dir, run_id, cfg)


# ---------------------------------------------------------------------------
# Story settings / doctor
# ---------------------------------------------------------------------------


def _story_name(story: Story, story_id: str) -> str:
    path = story.root / "bible" / "premise.md"
    if not path.is_file():
        return story_id
    try:
        doc = read_doc(path)
    except (HarnessError, OSError, UnicodeDecodeError, ValueError):
        return story_id
    raw_name = doc.meta.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return story_id


@router.get("/stories/{story_id}/settings")
def get_story_settings(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    models = [
        {"role": role, "provider": ref.provider, "name": ref.name}
        for role, ref in cfg.models.items()
    ]
    providers = [
        {
            "name": name,
            "base_url": provider.base_url,
            "api_key_env": provider.api_key_env,
            "key_present": (
                bool(os.environ.get(provider.api_key_env))
                if provider.api_key_env
                else True
            ),
        }
        for name, provider in cfg.providers.items()
    ]
    prompts = [
        {
            "name": name,
            "present": (cfg.root / "prompts" / f"{name}.md").exists(),
        }
        for name in SERVER_PROMPT_NAMES
    ]
    return {
        "slug": story_id,
        "name": _story_name(story, story_id),
        "directory": str(story.root),
        "models": models,
        "providers": providers,
        "prompts": prompts,
    }


@router.get("/stories/{story_id}/doctor")
def get_story_doctor(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, cfg = services.library.open_story(story_id)
    probe = services.ollama_probe or probe_ollama
    return story_doctor(story, cfg, probe=probe)
