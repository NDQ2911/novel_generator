from __future__ import annotations

from pathlib import Path

import pytest

import novelharness.entities as entities_mod
import novelharness.filetx as filetx_mod
import novelharness.frontmatter as frontmatter_mod
from conftest import add_chapter, add_entity, setup_basic_story
from novelharness.entities import (
    ENTITY_DIRS,
    EntityRecord,
    character_events,
    character_notes,
    character_state,
    create_entity,
    delete_entity,
    entity_references,
    get_entity,
    list_entities,
    update_entity,
)
from novelharness.errors import ConflictError, NotFoundError, ValidationError
from novelharness.events import create_event
from novelharness.frontmatter import Doc, read_doc, write_doc
from novelharness.notes import Note, create_note
from novelharness.state_files import STATE_FIELDS, parse_character_states
from novelharness.story import Story


def _state_path(project) -> Path:
    return project / "story" / "state" / "character-states.md"


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------

def test_create_entity_all_four_types(project, cfg):
    story = Story(project / "story")
    cases = [
        ("character", "Lâm Thanh", "lam-thanh"),
        ("location", "Bến Cảng", "ben-cang"),
        ("item", "Lá thư", "la-thu"),
        ("faction", "Hội Kín", "hoi-kin"),
    ]
    for kind, name, slug in cases:
        record, warnings = create_entity(story, cfg, {"type": kind, "name": f"  {name}  "})
        assert warnings == []
        assert isinstance(record, EntityRecord)
        assert record.slug == slug
        assert record.type == kind
        assert record.name == name
        assert record.body == f"# {name}\n"

        path = story.root / ENTITY_DIRS[kind] / f"{slug}.md"
        assert path.is_file()
        doc = read_doc(path)
        assert doc.meta == record.meta
        expected_keys = ["type", "name", "aliases", "status", "description"]
        if kind == "character":
            expected_keys += ["tinh_cach", "dac_diem"]
        assert list(doc.meta) == expected_keys
        assert doc.meta["type"] == kind
        assert doc.meta["name"] == name
        assert doc.meta["aliases"] == []
        assert doc.meta["status"] == "draft"
        assert doc.meta["description"] == ""
        if kind == "character":
            assert doc.meta["tinh_cach"] == ""
            assert doc.meta["dac_diem"] == []
        assert doc.body == f"# {name}\n"

    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Lâm Thanh"]
    assert all(state["Lâm Thanh"].fields[f] == "—" for f in STATE_FIELDS)
    assert state["Lâm Thanh"].updated_chapter == 0

    index_text = story.index_md.read_text(encoding="utf-8")
    for kind, _, slug in cases:
        assert f"{ENTITY_DIRS[kind]}/{slug}.md" in index_text


def test_create_entity_optional_fields_and_status_not_validated(project, cfg):
    story = Story(project / "story")
    record, warnings = create_entity(story, cfg, {
        "type": "character",
        "name": "Lâm Thanh",
        "aliases": "  Thanh  ",
        "status": "bị phong ấn kỳ lạ",
        "description": "nữ phóng viên",
        "tinh_cach": "Điềm tĩnh, đa nghi",
        "dac_diem": "nhớ dai",
        "body": "# Lâm Thanh\n\nThân tự do.\n",
    })
    assert warnings == []
    assert record.meta["aliases"] == ["Thanh"]
    assert record.meta["status"] == "bị phong ấn kỳ lạ"
    assert record.meta["description"] == "nữ phóng viên"
    assert record.meta["tinh_cach"] == "Điềm tĩnh, đa nghi"
    assert record.meta["dac_diem"] == ["nhớ dai"]
    assert record.body == "# Lâm Thanh\n\nThân tự do.\n"

    location, _ = create_entity(story, cfg, {
        "type": "location",
        "name": "Bến Cảng",
        "aliases": ["  Cảng  ", "", 5, "Bến"],
        "dac_diem": ["x", " y ", None],
    })
    assert location.meta["aliases"] == ["Cảng", "Bến"]
    assert "tinh_cach" not in location.meta
    assert "dac_diem" not in location.meta

    again = get_entity(story, "lam-thanh")
    assert again.meta["status"] == "bị phong ấn kỳ lạ"
    assert again.body == "# Lâm Thanh\n\nThân tự do.\n"


