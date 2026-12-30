from __future__ import annotations

import pytest

from novelharness.errors import ConflictError, NotFoundError, ValidationError
from novelharness.events import (
    _RANK,
    IMPORTANCE_LABELS,
    IMPORTANCE_LEVELS,
    EventParticipant,
    StoryEvent,
    create_event,
    current_position,
    delete_event,
    list_events,
    normalize_participants,
    parse_event,
    read_event,
    render_event,
    update_event,
)
from novelharness.frontmatter import Doc, parse_text, write_doc
from novelharness.story import Story


def _story(tmp_path):
    root = tmp_path / "story"
    root.mkdir()
    return Story(root)


def _cache(tmp_path):
    return tmp_path / ".harness"


def _event(event_id, *, title="Sự kiện", chapter=None, order=0,
           time_label="", participants=None, status="canon", body="Nội dung."):
    return StoryEvent(
        id=event_id,
        title=title,
        chapter=chapter,
        order=order,
        time_label=time_label,
        participants=list(participants or []),
        status=status,
        body=body,
    )


def _write_event(story, event):
    write_doc(story.root / "events" / f"evt-{event.id}.md", parse_text(render_event(event)))


def test_importance_constants_and_labels():
    assert IMPORTANCE_LEVELS == ("main", "supporting", "mentioned")
    assert IMPORTANCE_LABELS == {"main": "Chính", "supporting": "Phụ", "mentioned": "Nhắc đến"}
    assert _RANK == {"main": 3, "supporting": 2, "mentioned": 1}


def test_parse_render_roundtrip_preserves_participants():
    event = StoryEvent(
        id="bat-coc-than-bi",
        title="Bắt cóc thần bí",
        chapter=3,
        order=10,
        time_label="Đêm mưa",
        participants=[
            EventParticipant("Lâm Thanh", "main"),
            EventParticipant("Trần Minh", "supporting"),
            EventParticipant("Bến Cảng", "mentioned"),
        ],
        status="draft",
        body="Mô tả chi tiết.\n\nDòng hai.",
    )
    text = render_event(event)
    parsed, warnings = parse_event(text, event_id="bat-coc-than-bi")
    assert warnings == []
    assert parsed == event
    assert [p.name for p in parsed.participants] == ["Lâm Thanh", "Trần Minh", "Bến Cảng"]
    assert [p.importance for p in parsed.participants] == ["main", "supporting", "mentioned"]


def test_render_event_frontmatter_key_order():
    event = _event(
        "abc",
        title="Tiêu đề",
        chapter=1,
        order=2,
        time_label="Sáng",
        participants=[EventParticipant("A", "main")],
    )
    text = render_event(event)
    lines = text.splitlines()
    assert lines[0] == "---"
    closing = lines.index("---", 1)
    keys = [
        line.split(":", 1)[0]
        for line in lines[1:closing]
        if line and not line.startswith((" ", "-"))
    ]
    assert keys == ["id", "title", "chapter", "order", "time_label", "participants", "status"]
    assert parse_text(text).meta == {
        "id": "abc",
        "title": "Tiêu đề",
        "chapter": 1,
        "order": 2,
        "time_label": "Sáng",
        "participants": [{"name": "A", "importance": "main"}],
        "status": "canon",
    }


def test_parse_event_missing_title_raises_validation_error():
    text = "---\nid: abc\nchapter: 1\n---\nThân\n"
    with pytest.raises(ValidationError):
        parse_event(text, event_id="abc")

    with pytest.raises(ValidationError):
        parse_event("---\nid: abc\ntitle: '   '\n---\n", event_id="abc")


def test_parse_event_defaults_chapter_order_and_status():
    text = "---\nid: abc\ntitle: Sự kiện\nstatus: khác\n---\nThân\n"
    event, warnings = parse_event(text, event_id="abc")
    assert event.title == "Sự kiện"
    assert event.chapter is None
    assert event.order == 0
    assert event.time_label == ""
    assert event.status == "canon"
    assert event.body == "Thân\n"
    assert any("status" in w for w in warnings)


