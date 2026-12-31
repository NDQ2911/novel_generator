import json
from pathlib import Path

import pytest

from conftest import add_chapter, setup_basic_story
from fakes import FakeLLM
from novelharness import finalize
from novelharness.errors import ConflictError, ValidationError
from novelharness.finalize import (
    STATE_FILES,
    commit_finalize,
    load_pending,
    prepare_finalize,
    save_pending,
)
from novelharness.frontmatter import Doc, read_doc, write_doc

STATE_OK = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư trong ngăn kéo.",
    "su_kien": ["Lâm Thanh phát hiện lá thư không tem"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [
        {"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}
    ],
    "thuc_the_moi": [
        {"type": "item", "ten": "Chìa khóa cũ", "bi_danh": ["chìa khóa"], "mo_ta": "Chìa khóa đồng"},
        {"type": "location", "ten": "Phòng trọ", "bi_danh": [], "mo_ta": "Phòng trọ cũ"},
    ],
    "moc_thoi_gian": ["Đêm mưa, Lâm Thanh về phòng trọ"],
    "bang_chung": ["Lâm Thanh mở ngăn kéo"],
}
CHAPTER_TEXT = "Lâm Thanh mở ngăn kéo và thấy lá thư. Chìa khóa cũ rơi ra. Cô về phòng trọ."
ALL_PATCH_IDS = [
    "tom_tat:0",
    "threads:0",
    "trang_thai:0",
    "timeline:0",
    "changelog:0",
    "thuc_the_moi:0",
    "thuc_the_moi:1",
]
ALL_PATCH_PATHS = [
    "state/summary.md",
    "state/threads.md",
    "state/character-states.md",
    "bible/timeline.md",
    "state/changelog.md",
    "bible/items/chia-khoa-cu.md",
    "bible/locations/phong-tro.md",
]


def prepare_draft(story, chapter=2, text=CHAPTER_TEXT):
    write_doc(
        story.draft(chapter),
        Doc(
            {
                "chapter": chapter,
                "title": "Lá thư",
                "pov": "Lâm Thanh",
                "status": "draft",
                "words": len(text.split()),
                "generated": "2026-12-28",
                "sources": ["bible/style.md", "bible/characters/lam-thanh.md"],
            },
            text + "\n",
        ),
    )


def read_text(story, rel):
    return story.resolve(rel).read_text("utf-8")


def story_files(story):
    return {
        path.relative_to(story.root).as_posix(): path.read_bytes()
        for path in sorted(story.root.rglob("*"))
        if path.is_file()
    }


def queue_preview(fake, state=None):
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(state or STATE_OK, ensure_ascii=False))


def make_preview(project, cfg, state=None, today="2026-12-28"):
    story = setup_basic_story(project)
    prepare_draft(story)
    fake = FakeLLM()
    queue_preview(fake, state)
    preview = prepare_finalize(story, cfg, 2, client=fake, today=today)
    return story, preview


