"""Test route cốt truyện/chương/tìm kiếm/pending: outline, beats, chapters, draft, report."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from conftest_server import server_env  # noqa: E402,F401 - fixture cho pytest
from conftest import add_chapter, write_beat  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from novelharness.checks import CheckResult, Issue, render_report  # noqa: E402
from novelharness.finalize import save_pending  # noqa: E402
from novelharness.frontmatter import Doc, dump_text, read_doc, write_doc  # noqa: E402
from novelharness.library import Library  # noqa: E402
from novelharness.notes import create_note  # noqa: E402
from novelharness.retrieval import SearchIndex  # noqa: E402
from novelharness.server.app import create_app  # noqa: E402

TODAY = date.today().isoformat()


def _assert_error(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert set(err) == {"code", "message", "detail"}
    assert err["code"] == code
    assert isinstance(err["message"], str) and err["message"]
    return err


def _project_root(env) -> Path:
    return env.library_root / env.slug


def _story_root(env) -> Path:
    return _project_root(env) / "story"


def _base(env) -> str:
    return f"/api/stories/{env.slug}"


def _history_files(env, suffix: str) -> list[Path]:
    history = (_project_root(env) / ".harness" / "history")
    if not history.is_dir():
        return []
    return sorted(p for p in history.iterdir() if p.name.endswith(suffix))


# ---------------------------------------------------------------------------
# Outline
# ---------------------------------------------------------------------------


def test_outline_scaffold_defaults_and_missing_dirs(server_env):
    env = server_env
    base = _base(env)

    resp = env.client.get(f"{base}/outline", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"arcs", "chapters", "progress"}
    assert len(data["arcs"]) == 1
    arc = data["arcs"][0]
    assert set(arc) == {"slug", "title", "meta", "body", "path"}
    assert arc["slug"] == "arc-01"
    assert arc["title"] == "Arc 1"
    assert arc["meta"] == {"title": "Arc 1"}
    assert arc["path"] == "outline/arcs/arc-01.md"
    assert "# Arc 1" in arc["body"]
    assert "(Mô tả diễn biến chính của arc 1.)" in arc["body"]
    assert data["chapters"] == []
    assert data["progress"] == {"planned": 0, "final": 0, "total": 0}

    # Thiếu/thư mục rỗng + file hỏng/tên không hợp lệ không làm sập outline.
    arcs_dir = _story_root(env) / "outline" / "arcs"
    (arcs_dir / "arc-01.md").unlink()
    (arcs_dir / "Bad Name.md").write_text("---\ntitle: X\n---\n\nx\n", encoding="utf-8")
    (arcs_dir / "corrupt.md").write_text("---\ntitle: [\n---\n\nx\n", encoding="utf-8")
    resp = env.client.get(f"{base}/outline", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "arcs": [],
        "chapters": [],
        "progress": {"planned": 0, "final": 0, "total": 0},
    }

    # Thiếu hẳn thư mục outline/arcs và outline/chapters vẫn trả rỗng.
    (arcs_dir / "Bad Name.md").unlink()
    (arcs_dir / "corrupt.md").unlink()
    arcs_dir.rmdir()
    (arcs_dir.parent / "chapters").rmdir()
    resp = env.client.get(f"{base}/outline", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["arcs"] == []
    assert resp.json()["chapters"] == []
    assert resp.json()["progress"] == {"planned": 0, "final": 0, "total": 0}


def test_outline_chapters_progress_titles_status_and_arc_slug(server_env):
    env = server_env
    base = _base(env)
    project = _project_root(env)

    # Seed nhiều dạng chương/beat qua module core.
    write_beat(project, 1, "Beat một", "Lâm Thanh", ["Bến Cảng"], "1. Mở đầu.", arc=1, status="final")
    write_beat(project, 2, "Beat hai", "Lâm Thanh", ["Bến Cảng"], "1. Tiếp.", arc=None, status="planned")
    add_chapter(project, 1, "Chính thức một", "Nội dung một.")
    # Chương 3 chỉ có beat dạng chuỗi arc trỏ tới file arc-01; chương 4 chỉ có official.
    p3 = _story_root(env) / "outline" / "chapters" / "ch-003.beats.md"
    write_doc(
        p3,
        Doc(
            {"chapter": 3, "title": "Beat ba", "pov": "Minh", "target_words": 1800,
             "status": "planned", "arc": "arc-01.md"},
            "1. Ba.",
        ),
    )
    add_chapter(project, 4, "Chính thức bốn", "Nội dung bốn.")
    # Chương 5 chỉ có draft, beat không có -> title rơi về mặc định "Chương 5".
    write_doc(
        _story_root(env) / "chapters" / "ch-005.draft.md",
        Doc({"chapter": 5, "title": "Nháp năm", "status": "draft"}, "Nháp."),
    )
    # File tên không hợp lệ bị bỏ qua.
    (_story_root(env) / "chapters" / "ch-abc.md").write_text("x", encoding="utf-8")
    (_story_root(env) / "outline" / "chapters" / "ch-007.beats.txt").write_text("x", encoding="utf-8")

    resp = env.client.get(f"{base}/outline", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [a["slug"] for a in data["arcs"]] == ["arc-01"]
    assert data["progress"] == {"planned": 3, "final": 1, "total": 5}
    chapters = data["chapters"]
    assert [c["chapter"] for c in chapters] == [1, 2, 3, 4, 5]
    for c in chapters:
        assert set(c) == {
            "chapter", "title", "status", "has_final", "has_draft", "beat", "arc_slug",
        }
    by_n = {c["chapter"]: c for c in chapters}

    c1 = by_n[1]
    assert c1["title"] == "Beat một"
    assert c1["status"] == "final"
    assert c1["has_final"] is True
    assert c1["has_draft"] is False
    assert set(c1["beat"]) == {"meta", "body", "path"}
    assert c1["beat"]["meta"]["title"] == "Beat một"
    assert c1["beat"]["body"] == "1. Mở đầu."
    assert c1["beat"]["path"] == "outline/chapters/ch-001.beats.md"
    assert c1["arc_slug"] == "arc-01"

    c2 = by_n[2]
    assert c2["title"] == "Beat hai"
    assert c2["status"] == "planned"
    assert c2["has_final"] is False and c2["has_draft"] is False
    assert c2["arc_slug"] is None
    assert c2["beat"]["meta"]["arc"] is None

    c3 = by_n[3]
    assert c3["title"] == "Beat ba"
    assert c3["status"] == "planned"
    assert c3["arc_slug"] == "arc-01"

    c4 = by_n[4]
    assert c4["title"] == "Chính thức bốn"  # không beat -> fallback meta official
    assert c4["status"] == "none"  # không có beat
    assert c4["has_final"] is True
    assert c4["beat"] is None
    assert c4["arc_slug"] is None

    c5 = by_n[5]
    assert c5["title"] == "Chương 5"  # outline chỉ fallback beat/final
    assert c5["status"] == "none"
    assert c5["has_draft"] is True
    assert c5["beat"] is None

    # Beat thiếu status mặc định planned; arc int không dương -> null.
    p6 = _story_root(env) / "outline" / "chapters" / "ch-006.beats.md"
    write_doc(p6, Doc({"chapter": 6, "title": "", "arc": 0, "status": "draft"}, "1. Sáu."))
    p7 = _story_root(env) / "outline" / "chapters" / "ch-007.beats.md"
    write_doc(p7, Doc({"chapter": 7, "arc": "arc-99"}, "1. Bảy."))
    data = env.client.get(f"{base}/outline", headers=env.headers).json()
    assert data["progress"] == {"planned": 5, "final": 1, "total": 7}
    by_n = {c["chapter"]: c for c in data["chapters"]}
    assert by_n[6]["status"] == "planned"
    assert by_n[6]["title"] == "Chương 6"
    assert by_n[6]["arc_slug"] is None
    assert by_n[7]["status"] == "planned"
    assert by_n[7]["arc_slug"] is None


def test_put_arc_create_update_preserves_meta_and_validates(server_env):
    env = server_env
    base = _base(env)

    resp = env.client.put(
        f"{base}/outline/arcs/arc-02",
        headers=env.headers,
        json={
            "title": "Arc 2",
            "body": "# Arc 2\n\nNội dung arc hai.\n",
            "meta": {"description": "Mô tả hai", "custom_key": 123},
        },
    )
    assert resp.status_code == 200, resp.text
    arc = resp.json()
    assert set(arc) == {"slug", "title", "meta", "body", "path"}
    assert arc["slug"] == "arc-02"
    assert arc["title"] == "Arc 2"
    assert arc["meta"] == {"title": "Arc 2", "description": "Mô tả hai", "custom_key": 123}
    assert arc["body"] == "# Arc 2\n\nNội dung arc hai.\n"
    assert arc["path"] == "outline/arcs/arc-02.md"

    arc_path = _story_root(env) / "outline" / "arcs" / "arc-02.md"
    assert arc_path.is_file()
    doc = read_doc(arc_path)
    assert doc.meta == arc["meta"]
    assert doc.body == arc["body"]

    # rebuild_index được gọi sau khi ghi arc.
    index_text = (env.library_root / env.slug / "story" / "index.md").read_text(encoding="utf-8")
    assert "outline/arcs/arc-02.md" in index_text

    # Cập nhật giữ key lạ cũ, ghi đè title/description/body.
    resp = env.client.put(
        f"{base}/outline/arcs/arc-02",
        headers=env.headers,
        json={"title": "Arc 2 mới", "body": "# Mới\n", "meta": {"description": "Mới"}},
    )
    assert resp.status_code == 200, resp.text
    arc = resp.json()
    assert arc["title"] == "Arc 2 mới"
    assert arc["meta"] == {"title": "Arc 2 mới", "description": "Mới", "custom_key": 123}
    assert arc["body"] == "# Mới\n"
    assert read_doc(arc_path).meta == arc["meta"]

    # Arc mới không meta -> chỉ có title.
    resp = env.client.put(
        f"{base}/outline/arcs/arc-03",
        headers=env.headers,
        json={"title": "Arc 3", "body": "Thân arc 3."},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta"] == {"title": "Arc 3"}

    listing = env.client.get(f"{base}/outline", headers=env.headers).json()
    assert [a["slug"] for a in listing["arcs"]] == ["arc-01", "arc-02", "arc-03"]

    # Validation.
    bad_payloads = [
        {"body": "x"},  # thiếu title
        {"title": "", "body": "x"},
        {"title": "   ", "body": "x"},
        {"title": 123, "body": "x"},
        {"title": "X"},  # thiếu body
        {"title": "X", "body": 123},
        {"title": "X", "body": "x", "meta": ["không phải dict"]},
        {"title": "X", "body": "x", "meta": "chuỗi"},
    ]
    for payload in bad_payloads:
        _assert_error(
            env.client.put(f"{base}/outline/arcs/arc-04", headers=env.headers, json=payload),
            422,
            "du_lieu_khong_hop_le",
        )
    assert not (_story_root(env) / "outline" / "arcs" / "arc-04.md").exists()
    _assert_error(
        env.client.put(f"{base}/outline/arcs/Bad_Slug", headers=env.headers,
                       json={"title": "X", "body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.put(f"{base}/outline/arcs/arc-04", headers=env.headers, json=["không phải dict"]),
        422,
        "yeu_cau_khong_hop_le",
    )


# ---------------------------------------------------------------------------
# Beats
# ---------------------------------------------------------------------------


def test_beats_get_put_defaults_validation_and_official_untouched(server_env):
    env = server_env
    base = _base(env)
    project = _project_root(env)

    # Có sẵn chương chính thức: PUT beat không được đổi file này.
    add_chapter(project, 1, "Chính thức", "Nội dung chính thức gốc.")
    official_path = _story_root(env) / "chapters" / "ch-001.md"
    official_before = official_path.read_bytes()

    resp = env.client.get(f"{base}/outline/chapters/1/beats", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "chapter": 1,
        "exists": False,
        "path": "outline/chapters/ch-001.beats.md",
        "meta": {"chapter": 1, "title": "", "pov": "", "target_words": 2000, "status": "planned"},
        "body": "",
    }

    resp = env.client.put(
        f"{base}/outline/chapters/1/beats",
        headers=env.headers,
        json={
            "body": "1. Mở đầu.\n2. Kết.",
            "meta": {
                "title": "Lá thư",
                "pov": "Lâm Thanh",
                "entities": ["Lâm Thanh", "Bến Cảng"],
                "arc": 1,
                "custom": "giữ",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    beat = resp.json()
    assert set(beat) == {"chapter", "exists", "path", "meta", "body"}
    assert beat["chapter"] == 1
    assert beat["exists"] is True
    assert beat["path"] == "outline/chapters/ch-001.beats.md"
    assert beat["body"] == "1. Mở đầu.\n2. Kết."
    assert beat["meta"] == {
        "chapter": 1,
        "title": "Lá thư",
        "pov": "Lâm Thanh",
        "target_words": 2000,
        "status": "planned",
        "entities": ["Lâm Thanh", "Bến Cảng"],
        "arc": 1,
        "custom": "giữ",
    }
    beat_path = _story_root(env) / "outline" / "chapters" / "ch-001.beats.md"
    assert beat_path.is_file()
    assert read_doc(beat_path).meta == beat["meta"]
    assert read_doc(beat_path).body == beat["body"]
    assert official_path.read_bytes() == official_before
    assert not (_story_root(env) / "chapters" / "ch-001.draft.md").exists()

    # GET đọc lại đúng dữ liệu đã ghi.
    got = env.client.get(f"{base}/outline/chapters/1/beats", headers=env.headers)
    assert got.status_code == 200, got.text
    assert got.json() == beat

    # Cập nhật giữ meta cũ + key lạ, chapter luôn bị ép = n.
    resp = env.client.put(
        f"{base}/outline/chapters/1/beats",
        headers=env.headers,
        json={
            "body": "1. Đổi.",
            "meta": {"target_words": 2500, "status": "final", "chapter": 99},
        },
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["body"] == "1. Đổi."
    assert updated["meta"]["chapter"] == 1
    assert updated["meta"]["target_words"] == 2500
    assert updated["meta"]["status"] == "final"
    assert updated["meta"]["title"] == "Lá thư"
    assert updated["meta"]["pov"] == "Lâm Thanh"
    assert updated["meta"]["custom"] == "giữ"
    assert official_path.read_bytes() == official_before

    # PUT beat mới chỉ meta tối thiểu -> nhận mặc định.
    resp = env.client.put(
        f"{base}/outline/chapters/2/beats",
        headers=env.headers,
        json={"body": "1. Hai.", "meta": {"title": "Hai"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta"] == {
        "chapter": 2,
        "title": "Hai",
        "pov": "",
        "target_words": 2000,
        "status": "planned",
    }

    # Validation.
    _assert_error(
        env.client.get(f"{base}/outline/chapters/0/beats", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.get(f"{base}/outline/chapters/-2/beats", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.get(f"{base}/outline/chapters/abc/beats", headers=env.headers),
        422,
        "yeu_cau_khong_hop_le",
    )
    beat2_before = (_story_root(env) / "outline" / "chapters" / "ch-002.beats.md").read_bytes()
    bad_payloads = [
        {"meta": {}},
        {"body": 123},
        {"body": None},
        {"body": "x", "meta": []},
        {"body": "x", "meta": "chuỗi"},
        {"body": "x", "meta": {"target_words": 0}},
        {"body": "x", "meta": {"target_words": -5}},
        {"body": "x", "meta": {"target_words": "2000"}},
        {"body": "x", "meta": {"target_words": True}},
        {"body": "x", "meta": {"target_words": 1.5}},
        {"body": "x", "meta": {"status": "draft"}},
        {"body": "x", "meta": {"status": ""}},
        {"body": "x", "meta": {"status": 1}},
        {"body": "x", "meta": {"entities": "Lâm Thanh"}},
        {"body": "x", "meta": {"entities": ["Lâm Thanh", 1]}},
        {"body": "x", "meta": {"entities": None}},
    ]
    for payload in bad_payloads:
        _assert_error(
            env.client.put(f"{base}/outline/chapters/2/beats", headers=env.headers, json=payload),
            422,
            "du_lieu_khong_hop_le",
        )
    assert (_story_root(env) / "outline" / "chapters" / "ch-002.beats.md").read_bytes() == beat2_before
    _assert_error(
        env.client.put(f"{base}/outline/chapters/0/beats", headers=env.headers,
                       json={"body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.put(f"{base}/outline/chapters/2/beats", headers=env.headers,
                       json=["không phải dict"]),
        422,
        "yeu_cau_khong_hop_le",
    )
    assert not (_story_root(env) / "outline" / "chapters" / "ch-003.beats.md").exists()

    # Beat file hỏng khi GET -> 422 rõ ràng, không 500.
    corrupt = _story_root(env) / "outline" / "chapters" / "ch-004.beats.md"
    corrupt.write_text("---\ntitle: [\n---\n\nx\n", encoding="utf-8")
    _assert_error(
        env.client.get(f"{base}/outline/chapters/4/beats", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


# ---------------------------------------------------------------------------
# Chapters / report / pending
# ---------------------------------------------------------------------------


def _seed_chapter_fixture(env):
    project = _project_root(env)
    story, cfg = env.library.open_story(env.slug)

    # Chương 1: beat + official + draft; title lấy từ beat; words ưu tiên draft.
    write_beat(project, 1, "Beat một", "Lâm Thanh", ["Bến Cảng"], "1. Mở đầu.", arc=1, status="final")
    add_chapter(project, 1, "Chính thức một", "Một hai ba bốn năm.")
    write_doc(
        story.draft(1),
        Doc({"chapter": 1, "title": "Nháp một", "status": "draft", "words": 2}, "Hai từ"),
    )
    write_text = render_report(
        CheckResult(1, "ok", [], ["cảnh báo 1"]),
        ["chapters/ch-001.md", "state/summary.md"],
    )
    story.report(1).write_text(write_text, encoding="utf-8")

    # Chương 2: chỉ draft; report can_sua.
    write_doc(
        story.draft(2),
        Doc({"chapter": 2, "title": "Nháp hai", "status": "draft", "words": 3}, "Một hai ba"),
    )
    issue = Issue("code", "do_dai", "trích đoạn", "quá ngắn", "viết thêm")
    story.report(2).write_text(
        render_report(CheckResult(2, "can_sua", [issue], []), ["chapters/ch-002.draft.md"]),
        encoding="utf-8",
    )

    # Chương 3: chỉ beat, chưa có nháp/chính thức.
    write_beat(project, 3, "Beat ba", "Lâm Thanh", [], "1. Ba.", arc=2, status="planned")

    # Chương 4: chỉ official; report hỏng.
    add_chapter(project, 4, "Chính thức bốn", "Một hai ba bốn năm sáu.")
    story.report(4).write_text("---\nconclusion: [\n---\n\nhỏng\n", encoding="utf-8")

    note1 = create_note(
        story, cfg.cache_dir,
        {"id": "y-tuong-1", "title": "Ý tưởng chương một",
         "linked_chapters": [1], "body": "Ghi chú cho chương một."},
    )
    create_note(
        story, cfg.cache_dir,
        {"id": "y-tuong-2", "title": "Ý tưởng chương hai",
         "linked_chapters": [2], "body": "Ghi chú cho chương hai."},
    )
    save_pending(
        cfg.cache_dir,
        {
            "2": ["state/threads.md", "state/summary.md"],
            "1": ["state/summary.md"],
            "10": ["state/changelog.md"],
        },
    )
    return story, cfg, note1


def test_chapters_list_with_reports_and_pending(server_env):
    env = server_env
    base = _base(env)
    _seed_chapter_fixture(env)

    resp = env.client.get(f"{base}/chapters", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"chapters", "max_chapter", "pending"}
    assert data["max_chapter"] == 4
    assert data["pending"] == ["1", "2", "10"]
    chapters = data["chapters"]
    assert [c["chapter"] for c in chapters] == [1, 2, 3, 4]
    for c in chapters:
        assert set(c) == {
            "chapter", "title", "has_draft", "has_official", "status", "words",
            "has_report", "report_conclusion", "pending",
        }
    by_n = {c["chapter"]: c for c in chapters}

    assert by_n[1] == {
        "chapter": 1,
        "title": "Beat một",
        "has_draft": True,
        "has_official": True,
        "status": "final",
        "words": 2,  # ưu tiên draft
        "has_report": True,
        "report_conclusion": "ok",
        "pending": True,
    }
    assert by_n[2] == {
        "chapter": 2,
        "title": "Nháp hai",  # fallback meta draft
        "has_draft": True,
        "has_official": False,
        "status": "draft",
        "words": 3,
        "has_report": True,
        "report_conclusion": "can_sua",
        "pending": True,
    }
    assert by_n[3] == {
        "chapter": 3,
        "title": "Beat ba",
        "has_draft": False,
        "has_official": False,
        "status": "none",
        "words": 0,
        "has_report": False,
        "report_conclusion": None,
        "pending": False,
    }
    assert by_n[4] == {
        "chapter": 4,
        "title": "Chính thức bốn",
        "has_draft": False,
        "has_official": True,
        "status": "final",
        "words": 6,
        "has_report": False,  # report hỏng
        "report_conclusion": None,
        "pending": False,
    }


def test_chapter_detail_beat_draft_official_report_notes_pending(server_env):
    env = server_env
    base = _base(env)
    _story, _cfg, note1 = _seed_chapter_fixture(env)
    story_root = _story_root(env)

    resp = env.client.get(f"{base}/chapters/1", headers=env.headers)
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert set(detail) == {
        "chapter", "title", "beat", "draft", "official", "report", "notes", "pending",
    }
    assert detail["chapter"] == 1
    assert detail["title"] == "Beat một"

    assert set(detail["beat"]) == {"meta", "body"}
    assert detail["beat"]["meta"]["title"] == "Beat một"
    assert detail["beat"]["body"] == "1. Mở đầu."

    assert set(detail["draft"]) == {"meta", "body", "words", "path"}
    assert detail["draft"]["path"] == "chapters/ch-001.draft.md"
    assert detail["draft"]["body"] == "Hai từ"
    assert detail["draft"]["words"] == 2
    assert detail["draft"]["meta"]["title"] == "Nháp một"

    assert set(detail["official"]) == {"meta", "body", "words", "path"}
    assert detail["official"]["path"] == "chapters/ch-001.md"
    assert detail["official"]["body"] == "Một hai ba bốn năm."
    assert detail["official"]["words"] == 5
    assert detail["official"]["meta"]["title"] == "Chính thức một"

    report = detail["report"]
    assert set(report) == {"checked", "conclusion", "issues", "warnings", "context_sources"}
    assert report["checked"] == TODAY
    assert report["conclusion"] == "ok"
    assert report["issues"] == []
    assert report["warnings"] == ["cảnh báo 1"]
    assert report["context_sources"] == ["chapters/ch-001.md", "state/summary.md"]

    assert len(detail["notes"]) == 1
    note = detail["notes"][0]
    assert set(note) == {
        "id", "title", "linked_characters", "linked_chapters", "linked_events",
        "updated", "body", "path",
    }
    assert note["id"] == note1.id == "y-tuong-1"
    assert note["title"] == "Ý tưởng chương một"
    assert note["linked_chapters"] == [1]
    assert note["body"] == "Ghi chú cho chương một."
    assert note["path"] == "notes/y-tuong-1.md"
    assert detail["pending"] == ["state/summary.md"]

    # Chương 2: title fallback draft, report can_sua, note riêng, pending nhiều path.
    d2 = env.client.get(f"{base}/chapters/2", headers=env.headers).json()
    assert d2["title"] == "Nháp hai"
    assert d2["beat"] is None
    assert d2["official"] is None
    assert d2["draft"]["words"] == 3
    assert d2["report"]["conclusion"] == "can_sua"
    assert len(d2["report"]["issues"]) == 1
    issue = d2["report"]["issues"][0]
    assert set(issue) == {"source", "kind", "excerpt", "message", "suggestion"}
    assert issue["source"] == "code" and issue["kind"] == "do_dai"
    assert issue["excerpt"] == "trích đoạn"
    assert issue["message"] == "quá ngắn"
    assert issue["suggestion"] == "viết thêm"
    assert [n["id"] for n in d2["notes"]] == ["y-tuong-2"]
    assert d2["pending"] == ["state/threads.md", "state/summary.md"]

    # Chương 3: chỉ beat.
    d3 = env.client.get(f"{base}/chapters/3", headers=env.headers).json()
    assert d3["title"] == "Beat ba"
    assert d3["draft"] is None and d3["official"] is None and d3["report"] is None
    assert d3["notes"] == [] and d3["pending"] == []

    # Chương 4: report hỏng -> null; chương 5 không có gì vẫn trả object.
    d4 = env.client.get(f"{base}/chapters/4", headers=env.headers).json()
    assert d4["report"] is None
    d5 = env.client.get(f"{base}/chapters/5", headers=env.headers).json()
    assert d5 == {
        "chapter": 5,
        "title": "Chương 5",
        "beat": None,
        "draft": None,
        "official": None,
        "report": None,
        "notes": [],
        "pending": [],
    }

    # n không hợp lệ.
    _assert_error(env.client.get(f"{base}/chapters/0", headers=env.headers),
                  422, "du_lieu_khong_hop_le")
    _assert_error(env.client.get(f"{base}/chapters/-1", headers=env.headers),
                  422, "du_lieu_khong_hop_le")
    _assert_error(env.client.get(f"{base}/chapters/abc", headers=env.headers),
                  422, "yeu_cau_khong_hop_le")

    # GET report: hợp lệ trả payload; thiếu/hỏng trả 404.
    rep = env.client.get(f"{base}/chapters/1/report", headers=env.headers)
    assert rep.status_code == 200, rep.text
    assert rep.json() == report
    rep2 = env.client.get(f"{base}/chapters/2/report", headers=env.headers)
    assert rep2.status_code == 200, rep2.text
    assert rep2.json()["conclusion"] == "can_sua"
    assert rep2.json()["context_sources"] == ["chapters/ch-002.draft.md"]
    for n in (3, 4):
        _assert_error(
            env.client.get(f"{base}/chapters/{n}/report", headers=env.headers),
            404,
            "khong_tim_thay",
        )
    _assert_error(
        env.client.get(f"{base}/chapters/0/report", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )

    # Pending endpoint.
    assert env.client.get(f"{base}/chapters/1/pending", headers=env.headers).json() == {
        "chapter": 1,
        "paths": ["state/summary.md"],
    }
    assert env.client.get(f"{base}/chapters/2/pending", headers=env.headers).json() == {
        "chapter": 2,
        "paths": ["state/threads.md", "state/summary.md"],
    }
    assert env.client.get(f"{base}/chapters/3/pending", headers=env.headers).json() == {
        "chapter": 3,
        "paths": [],
    }
    _assert_error(
        env.client.get(f"{base}/chapters/0/pending", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    assert story_root.is_dir()


# ---------------------------------------------------------------------------
# Draft
# ---------------------------------------------------------------------------


def test_put_draft_create_update_preserve_meta_and_backup(server_env):
    env = server_env
    base = _base(env)
    project = _project_root(env)
    story, _cfg = env.library.open_story(env.slug)

    # Tạo mới từ beat: title fallback beat title, status draft, words đếm đúng.
    write_beat(project, 1, "Lá thư", "Lâm Thanh", ["Bến Cảng"], "1. Beat.", arc=1)
    resp = env.client.put(
        f"{base}/chapters/1/draft",
        headers=env.headers,
        json={"body": "Nội dung nháp đầu tiên."},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert set(payload) == {"meta", "body", "words", "path"}
    assert payload["path"] == "chapters/ch-001.draft.md"
    assert payload["body"] == "Nội dung nháp đầu tiên."
    assert payload["words"] == 5
    assert payload["meta"] == {
        "chapter": 1,
        "title": "Lá thư",
        "status": "draft",
        "words": 5,
    }
    draft_path = _story_root(env) / "chapters" / "ch-001.draft.md"
    assert draft_path.is_file()
    written = read_doc(draft_path)
    assert written.meta == payload["meta"]
    assert written.body == payload["body"]
    assert not (_story_root(env) / "chapters" / "ch-001.md").exists()

    # Không beat, không title -> "Chương n".
    resp = env.client.put(
        f"{base}/chapters/3/draft", headers=env.headers, json={"body": "Ba"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta"]["title"] == "Chương 3"
    assert resp.json()["words"] == 1

    # Gửi title -> dùng title; lần sau không gửi title -> giữ title cũ trong meta.
    resp = env.client.put(
        f"{base}/chapters/2/draft",
        headers=env.headers,
        json={"body": "Hai từ", "title": "Tựa đề mới"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["meta"]["title"] == "Tựa đề mới"
    assert resp.json()["words"] == 2
    resp = env.client.put(
        f"{base}/chapters/2/draft", headers=env.headers, json={"body": "Ba từ mới"}
    )
    assert resp.status_code == 200, resp.text
    data2 = resp.json()
    assert data2["meta"]["title"] == "Tựa đề mới"
    assert data2["meta"]["status"] == "draft"
    assert data2["meta"]["words"] == 3
    assert data2["body"] == "Ba từ mới"

    # Sửa draft có meta lạ: giữ key lạ, backup bản cũ, không đổi official.
    add_chapter(project, 4, "Chính thức bốn", "Chính thức giữ nguyên.")
    official_path = _story_root(env) / "chapters" / "ch-004.md"
    official_before = official_path.read_bytes()
    old_doc = Doc(
        {"chapter": 4, "title": "Cũ", "pov": "Lâm Thanh", "custom_key": "giữ tôi",
         "status": "draft", "words": 1},
        "Một",
    )
    write_doc(story.draft(4), old_doc)
    old_bytes = story.draft(4).read_bytes()

    resp = env.client.put(
        f"{base}/chapters/4/draft",
        headers=env.headers,
        json={"body": "Hai ba", "title": "Mới"},
    )
    assert resp.status_code == 200, resp.text
    data4 = resp.json()
    assert data4["meta"] == {
        "chapter": 4,
        "title": "Mới",
        "pov": "Lâm Thanh",
        "custom_key": "giữ tôi",
        "status": "draft",
        "words": 2,
    }
    assert data4["body"] == "Hai ba"
    assert data4["words"] == 2
    assert read_doc(story.draft(4)).meta == data4["meta"]
    assert official_path.read_bytes() == official_before
    backups = _history_files(env, "ch-004.draft.md")
    assert backups, "phải có backup draft cũ trong .harness/history"
    assert backups[-1].read_bytes() == old_bytes

    # Validation: không sửa file khi lỗi.
    draft2_before = story.draft(2).read_bytes()
    bad_payloads = [
        {},
        {"body": 123},
        {"body": None},
        {"body": "x", "title": 123},
        {"body": "x", "title": ["a"]},
    ]
    for payload in bad_payloads:
        _assert_error(
            env.client.put(f"{base}/chapters/2/draft", headers=env.headers, json=payload),
            422,
            "du_lieu_khong_hop_le",
        )
    assert story.draft(2).read_bytes() == draft2_before
    _assert_error(
        env.client.put(f"{base}/chapters/2/draft", headers=env.headers, json=["x"]),
        422,
        "yeu_cau_khong_hop_le",
    )
    _assert_error(
        env.client.put(f"{base}/chapters/0/draft", headers=env.headers, json={"body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.put(f"{base}/chapters/-3/draft", headers=env.headers, json={"body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )

    # Draft hiện có hỏng -> 422, không ghi đè mất dữ liệu.
    corrupt = story.draft(6)
    corrupt.write_text("---\ntitle: [\n---\n\nhỏng\n", encoding="utf-8")
    corrupt_before = corrupt.read_bytes()
    _assert_error(
        env.client.put(f"{base}/chapters/6/draft", headers=env.headers, json={"body": "x"}),
        422,
        "du_lieu_khong_hop_le",
    )
    assert corrupt.read_bytes() == corrupt_before


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def _seed_search_fixture(env):
    project = _project_root(env)
    story, cfg = env.library.open_story(env.slug)
    add_chapter(project, 1, "Mở đầu", "Rồng lửa bay qua bến cảng.")
    write_doc(
        story.draft(2),
        Doc({"chapter": 2, "title": "Nháp hai", "status": "draft"}, "Rồng trong bản nháp."),
    )
    create_note(
        story, cfg.cache_dir,
        {"id": "ghi-chu-rong", "title": "Ghi chú rồng", "body": "Ghi chú về rồng."},
    )
    write_beat(project, 2, "Hai", "Lâm Thanh", [], "1. Rồng xuất hiện.", arc=1)
    return story, cfg


def test_search_lexical_canon_filter_validation_and_reindex(server_env):
    env = server_env
    base = _base(env)
    _seed_search_fixture(env)

    resp = env.client.get(f"{base}/search", headers=env.headers, params={"q": "rồng"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"results", "warning"}
    assert data["warning"] is None
    results = data["results"]
    paths = {r["path"] for r in results}
    assert "chapters/ch-001.md" in paths
    assert "chapters/ch-002.draft.md" in paths
    assert "notes/ghi-chu-rong.md" in paths
    assert "outline/chapters/ch-002.beats.md" in paths
    by_path = {r["path"]: r for r in results}
    for item in results:
        assert set(item) == {"path", "title", "kind", "snippet", "score", "is_canon"}
        assert isinstance(item["snippet"], str) and item["snippet"]
        assert isinstance(item["score"], (int, float))
    assert by_path["chapters/ch-001.md"]["is_canon"] is True
    assert by_path["chapters/ch-001.md"]["kind"] == "chapter"
    assert by_path["chapters/ch-002.draft.md"]["is_canon"] is False
    assert by_path["chapters/ch-002.draft.md"]["kind"] == "draft"
    assert by_path["notes/ghi-chu-rong.md"]["is_canon"] is False
    assert by_path["notes/ghi-chu-rong.md"]["kind"] == "note"

    # include_noncanon=false chỉ trả canon.
    resp = env.client.get(
        f"{base}/search",
        headers=env.headers,
        params={"q": "rồng", "include_noncanon": "false"},
    )
    assert resp.status_code == 200, resp.text
    canon_results = resp.json()["results"]
    assert canon_results, "phải còn kết quả canon"
    assert all(r["is_canon"] is True for r in canon_results)
    canon_paths = {r["path"] for r in canon_results}
    assert "chapters/ch-001.md" in canon_paths
    assert "chapters/ch-002.draft.md" not in canon_paths
    assert "notes/ghi-chu-rong.md" not in canon_paths
    assert "outline/chapters/ch-002.beats.md" not in canon_paths

    # limit kẹp 1..50.
    resp = env.client.get(
        f"{base}/search", headers=env.headers, params={"q": "rồng", "limit": "0"}
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["results"]) == 1
    resp = env.client.get(
        f"{base}/search", headers=env.headers, params={"q": "rồng", "limit": "100"}
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["results"]) >= 3
    _assert_error(
        env.client.get(
            f"{base}/search", headers=env.headers, params={"q": "rồng", "limit": "abc"}
        ),
        422,
        "yeu_cau_khong_hop_le",
    )

    # q rỗng/thiếu -> 422.
    for params in ({"q": ""}, {"q": "   "}, {}):
        _assert_error(
            env.client.get(f"{base}/search", headers=env.headers, params=params),
            422,
            "du_lieu_khong_hop_le",
        )

    # Ghi file mới sau lần search trước -> ensure tăng dần tự thấy (lazy).
    story = _project_root(env) / "story"
    note_path = story / "notes" / "ghi-chu-ky-la.md"
    note_path.write_text(
        dump_text(Doc({"title": "Kỳ lạ", "linked_chapters": [], "updated": TODAY}, "Một ghi chú kỳ lạ.")),
        encoding="utf-8",
    )
    resp = env.client.get(f"{base}/search", headers=env.headers, params={"q": "kỳ lạ"})
    assert resp.status_code == 200, resp.text
    assert "notes/ghi-chu-ky-la.md" in {r["path"] for r in resp.json()["results"]}

    # Reindex trả số chunk.
    resp = env.client.post(f"{base}/search/reindex", headers=env.headers)
    assert resp.status_code == 200, resp.text
    reindexed = resp.json()
    assert set(reindexed) == {"chunks"}
    assert isinstance(reindexed["chunks"], int) and reindexed["chunks"] >= 4
    resp = env.client.get(f"{base}/search", headers=env.headers, params={"q": "rồng"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["results"]

    # Thiếu token -> 401; truyện lạ -> 404.
    assert env.client.get(f"{base}/search", params={"q": "rồng"}).status_code == 401
    _assert_error(
        env.client.get("/api/stories/khong-co/search", headers=env.headers, params={"q": "x"}),
        404,
        "khong_tim_thay",
    )


# ---------------------------------------------------------------------------
# Auth + shutdown
# ---------------------------------------------------------------------------


def test_story_routes_require_token(server_env):
    env = server_env
    base = _base(env)
    assert env.client.get(f"{base}/outline").status_code == 401
    assert env.client.get(f"{base}/outline/chapters/1/beats").status_code == 401
    assert env.client.get(f"{base}/chapters").status_code == 401
    assert env.client.get(f"{base}/chapters/1").status_code == 401
    assert env.client.get(f"{base}/chapters/1/report").status_code == 401
    assert env.client.get(f"{base}/chapters/1/pending").status_code == 401
    assert env.client.get(f"{base}/search", params={"q": "x"}).status_code == 401
    assert env.client.post(f"{base}/search/reindex").status_code == 401
    assert env.client.put(
        f"{base}/outline/arcs/arc-02", json={"title": "X", "body": "x"}
    ).status_code == 401
    assert env.client.put(f"{base}/chapters/1/draft", json={"body": "x"}).status_code == 401


def test_app_shutdown_closes_search_cache(tmp_path, monkeypatch):
    library_root = tmp_path / "lib"
    library = Library(str(library_root))
    card = library.create_story("Truyện Shutdown", "Tiền đề")
    app = create_app(library=library_root, token="tok", home=tmp_path / "home")

    closed: list[object] = []
    original_close = SearchIndex.close

    def spy_close(self):
        closed.append(self)
        original_close(self)

    monkeypatch.setattr(SearchIndex, "close", spy_close)

    with TestClient(app) as client:
        resp = client.get(
            f"/api/stories/{card.slug}/search",
            headers={"X-Novel-Token": "tok"},
            params={"q": "Arc"},
        )
        assert resp.status_code == 200, resp.text
        _story, cfg = library.open_story(card.slug)
        index = app.state.services.search_cache.get(card.slug, cfg)
        assert isinstance(index, SearchIndex)
        closed.clear()

    # Thoát TestClient -> shutdown event gọi close_all -> đóng SearchIndex trong cache.
    assert index in closed
    fresh = app.state.services.search_cache.get(card.slug, cfg)
    try:
        assert fresh is not index
    finally:
        fresh.close()
        app.state.services.search_cache.close_all()