def test_create_entity_validation_and_duplicate_name(project, cfg):
    story = Story(project / "story")
    with pytest.raises(ValidationError):
        create_entity(story, cfg, {"name": "X"})
    with pytest.raises(ValidationError):
        create_entity(story, cfg, {"type": "monster", "name": "X"})
    with pytest.raises(ValidationError):
        create_entity(story, cfg, {"type": "character", "name": "   "})
    with pytest.raises(ValidationError):
        create_entity(story, cfg, {"type": "character", "name": 123})
    with pytest.raises(ValidationError):
        create_entity(story, cfg, ["not", "a", "dict"])  # type: ignore[arg-type]

    record, _ = create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})
    assert record.slug == "lam-thanh"

    with pytest.raises(ConflictError):
        create_entity(story, cfg, {"type": "character", "name": "  lâm THANH  "})
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Lâm Thanh"]
    assert len(list((story.root / "bible/characters").glob("*.md"))) == 1

    # Same name in a different type is allowed, slug must still be unique across dirs.
    same_name_location, warnings = create_entity(
        story, cfg, {"type": "location", "name": "Lâm Thanh"}
    )
    assert warnings == []
    assert same_name_location.slug == "lam-thanh-2"
    assert (story.root / "bible/locations/lam-thanh-2.md").is_file()
    next_item, _ = create_entity(story, cfg, {"type": "item", "name": "Lâm Thanh"})
    assert next_item.slug == "lam-thanh-3"
    assert get_entity(story, "lam-thanh-2").type == "location"
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Lâm Thanh"]


def test_create_character_state_uses_latest_official_chapter(project, cfg):
    story = Story(project / "story")
    _state_path(project).write_text(
        "# Trạng thái nhân vật\n\n### Người Khác\n- Vị trí: Huế\n"
        "- Cập nhật đến chương: 1\n",
        encoding="utf-8",
        newline="\n",
    )
    add_chapter(project, 2, "Hai")
    add_chapter(project, 5, "Năm")
    write_doc(
        story.root / "chapters" / "ch-007.draft.md",
        Doc({"chapter": 7, "title": "Nháp"}, "Nháp."),
    )

    create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Người Khác", "Lâm Thanh"]
    assert state["Người Khác"].fields["Vị trí"] == "Huế"
    assert state["Lâm Thanh"].updated_chapter == 5
    assert all(state["Lâm Thanh"].fields[f] == "—" for f in STATE_FIELDS)
    assert "- Cập nhật đến chương: 5" in _state_path(project).read_text(encoding="utf-8")

    create_entity(story, cfg, {"type": "character", "name": "Trần Minh"})
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Người Khác", "Lâm Thanh", "Trần Minh"]
    assert state["Trần Minh"].updated_chapter == 5


def test_create_character_creates_state_file_when_missing(project, cfg):
    story = Story(project / "story")
    _state_path(project).unlink()
    create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert state["Lâm Thanh"].updated_chapter == 0
    assert all(state["Lâm Thanh"].fields[f] == "—" for f in STATE_FIELDS)
    create_entity(story, cfg, {"type": "character", "name": "Trần Minh"})
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert list(state) == ["Lâm Thanh", "Trần Minh"]


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------

