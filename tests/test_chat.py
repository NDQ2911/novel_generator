from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from conftest import add_chapter, add_entity, setup_basic_story
from fakes import FakeLLM
from novelharness.chat import (
    CHAT_DIR,
    ChatSession,
    ChatTurn,
    build_chat_context,
    create_chat,
    delete_chat,
    list_chats,
    parse_chat,
    read_chat,
    render_chat,
    send_chat_message,
    update_chat,
    validate_pinned,
)
from novelharness.default_prompts import DEFAULT_PROMPTS
from novelharness.errors import HarnessError, NotFoundError, ProviderError, ValidationError
from novelharness.frontmatter import Doc, parse_text, write_doc
from novelharness.prompts import load_prompt
from novelharness.story import Story
from novelharness.tokens import estimate_tokens

TODAY = date.today().isoformat()
DEFAULT_TITLE = "Cuộc trò chuyện mới"
TRIM_SUFFIX = "…(còn tiếp, chưa nạp hết)"


def _write_chat(story: Story, session: ChatSession) -> Path:
    path = story.root / CHAT_DIR / f"{session.id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_chat(session), encoding="utf-8", newline="\n")
    return path


def _session(
    chat_id: str,
    *,
    title: str = "Phiên chat",
    created: str = "2026-12-29",
    updated: str = "2026-12-30",
    model: str = "gemini-2.5-flash",
    pinned: list[str] | None = None,
    turns: list[ChatTurn] | None = None,
) -> ChatSession:
    return ChatSession(
        id=chat_id,
        title=title,
        created=created,
        updated=updated,
        model=model,
        pinned=list(pinned or []),
        turns=list(turns or []),
    )


# ---------------------------------------------------------------------------
# render / parse
# ---------------------------------------------------------------------------

def test_render_parse_roundtrip_multiline_vietnamese_and_pinned():
    session = ChatSession(
        id="phan-tich-chuong-1",
        title="Phân tích chương 1",
        created="2026-12-29",
        updated="2026-12-30",
        model="gemini-2.5-flash",
        pinned=["notes/y-tuong.md", "chapters/ch-001.md"],
        turns=[
            ChatTurn(
                role="user",
                text="Xin chào\nDòng hai\n\nĐoạn ba",
                date="2026-12-29",
            ),
            ChatTurn(
                role="assistant",
                text="**Trả lời**\n- ý một\n- ý hai",
                date="2026-12-30",
            ),
        ],
    )
    text = render_chat(session)
    assert parse_chat(text, chat_id=session.id) == session

    meta = parse_text(text).meta
    assert list(meta) == ["title", "created", "updated", "model", "pinned"]
    assert meta["pinned"] == ["notes/y-tuong.md", "chapters/ch-001.md"]
    assert (
        "## Bạn\n\nXin chào\nDòng hai\n\nĐoạn ba\n\n_2026-12-29_\n\n"
        "## Trợ lý\n\n**Trả lời**\n- ý một\n- ý hai\n\n_2026-12-30_\n"
    ) in text


def test_render_parse_empty_turns_and_optional_pinned_filtering():
    empty = _session("rong", pinned=[], turns=[])
    assert parse_chat(render_chat(empty), chat_id="rong") == empty

    text = (
        "---\n"
        "title: Không có pinned\n"
        "created: '2026-12-29'\n"
        "updated: '2026-12-30'\n"
        "model: ''\n"
        "---\n"
        "\n"
        "## Bạn\n\nChào\n\n_2026-12-30_\n"
    )
    parsed = parse_chat(text, chat_id="khong-pinned")
    assert parsed.pinned == []
    assert parsed.model == ""
    assert parsed.turns == [ChatTurn("user", "Chào", "2026-12-30")]

    mixed = (
        "---\n"
        "title: Lọc pinned\n"
        "created: 2026-12-29\n"
        "updated: 2026-12-30\n"
        "model: abc\n"
        "pinned:\n"
        "  - notes/a.md\n"
        "  - 123\n"
        "  - null\n"
        "  - notes/b.md\n"
        "---\n"
    )
    parsed_mixed = parse_chat(mixed, chat_id="loc-pinned")
    assert parsed_mixed.created == "2026-12-29"
    assert parsed_mixed.pinned == ["notes/a.md", "notes/b.md"]

    not_list = (
        "---\n"
        "title: Pinned sai kiểu\n"
        "pinned: notes/a.md\n"
        "---\n"
    )
    assert parse_chat(not_list, chat_id="pinned-sai").pinned == []


