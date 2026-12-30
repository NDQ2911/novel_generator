from __future__ import annotations

from dataclasses import asdict
from datetime import date

import pytest

from novelharness.errors import ConflictError, NotFoundError, ValidationError
from novelharness.frontmatter import Doc, parse_text, write_doc
from novelharness.notes import (
    Note,
    create_note,
    delete_note,
    list_notes,
    parse_note,
    read_note,
    render_note,
    update_note,
)
from novelharness.story import Story

TODAY = date.today().isoformat()


def _story(tmp_path):
    root = tmp_path / "story"
    root.mkdir()
    return Story(root)


def _cache(tmp_path):
    return tmp_path / ".harness"


def _note(note_id, *, title="Ghi chú", linked_characters=None,
          linked_chapters=None, linked_events=None, updated="2026-01-01",
          body="Nội dung."):
    return Note(
        id=note_id,
        title=title,
        linked_characters=list(linked_characters or []),
        linked_chapters=list(linked_chapters or []),
        linked_events=list(linked_events or []),
        updated=updated,
        body=body,
    )


def _write_note(story, note):
    write_doc(story.root / "notes" / f"{note.id}.md", Doc({
        "title": note.title,
        "linked_characters": note.linked_characters,
        "linked_chapters": note.linked_chapters,
        "linked_events": note.linked_events,
        "updated": note.updated,
    }, note.body))


def _write_raw(story, note_id, text):
    notes_dir = story.root / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    (notes_dir / f"{note_id}.md").write_text(text, encoding="utf-8")


def test_note_dataclass_fields_order():
    note = _note("abc")
    assert list(asdict(note)) == [
        "id",
        "title",
        "linked_characters",
        "linked_chapters",
        "linked_events",
        "updated",
        "body",
    ]


def test_parse_render_roundtrip_preserves_links_order_and_body():
    note = Note(
        id="y-tuong-chinh",
        title="Ý tưởng chính",
        linked_characters=["Lâm Thanh", "Trần Minh"],
        linked_chapters=[3, 1, 2],
        linked_events=["bat-coc", "ben-cang"],
        updated="2026-12-29",
        body="Dòng một.\n\nDòng hai.\n",
    )
    text = render_note(note)
    parsed, warnings = parse_note(text, note_id="y-tuong-chinh")
    assert warnings == []
    assert parsed == note
    assert parsed.linked_characters == ["Lâm Thanh", "Trần Minh"]
    assert parsed.linked_chapters == [3, 1, 2]
    assert parsed.linked_events == ["bat-coc", "ben-cang"]


def test_render_note_frontmatter_key_order_and_empty_lists():
    note = _note("abc", title="Tiêu đề", linked_chapters=[2])
    text = render_note(note)
    lines = text.splitlines()
    assert lines[0] == "---"
    closing = lines.index("---", 1)
    keys = [
        line.split(":", 1)[0]
        for line in lines[1:closing]
        if line and not line.startswith((" ", "-"))
    ]
    assert keys == ["title", "linked_characters", "linked_chapters", "linked_events", "updated"]
    meta = parse_text(text).meta
    assert meta == {
        "title": "Tiêu đề",
        "linked_characters": [],
        "linked_chapters": [2],
        "linked_events": [],
        "updated": "2026-01-01",
    }


def test_parse_note_missing_title_raises_validation_error():
    with pytest.raises(ValidationError):
        parse_note("---\nupdated: 2026-01-01\n---\nThân\n", note_id="abc")
    with pytest.raises(ValidationError):
        parse_note("---\ntitle: '   '\n---\n", note_id="abc")
    with pytest.raises(ValidationError):
        parse_note("Không có frontmatter.\n", note_id="abc")


def test_parse_note_defaults_updated_to_today_and_empty_links():
    note, warnings = parse_note("---\ntitle: Ghi chú\n---\nThân\n", note_id="abc")
    assert warnings == []
    assert note.updated == TODAY
    assert note.linked_characters == []
    assert note.linked_chapters == []
    assert note.linked_events == []
    assert note.body == "Thân\n"


def test_parse_note_coerces_chapter_strings_and_drops_garbage_with_warning():
    text = (
        "---\n"
        "title: Ghi chú\n"
        "linked_chapters:\n"
        "  - '2'\n"
        "  - 5\n"
        "  - abc\n"
        "  - null\n"
        "  - 2.5\n"
        "  - true\n"
        "updated: 2026-05-01\n"
        "---\n"
    )
    note, warnings = parse_note(text, note_id="abc")
    assert note.linked_chapters == [2, 5]
    assert note.updated == "2026-05-01"
    assert len(warnings) == 4