def test_update_preserves_unknown_meta_and_updates_fields(project, cfg):
    story = Story(project / "story")
    add_entity(
        project,
        "location",
        "ben-cang",
        "Bến Cảng",
        ["Cảng cũ"],
        "khu cảng",
        body="# Bến Cảng\n\nCũ.\n",
        custom_field="giữ nguyên",
        age=30,
    )
    record, warnings = update_entity(story, cfg, "ben-cang", {
        "name": "  Bến Cảng  ",
        "aliases": "Cảng",
        "status": "phá huỷ",
        "description": "khu cảng mới",
        "body": "# Bến Cảng\n\nMới.\n",
        "type": "character",
        "slug": "khac",
        "unknown": "bỏ qua",
    })
    assert warnings == []
    assert record.slug == "ben-cang"
    assert record.type == "location"
    assert record.name == "Bến Cảng"
    assert record.meta["custom_field"] == "giữ nguyên"
    assert record.meta["age"] == 30
    assert "unknown" not in record.meta
    assert record.meta["type"] == "location"
    assert record.meta["aliases"] == ["Cảng"]
    assert record.meta["status"] == "phá huỷ"
    assert record.meta["description"] == "khu cảng mới"
    assert record.body == "# Bến Cảng\n\nMới.\n"
    doc = read_doc(story.root / "bible/locations/ben-cang.md")
    assert doc.meta == record.meta
    assert doc.body == record.body
    assert not list((story.root / "bible/characters").glob("ben-cang*"))

    # Arbitrary status strings are preserved, untouched fields stay as-is.
    record2, _ = update_entity(story, cfg, "ben-cang", {"status": "??? status lạ"})
    assert record2.meta["status"] == "??? status lạ"
    assert record2.meta["custom_field"] == "giữ nguyên"
    assert record2.body == record.body

    before = (story.root / "bible/locations/ben-cang.md").read_bytes()
    with pytest.raises(ValidationError):
        update_entity(story, cfg, "ben-cang", {"name": "   "})
    assert (story.root / "bible/locations/ben-cang.md").read_bytes() == before

    history = cfg.cache_dir / "history"
    backups = [p for p in history.iterdir() if p.name.endswith("-ben-cang.md")]
    assert backups
    assert any(
        "custom_field: giữ nguyên" in p.read_text(encoding="utf-8") for p in backups
    )
    assert "khu cảng mới" in story.index_md.read_text(encoding="utf-8")

    with pytest.raises(NotFoundError):
        update_entity(story, cfg, "khong-co", {"name": "X"})
    with pytest.raises(ValidationError):
        update_entity(story, cfg, "../x", {"name": "X"})


def test_update_character_persists_tinh_cach_dac_diem(project, cfg):
    story = Story(project / "story")
    record, _ = create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})
    state_before = _state_path(project).read_bytes()

    updated, warnings = update_entity(story, cfg, record.slug, {
        "tinh_cach": "Điềm tĩnh, đa nghi",
        "dac_diem": ["nhớ dai", "sợ nước"],
        "description": "nữ phóng viên",
    })
    assert warnings == []
    assert updated.meta["tinh_cach"] == "Điềm tĩnh, đa nghi"
    assert updated.meta["dac_diem"] == ["nhớ dai", "sợ nước"]
    assert updated.meta["description"] == "nữ phóng viên"
    assert updated.meta["aliases"] == []
    assert updated.meta["status"] == "draft"
    doc = read_doc(story.root / "bible/characters/lam-thanh.md")
    assert doc.meta["tinh_cach"] == "Điềm tĩnh, đa nghi"
    assert doc.meta["dac_diem"] == ["nhớ dai", "sợ nước"]
    assert _state_path(project).read_bytes() == state_before

    updated2, _ = update_entity(story, cfg, record.slug, {"dac_diem": "  sợ nước  "})
    assert updated2.meta["dac_diem"] == ["sợ nước"]
    updated3, _ = update_entity(
        story, cfg, record.slug, {"aliases": ["Thanh", " Lâm ca "]}
    )
    assert updated3.meta["aliases"] == ["Thanh", "Lâm ca"]
    assert updated3.meta["tinh_cach"] == "Điềm tĩnh, đa nghi"
    assert _state_path(project).read_bytes() == state_before


def test_update_character_rename_renames_state_heading_with_backup(project, cfg):
    story = setup_basic_story(project)
    updated, warnings = update_entity(story, cfg, "lam-thanh", {"name": "  Lâm Thanh Mới  "})
    assert warnings == []
    assert updated.slug == "lam-thanh"
    assert updated.name == "Lâm Thanh Mới"
    assert (story.root / "bible/characters/lam-thanh.md").is_file()
    assert not (story.root / "bible/characters/lam-thanh-moi.md").exists()

    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert "Lâm Thanh" not in state
    assert "Lâm Thanh Mới" in state
    assert state["Lâm Thanh Mới"].fields["Vị trí"] == "Bến Cảng"
    assert state["Lâm Thanh Mới"].updated_chapter == 1
    assert state["Người Khác"].fields["Vị trí"] == "Hà Nội"

    history = cfg.cache_dir / "history"
    backups = list(history.iterdir())
    state_backups = [p for p in backups if p.name.endswith("-character-states.md")]
    assert state_backups
    assert any("### Lâm Thanh\n" in p.read_text(encoding="utf-8") for p in state_backups)
    entity_backups = [p for p in backups if p.name.endswith("-lam-thanh.md")]
    assert entity_backups
    assert any(
        "name: Lâm Thanh\n" in p.read_text(encoding="utf-8") for p in entity_backups
    )
    assert "Lâm Thanh Mới" in story.index_md.read_text(encoding="utf-8")