def test_parse_chat_rejects_missing_title_and_bad_yaml():
    with pytest.raises(ValidationError):
        parse_chat("---\ncreated: 2026-12-29\n---\n", chat_id="abc")
    with pytest.raises(ValidationError):
        parse_chat("---\ntitle: '   '\n---\n", chat_id="abc")
    with pytest.raises(HarnessError):
        parse_chat("---\ntitle: [không đóng\n---\n", chat_id="abc")


# ---------------------------------------------------------------------------
# list / create / read / update / delete
# ---------------------------------------------------------------------------

def test_list_chats_missing_dir_returns_empty(tmp_path):
    story = Story(tmp_path / "story")
    (tmp_path / "story").mkdir()
    assert list_chats(story) == []


def test_list_chats_skips_corrupt_and_sorts_updated_desc_then_id_asc(project):
    story = Story(project / "story")
    _write_chat(story, _session(
        "b-cu", title="Cũ", updated="2026-01-01", model="m1",
        pinned=["notes/a.md"],
        turns=[ChatTurn("user", "hi", "2026-01-01")],
    ))
    _write_chat(story, _session("z-moi", title="Mới Z", updated="2026-12-30", model="m2"))
    _write_chat(story, _session("a-moi", title="Mới A", updated="2026-12-30", model="m3"))

    chats_dir = story.root / CHAT_DIR
    (chats_dir / "hong-yaml.md").write_text("---\ntitle: [hỏng\n---\n", encoding="utf-8")
    (chats_dir / "khong-title.md").write_text("---\nupdated: 2026-12-30\n---\n", encoding="utf-8")
    (chats_dir / "Bad-Slug.md").write_text(render_chat(_session("bad")), encoding="utf-8")
    (chats_dir / "ghi-chu.txt").write_text("không phải markdown", encoding="utf-8")
    (chats_dir / "thu-muc.md").mkdir()

    listed = list_chats(story)
    assert listed == [
        {
            "id": "a-moi",
            "title": "Mới A",
            "updated": "2026-12-30",
            "model": "m3",
            "pinned": [],
            "turn_count": 0,
        },
        {
            "id": "z-moi",
            "title": "Mới Z",
            "updated": "2026-12-30",
            "model": "m2",
            "pinned": [],
            "turn_count": 0,
        },
        {
            "id": "b-cu",
            "title": "Cũ",
            "updated": "2026-01-01",
            "model": "m1",
            "pinned": ["notes/a.md"],
            "turn_count": 1,
        },
    ]


def test_create_chat_defaults_unique_ids_and_writes_parseable_file(project, cfg):
    story = Story(cfg.story_dir)
    first = create_chat(story, cfg.cache_dir)
    assert first.id == "cuoc-tro-chuyen-moi"
    assert first.title == DEFAULT_TITLE
    assert first.created == TODAY and first.updated == TODAY
    assert first.model == ""
    assert first.pinned == [] and first.turns == []
    path = story.root / CHAT_DIR / f"{first.id}.md"
    assert path.is_file()
    assert parse_chat(path.read_text(encoding="utf-8"), chat_id=first.id) == first

    second = create_chat(story, cfg.cache_dir, model="gemini-2.5-flash")
    third = create_chat(story, cfg.cache_dir)
    assert second.id == "cuoc-tro-chuyen-moi-2"
    assert second.model == "gemini-2.5-flash"
    assert third.id == "cuoc-tro-chuyen-moi-3"

    custom = create_chat(story, cfg.cache_dir, title="  Phân tích chương 1  ")
    assert custom.id == "phan-tich-chuong-1"
    assert custom.title == "Phân tích chương 1"

    fallback = create_chat(story, cfg.cache_dir, title="!!!")
    assert fallback.id == "cuoc-tro-chuyen"
    assert read_chat(story, fallback.id) == fallback


def test_create_chat_rejects_blank_or_nonstring_title(project, cfg):
    story = Story(cfg.story_dir)
    with pytest.raises(ValidationError):
        create_chat(story, cfg.cache_dir, title="   ")
    with pytest.raises(ValidationError):
        create_chat(story, cfg.cache_dir, title=123)  # type: ignore[arg-type]


