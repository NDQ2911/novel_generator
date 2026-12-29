"""Regression tests for the final-review Critical/Important findings."""

import json

import pytest

from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness import cli
from novelharness.checks import CheckResult, deterministic_checks, read_report, run_check
from novelharness.config import load_config
from novelharness.context import load_beat
from novelharness.errors import ConfigError, FrontmatterError, HarnessError
from novelharness.finalize import STATE_FILES, finalize_chapter, load_pending
from novelharness.frontmatter import Doc, read_doc, write_doc
from novelharness.index import collect_entries
from novelharness.rewrite import rewrite_chapter
from novelharness.state_files import parse_summary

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


# --- Finding 1: --state-only replay/idempotency -----------------------------


def test_state_only_replays_only_pending_groups_without_model_and_is_idempotent(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    fake = FakeLLM()
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    first = finalize_chapter(
        story,
        cfg,
        2,
        client=fake,
        confirm=lambda p: p.group in {"tom_tat", "threads"},
        out=lambda s: None,
        today="2026-12-28",
    )
    pending = load_pending(cfg.cache_dir)
    assert set(pending["2"]) == {
        "state/character-states.md",
        "bible/timeline.md",
        "state/changelog.md",
        "bible/items/chia-khoa-cu.md",
    }
    assert "state/summary.md" not in pending["2"] and "state/threads.md" not in pending["2"]
    assert first.rejected and set(first.rejected) == set(pending["2"])

    replay = FakeLLM()  # no queued replies: replay must not call any model
    res = finalize_chapter(
        story, cfg, 2, client=replay, yes=True, state_only=True, out=lambda s: None, today="2026-12-29"
    )
    assert replay.calls == []
    assert set(res.applied) == set(pending["2"])
    assert res.rejected == []
    assert load_pending(cfg.cache_dir) == {}
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert "- Vị trí: Phòng trọ" in read_text(story, "state/character-states.md")
    assert parse_summary(read_text(story, "state/summary.md")).recent == [(2, STATE_OK["tom_tat"])]
    threads = read_text(story, "state/threads.md")
    assert threads.count("Ai gửi lá thư?") == 1 and "T2" not in threads
    changelog = read_text(story, "state/changelog.md")
    assert changelog.count("## Chương 2") == 1
    timeline = read_text(story, "bible/timeline.md")
    assert timeline.count("- [Chương 2] Đêm mưa, Lâm Thanh về phòng trọ") == 1

    before = {
        rel: read_text(story, rel)
        for rel in ["state/summary.md", "state/threads.md", "state/character-states.md",
                    "state/changelog.md", "bible/timeline.md"]
    }
    again = FakeLLM()
    res2 = finalize_chapter(
        story, cfg, 2, client=again, yes=True, state_only=True, out=lambda s: None, today="2026-12-30"
    )
    assert again.calls == []
    assert res2.applied == [] and res2.rejected == []
    assert any("Không có state nào đang chờ" in w for w in res2.warnings)
    for rel, text in before.items():
        assert read_text(story, rel) == text


def test_skip_state_then_state_only_twice_does_not_duplicate_state(project, cfg):
    story = setup_basic_story(project)
    prepare_draft(story)
    finalize_chapter(story, cfg, 2, skip_state=True, out=lambda s: None, today="2026-12-28")
    assert load_pending(cfg.cache_dir)["2"] == list(STATE_FILES)

    fake = FakeLLM()
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    res = finalize_chapter(
        story, cfg, 2, client=fake, yes=True, state_only=True, out=lambda s: None, today="2026-12-29"
    )
    assert [c["role"] for c in fake.calls] == ["summary", "state"]
    assert load_pending(cfg.cache_dir) == {}
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert read_text(story, "state/summary.md").count("### Chương 2") == 1
    assert read_text(story, "state/threads.md").count("Ai gửi lá thư?") == 1
    assert read_text(story, "state/changelog.md").count("## Chương 2") == 1
    assert read_text(story, "bible/timeline.md").count("- [Chương 2]") == 1
    assert res.applied

    before = {
        rel: read_text(story, rel)
        for rel in ["state/summary.md", "state/threads.md", "state/character-states.md",
                    "state/changelog.md", "bible/timeline.md"]
    }
    again = FakeLLM()
    res2 = finalize_chapter(story, cfg, 2, client=again, yes=True, state_only=True, out=lambda s: None)
    assert again.calls == []
    assert res2.applied == [] and res2.rejected == []
    assert load_pending(cfg.cache_dir) == {}
    for rel, text in before.items():
        assert read_text(story, rel) == text


# --- Finding 2: rewrite source path containment -----------------------------


def test_rewrite_rejects_unsafe_source_paths(project, cfg):
    story = setup_basic_story(project)
    secret = project / "bi-mat.md"
    secret.write_text("# Bí mật\n\nTOKEN-BI-MAT-123\n", "utf-8")
    sources = [
        "bible/../../bi-mat.md",
        str(secret),
        "bible/../../config.toml",
    ]
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": sources}, "Bản nháp cũ."))
    write_doc(
        story.report(2),
        Doc(
            {
                "chapter": 2,
                "checked": "2026-12-28",
                "conclusion": "can_sua",
                "context_sources": sources,
                "issues": [
                    {"source": "model", "kind": "mau_thuan", "excerpt": "Bản nháp cũ",
                     "message": "Sai canon", "suggestion": "Sửa lại"}
                ],
                "warnings": [],
            },
            "Báo cáo cũ",
        ),
    )
    fake = FakeLLM()
    fake.queue("writer", "Bản viết lại.")
    res = rewrite_chapter(story, cfg, 2, client=fake)
    assert res is not None
    user = fake.calls[0]["messages"][1]["content"]
    assert "TOKEN-BI-MAT-123" not in user
    assert "api_key_env" not in user and "GEMINI_API_KEY" not in user
    new_sources = read_doc(story.draft(2)).meta["sources"]
    assert "bible/../../bi-mat.md" not in new_sources
    assert not any(".." in str(s) or "config.toml" in str(s) or "bi-mat.md" in str(s) for s in new_sources)
    assert any("bi-mat.md" in w for w in res.warnings)


# --- Finding 3: wrong-typed frontmatter / non-UTF-8 / clean CLI errors ------


def test_cli_reports_bad_beat_type_and_non_utf8_as_clean_errors(project, capsys):
    story = setup_basic_story(project)
    beat = story.beats(2)
    text = beat.read_text("utf-8")
    assert "target_words: 2200" in text
    beat.write_text(text.replace("target_words: 2200", 'target_words: "hai nghìn"', 1), "utf-8")
    assert cli.main(["--root", str(project), "context", "--chapter", "2"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Lỗi:") and "ch-002.beats.md" in err and "target_words" in err

    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"],
               "1. Lâm Thanh về phòng trọ.\n2. Cô phát hiện lá thư.")
    story.resolve("bible/premise.md").write_bytes("# Tiền đề\n".encode("utf-16"))
    assert cli.main(["--root", str(project), "context", "--chapter", "2"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Lỗi:") and "premise.md" in err


def test_cli_unexpected_exception_is_reported_cleanly(project, capsys, monkeypatch):
    def boom(root, args):
        raise RuntimeError("bùm")

    monkeypatch.setitem(cli._COMMANDS, "index", boom)
    assert cli.main(["--root", str(project), "index"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Lỗi:") and "RuntimeError" in err and "bùm" in err


def test_read_doc_non_utf8_names_file(project):
    path = project / "story" / "bible" / "premise.md"
    path.write_bytes("# Tiền đề\n".encode("utf-16"))
    with pytest.raises(FrontmatterError, match="premise.md"):
        read_doc(path)


def test_load_beat_coerces_scalar_entities_and_rejects_bad_numbers(project):
    story = setup_basic_story(project)
    write_doc(
        story.beats(2),
        Doc(
            {"chapter": 2, "title": "Lá thư", "pov": "Lâm Thanh", "target_words": 2200,
             "entities": "Bến Cảng"},
            "1. Một cảnh.",
        ),
    )
    beat = load_beat(story, 2)
    assert beat.entities == ["Bến Cảng"]

    write_doc(story.beats(2), Doc({"chapter": 2, "target_words": "hai nghìn"}, "1. Một cảnh."))
    with pytest.raises(HarnessError, match="ch-002.beats.md"):
        load_beat(story, 2)

    write_doc(story.beats(2), Doc({"chapter": 2, "target_words": 2200, "arc": "abc"}, "1. Một cảnh."))
    with pytest.raises(HarnessError, match="ch-002.beats.md"):
        load_beat(story, 2)


def test_collect_entries_tolerates_wrong_typed_aliases(project):
    story = setup_basic_story(project)
    path = project / "story" / "bible" / "characters" / "la.md"
    path.write_text(
        "---\ntype: character\nname: Lạ\naliases: 123\ndescription: [a, b]\n---\n# Lạ\n",
        "utf-8",
    )
    entries = collect_entries(story)
    entity = next(e for e in entries if e.path == "bible/characters/la.md")
    assert entity.aliases == []
    assert isinstance(entity.title, str) and isinstance(entity.description, str)


def test_run_check_accepts_string_banned_words_and_tolerates_hand_edited_report(project, cfg):
    story = setup_basic_story(project)
    style_path = story.resolve("bible/style.md")
    style_doc = read_doc(style_path)
    style_doc.meta["banned_words"] = "cấm kỵ"
    write_doc(style_path, style_doc)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh làm điều cấm kỵ.\n"))

    res = run_check(story, cfg, 2, client=None)
    banned_issues = [i for i in res.issues if i.kind == "banned_word"]
    assert len(banned_issues) == 1 and "cấm kỵ" in banned_issues[0].message

    report_path = story.report(2)
    text = report_path.read_text("utf-8")
    assert "chapter: 2" in text and "source: code" in text
    text = text.replace("chapter: 2", "chapter: hai", 1)
    text = text.replace("source: code", "source: code\n  khoa_la: true", 1)
    report_path.write_text(text, "utf-8")
    back = read_report(report_path)
    assert isinstance(back, CheckResult)
    assert back.chapter == 2 and back.issues and back.report_path == report_path


def test_config_wrong_typed_numbers_raise_config_error(project):
    config_path = project / "config.toml"
    original = config_path.read_text("utf-8")
    assert "context_tokens = 12000" in original
    config_path.write_text(original.replace("context_tokens = 12000", 'context_tokens = "mười"', 1), "utf-8")
    with pytest.raises(ConfigError, match="context_tokens"):
        load_config(project)

    assert "max_retries = 2" in original
    config_path.write_text(original.replace("max_retries = 2", 'max_retries = "hai"', 1), "utf-8")
    with pytest.raises(ConfigError, match="max_retries"):
        load_config(project)


# --- Finding 4: name typo check false positives on common prose -------------


def test_name_check_ignores_common_words_and_lowercase_prose(project):
    story = setup_basic_story(project)
    entries = collect_entries(story)
    text = "Mình đi dạo bên cạnh bến cảng. Bên cạnh đó, Minh vẫn chưa tới.\n"
    issues = deterministic_checks(text, target_words=len(text.split()), entries=entries)
    assert [i for i in issues if i.kind == "ten"] == []

    bad = "Lâm Thành nhìn trời.\n"
    issues2 = deterministic_checks(bad, target_words=len(bad.split()), entries=entries)
    assert any(i.kind == "ten" and "Lâm Thành" in i.excerpt for i in issues2)
