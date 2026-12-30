import json
import os
from datetime import datetime

import pytest

import novelharness.library as library_mod
from novelharness.errors import NotFoundError, ValidationError
from novelharness.frontmatter import Doc, read_doc, write_doc
from novelharness.library import (
    SLUG_RE,
    Library,
    StoryCard,
    StoryOverview,
    safe_story_path,
    validate_slug,
)
from novelharness.story import Story


@pytest.fixture
def lib(tmp_path):
    return Library(tmp_path / "library")


@pytest.mark.parametrize("value", ["a", "truyen", "truyen-2", "abc123", "a" * 64, "0"])
def test_validate_slug_accepts(value):
    assert validate_slug(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "../x",
        "/abs",
        "A",
        "a b",
        "",
        "a/b",
        "a\\b",
        "-abc",
        "a" * 65,
        "abc_def",
        "Truyen",
        "..",
        ".",
        "con:1",
    ],
)
def test_validate_slug_rejects(value):
    with pytest.raises(ValidationError):
        validate_slug(value)


def test_validate_slug_uses_what_in_message():
    with pytest.raises(ValidationError, match="mã truyện"):
        validate_slug("A", what="mã truyện")


def test_slug_regex_matches_interface():
    assert SLUG_RE.pattern == r"^[a-z0-9][a-z0-9-]{0,63}$"


def test_safe_story_path_allows_nested_paths(tmp_path):
    root = tmp_path / "story"
    root.mkdir()

    assert safe_story_path(root, "bible/premise.md") == (root / "bible" / "premise.md").resolve()
    assert safe_story_path(root, "a//b/./c.md") == (root / "a" / "b" / "c.md").resolve()


@pytest.mark.parametrize(
    "rel",
    [
        "../x",
        "..\\x",
        "a/../../x",
        "a\\..\\..\\x",
        "bible\\premise.md",
        "/abs",
        "\\abs",
        "C:\\Windows\\x",
        "C:/Windows/x",
        "",
        ".",
        "a/../b",
        "..",
        "//server/share/x",
        "%2e%2e/x",
        "%2E%2E/x",
        "..%2fx",
        "a%2fb",
        "a%5cb",
        "%2e%2e%5cx",
        "%252e%252e/x",
        "%252f",
        "%00",
        "%ff",
        "%43:%5cWindows",
    ],
)
def test_safe_story_path_rejects_paths_outside_root(tmp_path, rel):
    root = tmp_path / "story"
    root.mkdir()
    with pytest.raises(ValidationError):
        safe_story_path(root, rel)


def test_safe_story_path_rejects_backslashes_and_percent_encoded_traversal(tmp_path):
    root = tmp_path / "story"
    root.mkdir()
    for rel in ["bible\\premise.md", "%2e%2e/x", "%2E%2E%2Fx", "%2e%2e%5cx", "%252e%252e/x"]:
        with pytest.raises(ValidationError):
            safe_story_path(root, rel)


def test_library_creates_missing_root(tmp_path):
    root = tmp_path / "chua-co" / "lib"
    library = Library(root)
    assert library.root == root
    assert root.is_dir()


def test_list_stories_empty_and_filters_hidden_and_non_story(lib):
    assert lib.list_stories() == []

    (lib.root / ".hidden").mkdir()
    (lib.root / ".hidden" / "config.toml").write_text("x", encoding="utf-8")
    (lib.root / ".trash").mkdir()
    (lib.root / "khong-co-config").mkdir()
    (lib.root / "khong-co-config" / "story").mkdir()

    assert lib.list_stories() == []


def test_create_story_vietnamese_slug_and_premise(lib):
    card = lib.create_story("Ngôi Nhà Trên Đồi", "Một gia đình chuyển đến ngôi nhà cũ.")

    assert isinstance(card, StoryCard)
    assert card.slug == "ngoi-nha-tren-doi"
    assert card.name == "Ngôi Nhà Trên Đồi"
    assert card.premise == "Một gia đình chuyển đến ngôi nhà cũ."
    assert card.latest_chapter == 0
    assert card.character_count == 0
    assert card.event_count == 0
    assert card.warnings == []
    assert card.updated
    datetime.fromisoformat(card.updated)

    project = lib.root / "ngoi-nha-tren-doi"
    assert (project / "config.toml").is_file()
    premise_path = project / "story" / "bible" / "premise.md"
    assert premise_path.is_file()

    doc = read_doc(premise_path)
    assert doc.meta["name"] == "Ngôi Nhà Trên Đồi"
    assert doc.meta["description"] == "Một gia đình chuyển đến ngôi nhà cũ."
    assert doc.body.startswith("# Ngôi Nhà Trên Đồi")
    assert "Một gia đình chuyển đến ngôi nhà cũ." in doc.body

    index_text = (project / "story" / "index.md").read_text(encoding="utf-8")
    assert "bible/premise.md" in index_text


