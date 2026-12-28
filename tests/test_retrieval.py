from conftest import add_entity, add_chapter
from novelharness.retrieval import SearchIndex, chunk_text
from novelharness.story import Story
from novelharness.frontmatter import normalize_text


def test_chunk_doc_by_headings_and_cap_size():
    text = "# Lâm Thanh\n\n## Ngoại hình\nCao gầy.\n\n## Quá khứ\n" + ("cô nhớ ánh đèn bến cảng mỗi đêm. " * 120)
    chunks = chunk_text("bible/characters/lam-thanh.md", text)
    assert {c.heading for c in chunks} == {"", "Ngoại hình", "Quá khứ"}
    assert len([c for c in chunks if c.heading == "Quá khứ"]) > 1        # đoạn dài bị chẻ
    assert all(c.tokens <= 600 for c in chunks)
    assert chunks[0].id == "bible/characters/lam-thanh.md#0"


def test_chunk_chapter_paragraphs():
    text = "Đoạn một.\n\n" + ("Đoạn dài " * 260) + "\n\nĐoạn cuối."
    chunks = chunk_text("chapters/ch-002.md", text, kind="chapter")
    assert len(chunks) >= 2 and all(c.tokens <= 600 for c in chunks)
    assert chunks[0].id == "chapters/ch-002.md#p0"


def test_lexical_search_ensure_rebuild_and_exclude(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", [], "nữ phóng viên",
               body="# Lâm Thanh\n\nLâm Thanh tìm lá thư trong ngăn kéo.")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng",
               body="# Bến Cảng\n\nBến cảng về đêm rất vắng.")
    add_chapter(project, 1, "Mở đầu", "Rồng xuất hiện trên bầu trời.")
    story = Story(project / "story")
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    assert idx.rebuild(story) >= 4
    hits = idx.search("lam thanh", limit=5)
    assert hits and hits[0].chunk.path == "bible/characters/lam-thanh.md"
    hits2 = idx.search("ngăn kéo", exclude={"bible/characters/lam-thanh.md"}, limit=5)
    assert all(h.chunk.path != "bible/characters/lam-thanh.md" for h in hits2)
    add_entity(project, "item", "la-thu", "Lá thư", [], "thư cũ", body="# Lá thư\n\nPhong thư niêm sáp đỏ.")
    idx.ensure(story)                                   # tự rebuild khi file đổi
    hits3 = idx.search("niêm sáp", limit=3)
    assert hits3 and hits3[0].chunk.path == "bible/items/la-thu.md"
    assert idx.search("và là của", limit=3) == []       # toàn stopword


def test_semantic_rrf_and_fallback_warning(project):
    add_entity(project, "location", "nui-tuyet", "Núi Tuyết", [], "nơi lạnh", body="# Núi Tuyết\n\nBăng giá phủ kín.")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng", body="# Bến Cảng\n\nTàu thuyền neo đậu.")
    story = Story(project / "story")
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    idx.rebuild(story)
    def emb(texts):
        out = []
        for t in texts:
            n = normalize_text(t)
            out.append([1.0, 0.0] if any(k in n for k in ("tuyet", "bang", "lanh")) else [0.0, 1.0])
        return out
    hits = idx.search("lạnh", limit=2, embedder=emb, embed_model="fake")  # BM25 không khớp, semantic khớp
    assert hits and hits[0].chunk.path == "bible/locations/nui-tuyet.md"
    def bad(texts):
        raise RuntimeError("ollama chết")
    hits2 = idx.search("Tàu thuyền", limit=2, embedder=bad, embed_model="fake")
    assert hits2 and hits2[0].chunk.path == "bible/locations/ben-cang.md"
    assert idx.last_warning                                 # fallback BM25 + cảnh báo