def test_rename_character_conflicts_and_state_heading_conflict(project, cfg):
    story = setup_basic_story(project)
    entity_before = (story.root / "bible/characters/tran-minh.md").read_bytes()
    state_before = _state_path(project).read_bytes()

    with pytest.raises(ConflictError):
        update_entity(story, cfg, "tran-minh", {"name": "  lâm thanh  "})
    assert (story.root / "bible/characters/tran-minh.md").read_bytes() == entity_before
    assert _state_path(project).read_bytes() == state_before

    # Same name in another type is not a conflict.
    location, _ = update_entity(story, cfg, "ben-cang", {"name": "Lâm Thanh"})
    assert location.name == "Lâm Thanh"

    # Existing destination state heading blocks a character rename (no partial write).
    state_path = _state_path(project)
    state_path.write_text(
        state_path.read_text(encoding="utf-8").rstrip("\n")
        + "\n\n### Tên Đích\n- Vị trí: Đâu đó\n",
        encoding="utf-8",
        newline="\n",
    )
    entity_before = (story.root / "bible/characters/lam-thanh.md").read_bytes()
    state_before = state_path.read_bytes()
    with pytest.raises(ConflictError):
        update_entity(story, cfg, "lam-thanh", {"name": "Tên Đích"})
    assert (story.root / "bible/characters/lam-thanh.md").read_bytes() == entity_before
    assert state_path.read_bytes() == state_before


def test_rename_without_state_section_updates_entity_only(project, cfg):
    story = setup_basic_story(project)
    add_entity(project, "character", "nguoi-moi", "Người Mới")
    state_before = _state_path(project).read_bytes()

    updated, warnings = update_entity(story, cfg, "nguoi-moi", {"name": "Người Mới Hơn"})
    assert warnings == []
    assert updated.name == "Người Mới Hơn"
    assert read_doc(story.root / "bible/characters/nguoi-moi.md").meta["name"] == "Người Mới Hơn"

    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert "Người Mới" not in state
    assert "Người Mới Hơn" not in state
    assert _state_path(project).read_bytes() == state_before
    history = cfg.cache_dir / "history"
    assert history.is_dir()
    assert not [
        p for p in history.iterdir() if p.name.endswith("-character-states.md")
    ]


def test_update_duplicate_name_only_within_same_type(project, cfg):
    story = setup_basic_story(project)
    record, _ = create_entity(story, cfg, {"type": "location", "name": "Chợ Cũ"})
    with pytest.raises(ConflictError):
        update_entity(story, cfg, record.slug, {"name": "bến cảng"})
    renamed, _ = update_entity(story, cfg, record.slug, {"name": "Trần Minh"})
    assert renamed.name == "Trần Minh"
    same, _ = update_entity(story, cfg, record.slug, {"name": "Trần Minh"})
    assert same.name == "Trần Minh"


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------

def test_delete_character_trashes_file_removes_state_and_warns(project, cfg):
    story = setup_basic_story(project)
    event, _ = create_event(story, cfg.cache_dir, {
        "title": "Cuộc gặp",
        "chapter": 2,
        "participants": [{"name": "Lâm Thanh", "importance": "main"}],
        "body": "Họ gặp nhau.",
    })
    note = create_note(story, cfg.cache_dir, {
        "title": "Ghi chú Lâm Thanh",
        "linked_characters": ["Lâm Thanh"],
    })
    entity_path = story.root / "bible/characters/lam-thanh.md"
    original = entity_path.read_bytes()

    trash_path, warnings = delete_entity(story, cfg, "lam-thanh")

    assert not entity_path.exists()
    assert trash_path.parent == cfg.cache_dir / "trash"
    assert trash_path.name.endswith("-lam-thanh.md")
    assert trash_path.read_bytes() == original

    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert "Lâm Thanh" not in state
    assert "Người Khác" in state

    history = cfg.cache_dir / "history"
    state_backups = [p for p in history.iterdir() if p.name.endswith("-character-states.md")]
    assert any("### Lâm Thanh\n" in p.read_text(encoding="utf-8") for p in state_backups)

    assert warnings == sorted([
        "outline/chapters/ch-002.beats.md",
        f"events/evt-{event.id}.md",
        f"notes/{note.id}.md",
    ])
    index_text = story.index_md.read_text(encoding="utf-8")
    assert "bible/characters/lam-thanh.md" not in index_text
    assert "bible/characters/tran-minh.md" in index_text