def test_create_story_dedupes_slug(lib):
    first = lib.create_story("Truyện A")
    second = lib.create_story("Truyện A")
    third = lib.create_story("truyen a")

    assert first.slug == "truyen-a"
    assert second.slug == "truyen-a-2"
    assert third.slug == "truyen-a-3"
    dirs = sorted(
        p.name for p in lib.root.iterdir() if p.is_dir() and not p.name.startswith(".")
    )
    assert dirs == ["truyen-a", "truyen-a-2", "truyen-a-3"]


def test_create_story_falls_back_slug_and_validates_name(lib):
    card = lib.create_story("!!!")
    assert card.slug == "truyen"

    with pytest.raises(ValidationError):
        lib.create_story("   ")
    with pytest.raises(ValidationError):
        lib.create_story("")


def test_create_story_truncates_long_slug_but_keeps_uniqueness(lib):
    first = lib.create_story("a" * 100)
    second = lib.create_story("a" * 100)

    assert len(first.slug) <= 64
    assert validate_slug(first.slug) == first.slug
    assert first.slug == "a" * 64
    assert len(second.slug) <= 64
    assert second.slug.endswith("-2")
    assert validate_slug(second.slug) == second.slug


def test_create_story_without_premise_keeps_template_body(lib):
    card = lib.create_story("Không Tiền Đề")

    assert card.slug == "khong-tien-de"
    doc = read_doc(lib.root / card.slug / "story" / "bible" / "premise.md")
    assert doc.meta["name"] == "Không Tiền Đề"
    assert doc.meta["description"] == "Ý tưởng trung tâm, bối cảnh và xung đột chính"
    assert "# Tiền đề" in doc.body


def test_create_story_truncates_description_but_keeps_full_body(lib):
    premise = "x" * 200
    card = lib.create_story("Dài", premise)

    doc = read_doc(lib.root / card.slug / "story" / "bible" / "premise.md")
    assert doc.meta["description"] == "x" * 120
    assert "x" * 200 in doc.body
    assert card.premise == "x" * 120


def test_story_root_and_open_story(lib):
    card = lib.create_story("Một Truyện", "Tiền đề.")
    root = lib.story_root(card.slug)

    assert root.resolve() == (lib.root / card.slug).resolve()

    story, cfg = lib.open_story(card.slug)
    assert isinstance(story, Story)
    assert story.root.resolve() == (root / "story").resolve()
    assert cfg.root.resolve() == root.resolve()
    assert cfg.story_dir.resolve() == (root / "story").resolve()


def test_story_root_rejects_traversal(lib):
    with pytest.raises(ValidationError):
        lib.story_root("../x")
    with pytest.raises(ValidationError):
        lib.story_root("/abs")


def test_missing_story_raises_not_found(lib):
    with pytest.raises(NotFoundError):
        lib.story_root("khong-co")
    with pytest.raises(NotFoundError):
        lib.open_story("khong-co")
    with pytest.raises(NotFoundError):
        lib.overview("khong-co")


def test_list_stories_reads_metadata_and_warns_on_broken_config(lib):
    good = lib.create_story("Truyện Tốt", "Tiền đề tốt.")
    story_root = lib.story_root(good.slug)
    write_doc(story_root / "story" / "bible" / "characters" / "a.md", Doc({"type": "character", "name": "A"}, "# A\n"))
    write_doc(story_root / "story" / "bible" / "characters" / "b.md", Doc({"type": "character", "name": "B"}, "# B\n"))
    write_doc(story_root / "story" / "events" / "evt-x.md", Doc({"title": "X"}, "# X\n"))

    bad = lib.root / "truyen-hong"
    bad.mkdir()
    (bad / "config.toml").write_text("khong phai toml [[[", encoding="utf-8")

    cards = {c.slug: c for c in lib.list_stories()}

    assert set(cards) == {"truyen-tot", "truyen-hong"}
    card = cards["truyen-tot"]
    assert card.name == "Truyện Tốt"
    assert card.premise == "Tiền đề tốt."
    assert card.latest_chapter == 0
    assert card.character_count == 2
    assert card.event_count == 1
    assert card.warnings == []

    broken = cards["truyen-hong"]
    assert broken.name == "truyen-hong"
    assert broken.premise == ""
    assert broken.warnings and broken.warnings[0].startswith("Không đọc được config.toml:")


