import pytest
from pathlib import Path
from conftest import add_entity, setup_basic_story
from fakes import FakeLLM
from novelharness.context import build_base_context, render_user_message
from novelharness.lookup import apply_lookup
from novelharness.writer import write_chapter, count_words
from novelharness.frontmatter import read_doc, Doc, write_doc
from novelharness.errors import ProviderError


def test_lookup_adds_valid_files_and_rejects_bad(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM()
    fake.queue("lookup", '```json\n{"files": ["bible/characters/tran-minh.md", "bible/khong-co.md", "bible/characters/lam-thanh.md", "../config.toml"]}\n```')
    new = apply_lookup(ctx, story, cfg, fake)
    assert [r.path for r in new.lookup_files] == ["bible/characters/tran-minh.md"]
    assert set(new.lookup.rejected) == {"bible/khong-co.md", "bible/characters/lam-thanh.md", "../config.toml"}
    assert new.lookup.requested[0] == "bible/characters/tran-minh.md"
    msg = render_user_message(new, cfg.language)
    assert "<!-- nguồn: bible/characters/tran-minh.md -->" in msg
    assert "bible/characters/tran-minh.md" in new.all_sources
    assert new.lookup_files[0].reason == "lookup" and new.lookup_files[0].heading is None
    muc_luc = fake.calls[0]["messages"][1]["content"].split("<muc_luc>")[1]
    assert "bible/characters/lam-thanh.md" not in muc_luc     # đã nạp sẵn
    assert "bible/characters/tran-minh.md" in muc_luc        # chưa nạp → có trong mục lục


def test_lookup_bad_json_or_provider_error_never_blocks(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM(); fake.queue("lookup", "xin lỗi tôi không biết")
    new = apply_lookup(ctx, story, cfg, fake)
    assert new.lookup.warning and new.lookup_files == [] and new.entities == ctx.entities
    assert new.warnings and "lookup" in new.warnings[-1].lower()
    fake.queue("lookup", ProviderError("hết quota"))
    new2 = apply_lookup(ctx, story, cfg, fake)
    assert new2.lookup.warning and "hết quota" in new2.lookup.warning and new2.lookup_files == []


def test_lookup_respects_max_files_and_token_budget(project, cfg):
    story = setup_basic_story(project)
    long_body = "# {n}\n\n" + ("một đoạn văn dài kể về quá khứ ở bến cảng. " * 60)
    for i in range(4):
        add_entity(project, "item", f"vat-{i}", f"Vật {i}", [], "đồ cũ", body=long_body.format(n=f"Vật {i}"))
    cfg.budget.lookup_max_files = 2
    cfg.budget.lookup_tokens = 120
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM()
    fake.queue("lookup", '{"files": ["bible/items/vat-0.md", "bible/items/vat-1.md", "bible/items/vat-2.md"]}')
    new = apply_lookup(ctx, story, cfg, fake)
    assert len(new.lookup_files) == 2
    assert sum(r.tokens for r in new.lookup_files) <= 120
    assert new.lookup_files[0].text.endswith("…(còn tiếp, chưa nạp hết)")


def test_write_chapter_saves_draft_backup_and_sources(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    fake.queue("lookup", '{"files": []}')
    fake.queue("writer", "Chương văn bản.\n\n" * 60)
    res = write_chapter(story, cfg, 2, client=fake, lookup="auto")
    assert res.draft_path == story.draft(2) and res.truncated is False
    doc = read_doc(story.draft(2))
    assert doc.meta["chapter"] == 2 and doc.meta["status"] == "draft"
    assert doc.meta["words"] == count_words(doc.body)
    assert "bible/characters/lam-thanh.md" in doc.meta["sources"] and "state/summary.md" in doc.meta["sources"]
    assert [c["role"] for c in fake.calls] == ["lookup", "writer"]
    old = doc.body
    fake.queue("writer", "Bản mới.")
    write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert read_doc(story.draft(2)).body.strip() == "Bản mới."
    backups = list((cfg.cache_dir / "history").glob("*ch-002.draft.md"))
    assert backups and read_doc(backups[0]).body.strip() == old.strip()


def test_write_off_skips_lookup_and_length_warns(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM(); fake.queue("writer", "Đoạn bị cắt", finish_reason="length")
    res = write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert [c["role"] for c in fake.calls] == ["writer"]
    assert res.truncated and any("cắt" in w.lower() for w in res.warnings)


def test_write_provider_error_keeps_existing_draft(project, cfg):
    story = setup_basic_story(project)
    story.draft(2).write_text("BẢN CŨ", "utf-8")
    fake = FakeLLM(); fake.queue("writer", ProviderError("API chết"))
    with pytest.raises(ProviderError):
        write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert story.draft(2).read_text("utf-8") == "BẢN CŨ"