def test_delete_character_with_state_only_has_no_spurious_state_warning(project, cfg):
    story = Story(project / "story")
    create_entity(story, cfg, {"type": "character", "name": "Người Lặng"})
    trash, warnings = delete_entity(story, cfg, "nguoi-lang")
    assert warnings == []
    assert trash.is_file()
    state = parse_character_states(_state_path(project).read_text(encoding="utf-8"))
    assert "Người Lặng" not in state


def test_delete_character_without_state_section_does_not_write_state(project, cfg):
    story = setup_basic_story(project)
    add_entity(project, "character", "khong-muc", "Không Mục")
    state_before = _state_path(project).read_bytes()
    trash, warnings = delete_entity(story, cfg, "khong-muc")
    assert warnings == []
    assert trash.is_file()
    assert _state_path(project).read_bytes() == state_before


def test_delete_non_character_and_errors(project, cfg):
    story = setup_basic_story(project)
    state_before = _state_path(project).read_bytes()
    trash, warnings = delete_entity(story, cfg, "ben-cang")
    assert warnings == []
    assert trash.is_file()
    assert trash.parent == cfg.cache_dir / "trash"
    assert not (story.root / "bible/locations/ben-cang.md").exists()
    assert _state_path(project).read_bytes() == state_before
    assert "bible/locations/ben-cang.md" not in story.index_md.read_text(encoding="utf-8")

    with pytest.raises(NotFoundError):
        delete_entity(story, cfg, "ben-cang")
    with pytest.raises(ValidationError):
        delete_entity(story, cfg, "../x")


# ---------------------------------------------------------------------------
# rollback / atomic failure
# ---------------------------------------------------------------------------

def test_create_character_rolls_back_when_state_write_fails(project, cfg, monkeypatch):
    story = Story(project / "story")
    state_path = _state_path(project)
    state_before = state_path.read_bytes()
    real = filetx_mod.write_text_atomic

    def fail_state(path, text):
        if Path(path).resolve() == state_path.resolve():
            raise OSError("giả lập lỗi ghi state")
        return real(path, text)

    monkeypatch.setattr(filetx_mod, "write_text_atomic", fail_state)
    with pytest.raises(OSError):
        create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})

    assert not (story.root / "bible/characters/lam-thanh.md").exists()
    assert state_path.read_bytes() == state_before
    assert "bible/characters/lam-thanh.md" not in story.index_md.read_text(encoding="utf-8")


def test_create_character_rolls_back_when_entity_write_fails(project, cfg, monkeypatch):
    story = Story(project / "story")
    state_path = _state_path(project)
    state_before = state_path.read_bytes()
    entity_path = story.root / "bible/characters/lam-thanh.md"
    real = frontmatter_mod.write_text_atomic

    def fail_entity(path, text):
        if Path(path).resolve() == entity_path.resolve():
            raise OSError("giả lập lỗi ghi entity")
        return real(path, text)

    monkeypatch.setattr(frontmatter_mod, "write_text_atomic", fail_entity)
    with pytest.raises(OSError):
        create_entity(story, cfg, {"type": "character", "name": "Lâm Thanh"})

    assert not entity_path.exists()
    assert state_path.read_bytes() == state_before


def test_delete_character_rolls_back_when_state_write_fails(project, cfg, monkeypatch):
    story = setup_basic_story(project)
    entity_path = story.root / "bible/characters/lam-thanh.md"
    state_path = _state_path(project)
    entity_before = entity_path.read_bytes()
    state_before = state_path.read_bytes()
    real = filetx_mod.write_text_atomic

    def fail_state(path, text):
        if Path(path).resolve() == state_path.resolve():
            raise OSError("giả lập lỗi ghi state")
        return real(path, text)

    monkeypatch.setattr(filetx_mod, "write_text_atomic", fail_state)
    with pytest.raises(OSError):
        delete_entity(story, cfg, "lam-thanh")

    assert entity_path.read_bytes() == entity_before
    assert state_path.read_bytes() == state_before
    trash_dir = cfg.cache_dir / "trash"
    assert not trash_dir.exists() or list(trash_dir.iterdir()) == []