def test_list_stories_warns_on_non_utf8_config(lib):
    bad = lib.root / "truyen-utf16"
    bad.mkdir()
    (bad / "config.toml").write_bytes("đây là utf-16".encode("utf-16"))

    cards = {c.slug: c for c in lib.list_stories()}

    assert "truyen-utf16" in cards
    card = cards["truyen-utf16"]
    assert card.name == "truyen-utf16"
    assert card.warnings and card.warnings[0].startswith("Không đọc được config.toml:")


def test_list_stories_respects_story_dir_from_config(lib):
    card = lib.create_story("Thư Mục Khác", "Tiền đề.")
    project = lib.root / card.slug
    (project / "story").rename(project / "s2")
    config_path = project / "config.toml"
    config_text = config_path.read_text(encoding="utf-8").replace('dir = "story"', 'dir = "s2"')
    config_path.write_text(config_text, encoding="utf-8")
    write_doc(project / "s2" / "bible" / "characters" / "a.md", Doc({"type": "character", "name": "A"}, "# A\n"))

    cards = {c.slug: c for c in lib.list_stories()}

    assert cards[card.slug].character_count == 1
    assert cards[card.slug].name == "Thư Mục Khác"


def test_overview_counts_chapters_entities_events_notes(lib):
    card = lib.create_story("Truyện Đầy Đủ", "Tiền đề đầy đủ.")
    story = lib.story_root(card.slug) / "story"
    write_doc(story / "bible" / "characters" / "a.md", Doc({"type": "character", "name": "A"}, "# A\n"))
    write_doc(story / "bible" / "characters" / "b.md", Doc({"type": "character", "name": "B"}, "# B\n"))
    write_doc(story / "events" / "evt-1.md", Doc({"title": "Sự kiện"}, "# Sự kiện\n"))
    write_doc(story / "notes" / "n-1.md", Doc({"title": "Ghi chú"}, "# Ghi chú\n"))
    write_doc(story / "chapters" / "ch-001.md", Doc({"chapter": 1}, "Chương 1.\n"))
    write_doc(story / "chapters" / "ch-002.md", Doc({"chapter": 2}, "Chương 2.\n"))
    write_doc(story / "chapters" / "ch-003.draft.md", Doc({"chapter": 3}, "Nháp 3.\n"))

    overview = lib.overview(card.slug)

    assert isinstance(overview, StoryOverview)
    assert overview.slug == card.slug
    assert overview.name == "Truyện Đầy Đủ"
    assert overview.premise == "Tiền đề đầy đủ."
    assert overview.latest_chapter == 2
    assert overview.latest_draft_chapter == 3
    assert overview.character_count == 2
    assert overview.event_count == 1
    assert overview.note_count == 1
    assert overview.pending == []
    assert overview.warnings == []


def test_list_stories_updated_excludes_harness_and_index(lib):
    card = lib.create_story("Mốc Thời Gian")
    project = lib.story_root(card.slug)
    story = project / "story"
    old = datetime(2026, 1, 2, 3, 4, 5).timestamp()
    expected = datetime(2026, 1, 3, 4, 5, 6).timestamp()
    future = datetime(2030, 1, 1, 0, 0, 0).timestamp()
    for path in story.rglob("*"):
        if path.is_file():
            os.utime(path, (old, old))
    premise = story / "bible" / "premise.md"
    os.utime(premise, (expected, expected))
    os.utime(story / "index.md", (future, future))
    harness_dir = story / ".harness"
    harness_dir.mkdir()
    harness_file = harness_dir / "note.txt"
    harness_file.write_text("x", encoding="utf-8")
    os.utime(harness_file, (future, future))
    cache_file = project / ".harness" / "index.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text("{}", encoding="utf-8")
    os.utime(cache_file, (future, future))

    cards = {c.slug: c for c in lib.list_stories()}

    assert cards[card.slug].updated == datetime.fromtimestamp(expected).isoformat(timespec="seconds")