def test_prepare_preview_ids_diffs_evidence_warnings_no_story_writes(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    before = story_files(story)
    pending_path = cfg.cache_dir / "state-pending.json"
    assert not pending_path.exists()

    fake = FakeLLM()
    state = {**STATE_OK, "bang_chung": ["Lâm Thanh mở ngăn kéo", "Câu không hề có trong chương"]}
    queue_preview(fake, state)
    preview = prepare_finalize(story, cfg, 2, client=fake, today="2026-12-28")

    assert preview.chapter == 2
    assert preview.state_only is False and preview.skip_state is False
    assert preview.summary == STATE_OK["tom_tat"]
    assert preview.events == STATE_OK["su_kien"]
    assert preview.new_threads == ["Ai gửi lá thư?"]
    assert preview.close_threads == []
    assert preview.milestones == STATE_OK["moc_thoi_gian"]
    assert [p.patch_id for p in preview.patches] == ALL_PATCH_IDS
    assert len(set(p.patch_id for p in preview.patches)) == len(ALL_PATCH_IDS)
    stubs = [p for p in preview.patches if p.group == "thuc_the_moi"]
    assert [p.path for p in stubs] == [
        "bible/items/chia-khoa-cu.md",
        "bible/locations/phong-tro.md",
    ]
    assert any("Câu không hề có trong chương" in w for w in preview.warnings)
    for patch in preview.patches:
        assert patch.diff.startswith(f"[{patch.group}] {patch.description} — {patch.path}")
        assert "Bằng chứng:" in patch.diff
        assert patch.evidence == state["bang_chung"]
        assert patch.warnings == preview.warnings
        assert isinstance(patch.new_text, str) and patch.new_text
    assert len(preview.fingerprint) == 64
    assert story_files(story) == before
    assert not pending_path.exists()

    record_path = cfg.cache_dir / "ui-preview.json"
    record = json.loads(record_path.read_text("utf-8"))["2"]
    assert record["fingerprint"] == preview.fingerprint
    assert record["state_only"] is False and record["skip_state"] is False
    assert record["summary"] == STATE_OK["tom_tat"]
    assert record["events"] == STATE_OK["su_kien"]
    assert record["new_threads"] == ["Ai gửi lá thư?"]
    assert record["close_threads"] == []
    assert record["milestones"] == STATE_OK["moc_thoi_gian"]
    assert record["proposal"]["summary"] == STATE_OK["tom_tat"]
    assert record["warnings"] == preview.warnings
    assert [p["patch_id"] for p in record["patches"]] == ALL_PATCH_IDS
    assert set(record["patches"][0]) >= {
        "patch_id",
        "group",
        "path",
        "description",
        "diff",
        "evidence",
        "warnings",
        "new_text",
    }
    assert [c["role"] for c in fake.calls] == ["summary", "state"]


def test_commit_selected_ids_only_writes_selected_and_rejects_rest_to_pending(project, cfg):
    story, preview = make_preview(project, cfg)
    threads_before = read_text(story, "state/threads.md")
    character_before = read_text(story, "state/character-states.md")

    res = commit_finalize(
        story,
        cfg,
        2,
        accept_patch_ids=["tom_tat:0", "thuc_the_moi:1"],
        preview=preview,
        today="2026-12-28",
    )

    rejected = [
        "state/threads.md",
        "state/character-states.md",
        "bible/timeline.md",
        "state/changelog.md",
        "bible/items/chia-khoa-cu.md",
    ]
    assert res.chapter == 2 and res.chapter_path == story.chapter(2)
    assert res.applied == ["state/summary.md", "bible/locations/phong-tro.md"]
    assert res.rejected == rejected
    assert res.warnings == preview.warnings

    assert "### Chương 2" in read_text(story, "state/summary.md")
    assert read_text(story, "state/threads.md") == threads_before
    assert read_text(story, "state/character-states.md") == character_before
    assert story.resolve("bible/locations/phong-tro.md").exists()
    assert not story.resolve("bible/items/chia-khoa-cu.md").exists()

    chapter_path = story.chapter(2)
    assert chapter_path.exists() and not story.draft(2).exists()
    doc = read_doc(chapter_path)
    assert doc.meta["status"] == "final"
    assert doc.meta["finalized"] == "2026-12-28"
    assert doc.meta["title"] == "Lá thư" and doc.meta["pov"] == "Lâm Thanh"
    assert doc.meta["words"] == len(doc.body.split())
    assert doc.meta["sources"] == ["bible/style.md", "bible/characters/lam-thanh.md"]
    beat = read_doc(story.beats(2))
    assert beat.meta["status"] == "final" and beat.meta["target_words"] == 2200
    assert "Chương 2" in story.index_md.read_text("utf-8")

    assert load_pending(cfg.cache_dir) == {"2": rejected}
    raw_pending = json.loads((cfg.cache_dir / "state-pending.json").read_text("utf-8"))
    assert raw_pending["2"]["paths"] == rejected
    assert raw_pending["2"]["proposal"]["summary"] == STATE_OK["tom_tat"]
    records = json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))
    assert "2" not in records


