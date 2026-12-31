import sqlite3

import pytest

from conftest import add_entity, add_chapter, write_beat
from novelharness import cli, retrieval
from novelharness.errors import ValidationError
from novelharness.frontmatter import Doc, write_doc
from novelharness.retrieval import (
    SCHEMA_VERSION,
    Chunk,
    ChunkHit,
    SearchFile,
    SearchIndex,
    is_pipeline_canon,
    iter_indexable_files,
    iter_scope_files,
    result_item,
)
from novelharness.story import Story


def _rich_story(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", [], "nữ phóng viên",
               body="# Lâm Thanh\n\nEntityKeyword xuất hiện.\n")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng",
               body="# Bến Cảng\n\nHarborKeyword bến tàu.\n")
    add_chapter(project, 1, "Mở đầu", "ChapterKeyword chính thức.")
    write_doc(project / "story/chapters/ch-001.draft.md",
              Doc({"chapter": 1, "title": "Nháp", "status": "draft"},
                  "DraftKeyword nội dung nháp.\n"))
    write_doc(project / "story/notes/idea.md",
              Doc({"title": "Ý tưởng"}, "# Ý tưởng\n\nNoteKeyword ghi chú riêng.\n"))
    write_doc(project / "story/events/evt-canon.md",
              Doc({"id": "evt-canon", "title": "Sự kiện canon", "status": "canon"},
                  "# Sự kiện canon\n\nEventCanonKeyword đã xảy ra.\n"))
    write_doc(project / "story/events/evt-draft.md",
              Doc({"id": "evt-draft", "title": "Sự kiện nháp", "status": "draft"},
                  "# Sự kiện nháp\n\nEventDraftKeyword chưa chốt.\n"))
    write_beat(project, 1, "Beat một", "Lâm Thanh", [], "BeatsKeyword beat nội dung.")
    write_doc(project / "story/state/custom-state.md",
              Doc({}, "# Trạng thái phụ\n\nStateKeyword trạng thái.\n"))
    write_doc(project / "story/ai/chats/chat-01.md",
              Doc({"title": "Chat"}, "# Chat\n\nChatKeyword nội dung chat.\n"))
    timeline = project / "story/bible/timeline.md"
    timeline.write_text("# Dòng thời gian\n\nTimelineKeyword mốc chính.\n", encoding="utf-8")
    return Story(project / "story")


def _assert_fts_sync(idx):
    chunk_ids = [r[0] for r in idx.conn.execute("SELECT id FROM chunks ORDER BY id")]
    fts_ids = [r[0] for r in idx.conn.execute("SELECT id FROM chunks_fts ORDER BY id")]
    assert fts_ids == chunk_ids


def _table_cols(idx, table):
    return [r[1] for r in idx.conn.execute(f"PRAGMA table_info({table})")]