def test_delete_character_rolls_back_when_move_fails(project, cfg, monkeypatch):
    story = setup_basic_story(project)
    entity_path = story.root / "bible/characters/lam-thanh.md"
    state_path = _state_path(project)
    entity_before = entity_path.read_bytes()
    state_before = state_path.read_bytes()

    def fail_move(cache_dir, src):
        raise OSError("giả lập lỗi move")

    monkeypatch.setattr(entities_mod, "move_to_trash", fail_move)
    with pytest.raises(OSError):
        delete_entity(story, cfg, "lam-thanh")

    assert entity_path.read_bytes() == entity_before
    assert state_path.read_bytes() == state_before


# ---------------------------------------------------------------------------
# list / get / reading
# ---------------------------------------------------------------------------

def test_get_entity_list_entities_filters_and_traversal(project, cfg):
    story = setup_basic_story(project)
    record = get_entity(story, "lam-thanh")
    assert isinstance(record, EntityRecord)
    assert (record.slug, record.type, record.name) == ("lam-thanh", "character", "Lâm Thanh")
    assert record.meta["aliases"] == ["Thanh", "Lâm ca"]
    assert record.body.startswith("# Lâm Thanh")
    assert get_entity(story, "ben-cang").type == "location"

    with pytest.raises(ValidationError):
        get_entity(story, "../x")
    with pytest.raises(ValidationError):
        get_entity(story, "Lam-Thanh")
    with pytest.raises(ValidationError):
        get_entity(story, "")
    with pytest.raises(NotFoundError):
        get_entity(story, "khong-co")

    records = list_entities(story)
    assert [(r.type, r.name, r.slug) for r in records] == [
        ("character", "Lâm Thanh", "lam-thanh"),
        ("character", "Trần Minh", "tran-minh"),
        ("item", "Lá thư", "la-thu"),
        ("location", "Bến Cảng", "ben-cang"),
    ]
    assert [r.slug for r in list_entities(story, type="character")] == [
        "lam-thanh",
        "tran-minh",
    ]
    assert [r.slug for r in list_entities(story, type="location")] == ["ben-cang"]
    assert list_entities(story, type="faction") == []
    with pytest.raises(ValidationError):
        list_entities(story, type="bad")
    with pytest.raises(ValidationError):
        list_entities(story, type="")


def test_list_entities_skips_index_and_corrupt_and_uses_frontmatter_type(project, cfg):
    story = setup_basic_story(project)
    chars = story.root / "bible/characters"
    write_doc(chars / "index.md", Doc({"type": "character", "name": "Mục Lục"}, "# Mục lục\n"))
    (chars / "hong-yaml.md").write_text("---\nname: Hỏng\n", encoding="utf-8")
    (story.root / "bible/locations" / "hong-utf8.md").write_bytes(b"\xff\xfe\x00")
    write_doc(
        story.root / "bible/items" / "khong-loai.md",
        Doc({"description": "không có type"}, "# X\n"),
    )
    write_doc(
        story.root / "bible/items" / "le-hay.md",
        Doc({"type": "faction", "name": "Lễ Hội"}, "# Lễ\n"),
    )

    all_records = list_entities(story)
    slugs = [r.slug for r in all_records]
    assert "index" not in slugs
    assert "hong-yaml" not in slugs
    assert "hong-utf8" not in slugs

    by_slug = {r.slug: r for r in all_records}
    assert by_slug["khong-loai"].type == "item"
    assert by_slug["khong-loai"].name == "khong-loai"
    assert by_slug["le-hay"].type == "faction"
    assert by_slug["le-hay"].name == "Lễ Hội"
    assert by_slug["le-hay"].meta["type"] == "faction"

    keys = [(r.type, r.name.lower(), r.slug) for r in all_records]
    assert keys == sorted(keys)

    with pytest.raises(NotFoundError):
        get_entity(story, "index")


# ---------------------------------------------------------------------------
# references and character helpers
# ---------------------------------------------------------------------------