def test_commit_accept_by_group_name_and_dedupes(project, cfg):
    story, preview = make_preview(project, cfg)
    summary_before = read_text(story, "state/summary.md")

    res = commit_finalize(
        story,
        cfg,
        2,
        accept_patch_ids=["thuc_the_moi", "threads", "threads:0", "thuc_the_moi"],
        preview=preview,
        today="2026-12-28",
    )

    assert res.applied == [
        "state/threads.md",
        "bible/items/chia-khoa-cu.md",
        "bible/locations/phong-tro.md",
    ]
    assert res.rejected == [
        "state/summary.md",
        "state/character-states.md",
        "bible/timeline.md",
        "state/changelog.md",
    ]
    assert read_text(story, "state/threads.md").count("Ai gửi lá thư?") == 1
    assert read_text(story, "state/summary.md") == summary_before
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert story.resolve("bible/locations/phong-tro.md").exists()
    assert "Vị trí: Phòng trọ" not in read_text(story, "state/character-states.md")
    assert load_pending(cfg.cache_dir) == {"2": res.rejected}
    assert story.chapter(2).exists() and not story.draft(2).exists()


@pytest.mark.parametrize("accept", [None, []])
def test_commit_accept_none_or_empty_selects_all(project, cfg, accept):
    story, preview = make_preview(project, cfg)

    res = commit_finalize(
        story, cfg, 2, accept_patch_ids=accept, preview=preview, today="2026-12-28"
    )

    assert res.applied == ALL_PATCH_PATHS
    assert res.rejected == []
    assert load_pending(cfg.cache_dir) == {}
    assert not (cfg.cache_dir / "state-pending.json").exists() or load_pending(cfg.cache_dir) == {}
    for rel in [
        "bible/items/chia-khoa-cu.md",
        "bible/locations/phong-tro.md",
    ]:
        assert story.resolve(rel).exists()
    assert "### Chương 2" in read_text(story, "state/summary.md")
    assert "- [Chương 2]" in read_text(story, "bible/timeline.md")
    assert story.chapter(2).exists() and not story.draft(2).exists()


def test_commit_without_supplied_preview_loads_record(project, cfg):
    story, preview = make_preview(project, cfg)
    res = commit_finalize(
        story, cfg, 2, accept_patch_ids=["tom_tat"], preview=None, today="2026-12-28"
    )
    assert res.applied == ["state/summary.md"]
    assert res.rejected == [p for p in ALL_PATCH_PATHS if p != "state/summary.md"]
    assert load_pending(cfg.cache_dir) == {"2": res.rejected}
    assert "### Chương 2" in read_text(story, "state/summary.md")
    assert read_text(story, "state/threads.md").count("Ai gửi lá thư?") == 0
    assert "2" not in json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))


def test_commit_unknown_id_raises_validation_and_writes_nothing(project, cfg):
    story, preview = make_preview(project, cfg)
    before = story_files(story)
    pending_path = cfg.cache_dir / "state-pending.json"
    preview_path = cfg.cache_dir / "ui-preview.json"
    record_before = preview_path.read_bytes()

    with pytest.raises(ValidationError):
        commit_finalize(
            story,
            cfg,
            2,
            accept_patch_ids=["khong_ton_tai", "tom_tat:0"],
            preview=preview,
            today="2026-12-28",
        )

    assert story_files(story) == before
    assert not pending_path.exists()
    assert preview_path.read_bytes() == record_before
    assert story.draft(2).exists() and not story.chapter(2).exists()


def test_commit_conflict_when_state_or_draft_changes_after_preview(project, cfg):
    story, preview = make_preview(project, cfg)
    state_path = story.resolve("state/summary.md")
    state_path.write_text(state_path.read_text("utf-8") + "\nGhi chú thêm.\n", "utf-8")
    before = story_files(story)
    with pytest.raises(ConflictError, match="Dữ liệu đã thay đổi từ lúc xem trước"):
        commit_finalize(story, cfg, 2, preview=preview, today="2026-12-28")
    assert story_files(story) == before
    assert not story.chapter(2).exists() and story.draft(2).exists()
    assert not (cfg.cache_dir / "state-pending.json").exists()

    # Modify the draft and reload the preview from the on-disk record.
    draft_path = story.draft(2)
    draft_path.write_text(draft_path.read_text("utf-8") + "Sửa nháp.\n", "utf-8")
    before_draft_change = story_files(story)
    with pytest.raises(ConflictError, match="Dữ liệu đã thay đổi từ lúc xem trước"):
        commit_finalize(story, cfg, 2, preview=None, today="2026-12-28")
    assert story_files(story) == before_draft_change
    assert not story.chapter(2).exists()