def test_parse_note_normalizes_links_to_list_of_strings_safely():
    text = (
        "---\n"
        "title: Ghi chú\n"
        "linked_characters: \"chỉ một chuỗi\"\n"
        "linked_events:\n"
        "  - ben-cang\n"
        "  - 123\n"
        "  - '  '\n"
        "  - '  bat-coc  '\n"
        "  - null\n"
        "---\n"
        "Thân\n"
    )
    note, _ = parse_note(text, note_id="abc")
    assert note.linked_characters == []
    assert note.linked_events == ["ben-cang", "bat-coc"]


def test_list_notes_empty_when_no_dir(tmp_path):
    story = _story(tmp_path)
    assert list_notes(story) == ([], [])


def test_list_notes_sorts_updated_desc_then_id_asc(tmp_path):
    story = _story(tmp_path)
    _write_note(story, _note("b-old", updated="2026-01-01"))
    _write_note(story, _note("z-new", updated="2026-12-30"))
    _write_note(story, _note("a-new", updated="2026-12-30"))
    _write_note(story, _note("c-time-late", updated="2026-12-30T10:00:00"))
    _write_note(story, _note("d-time-early", updated="2026-12-30T09:00:00"))

    notes, warnings = list_notes(story)
    assert warnings == []
    assert [n.id for n in notes] == [
        "c-time-late",
        "d-time-early",
        "a-new",
        "z-new",
        "b-old",
    ]


def test_list_notes_filters_by_character_chapter_and_event(tmp_path):
    story = _story(tmp_path)
    _write_note(story, _note(
        "mot", linked_characters=["Lâm Thanh"], linked_chapters=[2],
        linked_events=["ben-cang"],
    ))
    _write_note(story, _note(
        "hai", linked_characters=["Trần Minh"], linked_chapters=[1, 3],
        linked_events=["bat-coc"],
    ))
    _write_note(story, _note("ba"))

    notes, _ = list_notes(story, character="Lâm Thanh")
    assert [n.id for n in notes] == ["mot"]

    notes, _ = list_notes(story, chapter=3)
    assert [n.id for n in notes] == ["hai"]

    notes, _ = list_notes(story, event="ben-cang")
    assert [n.id for n in notes] == ["mot"]

    notes, _ = list_notes(story, character="Trần Minh", chapter=3, event="bat-coc")
    assert [n.id for n in notes] == ["hai"]

    notes, _ = list_notes(story, character="Không Có")
    assert notes == []

    all_notes, _ = list_notes(story)
    assert [n.id for n in all_notes] == ["ba", "hai", "mot"]


def test_list_notes_corrupt_yaml_warns_and_others_still_read(tmp_path):
    story = _story(tmp_path)
    _write_note(story, _note("ok", title="Ổn"))
    _write_raw(story, "bad", "---\ntitle: [không đóng\n---\n")
    _write_raw(story, "notitle", "---\nupdated: 2026-01-01\n---\n")
    _write_raw(story, "nofence", "Thiếu frontmatter.\n")

    notes, warnings = list_notes(story)
    assert [n.id for n in notes] == ["ok"]
    assert len(warnings) == 3
    assert all(w.startswith(("bad.md", "notitle.md", "nofence.md")) for w in warnings)


def test_list_notes_skips_non_md_malformed_names_and_dirs(tmp_path):
    story = _story(tmp_path)
    _write_note(story, _note("ok"))
    notes_dir = story.root / "notes"
    (notes_dir / "readme.txt").write_text("bỏ qua", encoding="utf-8")
    (notes_dir / "Bad_Name.md").write_text("---\ntitle: X\n---\n", encoding="utf-8")
    (notes_dir / "subdir").mkdir()

    notes, warnings = list_notes(story)
    assert [n.id for n in notes] == ["ok"]
    assert len(warnings) == 1
    assert "Bad_Name.md" in warnings[0]


def test_read_note_roundtrip_and_errors(tmp_path):
    story = _story(tmp_path)
    note = _note("abc", title="Tiêu đề", linked_chapters=[2], body="Nội dung.\n")
    _write_note(story, note)

    assert read_note(story, "abc") == note

    with pytest.raises(NotFoundError):
        read_note(story, "missing")


@pytest.mark.parametrize("bad_id", ["../a", "a/b", "A", "", "a\\b", "%2e%2e"])
def test_read_note_rejects_unsafe_ids(tmp_path, bad_id):
    story = _story(tmp_path)
    with pytest.raises(ValidationError):
        read_note(story, bad_id)