def test_read_chat_validates_slug_and_missing(project):
    story = Story(project / "story")
    for bad in ("../x", "Bad", "a/b", "%2e%2e", ""):
        with pytest.raises(ValidationError):
            read_chat(story, bad)
    with pytest.raises(NotFoundError):
        read_chat(story, "khong-ton-tai")


def test_update_chat_title_and_pinned_preserve_turns_and_backup(project, cfg):
    story = Story(cfg.story_dir)
    session = _session(
        "phien-1",
        title="Tên cũ",
        created="2026-01-01",
        updated="2026-01-01",
        model="model-cu",
        pinned=["notes/a.md"],
        turns=[ChatTurn("user", "Câu hỏi", "2026-01-01")],
    )
    path = _write_chat(story, session)
    old_bytes = path.read_bytes()

    updated = update_chat(
        story, cfg.cache_dir, "phien-1",
        title="  Tên mới  ",
        pinned=["notes/a.md", "chapters/ch-001.md", "notes/a.md"],
    )
    assert updated.title == "Tên mới"
    assert updated.pinned == ["notes/a.md", "chapters/ch-001.md"]
    assert updated.created == "2026-01-01"
    assert updated.updated == TODAY
    assert updated.model == "model-cu"
    assert updated.turns == [ChatTurn("user", "Câu hỏi", "2026-01-01")]
    assert read_chat(story, "phien-1") == updated
    history = cfg.cache_dir / "history"
    assert any(p.is_file() for p in history.iterdir())

    # Chỉ đổi title thì giữ pinned; chỉ đổi pinned thì giữ title.
    only_title = update_chat(story, cfg.cache_dir, "phien-1", title="Chỉ title")
    assert only_title.title == "Chỉ title"
    assert only_title.pinned == ["notes/a.md", "chapters/ch-001.md"]
    only_pinned = update_chat(story, cfg.cache_dir, "phien-1", pinned=["events/evt-bat-coc.md"])
    assert only_pinned.title == "Chỉ title"
    assert only_pinned.pinned == ["events/evt-bat-coc.md"]
    assert old_bytes != path.read_bytes()

    before_bad = path.read_bytes()
    with pytest.raises(ValidationError):
        update_chat(story, cfg.cache_dir, "phien-1", pinned=["bible/premise.md"])
    assert path.read_bytes() == before_bad


def test_update_chat_validates_slug_and_existence(project, cfg):
    story = Story(cfg.story_dir)
    with pytest.raises(ValidationError):
        update_chat(story, cfg.cache_dir, "../x", title="x")
    with pytest.raises(NotFoundError):
        update_chat(story, cfg.cache_dir, "khong-co", title="x")


def test_delete_chat_moves_to_trash_and_returns_destination(project, cfg):
    story = Story(cfg.story_dir)
    session = create_chat(story, cfg.cache_dir, title="Xoá thử")
    path = story.root / CHAT_DIR / f"{session.id}.md"
    assert path.is_file()

    dest = delete_chat(story, cfg.cache_dir, session.id)
    assert isinstance(dest, Path)
    assert not path.exists()
    assert dest.is_file()
    assert dest.parent == cfg.cache_dir / "trash"
    assert "Xoá thử" in dest.read_text(encoding="utf-8")
    assert list_chats(story) == []

    with pytest.raises(NotFoundError):
        delete_chat(story, cfg.cache_dir, session.id)
    with pytest.raises(ValidationError):
        delete_chat(story, cfg.cache_dir, "../x")


# ---------------------------------------------------------------------------
# validate_pinned
# ---------------------------------------------------------------------------

def test_validate_pinned_accepts_all_kinds_and_dedupes_in_order(tmp_path):
    story = Story(tmp_path / "story")
    (tmp_path / "story").mkdir()
    refs = [
        "bible/characters/lam-thanh.md",
        "bible/locations/ben-cang.md",
        "bible/items/la-thu.md",
        "bible/factions/hoi-den.md",
        "chapters/ch-001.md",
        "chapters/ch-012.draft.md",
        "events/evt-bat-coc.md",
        "notes/y-tuong-chinh.md",
        "notes/" + "a" * 64 + ".md",
        "events/evt-" + "b" * 64 + ".md",
        "bible/characters/lam-thanh.md",
        "notes/y-tuong-chinh.md",
    ]
    assert validate_pinned(story, refs) == [
        "bible/characters/lam-thanh.md",
        "bible/locations/ben-cang.md",
        "bible/items/la-thu.md",
        "bible/factions/hoi-den.md",
        "chapters/ch-001.md",
        "chapters/ch-012.draft.md",
        "events/evt-bat-coc.md",
        "notes/y-tuong-chinh.md",
        "notes/" + "a" * 64 + ".md",
        "events/evt-" + "b" * 64 + ".md",
    ]
    assert validate_pinned(story, []) == []