def test_commit_without_preview_record_raises_conflict(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    before = story_files(story)

    with pytest.raises(
        ConflictError, match="Chưa có bản xem trước cho chương 2\\. Hãy xem trước lại\\."
    ):
        commit_finalize(story, cfg, 2)

    assert story_files(story) == before
    assert not (cfg.cache_dir / "ui-preview.json").exists()
    assert not (cfg.cache_dir / "state-pending.json").exists()


def test_state_only_pending_preview_and_commit_reuse_proposal_and_preserve_other_files(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    fake = FakeLLM()
    queue_preview(fake)
    preview = prepare_finalize(story, cfg, 2, client=fake, today="2026-12-28")
    first = commit_finalize(
        story,
        cfg,
        2,
        accept_patch_ids=["tom_tat:0", "threads:0"],
        preview=preview,
        today="2026-12-28",
    )
    pending_paths = list(first.rejected)
    assert pending_paths == [
        "state/character-states.md",
        "bible/timeline.md",
        "state/changelog.md",
        "bible/items/chia-khoa-cu.md",
        "bible/locations/phong-tro.md",
    ]

    # State-only must leave chapter/beat/draft untouched; put a sentinel draft back to prove it.
    write_doc(story.draft(2), Doc({"chapter": 2, "status": "draft"}, "Nháp giữ nguyên.\n"))
    chapter_before = story.chapter(2).read_bytes()
    beat_before = story.beats(2).read_bytes()
    draft_before = story.draft(2).read_bytes()
    timeline_before = read_text(story, "bible/timeline.md")
    changelog_before = read_text(story, "state/changelog.md")

    replay = FakeLLM()  # no queued replies: proposal snapshot must be reused without model calls
    pre2 = prepare_finalize(story, cfg, 2, client=replay, state_only=True, today="2026-12-29")
    assert replay.calls == []
    assert pre2.state_only is True and pre2.skip_state is False
    assert pre2.summary == STATE_OK["tom_tat"]
    assert set(p.path for p in pre2.patches) == set(pending_paths)
    assert [p.group for p in pre2.patches] == [
        "trang_thai",
        "timeline",
        "changelog",
        "thuc_the_moi",
        "thuc_the_moi",
    ]
    assert not any(p.path in ("state/summary.md", "state/threads.md") for p in pre2.patches)

    res = commit_finalize(
        story,
        cfg,
        2,
        accept_patch_ids=["trang_thai"],
        preview=pre2,
        today="2026-12-29",
    )
    assert res.applied == ["state/character-states.md"]
    expected_remaining = [p for p in pending_paths if p != "state/character-states.md"]
    assert res.rejected == expected_remaining
    assert "- Vị trí: Phòng trọ" in read_text(story, "state/character-states.md")
    assert read_text(story, "bible/timeline.md") == timeline_before
    assert read_text(story, "state/changelog.md") == changelog_before
    assert not story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert story.chapter(2).read_bytes() == chapter_before
    assert story.beats(2).read_bytes() == beat_before
    assert story.draft(2).read_bytes() == draft_before
    assert load_pending(cfg.cache_dir) == {"2": expected_remaining}
    raw_pending = json.loads((cfg.cache_dir / "state-pending.json").read_text("utf-8"))
    assert raw_pending["2"]["proposal"]["summary"] == STATE_OK["tom_tat"]

    replay2 = FakeLLM()
    pre3 = prepare_finalize(story, cfg, 2, client=replay2, state_only=True, today="2026-12-30")
    assert replay2.calls == []
    assert set(p.path for p in pre3.patches) == set(expected_remaining)
    res3 = commit_finalize(story, cfg, 2, preview=pre3, today="2026-12-30")
    assert set(res3.applied) == set(expected_remaining)
    assert res3.rejected == []
    assert load_pending(cfg.cache_dir) == {}
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert story.resolve("bible/locations/phong-tro.md").exists()
    assert "- [Chương 2]" in read_text(story, "bible/timeline.md")
    assert "## Chương 2" in read_text(story, "state/changelog.md")
    assert story.chapter(2).read_bytes() == chapter_before
    assert story.beats(2).read_bytes() == beat_before
    assert story.draft(2).read_bytes() == draft_before
    assert "2" not in json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))