def test_iter_scope_files_classification_sorted_and_validation(project):
    story = _rich_story(project)
    all_files = iter_scope_files(story, "all")
    rels = [f.rel for f in all_files]
    assert rels == sorted(rels)
    by_rel = {f.rel: f for f in all_files}

    assert by_rel["bible/characters/lam-thanh.md"] == SearchFile(
        "bible/characters/lam-thanh.md", "bible", True, "doc")
    assert by_rel["bible/timeline.md"] == SearchFile(
        "bible/timeline.md", "bible", True, "doc")
    assert by_rel["outline/arcs/arc-01.md"] == SearchFile(
        "outline/arcs/arc-01.md", "arc", True, "doc")
    assert by_rel["outline/chapters/ch-001.beats.md"] == SearchFile(
        "outline/chapters/ch-001.beats.md", "beats", False, "doc")
    assert by_rel["chapters/ch-001.md"] == SearchFile(
        "chapters/ch-001.md", "chapter", True, "chapter")
    assert by_rel["chapters/ch-001.draft.md"] == SearchFile(
        "chapters/ch-001.draft.md", "draft", False, "chapter")
    assert by_rel["events/evt-canon.md"] == SearchFile(
        "events/evt-canon.md", "event", True, "doc")
    assert by_rel["events/evt-draft.md"] == SearchFile(
        "events/evt-draft.md", "event", False, "doc")
    assert by_rel["notes/idea.md"] == SearchFile("notes/idea.md", "note", False, "doc")
    assert by_rel["state/custom-state.md"] == SearchFile(
        "state/custom-state.md", "state", False, "doc")
    assert by_rel["ai/chats/chat-01.md"] == SearchFile(
        "ai/chats/chat-01.md", "chat", False, "doc")

    assert "index.md" not in by_rel
    (project / "story/chapters/ch-001.report.md").write_text("# report\n", encoding="utf-8")
    assert "chapters/ch-001.report.md" not in {f.rel for f in iter_scope_files(story, "all")}

    canon = iter_scope_files(story, "canon")
    canon_rels = [f.rel for f in canon]
    assert canon_rels == sorted(canon_rels)
    for excluded in (
        "bible/timeline.md",
        "notes/idea.md",
        "chapters/ch-001.draft.md",
        "events/evt-canon.md",
        "events/evt-draft.md",
        "outline/chapters/ch-001.beats.md",
        "state/custom-state.md",
        "ai/chats/chat-01.md",
    ):
        assert excluded not in canon_rels
    for included in (
        "bible/characters/lam-thanh.md",
        "outline/arcs/arc-01.md",
        "chapters/ch-001.md",
    ):
        assert included in canon_rels
    assert all(f.kind in {"bible", "arc", "chapter"} and f.is_canon for f in canon)
    assert [f.rel for f in canon if f.kind == "chapter"] == ["chapters/ch-001.md"]

    assert [tuple(x) for x in iter_indexable_files(story)] == [
        (f.rel, f.chunk_kind) for f in canon
    ]
    assert is_pipeline_canon("bible/characters/lam-thanh.md", "bible") is True
    assert is_pipeline_canon("bible/timeline.md", "bible") is False
    assert is_pipeline_canon("outline/arcs/arc-01.md", "arc") is True
    assert is_pipeline_canon("chapters/ch-001.md", "chapter") is True
    assert is_pipeline_canon("chapters/ch-001.draft.md", "draft") is False
    assert is_pipeline_canon("events/evt-canon.md", "event") is False
    assert is_pipeline_canon("notes/idea.md", "note") is False

    with pytest.raises(ValidationError):
        iter_scope_files(story, "unknown")


def test_search_scopes_all_canon_and_canon_only(project):
    story = _rich_story(project)
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    assert idx.ensure(story) > 0
    _assert_fts_sync(idx)

    cases = {
        "notekeyword": "notes/idea.md",
        "draftkeyword": "chapters/ch-001.draft.md",
        "chatkeyword": "ai/chats/chat-01.md",
        "eventdraftkeyword": "events/evt-draft.md",
        "eventcanonkeyword": "events/evt-canon.md",
        "beatskeyword": "outline/chapters/ch-001.beats.md",
        "statekeyword": "state/custom-state.md",
        "timelinekeyword": "bible/timeline.md",
    }
    for query, path in cases.items():
        hits = idx.search(query, scope="all", limit=5)
        assert hits and hits[0].chunk.path == path, query

    for query, path in {
        "entitykeyword": "bible/characters/lam-thanh.md",
        "chapterkeyword": "chapters/ch-001.md",
    }.items():
        hits = idx.search(query, scope="canon", limit=5)
        assert hits and hits[0].chunk.path == path, query

    for query, path in cases.items():
        hits = idx.search(query, scope="canon", limit=10)
        assert all(h.chunk.path != path for h in hits), query
        assert all(is_pipeline_canon(h.chunk.path, h.chunk.kind) for h in hits)

    for query, path in cases.items():
        hits = idx.search(query, scope="all", canon_only=True, limit=10)
        if query in {"eventcanonkeyword", "timelinekeyword"}:
            assert hits and hits[0].chunk.path == path and hits[0].chunk.is_canon is True, query
        else:
            assert all(h.chunk.path != path for h in hits), query

    # timeline/event canon are canon_only but never pipeline canon
    assert idx.search("timelinekeyword", scope="canon", limit=5) == []
    assert idx.search("eventcanonkeyword", scope="canon", canon_only=True, limit=5) == []

    # exclude still removes by path
    hits = idx.search("eventcanonkeyword", scope="all", exclude={"events/evt-canon.md"})
    assert all(h.chunk.path != "events/evt-canon.md" for h in hits)

    # unknown scope rejected
    with pytest.raises(ValidationError):
        idx.search("entitykeyword", scope="bogus")


