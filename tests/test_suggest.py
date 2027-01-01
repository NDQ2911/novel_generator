from __future__ import annotations

import json

import pytest

from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness.beats import generate_beats_text, suggest_beats
from novelharness.errors import (
    JsonParseError,
    ProviderError,
    ValidationError,
)
from novelharness.frontmatter import Doc, read_doc, write_doc
from novelharness.suggest import SUGGEST_KINDS, suggest_ai


def _fake_chat(reply) -> FakeLLM:
    fake = FakeLLM()
    text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
    fake.queue("chat", text)
    return fake


def _snapshot(root) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _user(fake: FakeLLM, index: int = 0) -> str:
    return fake.calls[index]["messages"][1]["content"]


# ---------------------------------------------------------------------------
# character
# ---------------------------------------------------------------------------

def test_suggest_character_valid_json_defaults_and_prompt(project, cfg):
    story = setup_basic_story(project)
    before = _snapshot(project)
    reply = {
        "name": "Hà My",
        "aliases": ["My", "Hà"],
        "status": "alive",
        "description": "phóng viên mới",
        "tinh_cach": "điềm tĩnh",
        "dac_diem": ["nhớ dai", "sợ nước"],
        "body": "# Hà My\n\nĐồng nghiệp cũ.",
    }
    fake = _fake_chat(reply)
    result = suggest_ai(story, cfg, "character", {}, client=fake)

    assert result["kind"] == "character"
    assert result["warnings"] == []
    assert list(result["draft"]) == [
        "name",
        "aliases",
        "status",
        "description",
        "tinh_cach",
        "dac_diem",
        "body",
    ]
    assert result["draft"] == reply

    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["role"] == "chat"
    assert call["max_tokens"] == 1200
    assert call["stream"] is None
    system = call["messages"][0]["content"]
    assert call["messages"][0]["role"] == "system"
    assert "JSON" in system
    assert '"tinh_cach"' in system and '"dac_diem"' in system
    user = _user(fake)
    for needle in ["Tiền đề", "Tóm tắt truyện", "Lâm Thanh", "Trần Minh"]:
        assert needle in user
    assert '"name"' in user and '"body"' in user
    # Không ghi file nào (story/, prompts/, .harness/...).
    assert _snapshot(project) == before


def test_suggest_character_missing_optional_fields_use_defaults(project, cfg):
    story = setup_basic_story(project)
    fake = _fake_chat({"name": "  An  "})
    result = suggest_ai(story, cfg, "character", {}, client=fake)
    assert result["draft"] == {
        "name": "An",
        "aliases": [],
        "status": "draft",
        "description": "",
        "tinh_cach": "",
        "dac_diem": [],
        "body": "",
    }


def test_suggest_character_coerces_wrong_types(project, cfg):
    story = setup_basic_story(project)
    fake = _fake_chat(
        {
            "name": "An",
            "aliases": "Bạn thân",
            "status": 123,
            "description": None,
            "tinh_cach": 42,
            "dac_diem": "nhớ dai",
            "body": {"bad": True},
        }
    )
    result = suggest_ai(story, cfg, "character", {}, client=fake)
    assert result["draft"] == {
        "name": "An",
        "aliases": ["Bạn thân"],
        "status": "draft",
        "description": "",
        "tinh_cach": "",
        "dac_diem": ["nhớ dai"],
        "body": "",
    }


# ---------------------------------------------------------------------------
# event
# ---------------------------------------------------------------------------

def test_suggest_event_normalizes_participants_forces_draft(project, cfg):
    story = setup_basic_story(project)
    before = _snapshot(project)
    reply = {
        "title": "  Bắt cóc thần bí  ",
        "chapter": "3",
        "order": "2",
        "time_label": " Đêm mưa ",
        "participants": [
            {"name": "Lâm Thanh", "importance": "main"},
            {"name": "Lâm Thanh", "importance": "mentioned"},
            {"name": "Trần Minh", "importance": "weird"},
            {"name": "", "importance": "main"},
            {"name": "Bến Cảng"},
        ],
        "status": "canon",
        "body": "Diễn biến chính.",
    }
    fake = _fake_chat(reply)
    result = suggest_ai(story, cfg, "event", {}, client=fake)

    assert result["kind"] == "event"
    assert list(result["draft"]) == [
        "title",
        "chapter",
        "order",
        "time_label",
        "participants",
        "status",
        "body",
    ]
    assert result["draft"] == {
        "title": "Bắt cóc thần bí",
        "chapter": 3,
        "order": 2,
        "time_label": "Đêm mưa",
        "participants": [
            {"name": "Lâm Thanh", "importance": "main"},
            {"name": "Trần Minh", "importance": "mentioned"},
            {"name": "Bến Cảng", "importance": "mentioned"},
        ],
        "status": "draft",
        "body": "Diễn biến chính.",
    }
    assert len(result["warnings"]) == 1
    assert "Trần Minh" in result["warnings"][0]
    assert "mentioned" in result["warnings"][0]
    assert _snapshot(project) == before