@pytest.mark.parametrize(
    "bad",
    [
        "bible/premise.md",
        "bible/world.md",
        "bible/style.md",
        "bible/rules.md",
        "bible/timeline.md",
        "story/notes/a.md",
        "state/summary.md",
        "ai/chats/abc.md",
        "../x.md",
        "notes/../a.md",
        "bible/characters/../../x.md",
        "/etc/passwd",
        "C:/x.md",
        "C:\\x.md",
        "bible\\characters\\lam-thanh.md",
        "notes/%2e%2e/a.md",
        "notes/a%20b.md",
        "notes/a b.md",
        "Bible/characters/lam-thanh.md",
        "bible/characters/Lam-Thanh.md",
        "notes/ABC.md",
        "notes/-bad.md",
        "notes/a_b.md",
        "notes/a/b.md",
        "notes/.md",
        "notes/a.txt",
        "notes/" + "a" * 65 + ".md",
        "chapters/ch-1.md",
        "chapters/ch-0001.md",
        "chapters/ch-001.report.md",
        "chapters/ch-001.beats.md",
        "chapters/ch-abc.md",
        "chapters/ch-००१.md",
        "events/foo.md",
        "events/evt-.md",
        "events/evt-A.md",
        "notes/a.md ",
        " notes/a.md",
        "notes/a.md\n",
        "notes/\x00a.md",
    ],
)
def test_validate_pinned_rejects_invalid_refs(tmp_path, bad):
    story = Story(tmp_path / "story")
    (tmp_path / "story").mkdir()
    with pytest.raises(ValidationError):
        validate_pinned(story, [bad])


@pytest.mark.parametrize("bad_list", ["notes/a.md", None, 123, {"notes/a.md": 1}])
def test_validate_pinned_requires_list(tmp_path, bad_list):
    story = Story(tmp_path / "story")
    (tmp_path / "story").mkdir()
    with pytest.raises(ValidationError):
        validate_pinned(story, bad_list)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_item", [123, None, ["notes/a.md"], {"x": 1}])
def test_validate_pinned_requires_string_items(tmp_path, bad_item):
    story = Story(tmp_path / "story")
    (tmp_path / "story").mkdir()
    with pytest.raises(ValidationError):
        validate_pinned(story, [bad_item])  # type: ignore[list-item]


# ---------------------------------------------------------------------------
# build_chat_context
# ---------------------------------------------------------------------------

def _prepare_context_story(project):
    story = setup_basic_story(project)
    write_doc(
        story.root / "state/summary.md",
        Doc({}, "# Tóm tắt truyện\n\nLâm Thanh tìm lại lá thư ở bến cảng.\n"),
    )
    add_entity(
        project, "character", "lam-thanh", "Lâm Thanh", ["Thanh"],
        body="# Lâm Thanh\n\nNHÂN-VẬT-LÂM-THANH: phóng viên điều tra.\n",
    )
    add_chapter(project, 1, "Mở đầu", "CHƯƠNG-MỘT: trời mưa ở bến cảng.")
    write_doc(
        story.root / "notes/ghi-chu.md",
        Doc({"title": "Ghi chú"}, "NỘI-DUNG-GHI-CHU quan trọng.\n"),
    )
    return story


