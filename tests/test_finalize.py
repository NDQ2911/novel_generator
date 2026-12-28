import json, pytest
from conftest import setup_basic_story
from fakes import FakeLLM
from novelharness.finalize import (StateProposal, NewEntity, generate_state_proposal, build_patches,
    finalize_chapter, load_pending, pending_warning, parse_state_json, STATE_FILES)
from novelharness.state_files import parse_summary, SummaryDoc, render_summary
from novelharness.frontmatter import Doc, read_doc, write_doc, write_text_atomic, parse_text
from novelharness.errors import StateProposalError, ProviderError, JsonParseError

STATE_OK = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư trong ngăn kéo.",
    "su_kien": ["Lâm Thanh phát hiện lá thư không tem"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [{"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}],
    "thuc_the_moi": [{"type": "item", "ten": "Chìa khóa cũ", "bi_danh": ["chìa khóa"], "mo_ta": "Chìa khóa đồng"}],
    "moc_thoi_gian": ["Đêm mưa, Lâm Thanh về phòng trọ"],
}
CHAPTER_TEXT = "Lâm Thanh mở ngăn kéo và thấy lá thư. Chìa khóa cũ rơi ra."

def prepare_draft(story, chapter=2, text=CHAPTER_TEXT):
    write_doc(story.draft(chapter), Doc({"chapter": chapter, "title": "Lá thư", "pov": "Lâm Thanh",
        "status": "draft", "words": len(text.split()), "generated": "2026-12-28",
        "sources": ["bible/style.md", "bible/characters/lam-thanh.md"]}, text + "\n"))

def read_text(story, rel):
    return story.resolve(rel).read_text("utf-8")

def test_parse_state_json():
    p = parse_state_json(json.dumps(STATE_OK, ensure_ascii=False), 2)
    assert p == StateProposal(2, STATE_OK["tom_tat"], ["Lâm Thanh phát hiện lá thư không tem"], ["Ai gửi lá thư?"], [],
        [("Lâm Thanh", "Vị trí", "Phòng trọ")], [NewEntity("item", "Chìa khóa cũ", ["chìa khóa"], "Chìa khóa đồng")],
        ["Đêm mưa, Lâm Thanh về phòng trọ"])
    p2 = parse_state_json(json.dumps({"tom_tat": "Có", "day_moi": ["day dạng chuỗi"],
        "trang_thai_thay_doi": [{"nhan_vat": "A"}], "thuc_the_moi": [{"type": "sai", "ten": "X"}],
        "moc_thoi_gian": [1, "ok"]}), 3)
    assert p2.new_threads == ["day dạng chuỗi"] and p2.state_updates == [] and p2.new_entities == [] and p2.milestones == ["ok"]
    with pytest.raises(JsonParseError):
        parse_state_json('{"su_kien": []}', 2)

def test_generate_state_proposal_retries_once_then_raises(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM(); fake.queue("state", "không phải json"); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    p = generate_state_proposal(story, cfg, 2, chapter_text=CHAPTER_TEXT, summary_text="Tóm tắt.", client=fake)
    assert p.summary == STATE_OK["tom_tat"] and len(fake.calls) == 2
    assert "không đúng JSON" in fake.calls[1]["messages"][-1]["content"]
    first_user = fake.calls[0]["messages"][1]["content"]
    for needle in ["<tom_tat_chuong>", '<chuong so="2">', "<beat>", "<threads_hien_tai>", "<trang_thai_nhan_vat_hien_tai>", "<tom_tat_truyen_hien_tai>"]:
        assert needle in first_user
    fake2 = FakeLLM(); fake2.queue("state", "sai"); fake2.queue("state", "sai nữa")
    with pytest.raises(StateProposalError) as ei:
        generate_state_proposal(story, cfg, 2, chapter_text="x", summary_text="y", client=fake2)
    assert ei.value.raw == "sai nữa"

def test_build_patches_groups(project, cfg):
    story = setup_basic_story(project)
    proposal = parse_state_json(json.dumps(STATE_OK, ensure_ascii=False), 2)
    patches, warns = build_patches(story, cfg, 2, proposal, CHAPTER_TEXT, client=None, today="2026-12-28")
    by_group = {}
    for p in patches:
        by_group.setdefault(p.group, []).append(p)
    assert set(by_group) == {"tom_tat", "threads", "trang_thai", "timeline", "changelog", "thuc_the_moi"}
    sd = parse_summary(by_group["tom_tat"][0].new_text)
    assert sd.recent == [(2, STATE_OK["tom_tat"])] and sd.condensed == ""
    assert "- [ ] T1 | Ai gửi lá thư? | mở ở chương 2" in by_group["threads"][0].new_text
    assert "- Vị trí: Phòng trọ" in by_group["trang_thai"][0].new_text
    assert "- [Chương 2] Đêm mưa, Lâm Thanh về phòng trọ" in by_group["timeline"][0].new_text
    clog = by_group["changelog"][0].new_text
    assert "## Chương 2" in clog and "Lâm Thanh phát hiện lá thư không tem" in clog and "T1" in clog
    stub = by_group["thuc_the_moi"][0]
    assert stub.path == "bible/items/chia-khoa-cu.md" and stub.old_text is None
    stub_doc = parse_text(stub.new_text)
    assert stub_doc.meta["name"] == "Chìa khóa cũ" and stub_doc.meta["type"] == "item" and stub_doc.meta["status"] == "draft"
    assert "Chìa khóa cũ" in stub_doc.body

def test_build_patches_summary_overflow_condense_and_fallback(project, cfg):
    story = setup_basic_story(project)
    old = SummaryDoc("Cũ", 0, [(i, f"Tóm tắt chương {i}.") for i in range(1, 6)])
    write_text_atomic(story.resolve("state/summary.md"), render_summary(old))
    proposal = parse_state_json(json.dumps({"tom_tat": "Tóm tắt chương 6."}), 6)
    fake = FakeLLM(); fake.queue("summary", "Bản cô đọng mới gộp 1–6.")
    patches, _ = build_patches(story, cfg, 6, proposal, "Nội dung chương 6.", client=fake, today="2026-12-28")
    ns = parse_summary(next(p for p in patches if p.group == "tom_tat").new_text)
    assert ns.condensed == "Bản cô đọng mới gộp 1–6." and ns.condensed_through == 1
    assert [n for n, _ in ns.recent] == [2, 3, 4, 5, 6]
    assert fake.calls[0]["role"] == "summary" and "nén" in fake.calls[0]["messages"][1]["content"].lower()
    fake2 = FakeLLM(); fake2.queue("summary", ProviderError("local chết"))
    patches2, warns2 = build_patches(story, cfg, 6, proposal, "Nội dung chương 6.", client=fake2, today="2026-12-28")
    ns2 = parse_summary(next(p for p in patches2 if p.group == "tom_tat").new_text)
    assert "Cũ" in ns2.condensed and "Tóm tắt chương 1." in ns2.condensed
    assert [n for n, _ in ns2.recent] == [2, 3, 4, 5, 6] and warns2

def test_finalize_happy_path(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    fake = FakeLLM(); fake.queue("summary", "Tóm tắt chương 2."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    out_lines = []
    res = finalize_chapter(story, cfg, 2, client=fake, yes=True, out=out_lines.append, today="2026-12-28")
    assert res.chapter_path == story.chapter(2) and not story.draft(2).exists() and story.chapter(2).exists()
    ch = read_doc(story.chapter(2))
    assert ch.meta["status"] == "final" and ch.meta["finalized"] == "2026-12-28" and ch.meta["words"] == len(ch.body.split())
    assert read_doc(story.beats(2)).meta["status"] == "final"
    assert parse_summary(read_text(story, "state/summary.md")).recent == [(2, STATE_OK["tom_tat"])]
    assert "T1 | Ai gửi lá thư?" in read_text(story, "state/threads.md")
    assert "- Vị trí: Phòng trọ" in read_text(story, "state/character-states.md")
    assert "- [Chương 2] Đêm mưa" in read_text(story, "bible/timeline.md")
    assert "## Chương 2" in read_text(story, "state/changelog.md")
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert load_pending(cfg.cache_dir) == {} and pending_warning(cfg.cache_dir) is None
    assert "Chương 2" in story.index_md.read_text("utf-8")
    assert any("[tom_tat]" in line for line in out_lines)
    assert [c["role"] for c in fake.calls] == ["summary", "state"]

def test_finalize_reject_all_then_state_only_completes(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake, confirm=lambda p: False, out=lambda s: None, today="2026-12-28")
    assert story.chapter(2).exists() and not story.draft(2).exists() and not story.resolve("bible/items/chia-khoa-cu.md").exists()
    pending = load_pending(cfg.cache_dir)
    assert "bible/items/chia-khoa-cu.md" in pending["2"] and "state/threads.md" in pending["2"]
    assert "state/summary.md" in pending_warning(cfg.cache_dir)
    fake2 = FakeLLM(); fake2.queue("summary", "T."); fake2.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake2, yes=True, state_only=True, out=lambda s: None, today="2026-12-29")
    assert story.resolve("bible/items/chia-khoa-cu.md").exists() and load_pending(cfg.cache_dir) == {}
    assert read_doc(story.chapter(2)).meta["finalized"] == "2026-12-28"
    assert "T1 | Ai gửi lá thư?" in read_text(story, "state/threads.md")

def test_finalize_proposal_failure_writes_nothing(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    before = {rel: read_text(story, rel) for rel in ["state/threads.md", "state/summary.md", "state/character-states.md"]}
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", "hỏng"); fake.queue("state", "hỏng nữa")
    with pytest.raises(StateProposalError):
        finalize_chapter(story, cfg, 2, client=fake, yes=True, out=lambda s: None)
    assert story.draft(2).exists() and not story.chapter(2).exists()
    assert read_doc(story.beats(2)).meta["status"] == "planned"
    for rel, text in before.items():
        assert read_text(story, rel) == text
    assert load_pending(cfg.cache_dir) == {}

def test_finalize_skip_state_marks_pending(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    finalize_chapter(story, cfg, 2, skip_state=True, out=lambda s: None, today="2026-12-28")
    assert story.chapter(2).exists() and not story.draft(2).exists()
    assert load_pending(cfg.cache_dir)["2"] == list(STATE_FILES)
    assert "state/summary.md" in pending_warning(cfg.cache_dir)
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake, yes=True, state_only=True, out=lambda s: None)
    assert load_pending(cfg.cache_dir) == {}