def test_incremental_ensure_preserves_other_chunks_and_vectors(project, monkeypatch):
    story = _rich_story(project)
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    idx.ensure(story)

    def emb(texts):
        return [[1.0, float(len(t) % 7) + 0.5, 1.0] for t in texts]

    hits = idx.search("entitykeyword", scope="all", limit=5,
                      embedder=emb, embed_model="fake")
    assert hits and hits[0].chunk.path == "bible/characters/lam-thanh.md"

    target_path = "bible/characters/lam-thanh.md"
    other_path = "bible/locations/ben-cang.md"

    def snapshot(path):
        chunk_rows = [tuple(r) for r in idx.conn.execute(
            "SELECT id, path, heading, text, tokens, kind, is_canon FROM chunks "
            "WHERE path=? ORDER BY id", (path,))]
        ids = [r[0] for r in chunk_rows]
        vec_rows = []
        for cid in ids:
            vec_rows.extend(tuple(r) for r in idx.conn.execute(
                "SELECT id, model, vec FROM vectors WHERE id=? ORDER BY model", (cid,)))
        return chunk_rows, vec_rows

    other_before = snapshot(other_path)
    target_before = snapshot(target_path)
    assert other_before[0] and other_before[1]
    assert target_before[0] and target_before[1]

    calls = []
    real_chunk_text = retrieval.chunk_text

    def spy(path, text, *, kind="doc"):
        calls.append((path, kind))
        return real_chunk_text(path, text, kind=kind)

    monkeypatch.setattr(retrieval, "chunk_text", spy)

    add_entity(project, "character", "lam-thanh", "Lâm Thanh", [], "nữ phóng viên",
               body="# Lâm Thanh\n\nChangedKeyword nội dung mới.\n")
    assert idx.ensure(story) == 1
    assert calls == [(target_path, "doc")]

    assert snapshot(other_path) == other_before
    target_after = snapshot(target_path)
    assert target_after[0] != target_before[0]
    assert any("changedkeyword" in row[3].lower() for row in target_after[0])

    remaining = {r[0] for r in idx.conn.execute(
        "SELECT id FROM vectors WHERE model='fake'").fetchall()}
    old_target_vec_ids = {r[0] for r in target_before[1]}
    current_target_ids = {r[0] for r in target_after[0]}
    assert not (old_target_vec_ids & remaining)
    assert not (current_target_ids & remaining)
    assert {r[0] for r in other_before[0]} <= remaining

    # unchanged -> no work
    calls.clear()
    assert idx.ensure(story) == 0
    assert calls == []
    _assert_fts_sync(idx)