def test_build_chat_context_includes_summary_state_and_pinned(project, cfg):
    story = _prepare_context_story(project)
    pinned = [
        "bible/characters/lam-thanh.md",
        "chapters/ch-001.md",
        "notes/ghi-chu.md",
        "notes/khong-ton-tai.md",
    ]
    context, history = build_chat_context(
        story, cfg, pinned=pinned, message="Phân tích nhân vật Lâm Thanh",
        history=[],
    )
    assert "## Tóm tắt truyện" in context
    assert "Lâm Thanh tìm lại lá thư ở bến cảng." in context
    assert "## Trạng thái nhân vật" in context
    assert "### Lâm Thanh" in context
    assert "Vị trí: Bến Cảng" in context
    # Chỉ giữ nhân vật liên quan khi xác định được tên.
    assert "### Người Khác" not in context
    assert "## Tệp được ghim" in context
    assert "### bible/characters/lam-thanh.md" in context
    assert "NHÂN-VẬT-LÂM-THANH" in context
    assert "### chapters/ch-001.md" in context
    assert "CHƯƠNG-MỘT" in context
    assert "### notes/ghi-chu.md" in context
    assert "NỘI-DUNG-GHI-CHU" in context
    assert "notes/khong-ton-tai.md" not in context
    assert history == []


def test_build_chat_context_falls_back_to_whole_character_states_when_no_names(project, cfg):
    story = _prepare_context_story(project)
    context, _ = build_chat_context(
        story, cfg, pinned=[], message="Chào bạn", history=[],
    )
    assert "## Trạng thái nhân vật" in context
    assert "### Lâm Thanh" in context
    assert "### Người Khác" in context


def test_build_chat_context_truncates_each_pinned_file_to_about_1500_tokens(project, cfg):
    story = _prepare_context_story(project)
    long_body = "từ " * 6000
    write_doc(story.root / "notes/dai.md", Doc({"title": "Dài"}, long_body))
    write_doc(story.root / "notes/ngan.md", Doc({"title": "Ngắn"}, "NGAN-GON"))
    context, _ = build_chat_context(
        story, cfg, pinned=["notes/dai.md", "notes/ngan.md"],
        message="Đọc ghi chú", history=[],
    )
    assert "notes/dai.md" in context
    assert "NGAN-GON" in context
    assert TRIM_SUFFIX in context
    assert long_body not in context
    segment = context.split("### notes/dai.md", 1)[1].split("### notes/ngan.md", 1)[0]
    assert estimate_tokens(segment.strip()) <= 1500


def test_build_chat_context_truncates_history_newest_first_within_budget(project, cfg):
    story = _prepare_context_story(project)
    old = ChatTurn("user", "CŨ " + "a" * 900, "2026-12-01")
    mid = ChatTurn("assistant", "GIỮA " + "b" * 450, "2026-12-02")
    recent = ChatTurn("user", "MỚI-NHẤT " + "c" * 200, "2026-12-03")
    history = [old, mid, recent]
    original = list(history)

    small_cfg = replace(cfg, budget=replace(cfg.budget, context_tokens=650))
    context, kept = build_chat_context(
        story, small_cfg, pinned=[], message="Câu hỏi ngắn",
        history=history,
    )
    assert history == original  # không mutate đầu vào
    assert kept == [recent]
    assert kept[0] is recent

    # Message dài ăn vào ngân sách -> không còn lượt nào vừa.
    big_message_cfg = replace(cfg, budget=replace(cfg.budget, context_tokens=900))
    _, kept_with_big_message = build_chat_context(
        story, big_message_cfg, pinned=[],
        message="m" * 1000,
        history=history,
    )
    assert kept_with_big_message == []

    # Đủ ngân sách -> giữ nhiều lượt theo thứ tự cũ -> mới.
    large_cfg = replace(cfg, budget=replace(cfg.budget, context_tokens=6000))
    _, kept_large = build_chat_context(
        story, large_cfg, pinned=[], message="Câu hỏi ngắn",
        history=history,
    )
    assert kept_large == [old, mid, recent]


def test_build_chat_context_uses_prompt_file_in_budget(project, cfg):
    story = _prepare_context_story(project)
    history = [ChatTurn("user", "MỘT " + "a" * 1500, "2026-12-01")]
    # Prompt ngắn -> nhiều ngân sách hơn cho lịch sử so với prompt dài.
    prompt_path = project / "prompts" / "chat.md"
    small_cfg = replace(cfg, budget=replace(cfg.budget, context_tokens=1500))
    prompt_path.write_text("Prompt ngắn.\n", encoding="utf-8")
    _, kept_short_prompt = build_chat_context(
        story, small_cfg, pinned=[], message="x", history=history,
    )
    prompt_path.write_text("P " * 1200 + "\n", encoding="utf-8")
    _, kept_long_prompt = build_chat_context(
        story, small_cfg, pinned=[], message="x", history=history,
    )
    assert kept_short_prompt == history
    assert kept_long_prompt == []


