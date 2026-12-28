from conftest import add_entity, add_chapter
from novelharness.story import Story
from novelharness.index import collect_entries, render_index, rebuild_index
from novelharness.matching import find_mentions, find_by_name

def _setup(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", ["Thanh", "Lâm ca"], "nữ phóng viên 27 tuổi")
    add_entity(project, "character", "an", "An", ["An"], "cậu bé đưa thư")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng cũ")
    add_chapter(project, 1, "Khởi đầu", "Trời mưa.", summary="Lâm Thanh nhận việc mới.")
    return Story(project / "story")

def test_collect_entries(project):
    entries = collect_entries(_setup(project))
    e = next(x for x in entries if x.path == "bible/characters/lam-thanh.md")
    assert (e.kind, e.title, e.aliases, e.description) == ("character", "Lâm Thanh", ["Thanh", "Lâm ca"], "nữ phóng viên 27 tuổi")
    ch = next(x for x in entries if x.kind == "chapter")
    assert ch.chapter == 1 and ch.path == "chapters/ch-001.md" and "Lâm Thanh nhận việc mới." in ch.description
    assert {x.path for x in entries if x.kind == "core"} >= {"bible/style.md", "bible/rules.md", "bible/premise.md"}

def test_render_index_compacts_over_budget(project):
    story = _setup(project)
    for n in range(2, 41):
        add_chapter(project, n, f"Chương {n}")
    entries = collect_entries(story)
    full = render_index(entries, 10_000)
    assert "nữ phóng viên 27 tuổi" in full and "chapters/ch-001.md" in full
    compact = render_index(entries, 50)
    assert "nữ phóng viên 27 tuổi" not in compact      # bỏ mô tả
    assert "chapters/ch-001.md" not in compact         # quá 30 chương → bỏ chương cũ
    assert "chapters/ch-040.md" in compact and "Lâm Thanh" in compact

def test_rebuild_index_writes_story_and_cache(project, cfg):
    story = _setup(project)
    text = rebuild_index(story, cfg)
    assert story.index_md.read_text("utf-8") == text
    assert (cfg.cache_dir / "index.json").exists()

def test_find_mentions_and_find_by_name(project):
    entries = collect_entries(_setup(project))
    assert find_mentions("LÂM THANH bước vào.", entries) == ["bible/characters/lam-thanh.md"]
    assert find_mentions("lam thanh đi tới", entries) == ["bible/characters/lam-thanh.md"]
    assert find_mentions("Một anh nọ đi qua.", entries) == []          # "An" không khớp giữa từ "anh"
    assert find_mentions("An gật đầu.", entries) == ["bible/characters/an.md"]
    assert find_by_name("lâm thanh", entries) == ["bible/characters/lam-thanh.md"]
    assert find_by_name("Thanh", entries) == ["bible/characters/lam-thanh.md"]