def test_parse_event_non_positive_chapter_becomes_none():
    text = "---\nid: abc\ntitle: Sự kiện\nchapter: 0\n---\n"
    event, _ = parse_event(text, event_id="abc")
    assert event.chapter is None

    text = "---\nid: abc\ntitle: Sự kiện\nchapter: -2\n---\n"
    event, _ = parse_event(text, event_id="abc")
    assert event.chapter is None


def test_parse_event_id_mismatch_warns_and_uses_filename_id():
    text = "---\nid: khac\ntitle: Sự kiện\n---\n"
    event, warnings = parse_event(text, event_id="abc")
    assert event.id == "abc"
    assert any("id" in w for w in warnings)


def test_bad_importance_normalized_with_warning_no_error():
    raw = [{"name": "Lâm Thanh", "importance": "vip"}]
    participants, warnings = normalize_participants(raw)
    assert participants == [EventParticipant("Lâm Thanh", "mentioned")]
    assert len(warnings) == 1

    text = "---\nid: abc\ntitle: Sự kiện\nparticipants:\n  - name: Lâm Thanh\n    importance: vip\n---\n"
    event, warnings = parse_event(text, event_id="abc")
    assert event.participants == [EventParticipant("Lâm Thanh", "mentioned")]
    assert len(warnings) == 1


def test_normalize_participants_skips_invalid_items():
    raw = [
        "not a dict",
        {"importance": "main"},
        {"name": "  ", "importance": "main"},
        {"name": "  Lâm Thanh  ", "importance": "main"},
        {"name": 123, "importance": "main"},
        None,
    ]
    participants, warnings = normalize_participants(raw)
    assert participants == [EventParticipant("Lâm Thanh", "main")]
    assert warnings == []


def test_normalize_participants_missing_importance_defaults_mentioned():
    participants, warnings = normalize_participants([{"name": "A"}])
    assert participants == [EventParticipant("A", "mentioned")]
    assert warnings == []


def test_duplicate_participant_keeps_higher_rank():
    raw = [
        {"name": "Lâm Thanh", "importance": "mentioned"},
        {"name": "Trần Minh", "importance": "supporting"},
        {"name": "Lâm Thanh", "importance": "main"},
        {"name": "Trần Minh", "importance": "main"},
        {"name": "Lâm Thanh", "importance": "supporting"},
    ]
    participants, warnings = normalize_participants(raw)
    assert participants == [
        EventParticipant("Lâm Thanh", "main"),
        EventParticipant("Trần Minh", "main"),
    ]
    assert warnings == []


def test_normalize_participants_name_compared_exact_after_strip():
    raw = [
        {"name": "Lâm Thanh", "importance": "mentioned"},
        {"name": "lâm thanh", "importance": "main"},
    ]
    participants, _ = normalize_participants(raw)
    assert participants == [
        EventParticipant("Lâm Thanh", "mentioned"),
        EventParticipant("lâm thanh", "main"),
    ]


def test_list_events_sorts_by_chapter_order_filename_no_chapter_last(tmp_path):
    story = _story(tmp_path)
    _write_event(story, _event("b-no-chapter", chapter=None, order=0))
    _write_event(story, _event("z-ch2-order2", chapter=2, order=2))
    _write_event(story, _event("a-ch2-order1", chapter=2, order=1))
    _write_event(story, _event("c-ch2-order1", chapter=2, order=1))
    _write_event(story, _event("d-ch1", chapter=1, order=9))
    _write_event(story, _event("a-no-chapter", chapter=None, order=-5))

    events, warnings = list_events(story)
    assert warnings == []
    assert [e.id for e in events] == [
        "d-ch1",
        "a-ch2-order1",
        "c-ch2-order1",
        "z-ch2-order2",
        "a-no-chapter",
        "b-no-chapter",
    ]


def test_list_events_empty_when_no_dir(tmp_path):
    story = _story(tmp_path)
    assert list_events(story) == ([], [])


