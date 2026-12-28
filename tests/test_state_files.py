from novelharness.state_files import (ThreadItem, SummaryDoc, apply_character_state_patch, parse_threads,
    render_threads, next_thread_id, add_threads_and_close, parse_summary, render_summary,
    add_timeline_milestones, append_changelog)
from novelharness.default_prompts import STORY_TEMPLATES

def test_character_state_patch_only_replaces_named_fields():
    base = ("# Trạng thái nhân vật\n\n### Lâm Thanh\n- Vị trí: Bến Cảng\n- Tình trạng: tỉnh\n"
            "- Đang giữ: bút\n- Quan hệ: —\n- Mục tiêu: tìm thư\n- Thông tin đã biết: —\n"
            "- Cập nhật đến chương: 1\n\n### Người Khác\n- Vị trí: Hà Nội\n- Cập nhật đến chương: 1\n")
    new, warns = apply_character_state_patch(base, [
        ("Lâm Thanh", "Vị trí", "Phòng trọ"), ("Lâm Thanh", "Mục tiêu", "Trốn"),
        ("Lâm Thanh", "Sở thích", "x"), ("Không Có", "Vị trí", "y")], chapter=2)
    assert "- Vị trí: Phòng trọ" in new and "- Mục tiêu: Trốn" in new and "- Vị trí: Hà Nội" in new
    assert "- Tình trạng: tỉnh" in new and new.count("- Cập nhật đến chương: 2") == 1
    assert "Sở thích" not in new and len(warns) == 2
    assert apply_character_state_patch(base, [], chapter=2) == (base, [])

def test_threads_parse_add_close_and_ids():
    text = ("# Mối dây\n\n- [ ] T1 | ai gửi thư | mở ở chương 1\n"
            "- [x] T2 | mất tích | mở ở chương 1 | đóng ở chương 2\n")
    items = parse_threads(text)
    assert [(t.thread_id, t.text, t.opened_chapter, t.closed_chapter) for t in items] == \
        [("T1", "ai gửi thư", 1, None), ("T2", "mất tích", 1, 2)]
    assert next_thread_id(items) == "T3" and render_threads(items).splitlines()[0] == "- [ ] T1 | ai gửi thư | mở ở chương 1"
    new, opened, warns = add_threads_and_close(text, 3, ["gặp người lạ | ở cảng", "bức ảnh cũ"], ["T1", "T2", "T9"])
    assert opened == ["T3", "T4"]
    assert "- [x] T1 | ai gửi thư | mở ở chương 1 | đóng ở chương 3" in new
    assert "- [ ] T3 | gặp người lạ / ở cảng | mở ở chương 3" in new
    assert "- [ ] T4 | bức ảnh cũ | mở ở chương 3" in new
    assert len(warns) == 2 and "T9" in " ".join(warns) and "T2" in " ".join(warns)
    assert next_thread_id(parse_threads(new)) == "T5"

def test_summary_roundtrip_matches_template():
    doc = SummaryDoc(condensed="Ngày xưa...", condensed_through=2, recent=[(3, "Chương ba."), (4, "Chương bốn.")])
    assert parse_summary(render_summary(doc)) == doc
    empty = parse_summary(STORY_TEMPLATES["state/summary.md"])
    assert empty == SummaryDoc("", 0, [])
    assert render_summary(empty) == STORY_TEMPLATES["state/summary.md"]

def test_timeline_and_changelog():
    text = "# Dòng thời gian\n\n- Năm 1: x\n\n<!-- harness:moc-thoi-gian -->\n<!-- /harness -->\n"
    out = add_timeline_milestones(text, 2, ["Lâm Thanh nhận thư", "Đêm mưa"])
    assert out.index("<!-- harness:moc-thoi-gian -->") < out.index("- [Chương 2] Lâm Thanh nhận thư") \
        < out.index("- [Chương 2] Đêm mưa") < out.index("<!-- /harness -->")
    out2 = add_timeline_milestones("# Dòng thời gian\n", 3, ["Mốc mới"])
    assert "<!-- harness:moc-thoi-gian -->" in out2 and "- [Chương 3] Mốc mới" in out2 and "<!-- /harness -->" in out2
    assert add_timeline_milestones(text, 2, []) == text
    clog = append_changelog("# Biên niên\n\n", 2, ["Lâm Thanh tìm thấy thư", "Mở mối dây T1"])
    assert clog.endswith("## Chương 2\n- Lâm Thanh tìm thấy thư\n- Mở mối dây T1\n")
    assert append_changelog(clog, 2, []) == clog