def test_delete_file_removes_chunks_fts_vectors_and_files(project):
    story = _rich_story(project)
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    idx.ensure(story)
    _assert_fts_sync(idx)
    idx.search("notekeyword", scope="all", embedder=lambda ts: [[1.0] for _ in ts],
               embed_model="fake")

    note_path = "notes/idea.md"
    note_ids = [r[0] for r in idx.conn.execute(
        "SELECT id FROM chunks WHERE path=?", (note_path,))]
    assert note_ids
    placeholders = ",".join("?" * len(note_ids))
    assert idx.conn.execute(
        f"SELECT COUNT(*) FROM chunks_fts WHERE id IN ({placeholders})", note_ids
    ).fetchone()[0] == len(note_ids)
    assert idx.conn.execute(
        f"SELECT COUNT(*) FROM vectors WHERE id IN ({placeholders})", note_ids
    ).fetchone()[0] == len(note_ids)

    (project / "story" / note_path).unlink()
    assert idx.ensure(story) == 1
    assert idx.conn.execute(
        "SELECT COUNT(*) FROM chunks WHERE path=?", (note_path,)).fetchone()[0] == 0
    assert idx.conn.execute(
        "SELECT COUNT(*) FROM files WHERE path=?", (note_path,)).fetchone()[0] == 0
    for cid in note_ids:
        assert idx.conn.execute(
            "SELECT COUNT(*) FROM chunks_fts WHERE id=?", (cid,)).fetchone()[0] == 0
        assert idx.conn.execute(
            "SELECT COUNT(*) FROM vectors WHERE id=?", (cid,)).fetchone()[0] == 0
    _assert_fts_sync(idx)
    assert idx.ensure(story) == 0


def test_rebuild_returns_total_chunks_and_reindexes_all(project):
    story = _rich_story(project)
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    total = idx.rebuild(story)
    assert total == idx.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    assert total >= 4
    assert idx.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 0
    # all-scope files are present after rebuild
    note_hits = idx.search("notekeyword", scope="all", limit=3)
    assert note_hits and note_hits[0].chunk.path == "notes/idea.md"
    _assert_fts_sync(idx)


def test_corrupt_event_frontmatter_still_indexed_noncanon(project):
    story = _rich_story(project)
    broken = project / "story/events/evt-broken.md"
    broken.write_text(
        "---\nstatus: [unclosed\ntitle: hỏng\n---\n\nBrokenEventKeyword vẫn trong thân.\n",
        encoding="utf-8",
    )
    files = {f.rel: f for f in iter_scope_files(story, "all")}
    assert files["events/evt-broken.md"].kind == "event"
    assert files["events/evt-broken.md"].is_canon is False

    idx = SearchIndex(project / ".harness" / "search.sqlite")
    idx.ensure(story)
    _assert_fts_sync(idx)
    hits = idx.search("brokeneventkeyword", scope="all", limit=5)
    assert hits and hits[0].chunk.path == "events/evt-broken.md"
    assert hits[0].chunk.is_canon is False
    assert idx.search("brokeneventkeyword", scope="all", canon_only=True) == []
    row = idx.conn.execute(
        "SELECT is_canon FROM chunks WHERE path=?", ("events/evt-broken.md",)
    ).fetchone()
    assert row["is_canon"] == 0


