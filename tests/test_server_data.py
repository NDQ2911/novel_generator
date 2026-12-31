"""Test route dữ liệu server: entities, states, threads, events, notes."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from conftest_server import server_env  # noqa: E402,F401 - fixture cho pytest

from novelharness.frontmatter import read_doc, write_doc  # noqa: E402
from novelharness.server import routes_data  # noqa: E402
from novelharness.state_files import STATE_FIELDS  # noqa: E402

LAM_ENCODED = "L%C3%A2m%20Thanh"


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


def _write_chapter(env, n: int, *, draft: bool = False) -> Path:
    chapters = _story_root(env) / "chapters"
    chapters.mkdir(parents=True, exist_ok=True)
    name = f"ch-{n:03d}.draft.md" if draft else f"ch-{n:03d}.md"
    path = chapters / name
    path.write_text(f"# Chương {n}\n", encoding="utf-8")
    return path


def _set_stale_threshold(env, value: int) -> None:
    cfg = _project_root(env) / "config.toml"
    text = cfg.read_text(encoding="utf-8")
    old = "stale_thread_chapters = 15"
    assert old in text
    cfg.write_text(text.replace(old, f"stale_thread_chapters = {value}"), encoding="utf-8")


def _create_character(env, name: str, **extra) -> dict:
    payload = {"type": "character", "name": name, **extra}
    resp = env.client.post(f"{_base(env)}/entities", headers=env.headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


def test_entities_create_list_detail_and_duplicate(server_env):
    env = server_env
    base = _base(env)

    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={
            "type": "character",
            "name": "Lâm Thanh",
            "aliases": ["Thanh"],
            "status": "alive",
            "description": "Mô tả",
            "tinh_cach": "Điềm tĩnh",
            "dac_diem": ["nhớ dai"],
            "body": "# Lâm Thanh\n\nThân.",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert set(data) == {"entity", "warnings"}
    assert data["warnings"] == []
    entity = data["entity"]
    assert set(entity) == {"slug", "type", "name", "meta", "body", "state", "warnings"}
    assert entity["slug"] == "lam-thanh"
    assert entity["type"] == "character"
    assert entity["name"] == "Lâm Thanh"
    assert entity["body"] == "# Lâm Thanh\n\nThân."
    assert entity["warnings"] == []
    assert entity["meta"] == {
        "type": "character",
        "name": "Lâm Thanh",
        "aliases": ["Thanh"],
        "status": "alive",
        "description": "Mô tả",
        "tinh_cach": "Điềm tĩnh",
        "dac_diem": ["nhớ dai"],
    }
    assert entity["state"] == {
        "name": "Lâm Thanh",
        "fields": {field: "—" for field in STATE_FIELDS},
        "updated_chapter": 0,
    }
    entity_path = _story_root(env) / "bible" / "characters" / "lam-thanh.md"
    assert entity_path.is_file()

    # Tạo character tự thêm mục state vào /states
    resp = env.client.get(f"{base}/states", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"states": [entity["state"]], "warnings": []}

    # Tạo loại khác (aliases dạng chuỗi đơn được chuẩn hoá thành list)
    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={
            "type": "location",
            "name": "Bến Cảng",
            "aliases": "Cảng",
            "description": "Cảng",
        },
    )
    assert resp.status_code == 201, resp.text
    loc = resp.json()["entity"]
    assert loc["slug"] == "ben-cang"
    assert loc["type"] == "location"
    assert loc["body"] == "# Bến Cảng\n"
    assert loc["meta"] == {
        "type": "location",
        "name": "Bến Cảng",
        "aliases": ["Cảng"],
        "status": "draft",
        "description": "Cảng",
    }
    assert loc["state"] is None
    resp = env.client.get(f"{base}/states", headers=env.headers)
    assert [s["name"] for s in resp.json()["states"]] == ["Lâm Thanh"]

    # Trùng tên cùng loại -> 409; khác loại được phép
    _assert_error(
        env.client.post(
            f"{base}/entities",
            headers=env.headers,
            json={"type": "character", "name": "Lâm Thanh"},
        ),
        409,
        "xung_dot",
    )
    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={"type": "location", "name": "Lâm Thanh"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["entity"]["slug"] == "lam-thanh-2"

    # Validate qua core -> 422
    for bad in (
        {"type": "monster", "name": "X"},
        {"type": "character"},
        {"type": "character", "name": "   "},
    ):
        _assert_error(
            env.client.post(f"{base}/entities", headers=env.headers, json=bad),
            422,
            "du_lieu_khong_hop_le",
        )
    _assert_error(
        env.client.post(f"{base}/entities", headers=env.headers, json=["không phải dict"]),
        422,
        "yeu_cau_khong_hop_le",
    )

    # Danh sách + lọc type
    resp = env.client.get(f"{base}/entities", headers=env.headers)
    assert resp.status_code == 200, resp.text
    listing = resp.json()
    assert set(listing) == {"entities", "warnings"}
    assert listing["warnings"] == []
    assert [e["name"] for e in listing["entities"]] == [
        "Lâm Thanh",
        "Bến Cảng",
        "Lâm Thanh",
    ]
    assert [e["type"] for e in listing["entities"]] == ["character", "location", "location"]
    assert [e["slug"] for e in listing["entities"]] == ["lam-thanh", "ben-cang", "lam-thanh-2"]
    assert listing["entities"][0]["state"]["name"] == "Lâm Thanh"
    assert listing["entities"][1]["state"] is None
    assert listing["entities"][2]["state"] is None
    chars = env.client.get(f"{base}/entities?type=character", headers=env.headers).json()
    assert [e["slug"] for e in chars["entities"]] == ["lam-thanh"]
    locs = env.client.get(f"{base}/entities?type=location", headers=env.headers).json()
    assert [e["slug"] for e in locs["entities"]] == ["ben-cang", "lam-thanh-2"]
    _assert_error(
        env.client.get(f"{base}/entities?type=monster", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.get(f"{base}/entities?type=", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )

    # Chi tiết entity
    detail = env.client.get(f"{base}/entities/lam-thanh", headers=env.headers)
    assert detail.status_code == 200, detail.text
    detail_data = detail.json()
    assert set(detail_data) == {
        "slug", "type", "name", "meta", "body", "state", "events", "notes",
    }
    assert detail_data["slug"] == "lam-thanh"
    assert detail_data["state"] == entity["state"]
    assert detail_data["events"] == []
    assert detail_data["notes"] == []
    _assert_error(
        env.client.get(f"{base}/entities/khong-co", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.get(f"{base}/entities/Lam-Thanh", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


def test_entity_update_preserves_unknown_keys_and_renames_state(server_env):
    env = server_env
    base = _base(env)
    created = _create_character(env, "Lâm Thanh", aliases=["Thanh"])
    assert created["entity"]["slug"] == "lam-thanh"

    entity_path = _story_root(env) / "bible" / "characters" / "lam-thanh.md"
    doc = read_doc(entity_path)
    doc.meta["custom_note"] = "giữ tôi"
    write_doc(entity_path, doc)

    resp = env.client.put(
        f"{base}/entities/lam-thanh",
        headers=env.headers,
        json={"name": "  Lâm Thanh Mới  "},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"entity", "warnings"}
    entity = data["entity"]
    assert entity["name"] == "Lâm Thanh Mới"
    assert entity["slug"] == "lam-thanh"
    assert entity["meta"]["custom_note"] == "giữ tôi"
    assert entity["meta"]["aliases"] == ["Thanh"]
    assert entity["state"]["name"] == "Lâm Thanh Mới"
    assert entity_path.is_file()

    # File frontmatter giữ key lạ; state heading đổi tên, không còn heading cũ
    on_disk = read_doc(entity_path)
    assert on_disk.meta["custom_note"] == "giữ tôi"
    assert on_disk.meta["name"] == "Lâm Thanh Mới"
    state_text = (_story_root(env) / "state" / "character-states.md").read_text(
        encoding="utf-8"
    )
    assert "### Lâm Thanh Mới" in state_text
    assert "### Lâm Thanh\n" not in state_text
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert [s["name"] for s in listed["states"]] == ["Lâm Thanh Mới"]

    # Cập nhật các field meta/body khác, vẫn giữ key lạ
    resp = env.client.put(
        f"{base}/entities/lam-thanh",
        headers=env.headers,
        json={
            "aliases": ["LT"],
            "status": "archived",
            "description": "Mô tả mới",
            "tinh_cach": "Lạnh",
            "dac_diem": "ít nói",
            "body": "# Thân mới\n",
        },
    )
    assert resp.status_code == 200, resp.text
    entity = resp.json()["entity"]
    assert entity["meta"]["aliases"] == ["LT"]
    assert entity["meta"]["status"] == "archived"
    assert entity["meta"]["description"] == "Mô tả mới"
    assert entity["meta"]["tinh_cach"] == "Lạnh"
    assert entity["meta"]["dac_diem"] == ["ít nói"]
    assert entity["meta"]["custom_note"] == "giữ tôi"
    assert entity["body"] == "# Thân mới\n"
    assert read_doc(entity_path).meta["custom_note"] == "giữ tôi"

    # Tên rỗng -> 422; trùng tên nhân vật khác -> 409
    _assert_error(
        env.client.put(
            f"{base}/entities/lam-thanh", headers=env.headers, json={"name": "   "}
        ),
        422,
        "du_lieu_khong_hop_le",
    )
    _create_character(env, "Trần Minh")
    _assert_error(
        env.client.put(
            f"{base}/entities/lam-thanh", headers=env.headers, json={"name": "Trần Minh"}
        ),
        409,
        "xung_dot",
    )
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert [s["name"] for s in listed["states"]] == ["Lâm Thanh Mới", "Trần Minh"]
    _assert_error(
        env.client.put(
            f"{base}/entities/khong-co", headers=env.headers, json={"name": "X"}
        ),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.put(
            f"{base}/entities/Bad_Slug", headers=env.headers, json={"name": "X"}
        ),
        422,
        "du_lieu_khong_hop_le",
    )


def test_entity_detail_includes_events_and_notes(server_env):
    env = server_env
    base = _base(env)
    _create_character(env, "Lâm Thanh", aliases=["Thanh"])
    _create_character(env, "Trần Minh")

    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={"type": "location", "name": "Bến Cảng"},
    )
    assert resp.status_code == 201, resp.text

    resp = env.client.post(
        f"{base}/events",
        headers=env.headers,
        json={
            "id": "su-kien-an-danh",
            "title": "Sự kiện ẩn danh",
            "chapter": 2,
            "participants": [
                {"name": "Thanh", "importance": "main"},
                {"name": "Bến Cảng", "importance": "mentioned"},
            ],
        },
    )
    assert resp.status_code == 201, resp.text

    resp = env.client.post(
        f"{base}/notes",
        headers=env.headers,
        json={
            "title": "Ghi chú nhân vật",
            "linked_characters": ["Lâm Thanh"],
            "linked_chapters": [1],
            "linked_events": ["su-kien-an-danh"],
            "body": "Nội dung ghi chú.",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["note"]["id"] == "ghi-chu-nhan-vat"
    resp = env.client.post(
        f"{base}/notes",
        headers=env.headers,
        json={"title": "Ghi chú địa điểm", "linked_characters": ["Bến Cảng"]},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["note"]["id"] == "ghi-chu-dia-diem"

    char_detail = env.client.get(f"{base}/entities/lam-thanh", headers=env.headers)
    assert char_detail.status_code == 200, char_detail.text
    data = char_detail.json()
    assert set(data) == {"slug", "type", "name", "meta", "body", "state", "events", "notes"}
    assert data["events"] == [
        {
            "id": "su-kien-an-danh",
            "title": "Sự kiện ẩn danh",
            "chapter": 2,
            "importance": "main",
        }
    ]
    assert len(data["notes"]) == 1
    note = data["notes"][0]
    assert note["id"] == "ghi-chu-nhan-vat"
    assert note["title"] == "Ghi chú nhân vật"
    assert note["linked_characters"] == ["Lâm Thanh"]
    assert note["linked_chapters"] == [1]
    assert note["linked_events"] == ["su-kien-an-danh"]
    assert note["body"] == "Nội dung ghi chú."
    assert note["path"] == "notes/ghi-chu-nhan-vat.md"
    assert note["updated"] == date.today().isoformat()

    # Loại khác: state/events/notes đều rỗng/null dù tên xuất hiện trong event/note
    loc_detail = env.client.get(f"{base}/entities/ben-cang", headers=env.headers).json()
    assert loc_detail["state"] is None
    assert loc_detail["events"] == []
    assert loc_detail["notes"] == []


def test_entity_delete_moves_to_trash_removes_state_and_warns_refs(server_env):
    env = server_env
    base = _base(env)
    _create_character(env, "Lâm Thanh")
    assert len(env.client.get(f"{base}/states", headers=env.headers).json()["states"]) == 1

    resp = env.client.post(
        f"{base}/events",
        headers=env.headers,
        json={
            "title": "Bắt cóc",
            "participants": [{"name": "Lâm Thanh", "importance": "main"}],
        },
    )
    assert resp.status_code == 201, resp.text
    resp = env.client.post(
        f"{base}/notes",
        headers=env.headers,
        json={"title": "Ghi chú", "linked_characters": ["Lâm Thanh"]},
    )
    assert resp.status_code == 201, resp.text
    beats_dir = _story_root(env) / "outline" / "chapters"
    beats_dir.mkdir(parents=True, exist_ok=True)
    (beats_dir / "ch-001.beats.md").write_text(
        "---\nchapter: 1\npov: Lâm Thanh\n---\n\n1. Mở đầu\n", encoding="utf-8"
    )

    resp = env.client.delete(f"{base}/entities/lam-thanh", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"slug", "trashed_to", "warnings"}
    assert data["slug"] == "lam-thanh"
    trashed = Path(data["trashed_to"])
    assert trashed.is_file()
    assert trashed.parent == _project_root(env) / ".harness" / "trash"
    assert trashed.name.endswith("lam-thanh.md")
    assert not (_story_root(env) / "bible" / "characters" / "lam-thanh.md").exists()
    assert {"events/evt-bat-coc.md", "notes/ghi-chu.md", "outline/chapters/ch-001.beats.md"} <= set(
        data["warnings"]
    )

    # Mục state của nhân vật bị xoá
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert listed == {"states": [], "warnings": []}
    _assert_error(
        env.client.get(f"{base}/entities/lam-thanh", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    # Xoá lại -> 404
    _assert_error(
        env.client.delete(f"{base}/entities/lam-thanh", headers=env.headers),
        404,
        "khong_tim_thay",
    )


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


def test_states_put_create_partial_marker_and_validation(server_env):
    env = server_env
    base = _base(env)
    _write_chapter(env, 1)
    _write_chapter(env, 5)
    _write_chapter(env, 9, draft=True)  # nháp không tính marker

    resp = env.client.put(
        f"{base}/states/{LAM_ENCODED}",
        headers=env.headers,
        json={"values": {"Vị trí": "Bến Cảng", "Tình trạng": "tỉnh"}},
    )
    assert resp.status_code == 200, resp.text
    expected_fields = {field: "—" for field in STATE_FIELDS}
    expected_fields["Vị trí"] = "Bến Cảng"
    expected_fields["Tình trạng"] = "tỉnh"
    assert resp.json() == {
        "name": "Lâm Thanh",
        "fields": expected_fields,
        "updated_chapter": 5,
    }
    state_path = _story_root(env) / "state" / "character-states.md"
    state_text = state_path.read_text(encoding="utf-8")
    assert "### Lâm Thanh" in state_text
    assert "- Vị trí: Bến Cảng" in state_text
    assert "- Cập nhật đến chương: 5" in state_text
    listed = env.client.get(f"{base}/states", headers=env.headers)
    assert listed.status_code == 200
    assert listed.json() == {
        "states": [
            {
                "name": "Lâm Thanh",
                "fields": expected_fields,
                "updated_chapter": 5,
            }
        ],
        "warnings": [],
    }

    # Cập nhật một phần: giữ nguyên các trường khác
    resp = env.client.put(
        f"{base}/states/{LAM_ENCODED}",
        headers=env.headers,
        json={"values": {"Mục tiêu": "Tìm thư"}},
    )
    assert resp.status_code == 200, resp.text
    partial = resp.json()
    expected_partial = dict(expected_fields)
    expected_partial["Mục tiêu"] = "Tìm thư"
    assert partial == {
        "name": "Lâm Thanh",
        "fields": expected_partial,
        "updated_chapter": 5,
    }

    # Marker không giảm: xoá chương 5 (còn chương 1) rồi sửa -> vẫn giữ marker 5
    (_story_root(env) / "chapters" / "ch-005.md").unlink()
    resp = env.client.put(
        f"{base}/states/{LAM_ENCODED}",
        headers=env.headers,
        json={"values": {"Tình trạng": "tốt hơn"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated_chapter"] == 5
    assert resp.json()["fields"]["Vị trí"] == "Bến Cảng"

    # State mới cho nhân vật khác dùng chương chính thức mới nhất hiện tại (1)
    resp = env.client.put(
        f"{base}/states/Tr%E1%BA%A7n%20Minh",
        headers=env.headers,
        json={"values": {"Vị trí": "Hà Nội"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "name": "Trần Minh",
        "fields": {**{f: "—" for f in STATE_FIELDS}, "Vị trí": "Hà Nội"},
        "updated_chapter": 1,
    }
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert [s["name"] for s in listed["states"]] == ["Lâm Thanh", "Trần Minh"]

    # Field lạ -> 422, không ghi gì (kể cả khi trộn field hợp lệ)
    before = state_path.read_text(encoding="utf-8")
    for values in (
        {"Sở thích": "x"},
        {"Vị trí": "Huế", "Sở thích": "x"},
    ):
        _assert_error(
            env.client.put(
                f"{base}/states/{LAM_ENCODED}",
                headers=env.headers,
                json={"values": values},
            ),
            422,
            "du_lieu_khong_hop_le",
        )
    # Giá trị không phải str -> 422, không ghi gì
    for bad_value in (123, True, False, None, ["x"], {"a": 1}):
        _assert_error(
            env.client.put(
                f"{base}/states/{LAM_ENCODED}",
                headers=env.headers,
                json={"values": {"Vị trí": bad_value}},
            ),
            422,
            "du_lieu_khong_hop_le",
        )
    # Body thiếu/sai values -> 422
    for bad_body in ({}, {"values": []}, {"values": "x"}, {"values": None}):
        _assert_error(
            env.client.put(
                f"{base}/states/{LAM_ENCODED}", headers=env.headers, json=bad_body
            ),
            422,
            "du_lieu_khong_hop_le",
        )
    assert state_path.read_text(encoding="utf-8") == before

    # File state thiếu -> PUT tạo file mới với phần đầu mặc định
    state_path.unlink()
    resp = env.client.put(
        f"{base}/states/Ng%C6%B0%E1%BB%9Di%20M%E1%BB%9Bi",
        headers=env.headers,
        json={"values": {"Vị trí": "Huế"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "name": "Người Mới",
        "fields": {**{f: "—" for f in STATE_FIELDS}, "Vị trí": "Huế"},
        "updated_chapter": 1,
    }
    assert state_path.is_file()
    assert "# Trạng thái nhân vật" in state_path.read_text(encoding="utf-8")
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert [s["name"] for s in listed["states"]] == ["Người Mới"]


def test_states_get_missing_file_is_empty(server_env):
    env = server_env
    state_path = _story_root(env) / "state" / "character-states.md"
    state_path.unlink()
    resp = env.client.get(f"{_base(env)}/states", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"states": [], "warnings": []}


def test_state_docs_raw_and_missing(server_env):
    env = server_env
    base = _base(env)
    summary = _story_root(env) / "state" / "summary.md"
    changelog = _story_root(env) / "state" / "changelog.md"

    summary.unlink()
    changelog.unlink()
    resp = env.client.get(f"{base}/state-docs", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"summary": "", "changelog": ""}

    summary_raw = "# Tóm tắt\n\n## Tóm tắt cô đọng (đến chương 2)\nNội dung.\n"
    changelog_raw = "# Biên niên\n\n## Chương 1\n- Mục một\n- Mục hai\n"
    summary.write_text(summary_raw, encoding="utf-8", newline="\n")
    changelog.write_text(changelog_raw, encoding="utf-8", newline="\n")
    resp = env.client.get(f"{base}/state-docs", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"summary": summary_raw, "changelog": changelog_raw}


# ---------------------------------------------------------------------------
# Threads
# ---------------------------------------------------------------------------

THREADS_SEED = (
    "# Mối dây\n\n"
    "- [ ] T1 | Ai gửi thư | mở ở chương 1\n"
    "- [ ] T2 | Hạn chót | mở ở chương 2 | hạn chương 5\n"
    "- [x] T3 | Đã đóng | mở ở chương 1 | đóng ở chương 2\n"
    "- [ ] T4 | Gia hạn | mở ở chương 1 | hạn chương 3\n"
)


def _seed_threads(env, text: str = THREADS_SEED) -> Path:
    path = _story_root(env) / "state" / "threads.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_threads_get_lists_items_and_warnings(server_env):
    env = server_env
    base = _base(env)
    _write_chapter(env, 6)
    _set_stale_threshold(env, 2)
    path = _seed_threads(env)

    resp = env.client.get(f"{base}/threads", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"current_chapter", "threads", "warnings"}
    assert data["current_chapter"] == 6
    threads = data["threads"]
    assert [t["thread_id"] for t in threads] == ["T1", "T2", "T3", "T4"]
    for item in threads:
        assert set(item) == {
            "thread_id", "text", "opened_chapter", "closed_chapter",
            "han_chuong", "warnings",
        }
    by_id = {t["thread_id"]: t for t in threads}
    assert by_id["T1"]["text"] == "Ai gửi thư"
    assert by_id["T1"]["opened_chapter"] == 1
    assert by_id["T1"]["closed_chapter"] is None
    assert by_id["T1"]["han_chuong"] is None
    assert any("mở quá lâu" in w for w in by_id["T1"]["warnings"])
    # T2: quá hạn chương 5 (hiện 6) + mở quá lâu (age 4 >= 2)
    assert by_id["T2"]["han_chuong"] == 5
    assert any("quá hạn chương 5" in w for w in by_id["T2"]["warnings"])
    assert any("mở quá lâu" in w for w in by_id["T2"]["warnings"])
    assert by_id["T3"]["closed_chapter"] == 2
    assert by_id["T3"]["warnings"] == []
    assert any("quá hạn chương 3" in w for w in by_id["T4"]["warnings"])
    expected_top = [w for t in threads for w in t["warnings"]]
    assert data["warnings"] == expected_top
    assert len(expected_top) == 1 + 2 + 0 + 2

    # File thiếu -> threads rỗng, không lỗi
    path.unlink()
    resp = env.client.get(f"{base}/threads", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"current_chapter": 6, "threads": [], "warnings": []}


def test_threads_patch_close_open_deadline_and_validation(server_env):
    env = server_env
    base = _base(env)
    _write_chapter(env, 6)
    _set_stale_threshold(env, 2)
    path = _seed_threads(env)

    # Đóng T1 -> closed_chapter = chương hiện tại, hết cảnh báo
    resp = env.client.patch(
        f"{base}/threads/T1", headers=env.headers, json={"closed": True}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"thread", "warnings"}
    assert data["thread"]["closed_chapter"] == 6
    assert data["thread"]["han_chuong"] is None
    assert data["thread"]["warnings"] == []
    assert data["warnings"] == []
    assert "- [x] T1 | Ai gửi thư | mở ở chương 1 | đóng ở chương 6" in path.read_text(
        encoding="utf-8"
    )

    # Mở lại T1 -> bỏ đóng, cảnh báo stale trở lại
    resp = env.client.patch(
        f"{base}/threads/T1", headers=env.headers, json={"closed": False}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["thread"]["closed_chapter"] is None
    assert any("mở quá lâu" in w for w in data["thread"]["warnings"])
    assert data["warnings"] == data["thread"]["warnings"]
    assert "- [ ] T1 | Ai gửi thư | mở ở chương 1" in path.read_text(encoding="utf-8")

    # Đổi hạn T4 -> 10 (chưa quá hạn, vẫn stale)
    resp = env.client.patch(
        f"{base}/threads/T4", headers=env.headers, json={"han_chuong": 10}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["thread"]["han_chuong"] == 10
    assert not any("quá hạn" in w for w in data["thread"]["warnings"])
    assert any("mở quá lâu" in w for w in data["thread"]["warnings"])
    assert "hạn chương 10" in path.read_text(encoding="utf-8")

    # Xoá hạn T4 -> null
    resp = env.client.patch(
        f"{base}/threads/T4", headers=env.headers, json={"han_chuong": None}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["thread"]["han_chuong"] is None
    t4_line = next(
        line for line in path.read_text(encoding="utf-8").splitlines() if "T4" in line
    )
    assert t4_line == "- [ ] T4 | Gia hạn | mở ở chương 1"

    # Hạn 0 hợp lệ (>= 0); đóng + đổi hạn cùng lúc
    resp = env.client.patch(
        f"{base}/threads/T2",
        headers=env.headers,
        json={"closed": True, "han_chuong": 0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["thread"]["closed_chapter"] == 6
    assert data["thread"]["han_chuong"] == 0
    assert data["thread"]["warnings"] == []
    assert data["warnings"] == []

    # Mở lại T2 không xoá hạn
    resp = env.client.patch(
        f"{base}/threads/T2", headers=env.headers, json={"closed": False}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["thread"]["closed_chapter"] is None
    assert data["thread"]["han_chuong"] == 0
    assert any("quá hạn chương 0" in w for w in data["thread"]["warnings"])

    # Field lạ bị bỏ qua (không đổi gì)
    before = path.read_text(encoding="utf-8")
    resp = env.client.patch(
        f"{base}/threads/T3", headers=env.headers, json={"khong_biet": 1}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["thread"]["closed_chapter"] == 2
    assert data["thread"]["warnings"] == []
    assert path.read_text(encoding="utf-8") == before

    # Giá trị không hợp lệ -> 422, file giữ nguyên
    before = path.read_text(encoding="utf-8")
    for bad in (
        {"han_chuong": -1},
        {"han_chuong": True},
        {"han_chuong": False},
        {"han_chuong": "5"},
        {"han_chuong": 2.5},
        {"closed": "true"},
        {"closed": 1},
        {"closed": 0},
    ):
        _assert_error(
            env.client.patch(f"{base}/threads/T4", headers=env.headers, json=bad),
            422,
            "du_lieu_khong_hop_le",
        )
    assert path.read_text(encoding="utf-8") == before

    # tid không tồn tại -> 200 kèm cảnh báo, không ghi file
    resp = env.client.patch(
        f"{base}/threads/T99", headers=env.headers, json={"closed": True}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "thread": None,
        "warnings": ["Không tìm thấy mối dây T99."],
    }
    assert path.read_text(encoding="utf-8") == before

    # File thiếu -> tid không tồn tại, không tạo file
    path.unlink()
    resp = env.client.patch(
        f"{base}/threads/T1", headers=env.headers, json={"closed": True}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "thread": None,
        "warnings": ["Không tìm thấy mối dây T1."],
    }
    assert not path.exists()


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_events_crud_ordering_position_and_validation(server_env):
    env = server_env
    base = _base(env)
    _write_chapter(env, 1)
    _write_chapter(env, 3)
    _write_chapter(env, 5, draft=True)

    def post_event(payload: dict):
        resp = env.client.post(f"{base}/events", headers=env.headers, json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    b = post_event({"title": "Mở đầu", "chapter": 1, "order": 5})
    _assert_error(
        env.client.post(f"{base}/events", headers=env.headers, json={"chapter": 1}),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.post(f"{base}/events", headers=env.headers, json=["x"]),
        422,
        "yeu_cau_khong_hop_le",
    )
    f = post_event(
        {
            "title": "Draft event",
            "chapter": 2,
            "order": 0,
            "status": "draft",
            "participants": [{"name": "Lâm Thanh", "importance": "boss"}],
        }
    )
    assert f["event"]["status"] == "draft"
    assert f["event"]["participants"] == [{"name": "Lâm Thanh", "importance": "mentioned"}]
    assert any("boss" in w for w in f["warnings"])
    a = post_event(
        {
            "title": "Bắt cóc thần bí",
            "chapter": 3,
            "order": 2,
            "time_label": "Đêm mưa",
            "participants": [
                {"name": "Lâm Thanh", "importance": "main"},
                {"name": "Bến Cảng", "importance": "mentioned"},
            ],
            "status": "canon",
            "body": "Mô tả.",
        }
    )
    post_event({"title": "Cùng chương trước", "chapter": 3, "order": 2})
    post_event({"title": "Cùng chương sau", "chapter": 3, "order": 10})
    post_event({"title": "Chưa gắn chương", "chapter": None, "order": 0})

    assert set(a) == {"event", "warnings"}
    event = a["event"]
    assert set(event) == {
        "id", "title", "chapter", "order", "time_label", "participants",
        "status", "body", "path",
    }
    assert event["id"] == "bat-coc-than-bi"
    assert event["path"] == "events/evt-bat-coc-than-bi.md"
    assert event["time_label"] == "Đêm mưa"
    assert event["body"] == "Mô tả."
    assert (
        _story_root(env) / "events" / "evt-bat-coc-than-bi.md"
    ).is_file()

    resp = env.client.get(f"{base}/events", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"events", "position", "warnings"}
    assert data["warnings"] == []
    assert [e["id"] for e in data["events"]] == [
        "mo-dau",
        "draft-event",
        "bat-coc-than-bi",
        "cung-chuong-truoc",
        "cung-chuong-sau",
        "chua-gan-chuong",
    ]
    for item in data["events"]:
        assert item["path"] == f"events/evt-{item['id']}.md"
    assert data["events"][-1]["chapter"] is None
    assert data["position"] == {
        "current_chapter": 3,
        "draft_chapter": 5,
        "note": "Có nháp chương 5 mới hơn chương chính thức 3.",
    }

    # Bỏ nháp mới hơn -> position không còn draft
    (_story_root(env) / "chapters" / "ch-005.draft.md").unlink()
    position = env.client.get(f"{base}/events", headers=env.headers).json()["position"]
    assert position == {"current_chapter": 3, "draft_chapter": None, "note": ""}

    # PUT một phần giữ các field khác
    resp = env.client.put(
        f"{base}/events/bat-coc-than-bi",
        headers=env.headers,
        json={"body": "Thân mới."},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert set(updated) == {"event", "warnings"}
    ev = updated["event"]
    assert ev["title"] == "Bắt cóc thần bí"
    assert ev["chapter"] == 3
    assert ev["order"] == 2
    assert ev["time_label"] == "Đêm mưa"
    assert ev["participants"] == [
        {"name": "Lâm Thanh", "importance": "main"},
        {"name": "Bến Cảng", "importance": "mentioned"},
    ]
    assert ev["status"] == "canon"
    assert ev["body"] == "Thân mới."
    assert ev["path"] == "events/evt-bat-coc-than-bi.md"

    # PUT đầy đủ
    resp = env.client.put(
        f"{base}/events/bat-coc-than-bi",
        headers=env.headers,
        json={
            "title": "Bắt cóc mới",
            "chapter": 4,
            "order": 1,
            "time_label": "Sáng",
            "participants": [{"name": "Lâm Thanh", "importance": "main"}],
            "status": "draft",
            "body": "Đầy đủ.",
        },
    )
    assert resp.status_code == 200, resp.text
    ev = resp.json()["event"]
    assert ev["title"] == "Bắt cóc mới"
    assert ev["chapter"] == 4
    assert ev["order"] == 1
    assert ev["time_label"] == "Sáng"
    assert ev["participants"] == [{"name": "Lâm Thanh", "importance": "main"}]
    assert ev["status"] == "draft"
    assert ev["body"] == "Đầy đủ."
    on_disk = read_doc(_story_root(env) / "events" / "evt-bat-coc-than-bi.md")
    assert on_disk.meta["title"] == "Bắt cóc mới"
    assert on_disk.body == "Đầy đủ."

    _assert_error(
        env.client.put(
            f"{base}/events/bat-coc-than-bi", headers=env.headers, json={"title": "  "}
        ),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.put(
            f"{base}/events/khong-co", headers=env.headers, json={"title": "X"}
        ),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.put(
            f"{base}/events/Bad_Id", headers=env.headers, json={"title": "X"}
        ),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.get(f"{base}/events/khong-co", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.get(f"{base}/events/Bad_Id", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


def test_event_detail_unresolved_participants_and_linked_notes(server_env):
    env = server_env
    base = _base(env)
    _create_character(env, "Lâm Thanh", aliases=["Thanh"])
    _create_character(env, "Trần Minh", aliases=["Minh"])
    _create_character(env, "Người Lạ")
    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={"type": "location", "name": "Bến Cảng"},
    )
    assert resp.status_code == 201, resp.text

    participants = [
        {"name": "Lâm Thanh", "importance": "main"},
        {"name": "Thanh", "importance": "supporting"},
        {"name": "LÂM THANH", "importance": "mentioned"},
        {"name": "Trần Minh", "importance": "supporting"},
        {"name": "Minh", "importance": "mentioned"},
        {"name": "Người Lạ", "importance": "mentioned"},
        {"name": "Bến Cảng", "importance": "mentioned"},
        {"name": "Không Có", "importance": "mentioned"},
    ]
    resp = env.client.post(
        f"{base}/events",
        headers=env.headers,
        json={"id": "phuc-tap", "title": "Sự kiện phức tạp", "chapter": 1, "participants": participants},
    )
    assert resp.status_code == 201, resp.text
    resp = env.client.post(
        f"{base}/notes",
        headers=env.headers,
        json={
            "title": "Ghi chú sự kiện",
            "linked_events": ["phuc-tap"],
            "body": "Liên kết sự kiện.",
        },
    )
    assert resp.status_code == 201, resp.text
    resp = env.client.post(
        f"{base}/notes",
        headers=env.headers,
        json={"title": "Ghi chú khác", "body": "Không liên kết."},
    )
    assert resp.status_code == 201, resp.text

    resp = env.client.get(f"{base}/events/phuc-tap", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {
        "id", "title", "chapter", "order", "time_label", "participants",
        "status", "body", "path", "notes", "unresolved_participants",
    }
    assert data["id"] == "phuc-tap"
    assert data["path"] == "events/evt-phuc-tap.md"
    assert data["unresolved_participants"] == ["Bến Cảng", "Không Có"]
    assert len(data["notes"]) == 1
    note = data["notes"][0]
    assert note["id"] == "ghi-chu-su-kien"
    assert note["title"] == "Ghi chú sự kiện"
    assert note["linked_events"] == ["phuc-tap"]
    assert note["body"] == "Liên kết sự kiện."
    assert note["path"] == "notes/ghi-chu-su-kien.md"

    _assert_error(
        env.client.get(f"{base}/events/Bad_Id", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.get(f"{base}/events/khong-co", headers=env.headers),
        404,
        "khong_tim_thay",
    )


def test_events_corrupt_file_warns_and_delete_trash(server_env):
    env = server_env
    base = _base(env)
    resp = env.client.post(
        f"{base}/events",
        headers=env.headers,
        json={"id": "tam", "title": "Tạm"},
    )
    assert resp.status_code == 201, resp.text
    events_dir = _story_root(env) / "events"
    events_dir.mkdir(parents=True, exist_ok=True)
    (events_dir / "evt-hong.md").write_text("không có frontmatter", encoding="utf-8")
    (events_dir / "khong-dung.md").write_text("bỏ qua tôi", encoding="utf-8")

    resp = env.client.get(f"{base}/events", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [e["id"] for e in data["events"]] == ["tam"]
    assert any(w.startswith("evt-hong.md:") for w in data["warnings"])
    assert any("khong-dung.md" in w for w in data["warnings"])

    resp = env.client.delete(f"{base}/events/tam", headers=env.headers)
    assert resp.status_code == 200, resp.text
    deleted = resp.json()
    assert set(deleted) == {"event_id", "trashed_to"}
    assert deleted["event_id"] == "tam"
    trashed = Path(deleted["trashed_to"])
    assert trashed.is_file()
    assert trashed.parent == _project_root(env) / ".harness" / "trash"
    assert trashed.name.endswith("evt-tam.md")
    assert not (events_dir / "evt-tam.md").exists()
    _assert_error(
        env.client.get(f"{base}/events/tam", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.delete(f"{base}/events/tam", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.delete(f"{base}/events/Bad_Id", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


def test_notes_crud_filters_and_linked_chapters(server_env):
    env = server_env
    base = _base(env)

    def post_note(payload: dict):
        resp = env.client.post(f"{base}/notes", headers=env.headers, json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    n1 = post_note(
        {
            "title": "Ý tưởng mở đầu",
            "linked_characters": ["Lâm Thanh"],
            "linked_chapters": [1, 2],
            "linked_events": ["bat-coc"],
            "body": "Nội dung.",
        }
    )
    assert set(n1) == {"note"}
    note1 = n1["note"]
    assert set(note1) == {
        "id", "title", "linked_characters", "linked_chapters",
        "linked_events", "updated", "body", "path",
    }
    assert note1 == {
        "id": "y-tuong-mo-dau",
        "title": "Ý tưởng mở đầu",
        "linked_characters": ["Lâm Thanh"],
        "linked_chapters": [1, 2],
        "linked_events": ["bat-coc"],
        "updated": date.today().isoformat(),
        "body": "Nội dung.",
        "path": "notes/y-tuong-mo-dau.md",
    }
    assert (_story_root(env) / "notes" / "y-tuong-mo-dau.md").is_file()

    # linked_chapters chuỗi số -> int; bool/không phải số bị bỏ qua
    n2 = post_note(
        {
            "title": "Ghi chú chương hai",
            "linked_characters": ["Trần Minh"],
            "linked_chapters": ["2", True, "x", 3],
            "body": "Hai.",
        }
    )
    assert n2["note"]["id"] == "ghi-chu-chuong-hai"
    assert n2["note"]["linked_chapters"] == [2, 3]
    n4 = post_note({"title": "Không liên kết", "body": ""})
    assert n4["note"]["id"] == "khong-lien-ket"
    assert n4["note"]["linked_characters"] == []
    assert n4["note"]["linked_chapters"] == []
    assert n4["note"]["linked_events"] == []

    # Trùng id tường minh -> 409; thiếu title -> 422
    _assert_error(
        env.client.post(
            f"{base}/notes",
            headers=env.headers,
            json={"id": "y-tuong-mo-dau", "title": "Trùng"},
        ),
        409,
        "xung_dot",
    )
    for bad in ({"body": "x"}, {"title": "   "}):
        _assert_error(
            env.client.post(f"{base}/notes", headers=env.headers, json=bad),
            422,
            "du_lieu_khong_hop_le",
        )
    _assert_error(
        env.client.post(f"{base}/notes", headers=env.headers, json=["x"]),
        422,
        "yeu_cau_khong_hop_le",
    )

    # Danh sách
    resp = env.client.get(f"{base}/notes", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data) == {"notes", "warnings"}
    assert data["warnings"] == []
    assert {n["id"] for n in data["notes"]} == {
        "y-tuong-mo-dau",
        "ghi-chu-chuong-hai",
        "khong-lien-ket",
    }
    for item in data["notes"]:
        assert item["path"] == f"notes/{item['id']}.md"

    # Lọc theo character/chapter/event
    def ids(**params):
        resp = env.client.get(f"{base}/notes", headers=env.headers, params=params)
        assert resp.status_code == 200, resp.text
        return [n["id"] for n in resp.json()["notes"]]

    assert ids(character="Lâm Thanh") == ["y-tuong-mo-dau"]
    assert ids(character="Trần Minh") == ["ghi-chu-chuong-hai"]
    assert ids(chapter=2) == ["ghi-chu-chuong-hai", "y-tuong-mo-dau"]
    assert ids(chapter=3) == ["ghi-chu-chuong-hai"]
    assert ids(chapter=1) == ["y-tuong-mo-dau"]
    assert ids(chapter=99) == []
    assert ids(event="bat-coc") == ["y-tuong-mo-dau"]
    assert ids(character="Lâm Thanh", chapter=2, event="bat-coc") == ["y-tuong-mo-dau"]
    assert ids(character="Lâm Thanh", chapter=3) == []

    # chapter query không phải int -> 422
    for bad_chapter in ("abc", "1.5", ""):
        resp = env.client.get(
            f"{base}/notes", headers=env.headers, params={"chapter": bad_chapter}
        )
        _assert_error(resp, 422, "yeu_cau_khong_hop_le")

    # GET chi tiết: note + path ở top-level
    resp = env.client.get(f"{base}/notes/y-tuong-mo-dau", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == note1
    _assert_error(
        env.client.get(f"{base}/notes/khong-co", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.get(f"{base}/notes/Bad_Id", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )

    # PUT một phần giữ field không gửi, updated làm mới
    resp = env.client.put(
        f"{base}/notes/y-tuong-mo-dau",
        headers=env.headers,
        json={"title": "Ý tưởng mới", "linked_chapters": [3, 4], "body": "Thân mới."},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert set(updated) == {"note"}
    upd = updated["note"]
    assert upd["title"] == "Ý tưởng mới"
    assert upd["linked_chapters"] == [3, 4]
    assert upd["linked_characters"] == ["Lâm Thanh"]
    assert upd["linked_events"] == ["bat-coc"]
    assert upd["body"] == "Thân mới."
    assert upd["path"] == "notes/y-tuong-mo-dau.md"
    assert upd["updated"] == date.today().isoformat()
    resp = env.client.put(
        f"{base}/notes/y-tuong-mo-dau",
        headers=env.headers,
        json={"linked_characters": []},
    )
    assert resp.status_code == 200, resp.text
    upd = resp.json()["note"]
    assert upd["linked_characters"] == []
    assert upd["title"] == "Ý tưởng mới"
    assert upd["linked_chapters"] == [3, 4]
    assert upd["body"] == "Thân mới."

    _assert_error(
        env.client.put(
            f"{base}/notes/y-tuong-mo-dau", headers=env.headers, json={"title": "  "}
        ),
        422,
        "du_lieu_khong_hop_le",
    )
    _assert_error(
        env.client.put(
            f"{base}/notes/khong-co", headers=env.headers, json={"title": "X"}
        ),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.put(
            f"{base}/notes/Bad_Id", headers=env.headers, json={"title": "X"}
        ),
        422,
        "du_lieu_khong_hop_le",
    )

    # DELETE -> trash, GET sau đó 404
    resp = env.client.delete(f"{base}/notes/khong-lien-ket", headers=env.headers)
    assert resp.status_code == 200, resp.text
    deleted = resp.json()
    assert set(deleted) == {"note_id", "trashed_to"}
    assert deleted["note_id"] == "khong-lien-ket"
    trashed = Path(deleted["trashed_to"])
    assert trashed.is_file()
    assert trashed.parent == _project_root(env) / ".harness" / "trash"
    assert trashed.name.endswith("khong-lien-ket.md")
    assert not (_story_root(env) / "notes" / "khong-lien-ket.md").exists()
    _assert_error(
        env.client.get(f"{base}/notes/khong-lien-ket", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.delete(f"{base}/notes/khong-lien-ket", headers=env.headers),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.delete(f"{base}/notes/Bad_Id", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )
    assert "khong-lien-ket" not in ids()

    # File hỏng -> cảnh báo, không sập danh sách
    notes_dir = _story_root(env) / "notes"
    (notes_dir / "hong.md").write_text("không có frontmatter", encoding="utf-8")
    resp = env.client.get(f"{base}/notes", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert any(w.startswith("hong.md:") for w in resp.json()["warnings"])


# ---------------------------------------------------------------------------
# Corrupt files & rollback hardening
# ---------------------------------------------------------------------------


def test_entities_list_surfaces_corrupt_file_warnings(server_env):
    env = server_env
    base = _base(env)
    _create_character(env, "Lâm Thanh")
    resp = env.client.post(
        f"{base}/entities",
        headers=env.headers,
        json={"type": "location", "name": "Bến Cảng"},
    )
    assert resp.status_code == 201, resp.text

    chars = _story_root(env) / "bible" / "characters"
    locs = _story_root(env) / "bible" / "locations"
    # Frontmatter thiếu dấu đóng
    (chars / "hong.md").write_text("---\nname: Hỏng\n", encoding="utf-8")
    # Slug không hợp lệ (chữ hoa)
    (chars / "Bad_Slug.md").write_text(
        "---\nname: X\n---\n\n# X\n", encoding="utf-8"
    )
    # index.md và file không phải .md phải bị bỏ qua, không cảnh báo
    (chars / "index.md").write_text("---\n[\n", encoding="utf-8")
    (chars / "ghi-chu.txt").write_text("không phải md", encoding="utf-8")
    # Lỗi YAML ở thư mục loại khác
    (locs / "hong-loc.md").write_text("---\ntitle: [\n---\n", encoding="utf-8")

    resp = env.client.get(f"{base}/entities", headers=env.headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [e["slug"] for e in data["entities"]] == ["lam-thanh", "ben-cang"]
    warnings = data["warnings"]
    assert len(warnings) == 3
    assert any("hong.md" in w for w in warnings)
    assert any("Bad_Slug.md" in w for w in warnings)
    assert any("hong-loc.md" in w for w in warnings)
    assert not any("index.md" in w for w in warnings)
    assert not any("ghi-chu.txt" in w for w in warnings)

    # Lọc type -> chỉ cảnh báo file trong thư mục loại đó
    chars_data = env.client.get(
        f"{base}/entities?type=character", headers=env.headers
    ).json()
    assert [e["slug"] for e in chars_data["entities"]] == ["lam-thanh"]
    assert len(chars_data["warnings"]) == 2
    assert any("hong.md" in w for w in chars_data["warnings"])
    assert any("Bad_Slug.md" in w for w in chars_data["warnings"])
    assert not any("hong-loc.md" in w for w in chars_data["warnings"])

    locs_data = env.client.get(
        f"{base}/entities?type=location", headers=env.headers
    ).json()
    assert [e["slug"] for e in locs_data["entities"]] == ["ben-cang"]
    assert len(locs_data["warnings"]) == 1
    assert "hong-loc.md" in locs_data["warnings"][0]

    _assert_error(
        env.client.get(f"{base}/entities?type=monster", headers=env.headers),
        422,
        "du_lieu_khong_hop_le",
    )


def test_state_put_rolls_back_when_write_raises_or_verification_fails(
    server_env, monkeypatch
):
    env = server_env
    base = _base(env)
    state_path = _story_root(env) / "state" / "character-states.md"
    original = (
        "# Trạng thái nhân vật\n\n"
        "### Cũ\n"
        "- Vị trí: Nhà\n"
        "- Cập nhật đến chương: 2\n"
    )
    state_path.write_text(original, encoding="utf-8", newline="\n")
    original_bytes = state_path.read_bytes()
    real_write = routes_data.write_file_safe

    def _put():
        return env.client.put(
            f"{base}/states/{LAM_ENCODED}",
            headers=env.headers,
            json={"values": {"Vị trí": "X"}},
        )

    # Ghi nội dung không chứa tên mục -> verify sau ghi thất bại -> restore + 422
    def write_without_target(cache_dir, path, text):
        path.write_text(
            "# Trạng thái nhân vật\n\n### Người Khác\n",
            encoding="utf-8",
            newline="\n",
        )

    monkeypatch.setattr(routes_data, "write_file_safe", write_without_target)
    _assert_error(_put(), 422, "du_lieu_khong_hop_le")
    assert state_path.read_bytes() == original_bytes
    listed = env.client.get(f"{base}/states", headers=env.headers).json()
    assert [s["name"] for s in listed["states"]] == ["Cũ"]

    # Ghi frontmatter hỏng -> đọc lại lỗi -> restore + 422
    def write_broken_yaml(cache_dir, path, text):
        path.write_text("---\nname: [\n---\n", encoding="utf-8", newline="\n")

    monkeypatch.setattr(routes_data, "write_file_safe", write_broken_yaml)
    _assert_error(_put(), 422, "du_lieu_khong_hop_le")
    assert state_path.read_bytes() == original_bytes

    # Ghi dở rồi ném lỗi -> restore + ném lại lỗi gốc
    def write_then_raise(cache_dir, path, text):
        path.write_text("rác", encoding="utf-8", newline="\n")
        raise RuntimeError("disk full")

    monkeypatch.setattr(routes_data, "write_file_safe", write_then_raise)
    with pytest.raises(RuntimeError, match="disk full"):
        _put()
    assert state_path.read_bytes() == original_bytes

    # File chưa tồn tại: verify fail -> file mới bị xoá khỏi đĩa
    state_path.unlink()
    monkeypatch.setattr(routes_data, "write_file_safe", write_without_target)
    _assert_error(_put(), 422, "du_lieu_khong_hop_le")
    assert not state_path.exists()

    # Ghi thật hoạt động lại bình thường
    monkeypatch.setattr(routes_data, "write_file_safe", real_write)
    resp = _put()
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "Lâm Thanh"


def test_thread_patch_rolls_back_when_write_raises_or_verification_fails(
    server_env, monkeypatch
):
    env = server_env
    base = _base(env)
    path = _seed_threads(env)
    original_bytes = path.read_bytes()
    real_write = routes_data.write_file_safe

    def _patch():
        return env.client.patch(
            f"{base}/threads/T1", headers=env.headers, json={"closed": True}
        )

    # Ghi nội dung không còn tid -> verify sau ghi thất bại -> restore + 422
    def write_without_target(cache_dir, p, text):
        p.write_text("# Mối dây\n\n", encoding="utf-8", newline="\n")

    monkeypatch.setattr(routes_data, "write_file_safe", write_without_target)
    _assert_error(_patch(), 422, "du_lieu_khong_hop_le")
    assert path.read_bytes() == original_bytes

    # Ghi frontmatter hỏng -> đọc lại lỗi -> restore + 422
    def write_broken_yaml(cache_dir, p, text):
        p.write_text("---\nname: [\n---\n", encoding="utf-8", newline="\n")

    monkeypatch.setattr(routes_data, "write_file_safe", write_broken_yaml)
    _assert_error(_patch(), 422, "du_lieu_khong_hop_le")
    assert path.read_bytes() == original_bytes

    # Ghi dở rồi ném lỗi -> restore + ném lại lỗi gốc
    def write_then_raise(cache_dir, p, text):
        p.write_text("rác", encoding="utf-8", newline="\n")
        raise RuntimeError("disk full")

    monkeypatch.setattr(routes_data, "write_file_safe", write_then_raise)
    with pytest.raises(RuntimeError, match="disk full"):
        _patch()
    assert path.read_bytes() == original_bytes

    # Ghi thật hoạt động lại bình thường
    monkeypatch.setattr(routes_data, "write_file_safe", real_write)
    resp = _patch()
    assert resp.status_code == 200, resp.text
    assert resp.json()["thread"]["closed_chapter"] == 0


def test_corrupt_state_thread_and_docs_handled_gracefully(server_env):
    env = server_env
    base = _base(env)
    _set_stale_threshold(env, 2)
    _write_chapter(env, 3)
    state_path = _story_root(env) / "state" / "character-states.md"
    threads_path = _story_root(env) / "state" / "threads.md"
    summary_path = _story_root(env) / "state" / "summary.md"
    changelog_path = _story_root(env) / "state" / "changelog.md"

    # State: YAML frontmatter hỏng / bytes không phải UTF-8
    for corrupt in (
        "---\nname: [\n---\n\n### Ai Đó\n".encode("utf-8"),
        b"\xff\xfe\x00\x80",
    ):
        state_path.write_bytes(corrupt)
        resp = env.client.get(f"{base}/states", headers=env.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["states"] == []
        assert len(data["warnings"]) == 1
        assert "character-states.md" in data["warnings"][0]
        # PUT trên file hỏng -> 422, không ghi đè file hỏng
        _assert_error(
            env.client.put(
                f"{base}/states/{LAM_ENCODED}",
                headers=env.headers,
                json={"values": {"Vị trí": "X"}},
            ),
            422,
            "du_lieu_khong_hop_le",
        )
        assert state_path.read_bytes() == corrupt

    # Threads: YAML hỏng / không UTF-8 -> rỗng + cảnh báo, không stale warning
    for corrupt in (
        b"---\ntitle: [\n---\n\n- [ ] T1 | X | mo o chuong 1\n",
        b"\xff\xfe\x00\x80",
    ):
        threads_path.write_bytes(corrupt)
        resp = env.client.get(f"{base}/threads", headers=env.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"current_chapter", "threads", "warnings"}
        assert data["current_chapter"] == 3
        assert data["threads"] == []
        assert len(data["warnings"]) == 1
        assert "threads.md" in data["warnings"][0]
        _assert_error(
            env.client.patch(
                f"{base}/threads/T1", headers=env.headers, json={"closed": True}
            ),
            422,
            "du_lieu_khong_hop_le",
        )
        assert threads_path.read_bytes() == corrupt

    # State docs: bytes không hợp lệ -> trả an toàn (không 500), file hợp lệ giữ raw
    summary_path.write_bytes(b"\xff\xfe\x80")
    changelog_raw = "# Biên niên\n\n## Chương 1\n- Mục\n"
    changelog_path.write_text(changelog_raw, encoding="utf-8", newline="\n")
    resp = env.client.get(f"{base}/state-docs", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"summary": "", "changelog": changelog_raw}
    changelog_path.write_bytes(b"\xff\xfe")
    resp = env.client.get(f"{base}/state-docs", headers=env.headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"summary": "", "changelog": ""}


# ---------------------------------------------------------------------------
# Traversal, slug sai, token thiếu
# ---------------------------------------------------------------------------


def test_traversal_and_bad_slugs_rejected(server_env):
    env = server_env
    base = _base(env)

    # Path mã hoá traversal bị guard chặn 422; literal '..' bị normalize -> 404/422
    for path in (
        f"{base}/entities/%2e%2e",
        f"{base}/entities/..%2Fsecret",
        f"{base}/events/%2e%2e",
        f"{base}/events/..%5Cx",
        f"{base}/notes/%2e%2e",
        f"{base}/notes/..%2Fsecret",
        f"{base}/states/%2e%2e",
    ):
        _assert_error(env.client.get(path, headers=env.headers), 422, "du_lieu_khong_hop_le")
    # Lưu ý: HTTP client chuẩn hoá '/entities/..' về '/api/stories/{slug}' (route
    # tổng quan hợp lệ), nên kiểm tra '..' ở các vị trí chuẩn hoá về path không tồn tại.
    for path in (
        f"{base}/entities/../khong-co",
        f"{base}/events/../khong-co",
        f"{base}/notes/../khong-co",
        f"{base}/states/../khong-co",
    ):
        resp = env.client.get(path, headers=env.headers)
        assert resp.status_code in (404, 422), (path, resp.status_code, resp.text)

    # Slug chữ hoa / sai định dạng -> 422
    for path in (
        f"{base}/entities/Bad_Slug",
        f"{base}/events/Bad_Id",
        f"{base}/notes/Bad_Id",
        "/api/stories/Bad_Slug/entities",
    ):
        _assert_error(env.client.get(path, headers=env.headers), 422, "du_lieu_khong_hop_le")

    # Truyện không tồn tại -> 404 trên mọi route dữ liệu
    for suffix in (
        "/entities", "/entities/lam-thanh", "/states", "/state-docs", "/threads",
        "/events", "/events/tam", "/notes", "/notes/tam",
    ):
        _assert_error(
            env.client.get(f"/api/stories/khong-co{suffix}", headers=env.headers),
            404,
            "khong_tim_thay",
        )
    _assert_error(
        env.client.post(
            "/api/stories/khong-co/events",
            headers=env.headers,
            json={"title": "X"},
        ),
        404,
        "khong_tim_thay",
    )
    _assert_error(
        env.client.delete("/api/stories/khong-co/entities/x", headers=env.headers),
        404,
        "khong_tim_thay",
    )


def test_missing_token_401_on_all_data_routes(server_env):
    env = server_env
    base = _base(env)
    expected = {
        "error": {
            "code": "khong_duoc_phep",
            "message": "Thiếu hoặc sai token.",
            "detail": None,
        }
    }
    cases = [
        ("GET", f"{base}/entities", None),
        ("POST", f"{base}/entities", {"type": "character", "name": "X"}),
        ("GET", f"{base}/entities/lam-thanh", None),
        ("PUT", f"{base}/entities/lam-thanh", {"name": "Y"}),
        ("DELETE", f"{base}/entities/lam-thanh", None),
        ("GET", f"{base}/states", None),
        ("PUT", f"{base}/states/{LAM_ENCODED}", {"values": {"Vị trí": "A"}}),
        ("GET", f"{base}/state-docs", None),
        ("GET", f"{base}/threads", None),
        ("PATCH", f"{base}/threads/T1", {"closed": True}),
        ("GET", f"{base}/events", None),
        ("POST", f"{base}/events", {"title": "X"}),
        ("GET", f"{base}/events/tam", None),
        ("PUT", f"{base}/events/tam", {"title": "Y"}),
        ("DELETE", f"{base}/events/tam", None),
        ("GET", f"{base}/notes", None),
        ("POST", f"{base}/notes", {"title": "X"}),
        ("GET", f"{base}/notes/tam", None),
        ("PUT", f"{base}/notes/tam", {"title": "Y"}),
        ("DELETE", f"{base}/notes/tam", None),
    ]
    for method, path, payload in cases:
        resp = env.client.request(method, path, json=payload)
        assert resp.status_code == 401, (method, path, resp.text)
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json() == expected
    # Không có gì bị ghi bởi các request thiếu token
    assert not (_story_root(env) / "events").exists() or not list(
        (_story_root(env) / "events").glob("*.md")
    )