def test_entity_references_finds_beats_events_notes_and_state(project, cfg):
    story = setup_basic_story(project)
    event, _ = create_event(story, cfg.cache_dir, {
        "title": "Cuộc gặp",
        "chapter": 1,
        "participants": [
            {"name": "Lâm Thanh", "importance": "main"},
            {"name": "Trần Minh", "importance": "supporting"},
        ],
        "body": "Họ gặp nhau.",
    })
    note1 = create_note(story, cfg.cache_dir, {
        "title": "Ghi chú 1",
        "linked_characters": ["Lâm Thanh"],
    })
    note2 = create_note(story, cfg.cache_dir, {
        "title": "Ghi chú 2",
        "linked_characters": ["Trần Minh"],
    })
    (story.root / "outline/chapters" / "ch-009.beats.md").write_text(
        "---\n: [\n---\n", encoding="utf-8"
    )

    assert entity_references(story, "Lâm Thanh") == sorted([
        "outline/chapters/ch-002.beats.md",
        f"events/evt-{event.id}.md",
        f"notes/{note1.id}.md",
        "state/character-states.md",
    ])
    assert entity_references(story, "Trần Minh") == sorted([
        f"events/evt-{event.id}.md",
        f"notes/{note2.id}.md",
    ])
    assert entity_references(story, "Người Khác") == ["state/character-states.md"]
    assert entity_references(story, "Không Ai") == []
    assert entity_references(story, "   ") == []


def test_character_state_events_and_notes_helpers(project, cfg):
    story = setup_basic_story(project)
    state = character_state(story, "Lâm Thanh")
    assert state is not None
    assert state.name == "Lâm Thanh"
    assert state.fields["Vị trí"] == "Bến Cảng"
    assert state.fields["Mục tiêu"] == "tìm thư"
    assert state.updated_chapter == 1
    other = character_state(story, "Người Khác")
    assert other is not None
    assert other.fields["Vị trí"] == "Hà Nội"
    assert all(other.fields[f] == "—" for f in STATE_FIELDS if f != "Vị trí")
    assert character_state(story, "Không Có") is None

    e1, _ = create_event(story, cfg.cache_dir, {
        "title": "Sự kiện sau",
        "chapter": 3,
        "order": 1,
        "participants": [
            {"name": "Lâm Thanh", "importance": "supporting"},
            {"name": "Thanh", "importance": "main"},
        ],
    })
    e2, _ = create_event(story, cfg.cache_dir, {
        "title": "Sự kiện trước",
        "chapter": 1,
        "order": 2,
        "participants": [{"name": "Thanh", "importance": "main"}],
    })
    e3, _ = create_event(story, cfg.cache_dir, {
        "title": "Chỉ Trần Minh",
        "chapter": 2,
        "participants": [
            {"name": "Trần Minh", "importance": "mentioned"},
            {"name": "lâm thanh", "importance": "main"},
        ],
    })
    e4, _ = create_event(story, cfg.cache_dir, {
        "title": "Không chương",
        "participants": [{"name": "Lâm ca", "importance": "mentioned"}],
    })
    assert e3.id
    assert character_events(story, "Lâm Thanh", aliases=["Thanh"]) == [
        {"id": e2.id, "title": "Sự kiện trước", "chapter": 1, "importance": "main"},
        {"id": e1.id, "title": "Sự kiện sau", "chapter": 3, "importance": "main"},
    ]
    assert character_events(story, "Lâm Thanh") == [
        {"id": e1.id, "title": "Sự kiện sau", "chapter": 3, "importance": "supporting"},
    ]
    assert character_events(story, "Lâm Thanh", aliases=["Thanh", "Lâm ca"]) == [
        {"id": e2.id, "title": "Sự kiện trước", "chapter": 1, "importance": "main"},
        {"id": e1.id, "title": "Sự kiện sau", "chapter": 3, "importance": "main"},
        {"id": e4.id, "title": "Không chương", "chapter": None, "importance": "mentioned"},
    ]
    assert character_events(story, "Không Ai", aliases=["X"]) == []

    note_a = create_note(story, cfg.cache_dir, {
        "title": "Ghi chú A",
        "linked_characters": ["Lâm Thanh"],
        "linked_chapters": [1],
    })
    note_b = create_note(story, cfg.cache_dir, {
        "title": "Ghi chú B",
        "linked_characters": ["Trần Minh"],
    })
    notes = character_notes(story, "Lâm Thanh")
    assert [n.id for n in notes] == [note_a.id]
    assert isinstance(notes[0], Note)
    assert notes[0].title == "Ghi chú A"
    assert character_notes(story, "Trần Minh")[0].id == note_b.id
    assert character_notes(story, "Không Ai") == []

    _state_path(project).unlink()
    assert character_state(story, "Lâm Thanh") is None