def test_old_schema_v1_is_dropped_and_recreated_once(project):
    story = _rich_story(project)
    db = project / ".harness" / "search.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema_version', '1');
        INSERT INTO meta VALUES ('signature', 'garbage');
        CREATE TABLE chunks(
            id TEXT PRIMARY KEY, path TEXT, heading TEXT, text TEXT, tokens INTEGER
        );
        INSERT INTO chunks VALUES ('old#0', 'old/path.md', '', 'old garbage', 2);
        CREATE VIRTUAL TABLE chunks_fts USING fts5(id UNINDEXED, text);
        INSERT INTO chunks_fts VALUES ('old#0', 'old garbage');
        CREATE TABLE vectors(id TEXT, model TEXT, vec BLOB, PRIMARY KEY(id, model));
        INSERT INTO vectors VALUES ('old#0', 'old', x'00');
        CREATE TABLE junk_table(x);
        INSERT INTO junk_table VALUES (1);
        """
    )
    conn.commit()
    conn.close()

    assert SCHEMA_VERSION == 2
    idx = SearchIndex(db)
    assert idx.conn.execute(
        "SELECT value FROM meta WHERE key='schema_version'"
    ).fetchone()[0] == str(SCHEMA_VERSION)
    assert idx.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
    assert idx.conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 0
    assert idx.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 0
    assert idx.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    assert idx.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='junk_table'"
    ).fetchone() is None

    assert _table_cols(idx, "meta") == ["key", "value"]
    assert _table_cols(idx, "files") == [
        "path", "mtime_ns", "size", "hash", "kind", "is_canon"]
    assert _table_cols(idx, "chunks") == [
        "id", "path", "heading", "text", "tokens", "kind", "is_canon"]
    assert _table_cols(idx, "vectors") == ["id", "model", "vec"]
    assert _table_cols(idx, "chunks_fts") == ["id", "text"]

    idx.ensure(story)
    hits = idx.search("entitykeyword", scope="canon", limit=3)
    assert hits and hits[0].chunk.path == "bible/characters/lam-thanh.md"
    n_chunks = idx.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    idx.close()

    # reopening with the current schema does not wipe data again
    idx2 = SearchIndex(db)
    assert idx2.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == n_chunks
    assert idx2.ensure(story) == 0
    idx2.close()


def test_result_item_shape_title_snippet_score_and_canon(project):
    story = _rich_story(project)
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    idx.ensure(story)

    hits = idx.search("eventcanonkeyword", scope="all", limit=5)
    assert hits
    item = result_item(hits[0], query="eventcanonkeyword")
    assert set(item) == {"path", "title", "kind", "snippet", "score", "is_canon"}
    assert item["path"] == "events/evt-canon.md"
    assert item["title"] == "Sự kiện canon"
    assert item["kind"] == "event"
    assert item["is_canon"] is True
    assert item["score"] == round(hits[0].score, 4)
    assert "eventcanonkeyword" in item["snippet"].lower()

    draft_hits = idx.search("eventdraftkeyword", scope="all", limit=5)
    draft_item = result_item(draft_hits[0], query="eventdraftkeyword")
    assert draft_item["kind"] == "event"
    assert draft_item["is_canon"] is False

    def hit(text="", heading="", path="bible/characters/x.md", score=0.123456,
            kind="bible", is_canon=True):
        return ChunkHit(Chunk(f"{path}#0", path, heading, text, 5, kind, is_canon), score)

    heading_item = result_item(
        hit(heading="Ngoại hình", text="## Ngoại hình\nCao gầy."), query="cao")
    assert heading_item["title"] == "Ngoại hình"
    assert heading_item["score"] == 0.1235
    assert heading_item["kind"] == "bible"
    assert heading_item["is_canon"] is True

    first_line_item = result_item(
        hit(heading="", text="\n\n# Dòng đầu\n\nnội dung"), query="nội dung")
    assert first_line_item["title"] == "Dòng đầu"

    stem_item = result_item(
        hit(heading="", text="   \n\n", path="notes/abc-def.md"), query="abc")
    assert stem_item["title"] == "abc-def"
    assert stem_item["snippet"] == ""

    long_text = "## Bỏ qua\n\n" + ("a " * 100) + "ChìaKhóa ở giữa " + ("b " * 100)
    snippet_item = result_item(hit(heading="", text=long_text), query="chìa khóa")
    snippet = snippet_item["snippet"]
    assert snippet.startswith("…") and snippet.endswith("…")
    assert "chìakhóa" in snippet.lower()
    assert len(snippet) <= 244
    assert snippet_item["title"] == "Bỏ qua"

    no_match_item = result_item(
        hit(text="Đây là đoạn mở đầu. " + "x " * 200, heading="", path="a.md"),
        query="zzzzz")
    assert no_match_item["snippet"].startswith("Đây là đoạn mở đầu.")
    assert no_match_item["snippet"].endswith("…")


def test_cli_search_default_canon_and_all_flag(project, capsys):
    _rich_story(project)
    capsys.readouterr()

    assert cli.main(["--root", str(project), "search", "entitykeyword"]) == 0
    default_entity = capsys.readouterr().out
    assert "bible/characters/lam-thanh.md" in default_entity

    assert cli.main(["--root", str(project), "search", "notekeyword"]) == 0
    default_note = capsys.readouterr().out
    assert "notes/idea.md" not in default_note

    assert cli.main(["--root", str(project), "search", "--all", "notekeyword"]) == 0
    all_note = capsys.readouterr().out
    assert "notes/idea.md" in all_note