def test_suggest_event_defaults_and_invalid_chapter(project, cfg):
    story = setup_basic_story(project)
    fake = _fake_chat({"title": "T", "chapter": -2, "participants": "x"})
    result = suggest_ai(story, cfg, "event", {}, client=fake)
    assert result["draft"] == {
        "title": "T",
        "chapter": None,
        "order": 0,
        "time_label": "",
        "participants": [],
        "status": "draft",
        "body": "",
    }
    assert result["warnings"] == []


def test_suggest_event_includes_chapter_draft_or_beat_and_payload(project, cfg):
    story = setup_basic_story(project)
    write_doc(
        story.draft(3),
        Doc({"chapter": 3, "title": "Nháp"}, "Bản nháp chương ba có cảnh phản bội."),
    )
    fake = FakeLLM()
    fake.queue("chat", json.dumps({"title": "Phản bội"}, ensure_ascii=False))
    fake.queue("chat", json.dumps({"title": "Từ beat"}, ensure_ascii=False))
    payload = {
        "instruction": "Tập trung vào cảnh phản bội",
        "chapter": 3,
        "current": {"title": "Sự kiện cũ"},
    }
    suggest_ai(story, cfg, "event", payload, client=fake)
    user = _user(fake, 0)
    assert "Tập trung vào cảnh phản bội" in user
    assert "Sự kiện cũ" in user
    assert "Bản nháp chương ba có cảnh phản bội." in user

    # Chương 2 chưa có draft/chính thức nhưng có beat.
    suggest_ai(story, cfg, "event", {"chapter": 2}, client=fake)
    user2 = _user(fake, 1)
    assert "Lâm Thanh về phòng trọ." in user2


# ---------------------------------------------------------------------------
# note
# ---------------------------------------------------------------------------

def test_suggest_note_valid_defaults_and_link_coercion(project, cfg):
    story = setup_basic_story(project)
    before = _snapshot(project)
    reply = {
        "title": "Ý tưởng mở đầu",
        "linked_characters": ["Lâm Thanh", 5, "  "],
        "linked_chapters": [1, "2", "x"],
        "linked_events": "bat-coc",
        "body": "Nội dung ghi chú.",
        "extra": "bỏ qua",
    }
    fake = _fake_chat(reply)
    result = suggest_ai(story, cfg, "note", {}, client=fake)

    assert result["kind"] == "note"
    assert list(result["draft"]) == [
        "title",
        "linked_characters",
        "linked_chapters",
        "linked_events",
        "body",
    ]
    assert result["draft"] == {
        "title": "Ý tưởng mở đầu",
        "linked_characters": ["Lâm Thanh"],
        "linked_chapters": [1, 2],
        "linked_events": ["bat-coc"],
        "body": "Nội dung ghi chú.",
    }
    assert any("linked_chapters" in warning and "x" in warning for warning in result["warnings"])
    assert _snapshot(project) == before

    fake2 = _fake_chat({"title": "Tối giản"})
    result2 = suggest_ai(story, cfg, "note", {}, client=fake2)
    assert result2["draft"] == {
        "title": "Tối giản",
        "linked_characters": [],
        "linked_chapters": [],
        "linked_events": [],
        "body": "",
    }
    assert result2["warnings"] == []


# ---------------------------------------------------------------------------
# beat
# ---------------------------------------------------------------------------

def test_suggest_beat_valid_context_and_no_file_written(project, cfg):
    story = setup_basic_story(project)
    before = _snapshot(project)
    fake = _fake_chat({"body": "1. A\n2. B\n3. C", "extra": "bỏ qua"})
    result = suggest_ai(
        story,
        cfg,
        "beat",
        {"chapter": 3, "instruction": "Thêm căng thẳng"},
        client=fake,
    )
    assert result["kind"] == "beat"
    assert result["draft"] == {"body": "1. A\n2. B\n3. C"}
    assert result["warnings"] == []

    user = _user(fake)
    assert "Thêm căng thẳng" in user
    assert "Arc 1" in user
    assert "Mô tả diễn biến chính của arc 1" in user
    assert "Trời mưa. Lâm Thanh đứng ở bến cảng." in user
    assert "5–10" in user
    assert _snapshot(project) == before


def test_suggest_beat_includes_all_arcs_if_needed(project, cfg):
    story = setup_basic_story(project)
    arc_dir = project / "story/outline/arcs"
    write_doc(arc_dir / "arc-02.md", Doc({"title": "Arc 2"}, "Xung đột lớn ở arc hai."))
    fake = _fake_chat({"body": "1. X"})
    suggest_ai(story, cfg, "beat", {"chapter": 3}, client=fake)
    user = _user(fake)
    assert "Mô tả diễn biến chính của arc 1" in user
    assert "Xung đột lớn ở arc hai." in user


