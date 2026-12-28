import pytest
from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness.checks import deterministic_checks, run_check, read_report
from novelharness.index import collect_entries
from novelharness.frontmatter import Doc, write_doc, read_doc
from novelharness.errors import ProviderError

def test_deterministic_checks(project):
    story = setup_basic_story(project)
    entries = collect_entries(story)
    text = "Lâm Thành nhìn trời. " + "anh ấy bước đi rất chậm. " * 4 + "cô ấy cấm kỵ."
    issues = deterministic_checks(text, target_words=200, entries=entries, banned_words=["cấm kỵ"])
    kinds = {i.kind for i in issues}
    assert {"do_dai", "ten", "banned_word", "lap"} <= kinds
    name_issue = next(i for i in issues if i.kind == "ten")
    assert "Lâm Thành" in name_issue.excerpt and "Lâm Thanh" in name_issue.message
    rep = deterministic_checks("gió thổi qua hàng cây. " * 3, target_words=15, entries=[])
    assert any(i.kind == "lap" and "gió thổi qua" in i.message for i in rep)
    assert not any(i.kind == "ten" for i in deterministic_checks("Lâm Thanh đi. " * 10, target_words=30, entries=entries))

def test_run_check_model_report_roundtrip(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"],
               "1. Lâm Thanh về phòng trọ.\n2. Cô phát hiện lá thư.", target=5)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": ["bible/style.md", "bible/characters/lam-thanh.md"]},
                                 "Lâm Thanh mở ngăn kéo.\n"))
    fake = FakeLLM()
    fake.queue("check", '```json\n{"ket_luan":"can_sua","loi":[{"loai":"mau_thuan","trich_doan":"mở ngăn kéo",'
                        '"van_de":"Ngăn kéo đã bị khoá ở chương 1","goi_y":"Đổi thành tủ quần áo"}]}\n```')
    res = run_check(story, cfg, 2, client=fake)
    assert res.conclusion == "can_sua"
    assert [(i.source, i.kind, i.excerpt, i.message, i.suggestion) for i in res.issues if i.source == "model"] == \
        [("model", "mau_thuan", "mở ngăn kéo", "Ngăn kéo đã bị khoá ở chương 1", "Đổi thành tủ quần áo")]
    assert res.report_path == story.report(2)
    back = read_report(story.report(2))
    assert back.issues == res.issues and back.conclusion == "can_sua" and back.warnings == res.warnings
    assert read_doc(story.report(2)).meta["context_sources"] == ["bible/style.md", "bible/characters/lam-thanh.md"]
    call = fake.calls[0]
    assert call["role"] == "check" and call["max_tokens"] == 800
    msg = call["messages"][1]["content"]
    for needle in ["<beat>", "<quy_tac>", "<trang_thai>", "<ho_so>", "Lâm Thanh mở ngăn kéo"]:
        assert needle in msg

def test_run_check_model_errors_are_warnings(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh mở ngăn kéo.\n"))
    for reply in (ProviderError("ollama chết"), "không phải json"):
        fake = FakeLLM(); fake.queue("check", reply)
        res = run_check(story, cfg, 2, client=fake)
        assert [i for i in res.issues if i.source == "model"] == []
        assert any("model" in w.lower() for w in res.warnings)
        assert story.report(2).exists()
