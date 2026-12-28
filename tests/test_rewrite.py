import pytest
from conftest import setup_basic_story
from fakes import FakeLLM
from novelharness.rewrite import rewrite_chapter
from novelharness.frontmatter import Doc, read_doc, write_doc, write_text_atomic
from novelharness.errors import HarnessError


def test_rewrite_none_when_no_issues(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh đi."))
    fake = FakeLLM()
    assert rewrite_chapter(story, cfg, 2, client=fake, issues=[]) is None
    assert fake.calls == []


def test_rewrite_uses_current_canon_from_report_sources(project, cfg):
    story = setup_basic_story(project)
    sources = ["bible/characters/tran-minh.md", "bible/characters/da-xoa.md", "chapters/ch-001.md", "config.toml"]
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": sources}, "Bản nháp cũ."))
    write_doc(story.report(2), Doc({"chapter": 2, "checked": "2026-12-28", "conclusion": "can_sua",
        "context_sources": sources,
        "issues": [{"source": "model", "kind": "mau_thuan", "excerpt": "Bản nháp cũ", "message": "Sai canon", "suggestion": "Sửa lại"}],
        "warnings": []}, "Báo cáo cũ"))
    write_text_atomic(story.resolve("bible/characters/tran-minh.md"), "# Trần Minh\n\nCANON MỚI: Trần Minh không ở tù.\n")
    fake = FakeLLM(); fake.queue("writer", "Bản viết lại.")
    res = rewrite_chapter(story, cfg, 2, client=fake)
    assert res is not None and read_doc(story.draft(2)).body.strip() == "Bản viết lại."
    user = fake.calls[0]["messages"][1]["content"]
    for needle in ["CANON MỚI: Trần Minh không ở tù.", "<ban_nhap>", "Bản nháp cũ.", "<loi_can_sua>", "Sai canon", "gợi ý: Sửa lại"]:
        assert needle in user
    assert [c["role"] for c in fake.calls] == ["writer"]
    assert [r.path for r in res.context.lookup_files] == ["bible/characters/tran-minh.md"]
    new_sources = read_doc(story.draft(2)).meta["sources"]
    assert "bible/characters/tran-minh.md" in new_sources and "config.toml" not in new_sources and "bible/characters/da-xoa.md" not in new_sources
    assert any("da-xoa.md" in w for w in res.warnings)
    assert list((cfg.cache_dir / "history").glob("*ch-002.draft.md"))


def test_rewrite_without_report_runs_check_first(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": ["bible/characters/lam-thanh.md"]}, "Lâm Thanh mở ngăn kéo."))
    fake = FakeLLM()
    fake.queue("check", '{"ket_luan":"can_sua","loi":[{"loai":"pov","trich_doan":"mở ngăn kéo","van_de":"Lệch POV","goi_y":"Sửa"}]}')
    fake.queue("writer", "Bản sửa.")
    res = rewrite_chapter(story, cfg, 2, client=fake)
    assert [c["role"] for c in fake.calls] == ["check", "writer"]
    assert res is not None and story.report(2).exists() and read_doc(story.draft(2)).body.strip() == "Bản sửa."


def test_rewrite_force_and_missing_draft(project, cfg):
    story = setup_basic_story(project)
    with pytest.raises(HarnessError):
        rewrite_chapter(story, cfg, 2, client=FakeLLM(), issues=[])
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Nháp."))
    fake = FakeLLM(); fake.queue("writer", "Nháp mới.")
    assert rewrite_chapter(story, cfg, 2, client=fake, issues=[], force=True) is not None