# ---------------------------------------------------------------------------
# errors / validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("kind", "reply"),
    [
        ("character", "không phải json"),
        ("character", {"aliases": []}),
        ("character", {"name": "   "}),
        ("character", {"name": 123}),
        ("event", {"body": "thiếu title"}),
        ("event", {"title": "  "}),
        ("note", {"body": "thiếu title"}),
        ("note", {"title": None}),
        ("beat", {"other": "thiếu body"}),
        ("beat", {"body": "   "}),
        ("beat", {"body": 12}),
        ("note", ["không phải object"]),
        ("event", "[]"),
    ],
)
def test_suggest_bad_json_or_missing_required_key_raises_json_parse_error(
    project, cfg, kind, reply
):
    story = setup_basic_story(project)
    fake = _fake_chat(reply)
    before = _snapshot(project)
    with pytest.raises(JsonParseError):
        suggest_ai(story, cfg, kind, {}, client=fake)
    assert _snapshot(project) == before


def test_suggest_unknown_kind_raises_validation_error_without_llm_call(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    with pytest.raises(ValidationError):
        suggest_ai(story, cfg, "location", {}, client=fake)
    assert fake.calls == []
    with pytest.raises(ValidationError):
        suggest_ai(story, cfg, "CHARACTER", {}, client=fake)
    assert fake.calls == []


def test_suggest_invalid_payload_raises_validation_error_without_llm_call(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    with pytest.raises(ValidationError):
        suggest_ai(story, cfg, "note", ["not", "a", "dict"], client=fake)
    assert fake.calls == []


def test_suggest_kinds_constant():
    assert SUGGEST_KINDS == ("character", "event", "beat", "note")


# ---------------------------------------------------------------------------
# payload handling, stream, bounds
# ---------------------------------------------------------------------------

def test_suggest_forwards_stream_out(project, cfg):
    story = setup_basic_story(project)
    raw = json.dumps({"name": "An"}, ensure_ascii=False)
    fake = FakeLLM()
    fake.queue("chat", raw)
    chunks: list[str] = []
    result = suggest_ai(
        story, cfg, "character", {}, client=fake, stream_out=chunks.append
    )
    assert result["draft"]["name"] == "An"
    assert chunks == [raw]


def test_suggest_ignores_bad_instruction_chapter_current_gracefully(project, cfg):
    story = setup_basic_story(project)
    fake = _fake_chat({"title": "T"})
    result = suggest_ai(
        story,
        cfg,
        "note",
        {"instruction": 123, "chapter": "abc", "current": "không phải dict"},
        client=fake,
    )
    assert result["draft"]["title"] == "T"
    user = _user(fake)
    assert "123" not in user
    assert "không phải dict" not in user


def test_suggest_bounds_large_premise_and_current(project, cfg):
    story = setup_basic_story(project)
    write_doc(
        story.resolve("bible/premise.md"),
        Doc({"name": "Tiền đề"}, "A" * 50000),
    )
    write_doc(
        story.resolve("state/summary.md"),
        Doc({}, "B" * 50000),
    )
    fake = _fake_chat({"name": "An"})
    suggest_ai(
        story,
        cfg,
        "character",
        {"instruction": "C" * 20000, "current": {"note": "D" * 30000}},
        client=fake,
    )
    user = _user(fake)
    assert len(user) < 15000


# ---------------------------------------------------------------------------
# beats extraction
# ---------------------------------------------------------------------------

def test_generate_beats_text_returns_text_without_creating_file(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    raw = "1. Một.\n2. Hai.\n3. Ba."
    fake.queue("writer", raw)
    chunks: list[str] = []
    text = generate_beats_text(
        story, cfg, 3, client=fake, arc=1, stream_out=chunks.append
    )
    assert text == raw
    assert chunks == [raw]
    assert not story.beats(3).exists()
    call = fake.calls[0]
    assert call["role"] == "writer"
    assert call["max_tokens"] == 800
    assert call["stream"] is None
    user = call["messages"][1]["content"]
    for needle in ["<outline_arc>", "<tom_tat_truyen>", "<doan_truoc>", "chương 3"]:
        assert needle in user


def test_generate_beats_text_empty_response_error_unchanged(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    fake.queue("writer", "   ")
    with pytest.raises(ProviderError, match="Phản hồi rỗng hoặc bị chặn"):
        generate_beats_text(story, cfg, 3, client=fake, arc=1)


def test_suggest_beats_still_writes_file(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    fake.queue("writer", "1. Ghi vào file.")
    path = suggest_beats(story, cfg, 3, client=fake, arc=1)
    assert path == story.beats(3)
    assert path.exists()
    assert read_doc(path).body.strip() == "1. Ghi vào file."


def test_no_new_files_for_all_kinds(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 9, "Chín", "Lâm Thanh", [], "1. Beat chín.")
    before = _snapshot(project)
    replies = {
        "character": {"name": "Nhân vật mới"},
        "event": {"title": "Sự kiện mới"},
        "note": {"title": "Ghi chú mới"},
        "beat": {"body": "1. Beat mới"},
    }
    for kind, reply in replies.items():
        fake = _fake_chat(reply)
        result = suggest_ai(story, cfg, kind, {"chapter": 2}, client=fake)
        assert result["kind"] == kind
    assert _snapshot(project) == before
