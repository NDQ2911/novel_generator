"""Test nền server FastAPI: xác thực, dạng lỗi, library/story/world, runtime, deps."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import threading
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from conftest_server import server_env  # noqa: E402,F401 - fixture cho pytest

from fastapi.testclient import TestClient  # noqa: E402

from novelharness import __version__, cli  # noqa: E402
from novelharness.errors import (  # noqa: E402
    ConfigError,
    ConflictError,
    HarnessError,
    NotFoundError,
    ProviderError,
    ValidationError,
)
from novelharness.frontmatter import Doc, dump_text, read_doc  # noqa: E402
from novelharness.library import Library  # noqa: E402
from novelharness.retrieval import SearchIndex  # noqa: E402
from novelharness.server.app import create_app  # noqa: E402
from novelharness.server.deps import (  # noqa: E402
    LockManager,
    SearchCache,
    ServerState,
    error_body,
    http_error,
)
from novelharness.server.runtime import (  # noqa: E402
    app_home,
    read_runtime,
    runtime_path,
    write_runtime,
)


def _assert_error(resp, status: int, code: str) -> dict:
    """Kiểm tra response lỗi đúng status + đúng shape {"error": {code, message, detail}}."""
    assert resp.status_code == status, resp.text
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert set(err) == {"code", "message", "detail"}
    assert err["code"] == code
    assert isinstance(err["message"], str) and err["message"]
    return err


# ---------------------------------------------------------------------------
# System: /health, xác thực token, /api/settings
# ---------------------------------------------------------------------------


def test_health_no_token(server_env):
    resp = server_env.client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}
    # /health bỏ qua xác thực kể cả khi có token sai
    resp = server_env.client.get("/health", headers={"X-Novel-Token": "sai-token"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_auth_missing_or_wrong_token_401_exact(server_env):
    expected = {
        "error": {
            "code": "khong_duoc_phep",
            "message": "Thiếu hoặc sai token.",
            "detail": None,
        }
    }
    for headers in (
        {},
        {"X-Novel-Token": ""},
        {"X-Novel-Token": "sai-token"},
        {"X-Novel-Token": "test-token-x"},
        {"X-Novel-Token": "test-token "},
    ):
        resp = server_env.client.get("/api/library", headers=headers)
        assert resp.status_code == 401, headers
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json() == expected

    # Header chứa byte không phải ASCII (latin-1) -> 401 an toàn, không TypeError/500
    import httpx

    non_ascii = httpx.Headers([(b"x-novel-token", "tökén".encode("latin-1"))])
    resp = server_env.client.get("/api/library", headers=non_ascii)
    assert resp.status_code == 401
    assert resp.json() == expected

    # Các route khác (kể cả docs và POST /health) cũng yêu cầu token
    assert server_env.client.get("/api/settings").status_code == 401
    assert server_env.client.get("/docs").status_code == 401
    assert server_env.client.get("/openapi.json").status_code == 401
    assert server_env.client.post("/api/library/stories", json={"name": "X"}).status_code == 401
    resp = server_env.client.post("/health")
    assert resp.status_code == 401
    assert resp.json() == expected


def test_settings_with_token(server_env):
    resp = server_env.client.get("/api/settings", headers=server_env.headers)
    assert resp.status_code == 200
    assert resp.json() == {
        "library": str(server_env.library_root),
        "version": __version__,
    }


# ---------------------------------------------------------------------------
# Dạng lỗi JSON: docs tắt, route lạ, sai method, lỗi harness, lỗi nội bộ
# ---------------------------------------------------------------------------


def test_docs_and_openapi_disabled(server_env):
    for path in ("/docs", "/redoc", "/openapi.json"):
        resp = server_env.client.get(path, headers=server_env.headers)
        err = _assert_error(resp, 404, "khong_tim_thay")
        assert err["message"] == "Không tìm thấy."
        assert isinstance(err["detail"], str) and err["detail"]
        assert "swagger" not in resp.text.lower()


def test_unknown_route_404_json(server_env):
    for path in ("/api/khong-co", "/khong-co", "/api/stories/x/khong-co"):
        resp = server_env.client.get(path, headers=server_env.headers)
        err = _assert_error(resp, 404, "khong_tim_thay")
        assert err["message"] == "Không tìm thấy."
        assert isinstance(err["detail"], str) and err["detail"]


def test_wrong_method_405_json(server_env):
    resp = server_env.client.put("/api/library", headers=server_env.headers)
    err = _assert_error(resp, 405, "phuong_thuc_khong_hop_le")
    assert err["message"] == "Phương thức không được phép."
    assert isinstance(err["detail"], str) and err["detail"]

    # POST /health không phải ngoại lệ "GET /health"
    resp = server_env.client.post("/health", headers=server_env.headers)
    err = _assert_error(resp, 405, "phuong_thuc_khong_hop_le")
    assert err["message"] == "Phương thức không được phép."

    resp = server_env.client.delete("/api/settings", headers=server_env.headers)
    _assert_error(resp, 405, "phuong_thuc_khong_hop_le")


def test_harness_error_mapping_via_routes(server_env):
    cases = [
        ("/api/_err/notfound", NotFoundError("Không có X"), 404, "khong_tim_thay"),
        ("/api/_err/conflict", ConflictError("Trùng X"), 409, "xung_dot"),
        ("/api/_err/validation", ValidationError("Sai X"), 422, "du_lieu_khong_hop_le"),
        ("/api/_err/provider", ProviderError("Model lỗi X"), 502, "provider_loi"),
        ("/api/_err/other", HarnessError("Lỗi khác X"), 400, "loi_harness"),
        ("/api/_err/config", ConfigError("Thiếu config X"), 400, "loi_harness"),
    ]
    for path, exc, status, code in cases:
        def endpoint(_exc=exc):
            raise _exc

        server_env.app.add_api_route(path, endpoint, methods=["GET"])
        resp = server_env.client.get(path, headers=server_env.headers)
        err = _assert_error(resp, status, code)
        assert err["detail"] == str(exc)


def test_unhandled_exception_returns_500_generic_and_logs(server_env):
    secret = "bi-mat-noi-bo-sk-12345"

    @server_env.app.get("/api/_no")
    def _boom():
        raise RuntimeError(f"hỏng {secret}")

    # Xoá thư mục logs để chắc chắn handler tự tạo lại (mkdir robust)
    shutil.rmtree(server_env.home / "logs")

    client = TestClient(server_env.app, raise_server_exceptions=False)
    resp = client.get("/api/_no", headers=server_env.headers)
    assert resp.status_code == 500
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.json() == {
        "error": {
            "code": "loi_noi_bo",
            "message": "Lỗi nội bộ server. Xem log server để biết chi tiết.",
            "detail": None,
        }
    }
    # Không lộ chi tiết nội bộ / token ra response
    assert secret not in resp.text
    assert server_env.token not in resp.text

    log_path = server_env.home / "logs" / "server.log"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "RuntimeError" in log_text
    assert secret in log_text
    assert "GET" in log_text and "/api/_no" in log_text
    assert server_env.token not in log_text
    assert "X-Novel-Token" not in log_text


def test_error_body_and_http_error_mapping():
    assert error_body("a", "b") == {"error": {"code": "a", "message": "b", "detail": None}}
    assert error_body("a", "b", {"x": 1}) == {
        "error": {"code": "a", "message": "b", "detail": {"x": 1}}
    }
    cases = [
        (NotFoundError("khong thay"), 404, "khong_tim_thay"),
        (ConflictError("trung"), 409, "xung_dot"),
        (ValidationError("sai"), 422, "du_lieu_khong_hop_le"),
        (ProviderError("mang loi sk-bi-mat"), 502, "provider_loi"),
        (HarnessError("khac"), 400, "loi_harness"),
        (ConfigError("thieu config"), 400, "loi_harness"),
    ]
    for exc, status, code in cases:
        got_status, body = http_error(exc)
        assert got_status == status
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message", "detail"}
        assert body["error"]["code"] == code
        assert body["error"]["detail"] == str(exc)
        assert body["error"]["message"]
        # message tiếng Việt chung, không nhét detail lỗi vào message
        assert "sk-bi-mat" not in body["error"]["message"]


# ---------------------------------------------------------------------------
# Library / Story CRUD
# ---------------------------------------------------------------------------


def test_library_list_create_story_and_detail(server_env):
    env = server_env
    resp = env.client.get("/api/library", headers=env.headers)
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == {"stories"}
    assert [s["slug"] for s in data["stories"]] == [env.slug]
    assert data["stories"][0]["name"] == "Truyện Thử"
    assert data["stories"][0]["premise"] == "Tiền đề"
    assert set(data["stories"][0]) == {
        "slug", "name", "premise", "latest_chapter", "character_count",
        "event_count", "updated", "warnings",
    }

    # Tạo truyện mới -> 201 StoryCard + project con đầy đủ
    resp = env.client.post(
        "/api/library/stories",
        headers=env.headers,
        json={"name": "Truyện Mới", "premise": "Một tiền đề mới"},
    )
    assert resp.status_code == 201, resp.text
    card = resp.json()
    assert card["slug"] == "truyen-moi"
    assert card["name"] == "Truyện Mới"
    assert card["premise"] == "Một tiền đề mới"
    assert card["latest_chapter"] == 0
    assert card["character_count"] == 0
    assert card["event_count"] == 0
    assert card["warnings"] == []
    assert isinstance(card["updated"], str)
    project = env.library_root / "truyen-moi"
    assert (project / "config.toml").is_file()
    assert (project / "prompts").is_dir()
    assert (project / "story").is_dir()
    assert (project / "story" / "bible" / "premise.md").is_file()
    assert (project / "story" / "index.md").is_file()
    premise_doc = read_doc(project / "story" / "bible" / "premise.md")
    assert premise_doc.meta["name"] == "Truyện Mới"
    assert "Một tiền đề mới" in premise_doc.body

    # Field lạ bị bỏ qua; premise mặc định rỗng
    resp = env.client.post(
        "/api/library/stories",
        headers=env.headers,
        json={"name": "Truyện Khác", "extra": 123},
    )
    assert resp.status_code == 201, resp.text
    other = resp.json()
    assert other["slug"] == "truyen-khac"
    assert other["name"] == "Truyện Khác"
    assert isinstance(other["premise"], str)
    assert "extra" not in other

    slugs = [
        s["slug"]
        for s in env.client.get("/api/library", headers=env.headers).json()["stories"]
    ]
    assert slugs == ["truyen-khac", "truyen-moi", "truyen-thu"]

    # Lỗi validate body / tên rỗng
    err = _assert_error(
        env.client.post("/api/library/stories", headers=env.headers, json={"premise": "x"}),
        422,
        "yeu_cau_khong_hop_le",
    )
    assert isinstance(err["detail"], list) and err["detail"]
    _assert_error(
        env.client.post("/api/library/stories", headers=env.headers, json={"name": "   "}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.post("/api/library/stories", headers=env.headers, json=[1, 2]),
        422,
        "yeu_cau_khong_hop_le",
    )
    _assert_error(
        env.client.post("/api/library/stories", headers=env.headers, json={"name": 123}),
        422,
        "yeu_cau_khong_hop_le",
    )
    assert not (env.library_root / "truyen").exists()

    # Chi tiết truyện
    resp = env.client.get("/api/stories/truyen-moi", headers=env.headers)
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert detail == {
        "slug": "truyen-moi",
        "name": "Truyện Mới",
        "premise": "Một tiền đề mới",
        "latest_chapter": 0,
        "latest_draft_chapter": 0,
        "character_count": 0,
        "event_count": 0,
        "note_count": 0,
        "pending": [],
        "warnings": [],
        "directory": str(project / "story"),
    }

    _assert_error(env.client.get("/api/stories/khong-ton-tai", headers=env.headers), 404, "khong_tim_thay")
    _assert_error(env.client.get("/api/stories/Truyen_Moi", headers=env.headers), 422, "du_lieu_khong_hop_le")
    _assert_error(env.client.get("/api/stories/truyen-moi%20x", headers=env.headers), 422, "du_lieu_khong_hop_le")


def test_malformed_json_body_returns_422_json(server_env):
    resp = server_env.client.post(
        "/api/library/stories",
        headers={**server_env.headers, "Content-Type": "application/json"},
        content="{khong phai json",
    )
    err = _assert_error(resp, 422, "yeu_cau_khong_hop_le")
    assert err["message"] == "Yêu cầu không hợp lệ."
    assert isinstance(err["detail"], list) and err["detail"]


def test_story_detail_missing_premise_falls_back_to_slug(server_env):
    env = server_env
    premise = env.library_root / env.slug / "story" / "bible" / "premise.md"
    premise.unlink()
    resp = env.client.get(f"/api/stories/{env.slug}", headers=env.headers)
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert detail["slug"] == env.slug
    assert detail["name"] == env.slug
    assert detail["premise"] == ""
    assert detail["directory"] == str(env.library_root / env.slug / "story")


def test_story_rename_and_delete_flow(server_env):
    env = server_env
    project = env.library_root / env.slug
    premise_path = project / "story" / "bible" / "premise.md"
    old_premise_body = read_doc(premise_path).body

    # PATCH đổi tên hiển thị
    resp = env.client.patch(
        f"/api/stories/{env.slug}", headers=env.headers, json={"name": "  Tên Đổi  "}
    )
    assert resp.status_code == 200, resp.text
    renamed = resp.json()
    assert renamed["slug"] == env.slug  # không đổi thư mục
    assert renamed["name"] == "Tên Đổi"
    assert renamed["premise"] == "Tiền đề"
    doc = read_doc(premise_path)
    assert doc.meta["name"] == "Tên Đổi"
    assert doc.body == old_premise_body  # giữ nguyên thân
    assert project.is_dir()
    detail = env.client.get(f"/api/stories/{env.slug}", headers=env.headers).json()
    assert detail["name"] == "Tên Đổi"
    assert detail["directory"] == str(project / "story")

    # PATCH lỗi
    _assert_error(
        env.client.patch(f"/api/stories/{env.slug}", headers=env.headers, json={"name": "   "}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.patch(f"/api/stories/{env.slug}", headers=env.headers, json={}),
        422,
        "yeu_cau_khong_hop_le",
    )
    _assert_error(
        env.client.patch("/api/stories/khong-co", headers=env.headers, json={"name": "X"}),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.patch("/api/stories/Bad_Slug", headers=env.headers, json={"name": "X"}),
        422,
        "du_lieu_khong_hop_le",
    )

    # DELETE thiếu / sai confirm -> 422, không đụng thư mục
    _assert_error(
        env.client.delete(f"/api/stories/{env.slug}", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.delete(f"/api/stories/{env.slug}?confirm=truyen-khac", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.delete(f"/api/stories/{env.slug}?confirm=", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    assert project.is_dir()

    # DELETE đúng confirm -> chuyển vào <library>/.trash/<slug>-<stamp>/
    resp = env.client.delete(f"/api/stories/{env.slug}?confirm={env.slug}", headers=env.headers)
    assert resp.status_code == 200, resp.text
    deleted = resp.json()
    assert set(deleted) == {"slug", "trashed_to"}
    assert deleted["slug"] == env.slug
    trashed = Path(deleted["trashed_to"])
    assert trashed.is_dir()
    assert trashed.parent == env.library_root / ".trash"
    assert trashed.name.startswith(f"{env.slug}-")
    assert (trashed / "config.toml").is_file()
    assert (trashed / "story" / "bible" / "premise.md").is_file()
    assert not project.exists()
    slugs_after = [
        s["slug"]
        for s in env.client.get("/api/library", headers=env.headers).json()["stories"]
    ]
    assert slugs_after == []

    # Xoá lần nữa -> 404
    _assert_error(
        env.client.delete(f"/api/stories/{env.slug}?confirm={env.slug}", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    # confirm hợp lệ nhưng slug sai -> 422
    _assert_error(
        env.client.delete("/api/stories/Bad_Slug?confirm=Bad_Slug", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


def test_story_id_traversal_rejected(server_env):
    env = server_env
    for path in (
        "/api/stories/..%2Fx",
        "/api/stories/%2e%2e%2fx",
        "/api/stories/..%5Cx",
        "/api/stories/..%2Fx/world/premise",
        "/api/stories/a%2Fb",
    ):
        resp = env.client.get(path, headers=env.headers)
        err = _assert_error(resp, 422, "du_lieu_khong_hop_le")
        assert isinstance(err["detail"], str) and err["detail"]

    resp = env.client.patch(
        "/api/stories/..%2Fx", headers=env.headers, json={"name": "X"}
    )
    _assert_error(resp, 422, "du_lieu_khong_hop_le")
    resp = env.client.delete("/api/stories/..%2Fx?confirm=..%2Fx", headers=env.headers)
    _assert_error(resp, 422, "du_lieu_khong_hop_le")
    # Không có truyện nào bị tạo/xoá ngoài ý muốn
    assert [s["slug"] for s in env.client.get("/api/library", headers=env.headers).json()["stories"]] == [env.slug]


# ---------------------------------------------------------------------------
# World (4 file bible)
# ---------------------------------------------------------------------------


def test_world_get_defaults_and_unknown_key(server_env):
    env = server_env
    resp = env.client.get(f"/api/stories/{env.slug}/world/premise", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"key", "path", "meta", "body", "raw"}
    assert data["key"] == "premise"
    assert data["path"] == "bible/premise.md"
    assert data["meta"]["name"] == "Truyện Thử"
    assert data["meta"]["description"] == "Tiền đề"
    assert data["body"].startswith("# Truyện Thử")
    assert data["raw"] == dump_text(Doc(data["meta"], data["body"]))
    assert data["raw"] == (
        env.library_root / env.slug / "story" / "bible" / "premise.md"
    ).read_text(encoding="utf-8")

    for key in ("world", "style", "rules"):
        r = env.client.get(f"/api/stories/{env.slug}/world/{key}", headers=env.headers)
        assert r.status_code == 200, (key, r.text)
        d = r.json()
        assert d["key"] == key
        assert d["path"] == f"bible/{key}.md"
        assert isinstance(d["meta"], dict)
        assert isinstance(d["body"], str)
        assert d["raw"] == dump_text(Doc(d["meta"], d["body"]))

    for bad_key in ("timeline", "khong-co", "premise.md", "bible"):
        _assert_error(
            env.client.get(f"/api/stories/{env.slug}/world/{bad_key}", headers=env.headers),
            404,
            "khong_tim_thay",
        )
    _assert_error(
        env.client.get("/api/stories/khong-co/world/premise", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.get("/api/stories/Bad_Slug/world/premise", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


def test_world_get_meta_with_yaml_date_is_json_serializable(server_env):
    env = server_env
    path = env.library_root / env.slug / "story" / "bible" / "world.md"
    raw_text = (
        "---\n"
        "name: Thế giới\n"
        "updated: 2026-12-30\n"
        "tags:\n"
        "  - a\n"
        "  - b\n"
        "---\n\n"
        "Nội dung thế giới.\n"
    )
    path.write_text(raw_text, encoding="utf-8")
    resp = env.client.get(f"/api/stories/{env.slug}/world/world", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["meta"]["updated"] == "2026-12-30"
    assert data["meta"]["tags"] == ["a", "b"]
    assert data["body"] == "\nNội dung thế giới.\n"
    assert data["raw"] == dump_text(read_doc(path))


def test_world_missing_file_is_empty_doc_and_put_creates(server_env):
    env = server_env
    path = env.library_root / env.slug / "story" / "bible" / "rules.md"
    path.unlink()
    resp = env.client.get(f"/api/stories/{env.slug}/world/rules", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "key": "rules",
        "path": "bible/rules.md",
        "meta": {},
        "body": "",
        "raw": dump_text(Doc({}, "")),
    }
    # PUT tạo lại file từ trạng thái rỗng
    resp = env.client.put(
        f"/api/stories/{env.slug}/world/rules",
        headers=env.headers,
        json={"body": "Luật mới\n", "meta": {"name": "Luật"}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["key"] == "rules"
    assert data["path"] == "bible/rules.md"
    assert data["meta"] == {"name": "Luật"}
    assert data["body"] == "Luật mới\n"
    assert data["raw"] == dump_text(Doc({"name": "Luật"}, "Luật mới\n"))
    assert path.read_text(encoding="utf-8") == data["raw"]
    assert read_doc(path).meta == {"name": "Luật"}
    assert read_doc(path).body == "Luật mới\n"


def test_world_put_body_meta_keeps_unknown_keys(server_env):
    env = server_env
    base = f"/api/stories/{env.slug}/world"
    story_root = env.library_root / env.slug / "story"
    file_path = story_root / "bible" / "style.md"
    original = env.client.get(f"{base}/style", headers=env.headers).json()

    # Lần 1: chỉ gửi meta -> thêm key lạ, đổi name; body giữ nguyên
    resp = env.client.put(
        f"{base}/style",
        headers=env.headers,
        json={"meta": {"name": "Văn Phong Mới", "custom_note": "giữ tôi"}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["body"] == original["body"]
    expected_meta = {
        **original["meta"],
        "name": "Văn Phong Mới",
        "custom_note": "giữ tôi",
    }
    assert data["meta"] == expected_meta
    assert data["raw"] == dump_text(Doc(expected_meta, original["body"]))
    assert file_path.read_text(encoding="utf-8") == data["raw"]
    # rebuild_index đã chạy -> index.md mang tên mới của style
    assert "Văn Phong Mới" in (story_root / "index.md").read_text(encoding="utf-8")

    # Lần 2: gửi body + meta banned_words; key lạ cũ vẫn được giữ
    new_body = "# Văn phong\n\nCâu ngắn, nhiều hành động.\n"
    resp = env.client.put(
        f"{base}/style",
        headers=env.headers,
        json={"body": new_body, "meta": {"banned_words": ["thực sự", "rất"]}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["body"] == new_body
    assert data["meta"]["banned_words"] == ["thực sự", "rất"]
    assert data["meta"]["custom_note"] == "giữ tôi"
    assert data["meta"]["name"] == "Văn Phong Mới"
    assert data["meta"]["description"] == original["meta"]["description"]
    assert data["raw"] == dump_text(Doc(data["meta"], new_body))
    on_disk = read_doc(file_path)
    assert on_disk.meta["banned_words"] == ["thực sự", "rất"]
    assert on_disk.meta["custom_note"] == "giữ tôi"
    assert on_disk.body == new_body
    assert file_path.read_text(encoding="utf-8") == data["raw"]
    assert "Văn Phong Mới" in (story_root / "index.md").read_text(encoding="utf-8")
    # Backup lịch sử được tạo trước khi ghi đè
    history = env.library_root / env.slug / ".harness" / "history"
    assert history.is_dir() and any(p.name.endswith("style.md") for p in history.iterdir())

    # GET sau đó trả đúng dữ liệu đã ghi
    again = env.client.get(f"{base}/style", headers=env.headers).json()
    assert again == data

    # meta rỗng / body vắng -> không đổi gì
    resp = env.client.put(f"{base}/style", headers=env.headers, json={"meta": {}})
    assert resp.status_code == 200
    assert resp.json() == data
    resp = env.client.put(f"{base}/style", headers=env.headers, json={})
    assert resp.status_code == 200
    assert resp.json() == data
    resp = env.client.put(f"{base}/style", headers=env.headers, json={"meta": None, "body": None})
    assert resp.status_code == 200
    assert resp.json() == data

    # Key không hợp lệ -> 404, không ghi file lạ
    _assert_error(
        env.client.put(f"{base}/timeline", headers=env.headers, json={"body": "x"}),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.put(f"{base}/khong-co", headers=env.headers, json={"body": "x", "meta": {"a": 1}}),
        404,
        "khong_tim_thay",
    )
    assert not (story_root / "bible" / "khong-co.md").exists()
    # key hợp lệ nhưng truyện không tồn tại / slug sai
    _assert_error(
        env.client.put("/api/stories/khong-co/world/premise", headers=env.headers, json={"body": "x"}),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.put("/api/stories/Bad_Slug/world/premise", headers=env.headers, json={"body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )

    # Body/meta sai kiểu -> 422 RequestValidationError
    _assert_error(
        env.client.put(f"{base}/style", headers=env.headers, json={"body": 123}),
        422,
        "yeu_cau_khong_hop_le",
    )
    _assert_error(
        env.client.put(f"{base}/style", headers=env.headers, json={"meta": ["không phải dict"]}),
        422,
        "yeu_cau_khong_hop_le",
    )
    # File không bị thay đổi bởi các request lỗi
    assert file_path.read_text(encoding="utf-8") == data["raw"]


# ---------------------------------------------------------------------------
# Runtime file
# ---------------------------------------------------------------------------


def test_runtime_write_read_roundtrip(tmp_path):
    home = tmp_path / "home"
    lib = tmp_path / "lib"
    path = write_runtime(port=8765, token="tok-abc", library=lib, home=home)
    assert path == home / "runtime.json"
    assert path == runtime_path(home)
    assert path.is_file()

    data = read_runtime(home)
    assert isinstance(data, dict)
    assert set(data) == {"port", "token", "library", "version", "started_at"}
    assert data["port"] == 8765 and isinstance(data["port"], int)
    assert data["token"] == "tok-abc"
    assert data["library"] == str(lib.resolve())
    assert Path(data["library"]).is_absolute()
    assert data["version"] == __version__
    started = datetime.fromisoformat(data["started_at"])
    assert started.tzinfo is not None
    assert started.utcoffset().total_seconds() == 0

    # File JSON UTF-8 khớp dữ liệu đọc được, ghi atomic không để lại file tạm
    assert json.loads(path.read_text(encoding="utf-8")) == data
    assert [p.name for p in home.iterdir()] == ["runtime.json"]

    # Ghi lần sau ghi đè đúng
    path2 = write_runtime(port=9000, token="tok-2", library=tmp_path / "lib2", home=home)
    assert path2 == path
    assert read_runtime(home)["port"] == 9000
    assert read_runtime(home)["token"] == "tok-2"
    assert [p.name for p in home.iterdir()] == ["runtime.json"]


def test_runtime_read_missing_or_corrupt_returns_none(tmp_path):
    home = tmp_path / "home"
    assert read_runtime(home) is None  # thư mục chưa tồn tại
    home.mkdir()
    assert read_runtime(home) is None  # chưa có file

    rt = home / "runtime.json"
    for content in ("", "{không phải json", "[1, 2, 3]", '"chuỗi"', "null", "42", "true"):
        rt.write_text(content, encoding="utf-8")
        assert read_runtime(home) is None, content
    # File nhị phân không phải UTF-8 -> None
    rt.write_bytes(b"\xff\xfe\x00\x80")
    assert read_runtime(home) is None
    # File JSON object hợp lệ -> dict
    rt.write_text(json.dumps({"port": 1}), encoding="utf-8")
    assert read_runtime(home) == {"port": 1}


def test_runtime_env_home_respected(tmp_path, monkeypatch):
    custom = tmp_path / "env-home"
    monkeypatch.setenv("NOVEL_HARNESS_HOME", str(custom))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localapp"))
    assert app_home() == custom
    assert custom.is_dir()  # app_home tự tạo thư mục
    assert runtime_path() == custom / "runtime.json"
    assert not (tmp_path / "localapp" / "NovelHarness").exists()

    rt = write_runtime(port=8123, token="t-env", library=tmp_path / "lib")
    assert rt == custom / "runtime.json"
    assert custom.is_dir()
    data = read_runtime()
    assert data is not None and data["port"] == 8123 and data["token"] == "t-env"
    assert data["library"] == str((tmp_path / "lib").resolve())

    # create_app không truyền home -> dùng app_home() theo env
    app = create_app(library=tmp_path / "lib-create", token="t")
    try:
        assert app.state.services.home == custom
        assert (custom / "logs").is_dir()
    finally:
        app.state.services.search_cache.close_all()


def test_runtime_home_fallbacks(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVEL_HARNESS_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localapp"))
    assert app_home() == tmp_path / "localapp" / "NovelHarness"
    assert (tmp_path / "localapp" / "NovelHarness").is_dir()

    # NOVEL_HARNESS_HOME rỗng/toàn khoảng trắng -> fallback LOCALAPPDATA
    for blank in ("", "   "):
        monkeypatch.setenv("NOVEL_HARNESS_HOME", blank)
        assert app_home() == tmp_path / "localapp" / "NovelHarness"

    # Không có LOCALAPPDATA -> ~/.novelharness
    monkeypatch.delenv("NOVEL_HARNESS_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    fake_home = tmp_path / "fakehome"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert app_home() == fake_home / ".novelharness"
    assert (fake_home / ".novelharness").is_dir()
    assert runtime_path() == fake_home / ".novelharness" / "runtime.json"


def test_runtime_explicit_home_does_not_require_existing_dir(tmp_path):
    target = tmp_path / "chua" / "ton" / "tai"
    assert runtime_path(target) == target / "runtime.json"
    assert read_runtime(target) is None
    assert not target.exists()


# ---------------------------------------------------------------------------
# ServerState / LockManager / SearchCache
# ---------------------------------------------------------------------------


def test_create_app_initializes_state(tmp_path):
    home = tmp_path / "home"
    lib = tmp_path / "lib"
    client_factory = lambda cfg, role: object()  # noqa: E731
    probe = lambda url: "ok"  # noqa: E731
    app = create_app(
        library=lib,
        token="tok",
        home=home,
        client_factory=client_factory,
        ollama_probe=probe,
    )
    services = app.state.services
    try:
        assert isinstance(services, ServerState)
        assert isinstance(services.library, Library)
        assert services.library.root == lib
        assert lib.is_dir()
        assert services.token == "tok"
        assert services.home == home
        assert home.is_dir() and (home / "logs").is_dir()
        assert services.client_factory is client_factory
        assert services.ollama_probe is probe
        assert isinstance(services.locks, LockManager)
        assert isinstance(services.search_cache, SearchCache)
        # docs/openapi bị tắt
        assert app.docs_url is None
        assert app.redoc_url is None
        assert app.openapi_url is None
        # CORS tắt: không có header access-control-allow-origin
        with TestClient(app) as client:
            resp = client.get("/health", headers={"Origin": "http://evil.example"})
            assert resp.status_code == 200
            assert "access-control-allow-origin" not in resp.headers
            resp = client.options(
                "/api/library",
                headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
            )
            assert "access-control-allow-origin" not in resp.headers
    finally:
        services.search_cache.close_all()


def test_lock_manager_basic_and_release_safety():
    locks = LockManager()
    lock = locks.lock_for("truyen-a")
    assert lock is locks.lock_for("truyen-a")
    assert lock is not locks.lock_for("truyen-b")
    assert hasattr(lock, "acquire") and hasattr(lock, "release")
    assert not locks.is_locked("truyen-a")

    # release khi chưa giữ là no-op an toàn
    locks.release("truyen-a")
    locks.release("chua-tung-co")
    assert not locks.is_locked("truyen-a")

    with locks.hold("truyen-a"):
        assert locks.is_locked("truyen-a")
        assert locks.try_acquire("truyen-a") is False
        # release() không được phá khoá đang do hold() giữ
        locks.release("truyen-a")
        assert locks.is_locked("truyen-a")
        assert locks.try_acquire("truyen-a") is False
    assert not locks.is_locked("truyen-a")

    # hold() nhả khoá kể cả khi thân ném lỗi
    with pytest.raises(RuntimeError):
        with locks.hold("truyen-a"):
            assert locks.is_locked("truyen-a")
            raise RuntimeError("lỗi trong vùng khoá")
    assert not locks.is_locked("truyen-a")

    # try_acquire / release
    assert locks.try_acquire("truyen-b") is True
    assert locks.is_locked("truyen-b")
    assert locks.try_acquire("truyen-b") is False
    locks.release("truyen-b")
    assert not locks.is_locked("truyen-b")
    locks.release("truyen-b")  # nhả lần nữa vẫn an toàn
    assert not locks.is_locked("truyen-b")
    assert locks.try_acquire("truyen-b") is True
    locks.release("truyen-b")


def test_lock_manager_try_acquire_release_across_threads():
    locks = LockManager()
    assert locks.try_acquire("s") is True
    entered = threading.Event()

    def worker():
        with locks.hold("s"):
            entered.set()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        # hold() trong luồng khác phải chờ tới khi try_acquire được nhả
        assert not entered.wait(0.15)
        locks.release("s")
        assert entered.wait(2.0)
    finally:
        locks.release("s")
        t.join(2.0)
    assert not t.is_alive()
    assert not locks.is_locked("s")


def test_search_cache_lru_evicts_and_closes(tmp_path):
    cache = SearchCache()
    opened: list[SearchIndex] = []

    def cfg(slug: str):
        return SimpleNamespace(cache_dir=tmp_path / f"cache-{slug}")

    def assert_closed(index: SearchIndex):
        with pytest.raises(sqlite3.ProgrammingError):
            index.conn.execute("SELECT 1")

    try:
        idx_a = cache.get("a", cfg("a"))
        assert isinstance(idx_a, SearchIndex)
        assert idx_a.db_path == tmp_path / "cache-a" / "search.sqlite"
        assert idx_a.db_path.is_file()
        opened.append(idx_a)
        # cùng slug -> cùng instance, không mở lại
        assert cache.get("a", cfg("a")) is idx_a

        idx_b = cache.get("b", cfg("b"))
        idx_c = cache.get("c", cfg("c"))
        idx_d = cache.get("d", cfg("d"))
        opened.extend([idx_b, idx_c, idx_d])

        # Chạm a -> a thành mới nhất, b thành cũ nhất
        assert cache.get("a", cfg("a")) is idx_a
        idx_e = cache.get("e", cfg("e"))
        opened.append(idx_e)

        # Vượt quá 4 -> evict + close b (cũ nhất)
        assert_closed(idx_b)
        for idx in (idx_a, idx_c, idx_d, idx_e):
            assert idx.conn.execute("SELECT 1").fetchone()[0] == 1

        # Mở lại b -> tạo instance mới, evict + close c (cũ nhất lúc này)
        idx_b2 = cache.get("b", cfg("b"))
        opened.append(idx_b2)
        assert idx_b2 is not idx_b
        assert_closed(idx_c)
        for idx in (idx_a, idx_d, idx_e, idx_b2):
            assert idx.conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        cache.close_all()

    for idx in opened:
        assert_closed(idx)

    # Sau close_all, get cùng slug mở instance mới
    reopened = cache.get("a", cfg("a"))
    try:
        assert reopened is not idx_a
        assert reopened.conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        cache.close_all()
    assert_closed(reopened)
    cache.close_all()  # gọi lại lần nữa vẫn an toàn


# ---------------------------------------------------------------------------
# CLI serve
# ---------------------------------------------------------------------------


def test_cli_serve_parser_defaults():
    parser = cli.build_parser()
    args = parser.parse_args(["serve"])
    assert args.command == "serve"
    assert args.port == 8765
    assert args.library == str(Path.home() / "Documents" / "NovelHarness")
    assert args.token is None
    assert args.home is None

    args = parser.parse_args(
        ["serve", "--port", "9001", "--library", "D:/ThuVien", "--token", "abc", "--home", "D:/Home"]
    )
    assert (args.port, args.library, args.token, args.home) == (
        9001, "D:/ThuVien", "abc", "D:/Home",
    )
    assert "serve" in cli._COMMANDS


def test_cli_serve_runs_uvicorn_and_writes_runtime(tmp_path, monkeypatch, capsys):
    calls = {}
    fake_uvicorn = types.ModuleType("uvicorn")

    def fake_run(app, **kwargs):
        calls["app"] = app
        calls.update(kwargs)

    fake_uvicorn.run = fake_run
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    lib = tmp_path / "lib"
    home = tmp_path / "home"
    code = cli.main([
        "serve", "--port", "8799", "--token", "tok-cli",
        "--library", str(lib), "--home", str(home),
    ])
    assert code == 0
    out = capsys.readouterr().out
    assert "http://127.0.0.1:8799" in out
    assert "tok-cli" in out
    rt = home / "runtime.json"
    assert str(rt) in out

    assert lib.is_dir()
    data = read_runtime(home)
    assert data["port"] == 8799
    assert data["token"] == "tok-cli"
    assert data["library"] == str(lib.resolve())
    assert data["version"] == __version__

    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == 8799
    assert calls["log_level"] == "info"
    services = calls["app"].state.services
    try:
        assert services.token == "tok-cli"
        assert services.library.root == lib
        assert services.home == home
    finally:
        services.search_cache.close_all()


def test_cli_serve_autogenerates_token_when_omitted(tmp_path, monkeypatch, capsys):
    calls = {}
    fake_uvicorn = types.ModuleType("uvicorn")
    fake_uvicorn.run = lambda app, **kwargs: calls.update(app=app, **kwargs)
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    home = tmp_path / "home"
    code = cli.main([
        "serve", "--library", str(tmp_path / "lib"), "--home", str(home),
    ])
    assert code == 0
    capsys.readouterr()
    data = read_runtime(home)
    token = data["token"]
    assert isinstance(token, str) and len(token) >= 20
    services = calls["app"].state.services
    try:
        assert services.token == token
    finally:
        services.search_cache.close_all()


def test_cli_serve_missing_deps_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    code = cli.main([
        "serve", "--library", str(tmp_path / "lib"), "--home", str(tmp_path / "home"),
    ])
    out = capsys.readouterr().out
    assert code == 1
    assert 'Thiếu fastapi/uvicorn. Cài bằng: pip install -e ".[server]"' in out
    assert not (tmp_path / "lib").exists()
    assert not (tmp_path / "home").exists()
