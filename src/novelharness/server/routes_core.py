"""Các route REST lõi: thư viện, truyện, 4 file thế giới (bible), settings."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from .. import __version__
from ..errors import NotFoundError, ValidationError
from ..filetx import write_file_safe
from ..frontmatter import Doc, dump_text, read_doc
from ..index import rebuild_index
from ..library import validate_slug
from ..story import Story
from .deps import ServerState

router = APIRouter(prefix="/api")

WORLD_KEYS = ("premise", "world", "style", "rules")


class StoryCreateBody(BaseModel):
    name: str
    premise: str = ""


class StoryRenameBody(BaseModel):
    name: str


class WorldUpdateBody(BaseModel):
    body: str | None = None
    meta: dict | None = None


def _services(request: Request) -> ServerState:
    return request.app.state.services


def _world_path(story: Story, key: str) -> Path:
    return story.root / "bible" / f"{key}.md"


def _load_world_doc(story: Story, key: str) -> Doc:
    path = _world_path(story, key)
    if not path.is_file():
        return Doc({}, "")
    return read_doc(path)


def _world_payload(key: str, doc: Doc) -> dict:
    return {
        "key": key,
        "path": f"bible/{key}.md",
        "meta": jsonable_encoder(doc.meta),
        "body": doc.body,
        "raw": dump_text(doc),
    }


# ---------------------------------------------------------------------------
# Settings (app-level)
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_settings(request: Request) -> dict:
    services = _services(request)
    return {"library": str(services.library.root), "version": __version__}


# ---------------------------------------------------------------------------
# Library / Story
# ---------------------------------------------------------------------------


@router.get("/library")
def list_library(request: Request) -> dict:
    services = _services(request)
    cards = services.library.list_stories()
    return {"stories": [asdict(card) for card in cards]}


@router.post("/library/stories", status_code=201)
def create_story(payload: StoryCreateBody, request: Request) -> dict:
    services = _services(request)
    card = services.library.create_story(payload.name, payload.premise)
    return asdict(card)


@router.get("/stories/{story_id}")
def get_story(story_id: str, request: Request) -> dict:
    services = _services(request)
    story, _cfg = services.library.open_story(story_id)
    overview = services.library.overview(story_id)
    data = asdict(overview)
    data["name"] = overview.name or story_id
    data["directory"] = str(story.root)
    return data


@router.patch("/stories/{story_id}")
def rename_story(story_id: str, payload: StoryRenameBody, request: Request) -> dict:
    services = _services(request)
    validate_slug(story_id, what="slug truyện")
    with services.locks.hold(story_id):
        card = services.library.rename_story(story_id, payload.name)
    return asdict(card)


@router.delete("/stories/{story_id}")
def delete_story(story_id: str, request: Request, confirm: str | None = None) -> dict:
    services = _services(request)
    if confirm is None or confirm != story_id:
        raise ValidationError(
            "Thiếu hoặc sai xác nhận xoá: cần ?confirm=<slug truyện> trùng với slug truyện."
        )
    validate_slug(story_id, what="slug truyện")
    with services.locks.hold(story_id):
        # Đóng SearchIndex đang mở (nếu có) để Windows không khoá file khi chuyển thư mục.
        services.search_cache.close(story_id)
        dest = services.library.delete_story(story_id)
    return {"slug": story_id, "trashed_to": str(dest)}


# ---------------------------------------------------------------------------
# World: premise | world | style | rules
# ---------------------------------------------------------------------------


@router.get("/stories/{story_id}/world/{key}")
def get_world(story_id: str, key: str, request: Request) -> dict:
    services = _services(request)
    if key not in WORLD_KEYS:
        raise NotFoundError(f"Không tìm thấy mục thế giới '{key}'.")
    story, _cfg = services.library.open_story(story_id)
    doc = _load_world_doc(story, key)
    return _world_payload(key, doc)


@router.put("/stories/{story_id}/world/{key}")
def update_world(story_id: str, key: str, payload: WorldUpdateBody, request: Request) -> dict:
    services = _services(request)
    if key not in WORLD_KEYS:
        raise NotFoundError(f"Không tìm thấy mục thế giới '{key}'.")
    validate_slug(story_id, what="slug truyện")
    with services.locks.hold(story_id):
        story, cfg = services.library.open_story(story_id)
        path = _world_path(story, key)
        if not path.resolve().is_relative_to(story.root.resolve()):
            raise ValidationError(f"Đường dẫn không hợp lệ: {key!r}")
        doc = _load_world_doc(story, key)
        new_meta = {**doc.meta, **(payload.meta or {})}
        new_body = doc.body if payload.body is None else payload.body
        new_doc = Doc(new_meta, new_body)
        write_file_safe(cfg.cache_dir, path, dump_text(new_doc))
        rebuild_index(story, cfg)
    return _world_payload(key, new_doc)
