import pytest
from conftest import add_entity, add_chapter, write_beat, setup_basic_story
from novelharness.context import (load_beat, select_character_states, build_base_context,
                                  render_user_message, render_lookup_message, render_context_summary)
from novelharness.retrieval import SearchIndex
from novelharness.tokens import estimate_tokens, effective_budget
from novelharness.errors import HarnessError, ContextBudgetError
from novelharness.frontmatter import Doc, write_doc

def test_load_beat_and_errors(project):
    story = setup_basic_story(project)
    b = load_beat(story, 2)
    assert (b.chapter, b.title, b.pov, b.target_words, b.entities, b.arc, b.status) == \
        (2, "Lá thư", "Lâm Thanh", 2200, ["Bến Cảng"], 1, "planned")
    with pytest.raises(HarnessError, match="ch-009.beats.md"):
        load_beat(story, 9)
    write_doc(story.beats(3), Doc({"chapter": 3}, "   "))
    with pytest.raises(HarnessError, match="rỗng"):
        load_beat(story, 3)

def test_select_character_states_threshold_and_filter():
    text = "# DS\n\n### Lâm Thanh\n- Vị trí: A\n\n### Người Khác\n- Vị trí: B\n"
    assert select_character_states(text, ["Lâm Thanh"], whole_threshold=1000) == text
    filtered = select_character_states(text, ["Lâm Thanh"], whole_threshold=0)
    assert "### Lâm Thanh" in filtered and "Người Khác" not in filtered

def test_build_context_blocks_entities_and_retrieval(project, cfg):
    story = setup_basic_story(project)
    idx = SearchIndex(cfg.cache_dir / "search.sqlite")
    ctx = build_base_context(story, cfg, 2, search=idx)
    assert [e.path for e in ctx.entities] == [
        "bible/characters/lam-thanh.md", "bible/locations/ben-cang.md", "bible/items/la-thu.md"]
    assert ctx.entities[0].reason == "pov" and ctx.entities[1].reason == "explicit"
    assert ctx.retrieved and all(r.path not in {e.path for e in ctx.entities} for r in ctx.retrieved)
    assert "bible/characters/tran-minh.md" in ctx.all_sources     # vào từ tìm kiếm
    msg = render_user_message(ctx, "vi")
    for tag in ["<van_phong>", "<quy_tac>", "<tien_de>", "<trang_thai>", "<nhan_vat>",
                "<beat>", "<tai_lieu_tim_duoc>", "<doan_truoc>", "<yeu_cau>"]:
        assert tag in msg
    assert "<!-- nguồn: bible/characters/lam-thanh.md -->" in msg
    assert "Vị trí: Bến Cảng" in msg and "### Người Khác" not in msg
    assert "POV: Lâm Thanh" in msg and "Khoảng 2200 từ" in msg
    summary = render_context_summary(ctx, cfg)
    assert "Chương 2" in summary and "bible/characters/lam-thanh.md" in summary and "pov" in summary

def test_missing_previous_chapter_is_fine(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 4, "Nhảy cóc", "Lâm Thanh", [], "1. Một cảnh mới.")
    ctx = build_base_context(story, cfg, 4)
    assert ctx.previous_tail == "" and "<doan_truoc>" not in render_user_message(ctx, "vi")

def test_budget_trim_retrieval_before_entities_and_error(project, cfg):
    story = setup_basic_story(project)
    add_entity(project, "character", "phu", "Người Phụ", [], "phụ", body="# Người Phụ\n\n" + ("bến cảng " * 200))
    idx = SearchIndex(cfg.cache_dir / "search.sqlite")
    full = build_base_context(story, cfg, 2, search=idx)
    assert full.retrieved
    cfg.budget.context_tokens = int(full.total_tokens / 0.9) - 30
    trimmed = build_base_context(story, cfg, 2, search=idx)
    assert trimmed.total_tokens <= effective_budget(cfg.budget.context_tokens)
    assert len(trimmed.retrieved) < len(full.retrieved)
    assert [e.path for e in trimmed.entities] == [e.path for e in full.entities]
    assert ctx_has(trimmed, "Vị trí: Bến Cảng")
    cfg.budget.context_tokens = 10
    with pytest.raises(ContextBudgetError):
        build_base_context(story, cfg, 2, search=idx)

def ctx_has(ctx, needle):
    return needle in render_user_message(ctx, "vi")

def test_render_lookup_message_lists_index_and_limit(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    msg = render_lookup_message(ctx, "- bible/characters/tran-minh.md — Trần Minh", 5)
    assert "<muc_luc>" in msg and "Trần Minh" in msg and "<da_nap>" in msg
    assert "bible/characters/lam-thanh.md" in msg and "tối đa 5" in msg