# ---------------------------------------------------------------------------
# send_chat_message
# ---------------------------------------------------------------------------

def test_send_chat_message_with_fake_llm_writes_two_turns_and_updates_title_model(
    project, cfg,
):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()
    reply = "Xin chào! Tôi là trợ lý biên tập.\n\nBạn muốn phân tích gì?"
    fake.queue("chat", reply)
    message = "Hãy phân tích nhân vật Lâm Thanh trong chương đầu tiên giúp tôi nhé"

    session = send_chat_message(story, cfg, cfg.cache_dir, chat.id, message, client=fake)

    assert session.id == chat.id
    assert session.title == message[:40]
    assert session.created == TODAY
    assert session.updated == TODAY
    assert session.model == cfg.models["chat"].name
    assert session.pinned == []
    assert session.turns == [
        ChatTurn("user", message, TODAY),
        ChatTurn("assistant", reply.strip(), TODAY),
    ]

    path = story.root / CHAT_DIR / f"{chat.id}.md"
    assert path.is_file()
    assert parse_chat(path.read_text(encoding="utf-8"), chat_id=chat.id) == session
    file_text = path.read_text(encoding="utf-8")
    assert "## Bạn" in file_text and "## Trợ lý" in file_text
    assert f"_{TODAY}_" in file_text
    cached = list_chats(story)
    assert cached == [{
        "id": chat.id,
        "title": message[:40],
        "updated": TODAY,
        "model": cfg.models["chat"].name,
        "pinned": [],
        "turn_count": 2,
    }]

    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["role"] == "chat"
    assert call["max_tokens"] == 1500
    assert call["stream"] is None
    messages = call["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[0]["content"].startswith(DEFAULT_PROMPTS["chat"].strip())
    assert "<ngu_canh>\n" in messages[0]["content"]
    assert "</ngu_canh>" in messages[0]["content"]
    assert "## Tóm tắt truyện" in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": message}
    # Backup file cũ được tạo khi ghi đè.
    assert any(p.is_file() for p in (cfg.cache_dir / "history").iterdir())


def test_send_chat_message_second_turn_keeps_title_and_includes_history(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir, title="Phiên cố định")
    fake = FakeLLM()
    fake.queue("chat", "Trả lời một")
    first = send_chat_message(story, cfg, cfg.cache_dir, chat.id, "Câu một", client=fake)
    assert first.title == "Phiên cố định"
    fake.queue("chat", "Trả lời hai")
    second = send_chat_message(story, cfg, cfg.cache_dir, chat.id, "Câu hai", client=fake)

    assert second.title == "Phiên cố định"
    assert [t.role for t in second.turns] == ["user", "assistant", "user", "assistant"]
    assert [t.text for t in second.turns] == [
        "Câu một", "Trả lời một", "Câu hai", "Trả lời hai",
    ]
    messages = fake.calls[1]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1] == {"role": "user", "content": "Câu một"}
    assert messages[2] == {"role": "assistant", "content": "Trả lời một"}
    assert messages[3] == {"role": "user", "content": "Câu hai"}
    assert read_chat(story, chat.id) == second


def test_send_chat_message_explicit_pinned_is_validated_and_persisted(project, cfg):
    story = _prepare_context_story(project)
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()
    fake.queue("chat", "Đã đọc ghi chú.")
    session = send_chat_message(
        story, cfg, cfg.cache_dir, chat.id, "Tóm tắt ghi chú",
        client=fake,
        pinned=["notes/ghi-chu.md", "notes/ghi-chu.md", "chapters/ch-001.md"],
    )
    assert session.pinned == ["notes/ghi-chu.md", "chapters/ch-001.md"]
    assert read_chat(story, chat.id).pinned == ["notes/ghi-chu.md", "chapters/ch-001.md"]
    system = fake.calls[0]["messages"][0]["content"]
    assert "NỘI-DUNG-GHI-CHU" in system
    assert "CHƯƠNG-MỘT" in system

    # Không truyền pinned -> dùng lại pinned đã lưu.
    fake.queue("chat", "Lần hai.")
    send_chat_message(story, cfg, cfg.cache_dir, chat.id, "Hỏi tiếp", client=fake)
    assert "NỘI-DUNG-GHI-CHU" in fake.calls[1]["messages"][0]["content"]

    # Pin sai -> ValidationError, không gọi model, file không đổi.
    path = story.root / CHAT_DIR / f"{chat.id}.md"
    before = path.read_bytes()
    with pytest.raises(ValidationError):
        send_chat_message(
            story, cfg, cfg.cache_dir, chat.id, "Pin sai",
            client=fake, pinned=["bible/premise.md"],
        )
    assert path.read_bytes() == before
    assert len(fake.calls) == 2