def test_state_only_without_pending_returns_empty_preview_warning_and_no_changes(project, cfg):
    story = setup_basic_story(project)
    add_chapter(project, 2, "Lá thư", "Nội dung chương hai.")
    before = story_files(story)

    preview = prepare_finalize(story, cfg, 2, state_only=True, today="2026-12-28")
    assert preview.state_only is True
    assert preview.patches == []
    assert preview.fingerprint and len(preview.fingerprint) == 64
    assert any("state-pending" in w for w in preview.warnings)
    assert any("Không có state nào đang chờ" in w for w in preview.warnings)
    assert story_files(story) == before
    assert not (cfg.cache_dir / "state-pending.json").exists()
    record = json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))["2"]
    assert record["state_only"] is True and record["skip_state"] is False
    assert record["patches"] == [] and record["proposal"] is None
    assert record["fingerprint"] == preview.fingerprint

    res = commit_finalize(story, cfg, 2, preview=None, today="2026-12-28")
    assert res.applied == [] and res.rejected == []
    assert res.warnings == preview.warnings
    assert res.chapter_path == story.chapter(2)
    assert story_files(story) == before
    assert not (cfg.cache_dir / "state-pending.json").exists()
    assert "2" not in json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))


def test_skip_state_preview_creates_pending_all_state_files(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    state_before = {
        rel: read_text(story, rel)
        for rel in ["state/summary.md", "state/threads.md", "state/character-states.md",
                    "state/changelog.md", "bible/timeline.md"]
    }

    preview = prepare_finalize(story, cfg, 2, skip_state=True, today="2026-12-28")
    assert preview.skip_state is True and preview.state_only is False
    assert preview.patches == [] and preview.warnings == []
    assert preview.fingerprint and len(preview.fingerprint) == 64
    assert story.draft(2).exists() and not story.chapter(2).exists()
    assert load_pending(cfg.cache_dir) == {}
    record = json.loads((cfg.cache_dir / "ui-preview.json").read_text("utf-8"))["2"]
    assert record["skip_state"] is True and record["proposal"] is None and record["patches"] == []

    res = commit_finalize(story, cfg, 2, preview=preview, today="2026-12-28")
    assert res.applied == [] and res.rejected == []
    assert story.chapter(2).exists() and not story.draft(2).exists()
    assert read_doc(story.beats(2)).meta["status"] == "final"
    assert load_pending(cfg.cache_dir) == {"2": list(STATE_FILES)}
    raw_pending = json.loads((cfg.cache_dir / "state-pending.json").read_text("utf-8"))
    assert raw_pending["2"] == {"paths": list(STATE_FILES), "proposal": None}
    for rel, text in state_before.items():
        assert read_text(story, rel) == text


def test_commit_rolls_back_all_files_when_write_file_safe_raises(project, cfg, monkeypatch):
    story = setup_basic_story(project)
    prepare_draft(story)
    pending_path = cfg.cache_dir / "state-pending.json"
    save_pending(cfg.cache_dir, {"9": {"paths": ["state/summary.md"], "proposal": None}})
    fake = FakeLLM()
    queue_preview(fake)
    preview = prepare_finalize(story, cfg, 2, client=fake, today="2026-12-28")

    story_before = story_files(story)
    pending_before = pending_path.read_bytes()
    preview_path = cfg.cache_dir / "ui-preview.json"
    preview_before = preview_path.read_bytes()
    index_cache = cfg.cache_dir / "index.json"
    index_before = index_cache.read_bytes() if index_cache.exists() else None

    real_write_file_safe = finalize.write_file_safe
    calls = []

    def flaky_write_file_safe(cache_dir, path, text):
        calls.append(Path(path))
        if len(calls) == 2:
            raise OSError("đĩa hỏng giữa commit")
        return real_write_file_safe(cache_dir, path, text)

    monkeypatch.setattr(finalize, "write_file_safe", flaky_write_file_safe)
    with pytest.raises(OSError, match="đĩa hỏng giữa commit"):
        commit_finalize(story, cfg, 2, preview=preview, today="2026-12-28")

    assert len(calls) == 2
    assert story_files(story) == story_before
    assert not story.chapter(2).exists() and story.draft(2).exists()
    assert read_doc(story.beats(2)).meta["status"] == "planned"
    assert pending_path.read_bytes() == pending_before
    assert preview_path.read_bytes() == preview_before
    assert (index_cache.read_bytes() if index_cache.exists() else None) == index_before


def test_commit_rolls_back_patches_pending_and_record_on_index_failure(
    project, cfg, monkeypatch
):
    story = setup_basic_story(project)
    add_chapter(project, 2, "Lá thư", "Nội dung chương hai.")
    save_pending(cfg.cache_dir, {"2": {"paths": list(STATE_FILES), "proposal": None}})
    fake = FakeLLM()
    queue_preview(fake)
    preview = prepare_finalize(
        story, cfg, 2, client=fake, state_only=True, today="2026-12-28"
    )
    assert preview.patches

    story_before = story_files(story)
    pending_path = cfg.cache_dir / "state-pending.json"
    pending_before = pending_path.read_bytes()
    preview_path = cfg.cache_dir / "ui-preview.json"
    preview_before = preview_path.read_bytes()

    def boom(*args, **kwargs):
        raise RuntimeError("index lỗi")

    monkeypatch.setattr(finalize, "rebuild_index", boom)
    with pytest.raises(RuntimeError, match="index lỗi"):
        commit_finalize(story, cfg, 2, preview=preview, today="2026-12-28")

    assert story_files(story) == story_before
    assert pending_path.read_bytes() == pending_before
    assert preview_path.read_bytes() == preview_before
    assert "2" in json.loads(preview_path.read_text("utf-8"))


def test_prepare_cancel_check_aborts_without_preview_or_story_changes(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    before = story_files(story)
    fake = FakeLLM()
    queue_preview(fake)

    def cancel():
        raise RuntimeError("Người dùng huỷ")

    with pytest.raises(RuntimeError, match="Người dùng huỷ"):
        prepare_finalize(story, cfg, 2, client=fake, cancel_check=cancel)

    assert not (cfg.cache_dir / "ui-preview.json").exists()
    assert not (cfg.cache_dir / "state-pending.json").exists()
    assert story_files(story) == before


def test_state_only_cancel_check_does_not_write_pending_snapshot(project, cfg):
    story = setup_basic_story(project)
    add_chapter(project, 2, "Lá thư", "Nội dung chương hai.")
    pending_path = cfg.cache_dir / "state-pending.json"
    save_pending(cfg.cache_dir, {"2": {"paths": list(STATE_FILES), "proposal": None}})
    pending_before = pending_path.read_bytes()
    before = story_files(story)
    fake = FakeLLM()
    queue_preview(fake)

    def cancel():
        raise RuntimeError("Người dùng huỷ")

    with pytest.raises(RuntimeError, match="Người dùng huỷ"):
        prepare_finalize(
            story, cfg, 2, client=fake, state_only=True, cancel_check=cancel
        )

    assert not (cfg.cache_dir / "ui-preview.json").exists()
    assert pending_path.read_bytes() == pending_before
    assert story_files(story) == before


def test_prepare_and_commit_validation_errors(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    with pytest.raises(ValidationError):
        prepare_finalize(story, cfg, 2, skip_state=True, state_only=True)
    with pytest.raises(ValidationError):
        prepare_finalize(story, cfg, 2, state_only=True)  # no official chapter 2
    with pytest.raises(ValidationError):
        prepare_finalize(story, cfg, 2)  # no client for normal preview

    # state-only with pending but no snapshot needs a client to generate a proposal
    add_chapter(project, 2, "Lá thư", "Nội dung chương hai.")
    save_pending(cfg.cache_dir, {"2": {"paths": list(STATE_FILES), "proposal": None}})
    with pytest.raises(ValidationError, match="Cần client để tạo proposal state"):
        prepare_finalize(story, cfg, 2, state_only=True)

    story.draft(2).unlink()
    with pytest.raises(ValidationError):
        prepare_finalize(story, cfg, 2, skip_state=True)