def test_overview_reads_pending_keys_and_ignores_corrupt_json(lib):
    card = lib.create_story("Pending")
    pending_path = lib.story_root(card.slug) / ".harness" / "state-pending.json"
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps({"2": {"paths": ["state/summary.md"], "proposal": None}, "10": ["x"], "1": {"paths": ["a"]}}),
        encoding="utf-8",
    )
    assert lib.overview(card.slug).pending == ["1", "2", "10"]

    pending_path.write_text("{hỏng", encoding="utf-8")
    assert lib.overview(card.slug).pending == []

    pending_path.write_text(json.dumps(["không phải object"]), encoding="utf-8")
    assert lib.overview(card.slug).pending == []


def test_overview_pending_handles_non_ascii_and_huge_digit_keys(lib):
    card = lib.create_story("Pending Lạ")
    pending_path = lib.story_root(card.slug) / ".harness" / "state-pending.json"
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    huge = "9" * 5000
    data = {"²": ["a"], "9": ["b"], "x": ["c"], huge: ["d"], "٢": ["e"]}
    pending_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    pending = lib.overview(card.slug).pending

    assert set(pending) == set(data)
    assert len(pending) == len(data)
    assert pending[0] == "9"


def test_rename_story_updates_only_meta_name_with_backup(lib):
    card = lib.create_story("Tên Cũ", "Tiền đề giữ nguyên.")
    project = lib.story_root(card.slug)
    premise_path = project / "story" / "bible" / "premise.md"
    doc = read_doc(premise_path)
    doc.meta["custom_key"] = "giá trị lạ"
    write_doc(premise_path, doc)
    before = read_doc(premise_path)

    renamed = lib.rename_story(card.slug, "Tên Mới")

    assert renamed.slug == card.slug
    assert renamed.name == "Tên Mới"
    assert renamed.premise == "Tiền đề giữ nguyên."
    assert project.is_dir()
    assert not (lib.root / "ten-moi").exists()

    after = read_doc(premise_path)
    assert after.meta["name"] == "Tên Mới"
    assert after.meta["description"] == before.meta["description"]
    assert after.meta["custom_key"] == "giá trị lạ"
    assert after.body == before.body

    backups = list((project / ".harness" / "history").iterdir())
    assert len(backups) == 1
    assert backups[0].name.endswith("-premise.md")
    assert read_doc(backups[0]).meta["name"] == "Tên Cũ"

    assert "Tên Mới" in (project / "story" / "index.md").read_text(encoding="utf-8")


def test_rename_story_validates_name_and_slug(lib):
    card = lib.create_story("Đổi Tên")

    with pytest.raises(ValidationError):
        lib.rename_story(card.slug, "   ")
    with pytest.raises(NotFoundError):
        lib.rename_story("khong-co", "X")
    with pytest.raises(ValidationError):
        lib.rename_story("../x", "X")


def test_delete_story_moves_to_unique_trash_and_hides_from_list(lib, monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, 8, 9, 10)

    monkeypatch.setattr(library_mod, "datetime", FixedDatetime)
    card = lib.create_story("Xoá Tôi", "Tiền đề.")
    project = lib.story_root(card.slug)

    dest = lib.delete_story(card.slug)

    assert dest == lib.root / ".trash" / "xoa-toi-20261230-080910"
    assert dest.is_dir()
    assert (dest / "config.toml").is_file()
    assert not project.exists()
    assert lib.list_stories() == []

    again = lib.create_story("Xoá Tôi")
    assert again.slug == "xoa-toi"
    second = lib.delete_story(again.slug)
    assert second == lib.root / ".trash" / "xoa-toi-20261230-080910-2"
    assert second.is_dir()


def test_delete_story_missing_and_invalid(lib):
    with pytest.raises(NotFoundError):
        lib.delete_story("khong-co")
    with pytest.raises(ValidationError):
        lib.delete_story("../x")


def test_story_latest_chapter_helpers(tmp_path):
    story = Story(tmp_path / "story")
    assert story.latest_official_chapter() == 0
    assert story.latest_draft_chapter() == 0

    chapters = story.root / "chapters"
    chapters.mkdir(parents=True)
    for name in [
        "ch-001.md",
        "ch-002.md",
        "ch-010.draft.md",
        "ch-abc.md",
        "ch-005.report.md",
        "khac.md",
        "ch-003.bak.md",
        "ch-004.draft.md",
    ]:
        (chapters / name).write_text("x", encoding="utf-8")

    assert story.latest_official_chapter() == 2
    assert story.latest_draft_chapter() == 10
