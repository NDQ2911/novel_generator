"""Fixture dùng chung cho test server FastAPI.

Module này tự bỏ qua (skip) nếu chưa cài dependency server (fastapi/httpx).
Tên file không bắt đầu bằng ``test_`` nên pytest không tự collect.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from novelharness.library import Library, StoryCard  # noqa: E402
from novelharness.server.app import create_app  # noqa: E402


@dataclass
class ServerEnv:
    app: object
    client: TestClient
    library: Library
    library_root: Path
    home: Path
    token: str
    headers: dict[str, str]
    card: StoryCard
    slug: str


@pytest.fixture
def server_env(tmp_path):
    """Thư viện thật có sẵn 1 truyện + app FastAPI + TestClient (có token)."""
    library_root = tmp_path / "library"
    library = Library(str(library_root))
    card = library.create_story("Truyện Thử", "Tiền đề")
    token = "test-token"
    home = tmp_path / "home"
    app = create_app(library=library_root, token=token, home=home)
    headers = {"X-Novel-Token": token}
    with TestClient(app) as client:
        yield ServerEnv(
            app=app,
            client=client,
            library=library,
            library_root=library_root,
            home=home,
            token=token,
            headers=headers,
            card=card,
            slug=card.slug,
        )