def test_create_note_generates_unique_slug_and_defaults(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)

    note = create_note(story, cache, {"title": "Ý tưởng chính"})
    assert note.id == "y-tuong-chinh"
    assert note.title == "Ý tưởng chính"
    assert note.linked_characters == []
    assert note.linked_chapters == []
    assert note.linked_events == []
    assert note.updated == TODAY
    assert note.body == ""
    path = story.root / "notes" / "y-tuong-chinh.md"
    assert path.is_file()
    assert read_note(story, "y-tuong-chinh") == note

    second = create_note(story, cache, {"title": "Ý tưởng chính"})
    assert second.id == "y-tuong-chinh-2"
    assert (story.root / "notes" / "y-tuong-chinh-2.md").is_file()

    third = create_note(story, cache, {"title": "Ý tưởng chính"})
    assert third.id == "y-tuong-chinh-3"


def test_create_note_with_links_body_and_string_chapters(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)

    note = create_note(story, cache, {
        "title": "Ghi chú có liên kết",
        "linked_characters": ["Lâm Thanh", "  Trần Minh  ", 5, ""],
        "linked_chapters": ["2", 3, "rác"],
        "linked_events": ["ben-cang"],
        "body": "Thân ghi chú.\n",
    })
    assert note.linked_characters == ["Lâm Thanh", "Trần Minh"]
    assert note.linked_chapters == [2, 3]
    assert note.linked_events == ["ben-cang"]
    assert note.body == "Thân ghi chú.\n"
    assert read_note(story, note.id) == note


def test_create_note_explicit_id_and_conflict(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)

    note = create_note(story, cache, {"id": "my-note", "title": "Khác"})
    assert note.id == "my-note"
    assert (story.root / "notes" / "my-note.md").is_file()

    with pytest.raises(ConflictError):
        create_note(story, cache, {"id": "my-note", "title": "Khác"})

    with pytest.raises(ValidationError):
        create_note(story, cache, {"id": "../bad", "title": "Khác"})


def test_create_note_requires_title_and_object_payload(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    with pytest.raises(ValidationError):
        create_note(story, cache, {"title": "  "})
    with pytest.raises(ValidationError):
        create_note(story, cache, {})
    with pytest.raises(ValidationError):
        create_note(story, cache, ["không phải dict"])


def test_update_note_preserves_absent_fields_refreshes_updated_and_backs_up(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    old = _note(
        "ghi-chu",
        title="Ban đầu",
        linked_characters=["Lâm Thanh"],
        linked_chapters=[1, 2],
        linked_events=["ben-cang"],
        updated="2020-01-01",
        body="Thân cũ.\n",
    )
    _write_note(story, old)

    updated = update_note(story, cache, "ghi-chu", {"linked_chapters": [3], "body": "Thân mới."})
    assert updated.id == "ghi-chu"
    assert updated.title == "Ban đầu"
    assert updated.linked_characters == ["Lâm Thanh"]
    assert updated.linked_chapters == [3]
    assert updated.linked_events == ["ben-cang"]
    assert updated.updated == TODAY
    assert updated.body == "Thân mới."
    assert read_note(story, "ghi-chu") == updated

    backups = list((cache / "history").glob("*ghi-chu.md"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == render_note(old)


def test_update_note_can_change_all_fields_and_ignores_id(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    create_note(story, cache, {"id": "abc", "title": "Tên cũ", "linked_chapters": [1]})

    updated = update_note(story, cache, "abc", {
        "id": "ignored",
        "title": "Tên mới",
        "linked_characters": ["Trần Minh"],
        "linked_chapters": [],
        "linked_events": ["bat-coc"],
        "body": "Mới.",
    })
    assert updated == Note(
        id="abc",
        title="Tên mới",
        linked_characters=["Trần Minh"],
        linked_chapters=[],
        linked_events=["bat-coc"],
        updated=TODAY,
        body="Mới.",
    )

    with pytest.raises(ValidationError):
        update_note(story, cache, "abc", {"title": " "})
    with pytest.raises(NotFoundError):
        update_note(story, cache, "missing", {"title": "X"})
    with pytest.raises(ValidationError):
        update_note(story, cache, "../x", {"title": "X"})
    with pytest.raises(ValidationError):
        update_note(story, cache, "abc", ["không phải dict"])


def test_delete_note_moves_to_trash(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    note = create_note(story, cache, {"title": "Xoá tôi"})
    path = story.root / "notes" / f"{note.id}.md"
    assert path.is_file()

    dest = delete_note(story, cache, note.id)
    assert not path.exists()
    assert dest.exists()
    assert dest.parent == cache / "trash"
    assert dest.name.endswith(f"{note.id}.md")


def test_delete_note_errors(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    with pytest.raises(NotFoundError):
        delete_note(story, cache, "missing")
    with pytest.raises(ValidationError):
        delete_note(story, cache, "../x")