def test_list_events_corrupt_file_warns_and_others_still_read(tmp_path):
    story = _story(tmp_path)
    _write_event(story, _event("ok", title="Ổn", chapter=1))
    (story.root / "events" / "evt-bad.md").write_text(
        "---\nid: bad\ntitle: [không đóng\n---\n", encoding="utf-8"
    )
    (story.root / "events" / "evt-notitle.md").write_text(
        "---\nid: notitle\n---\n", encoding="utf-8"
    )

    events, warnings = list_events(story)
    assert [e.id for e in events] == ["ok"]
    assert len(warnings) == 2


def test_list_events_skips_malformed_filenames_with_warning(tmp_path):
    story = _story(tmp_path)
    _write_event(story, _event("ok"))
    events_dir = story.root / "events"
    (events_dir / "notes.md").write_text("---\nid: notes\ntitle: X\n---\n", encoding="utf-8")
    (events_dir / "evt-Bad_Name.md").write_text(
        "---\nid: bad\ntitle: X\n---\n", encoding="utf-8"
    )
    (events_dir / "subdir").mkdir()

    events, warnings = list_events(story)
    assert [e.id for e in events] == ["ok"]
    assert len(warnings) == 2


def test_read_event_roundtrip_and_errors(tmp_path):
    story = _story(tmp_path)
    event = _event("abc", title="Tiêu đề", chapter=2, body="Nội dung.")
    _write_event(story, event)

    assert read_event(story, "abc") == event

    with pytest.raises(NotFoundError):
        read_event(story, "missing")


@pytest.mark.parametrize("bad_id", ["../x", "a/b", "A", "", "a\\b", "%2e%2e"])
def test_read_event_rejects_unsafe_ids(tmp_path, bad_id):
    story = _story(tmp_path)
    with pytest.raises(ValidationError):
        read_event(story, bad_id)


def test_create_event_generates_unique_slug_and_default_canon(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)

    event, warnings = create_event(
        story,
        cache,
        {
            "title": "Bắt cóc thần bí",
            "chapter": 3,
            "participants": [{"name": "Lâm Thanh", "importance": "main"}],
            "body": "Mô tả.",
        },
    )
    assert event.id == "bat-coc-than-bi"
    assert event.status == "canon"
    assert event.chapter == 3
    assert event.order == 0
    assert event.time_label == ""
    assert event.body == "Mô tả."
    assert warnings == []
    path = story.root / "events" / "evt-bat-coc-than-bi.md"
    assert path.is_file()
    assert read_event(story, "bat-coc-than-bi") == event

    second, _ = create_event(story, cache, {"title": "Bắt cóc thần bí"})
    assert second.id == "bat-coc-than-bi-2"
    assert (story.root / "events" / "evt-bat-coc-than-bi-2.md").is_file()

    third, _ = create_event(story, cache, {"title": "Bắt cóc thần bí"})
    assert third.id == "bat-coc-than-bi-3"


def test_create_event_explicit_id_and_conflict(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)

    event, _ = create_event(story, cache, {"id": "my-evt", "title": "Khác"})
    assert event.id == "my-evt"
    assert (story.root / "events" / "evt-my-evt.md").is_file()

    with pytest.raises(ConflictError):
        create_event(story, cache, {"id": "my-evt", "title": "Khác"})

    with pytest.raises(ValidationError):
        create_event(story, cache, {"id": "../bad", "title": "Khác"})