def test_send_chat_message_provider_error_leaves_file_unchanged(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    path = story.root / CHAT_DIR / f"{chat.id}.md"
    before = path.read_bytes()
    fake = FakeLLM()
    fake.queue("chat", ProviderError("provider lỗi mạng"))

    with pytest.raises(ProviderError):
        send_chat_message(story, cfg, cfg.cache_dir, chat.id, "Xin chào", client=fake)

    assert path.read_bytes() == before
    assert read_chat(story, chat.id).turns == []
    assert len(fake.calls) == 1


def test_send_chat_message_on_delta_exception_leaves_file_unchanged(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    path = story.root / CHAT_DIR / f"{chat.id}.md"
    before = path.read_bytes()
    fake = FakeLLM()
    fake.queue("chat", "Trả lời dở")

    def abort(_delta):
        raise RuntimeError("người dùng huỷ stream")

    with pytest.raises(RuntimeError, match="huỷ stream"):
        send_chat_message(
            story, cfg, cfg.cache_dir, chat.id, "Xin chào",
            client=fake, stream_out=abort,
        )

    assert path.read_bytes() == before
    assert read_chat(story, chat.id).turns == []


def test_send_chat_message_cancel_check_exception_leaves_file_unchanged(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    path = story.root / CHAT_DIR / f"{chat.id}.md"
    before = path.read_bytes()
    fake = FakeLLM()
    fake.queue("chat", "Trả lời xong")

    def cancel():
        raise RuntimeError("đã huỷ trước khi ghi")

    with pytest.raises(RuntimeError, match="trước khi ghi"):
        send_chat_message(
            story, cfg, cfg.cache_dir, chat.id, "Xin chào",
            client=fake, cancel_check=cancel,
        )

    assert len(fake.calls) == 1
    assert path.read_bytes() == before
    assert read_chat(story, chat.id).turns == []


def test_send_chat_message_stream_out_receives_delta(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()
    fake.queue("chat", "Xin chào")
    deltas = []
    session = send_chat_message(
        story, cfg, cfg.cache_dir, chat.id, "Chào",
        client=fake, stream_out=deltas.append,
    )
    assert deltas == ["Xin chào"]
    assert session.turns[-1].text == "Xin chào"


@pytest.mark.parametrize("bad_text", ["", "   ", "\n\t "])
def test_send_chat_message_rejects_blank_text(project, cfg, bad_text):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()  # không có reply: nếu bị gọi sẽ AssertionError
    with pytest.raises(ValidationError):
        send_chat_message(story, cfg, cfg.cache_dir, chat.id, bad_text, client=fake)


def test_send_chat_message_rejects_non_string_text(project, cfg):
    story = Story(cfg.story_dir)
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()
    with pytest.raises(ValidationError):
        send_chat_message(story, cfg, cfg.cache_dir, chat.id, None, client=fake)  # type: ignore[arg-type]


def test_send_chat_message_auto_creates_missing_chat_prompt_for_old_project(project, cfg):
    story = Story(cfg.story_dir)
    prompt_path = project / "prompts" / "chat.md"
    prompt_path.unlink()
    chat = create_chat(story, cfg.cache_dir)
    fake = FakeLLM()
    fake.queue("chat", "Đã trả lời")

    session = send_chat_message(story, cfg, cfg.cache_dir, chat.id, "Xin chào", client=fake)

    assert prompt_path.is_file()
    assert load_prompt(project, "chat") == DEFAULT_PROMPTS["chat"].strip()
    assert len(session.turns) == 2
    assert fake.calls[0]["messages"][0]["content"].startswith(DEFAULT_PROMPTS["chat"].strip())


def test_send_chat_message_unknown_chat_raises_not_found(project, cfg):
    story = Story(cfg.story_dir)
    fake = FakeLLM()
    with pytest.raises(NotFoundError):
        send_chat_message(story, cfg, cfg.cache_dir, "khong-co", "Xin chào", client=fake)