def test_create_event_requires_title_and_normalizes_bad_status(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    with pytest.raises(ValidationError):
        create_event(story, cache, {"title": "  "})
    with pytest.raises(ValidationError):
        create_event(story, cache, {})

    event, warnings = create_event(
        story, cache, {"title": "X", "status": "unknown",
                       "participants": [{"name": "A", "importance": "bad"}]}
    )
    assert event.status == "canon"
    assert event.participants == [EventParticipant("A", "mentioned")]
    assert len(warnings) == 2


def test_update_event_preserves_absent_fields_and_backs_up(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    created, _ = create_event(
        story,
        cache,
        {
            "title": "Ban đầu",
            "chapter": 2,
            "order": 5,
            "time_label": "Chiều",
            "participants": [{"name": "Lâm Thanh", "importance": "main"}],
            "status": "draft",
            "body": "Thân cũ.",
        },
    )

    updated, warnings = update_event(story, cache, created.id, {"order": 9})
    assert warnings == []
    assert updated.id == created.id
    assert updated.title == "Ban đầu"
    assert updated.chapter == 2
    assert updated.order == 9
    assert updated.time_label == "Chiều"
    assert updated.participants == created.participants
    assert updated.status == "draft"
    assert updated.body == "Thân cũ."
    assert read_event(story, created.id) == updated
    backups = list((cache / "history").glob(f"*evt-{created.id}.md"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == render_event(created)


def test_update_event_can_change_fields_and_clear_chapter(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    created, _ = create_event(
        story, cache, {"title": "Tên cũ", "chapter": 2, "status": "draft"}
    )

    updated, _ = update_event(
        story,
        cache,
        created.id,
        {
            "id": "ignored",
            "title": "Tên mới",
            "chapter": None,
            "status": "canon",
            "participants": [{"name": "Trần Minh", "importance": "supporting"}],
            "body": "Thân mới.",
        },
    )
    assert updated.id == created.id
    assert updated.title == "Tên mới"
    assert updated.chapter is None
    assert updated.status == "canon"
    assert updated.participants == [EventParticipant("Trần Minh", "supporting")]
    assert updated.body == "Thân mới."

    with pytest.raises(ValidationError):
        update_event(story, cache, created.id, {"title": " "})
    with pytest.raises(NotFoundError):
        update_event(story, cache, "missing", {"order": 1})


def test_update_event_rejects_unsafe_id(tmp_path):
    story = _story(tmp_path)
    with pytest.raises(ValidationError):
        update_event(story, _cache(tmp_path), "../x", {"order": 1})


def test_delete_event_moves_to_trash(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    created, _ = create_event(story, cache, {"title": "Xoá tôi"})
    path = story.root / "events" / f"evt-{created.id}.md"
    assert path.is_file()

    dest = delete_event(story, cache, created.id)
    assert not path.exists()
    assert dest.exists()
    assert dest.parent == cache / "trash"
    assert dest.name.endswith(f"evt-{created.id}.md")


def test_delete_event_errors(tmp_path):
    story = _story(tmp_path)
    cache = _cache(tmp_path)
    with pytest.raises(NotFoundError):
        delete_event(story, cache, "missing")
    with pytest.raises(ValidationError):
        delete_event(story, cache, "../x")


def test_current_position_no_chapters(tmp_path):
    story = _story(tmp_path)
    assert current_position(story) == {
        "current_chapter": 0,
        "draft_chapter": None,
        "note": "",
    }


def test_current_position_official_only(tmp_path):
    story = _story(tmp_path)
    chapters = story.root / "chapters"
    chapters.mkdir()
    (chapters / "ch-001.md").write_text("x", encoding="utf-8")
    (chapters / "ch-002.md").write_text("x", encoding="utf-8")
    assert current_position(story) == {
        "current_chapter": 2,
        "draft_chapter": None,
        "note": "",
    }


def test_current_position_draft_not_newer(tmp_path):
    story = _story(tmp_path)
    chapters = story.root / "chapters"
    chapters.mkdir()
    (chapters / "ch-003.md").write_text("x", encoding="utf-8")
    (chapters / "ch-003.draft.md").write_text("x", encoding="utf-8")
    (chapters / "ch-001.draft.md").write_text("x", encoding="utf-8")
    assert current_position(story) == {
        "current_chapter": 3,
        "draft_chapter": None,
        "note": "",
    }


def test_current_position_draft_newer_sets_note(tmp_path):
    story = _story(tmp_path)
    chapters = story.root / "chapters"
    chapters.mkdir()
    (chapters / "ch-002.md").write_text("x", encoding="utf-8")
    (chapters / "ch-004.draft.md").write_text("x", encoding="utf-8")
    assert current_position(story) == {
        "current_chapter": 2,
        "draft_chapter": 4,
        "note": "Có nháp chương 4 mới hơn chương chính thức 2.",
    }
