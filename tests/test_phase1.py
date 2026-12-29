import json

import pytest

from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness import finalize
from novelharness.checks import (
    MODEL_KINDS,
    build_check_message,
    check_ai_tells,
    deterministic_checks,
    run_check,
)
from novelharness.config import load_config
from novelharness.context import build_base_context
from novelharness.default_prompts import DEFAULT_CONFIG_TOML, DEFAULT_PROMPTS
from novelharness.errors import ConfigError
from novelharness.finalize import load_pending
from novelharness.frontmatter import Doc, read_doc, write_doc, write_text_atomic
from novelharness.index import collect_entries
from novelharness.state_files import ThreadItem, parse_threads, render_threads, stale_thread_warnings


def _prepare_chapter2(story, text="Lâm Thanh mở ngăn kéo và thấy lá thư."):
    write_doc(
        story.draft(2),
        Doc(
            {
                "chapter": 2,
                "title": "Lá thư",
                "pov": "Lâm Thanh",
                "status": "draft",
                "words": len(text.split()),
                "sources": ["bible/style.md"],
            },
            text + "\n",
        ),
    )


STATE_OK = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư.",
    "su_kien": ["Lâm Thanh phát hiện lá thư"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [{"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}],
    "thuc_the_moi": [],
    "moc_thoi_gian": ["Đêm mưa"],
}


def test_config_phase1_defaults_and_overrides(project):
    cfg = load_config(project)
    assert cfg.check_style_tells is True
    assert cfg.stale_thread_chapters == 15
    assert "style_tells = true" in DEFAULT_CONFIG_TOML
    assert "stale_thread_chapters = 15" in DEFAULT_CONFIG_TOML

    config_path = project / "config.toml"
    text = config_path.read_text("utf-8")
    text = text.replace("style_tells = true", "style_tells = false").replace(
        "stale_thread_chapters = 15", "stale_thread_chapters = 4"
    )
    config_path.write_text(text, "utf-8")
    cfg2 = load_config(project)
    assert cfg2.check_style_tells is False
    assert cfg2.stale_thread_chapters == 4

    config_path.write_text(
        config_path.read_text("utf-8").replace("stale_thread_chapters = 4", "stale_thread_chapters = 0"),
        "utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(project)


def test_ai_tells_hard_issues_and_clean_prose():
    hard = "**Trong chương này** Lâm Thanh nhìn trời.\n- [ ] điều còn thiếu\n"
    issues, warnings = check_ai_tells(hard)
    kinds = {issue.kind for issue in issues}
    assert {"dinh_dang", "meta"}.issubset(kinds)
    assert all(issue.source == "code" for issue in issues)
    assert isinstance(warnings, list)

    clean = (
        "Lâm Thanh đẩy cửa bước vào phòng. Ánh đèn vàng hắt lên bàn gỗ. "
        "Cô lật lá thư, ngón tay dừng lại ở dòng địa chỉ."
    )
    assert check_ai_tells(clean) == ([], [])

    placeholder = "Lâm Thanh nhìn thấy [chưa rõ] trên bàn."
    p_issues, _ = check_ai_tells(placeholder)
    assert any(i.kind == "placeholder" for i in p_issues)


def test_ai_tells_heuristics_are_warnings_not_hard_issues():
    text = (
        "Trời mưa. Không phải cô sợ bóng tối mà là cô sợ im lặng. "
        "Cô bước chậm. Không phải cô muốn đi mà là cô phải đi. "
        "Gió thổi qua bến cảng lúc này thật lạnh và buồn."
    )
    issues, warnings = check_ai_tells(text)
    assert issues == []
    assert warnings and any("mẫu" in w.lower() for w in warnings)


def test_run_check_style_tells_warning_keeps_conclusion_ok(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"], "1. Lâm Thanh về phòng.", target=40)
    _prepare_chapter2(
        story,
        "Trời mưa. Không phải cô sợ bóng tối mà là cô sợ im lặng. "
        "Cô bước chậm. Không phải cô muốn đi mà là cô phải đi. "
        "Gió thổi qua bến cảng lúc này thật lạnh và buồn.",
    )
    fake = FakeLLM()
    fake.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    res = run_check(story, cfg, 2, client=fake)
    assert res.issues == [] and res.conclusion == "ok"
    assert any("mẫu" in w.lower() for w in res.warnings)

    cfg.check_style_tells = False
    fake2 = FakeLLM()
    fake2.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    res2 = run_check(story, cfg, 2, client=fake2)
    assert res2.issues == []
    assert not any("mẫu" in w.lower() for w in res2.warnings)


def test_style_hard_issues_can_disable(project):
    entries = collect_entries(setup_basic_story(project))
    text = "**Lâm Thanh** nhìn trời."
    assert any(i.kind == "dinh_dang" for i in deterministic_checks(
        text, target_words=5, entries=entries, style_tells=True
    ))
    assert not any(i.kind == "dinh_dang" for i in deterministic_checks(
        text, target_words=5, entries=entries, style_tells=False
    ))


def test_check_message_includes_threads_timeline_previous_and_new_kinds(project, cfg):
    story = setup_basic_story(project)
    write_text_atomic(
        story.resolve("state/threads.md"),
        "# Mối dây\n\n- [ ] T1 | Ai gửi thư? | mở ở chương 1\n",
    )
    write_text_atomic(
        story.resolve("bible/timeline.md"),
        "# Dòng thời gian\n\n- [Chương 1] Đêm mưa ở bến cảng\n",
    )
    _prepare_chapter2(story, "Lâm Thanh mở ngăn kéo và nhận ra mình biết quá nhiều.")
    msg = build_check_message(story, 2, "Lâm Thanh mở ngăn kéo.", collect_entries(story))
    assert "<!-- nguồn: state/threads.md -->" in msg and "T1 | Ai gửi thư?" in msg
    assert "<!-- nguồn: bible/timeline.md -->" in msg and "Đêm mưa ở bến cảng" in msg
    assert "<doan_truoc>" in msg and "Lâm Thanh đứng ở bến cảng" in msg
    for kind in ("nhan_thuc", "thoi_gian", "vat_pham"):
        assert kind in MODEL_KINDS
        assert kind in DEFAULT_PROMPTS["check"]
    assert "Thông tin đã biết" in DEFAULT_PROMPTS["state-update"]

    fake = FakeLLM()
    fake.queue(
        "check",
        json.dumps(
            {
                "ket_luan": "can_sua",
                "loi": [
                    {"loai": "nhan_thuc", "trich_doan": "biết quá nhiều", "van_de": "Biết điều chưa tiết lộ", "goi_y": "Sửa"},
                    {"loai": "thoi_gian", "trich_doan": "đêm", "van_de": "Sai thời gian", "goi_y": "Sửa"},
                    {"loai": "vat_pham", "trich_doan": "chìa khóa", "van_de": "Không có vật", "goi_y": "Sửa"},
                ],
            }
        ),
    )
    res = run_check(story, cfg, 2, client=fake)
    assert [i.kind for i in res.issues if i.source == "model"] == ["nhan_thuc", "thoi_gian", "vat_pham"]


def test_stale_thread_warning_in_context_and_check(project, cfg):
    story = setup_basic_story(project)
    write_text_atomic(
        story.resolve("state/threads.md"),
        "# Mối dây\n\n- [ ] T1 | Ai gửi thư? | mở ở chương 1\n"
        "- [x] T2 | Mất tích | mở ở chương 1 | đóng ở chương 2\n",
    )
    cfg.stale_thread_chapters = 3
    write_beat(project, 4, "Lá thư", "Lâm Thanh", ["Bến Cảng"], "1. Lâm Thanh về phòng.")
    ctx = build_base_context(story, cfg, 4)
    assert any("T1" in w and "3" in w for w in ctx.warnings)
    assert not any("T2" in w for w in ctx.warnings)

    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"], "1. Lâm Thanh về phòng.", target=8)
    _prepare_chapter2(story, "Lâm Thanh mở ngăn kéo rồi nhìn lá thư.")
    cfg.stale_thread_chapters = 1
    fake = FakeLLM()
    fake.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    res = run_check(story, cfg, 2, client=fake)
    assert res.conclusion == "ok"
    assert any("T1" in w and "mở quá lâu" in w for w in res.warnings)

    direct = stale_thread_warnings(
        render_threads([ThreadItem("T1", "Mở", 1), ThreadItem("T2", "Đóng", 1, 3)]),
        current_chapter=5,
        threshold=3,
    )
    assert len(direct) == 1 and "T1" in direct[0]
    assert parse_threads(render_threads([ThreadItem("T1", "Mở", 1)]))[0].opened_chapter == 1


def test_finalize_phase_b_rolls_back_on_patch_failure(project, cfg, monkeypatch):
    story = setup_basic_story(project)
    _prepare_chapter2(story)
    before = {
        "state/summary.md": story.resolve("state/summary.md").read_text("utf-8"),
        "state/threads.md": story.resolve("state/threads.md").read_text("utf-8"),
        "state/character-states.md": story.resolve("state/character-states.md").read_text("utf-8"),
        "state/changelog.md": story.resolve("state/changelog.md").read_text("utf-8"),
        "bible/timeline.md": story.resolve("bible/timeline.md").read_text("utf-8"),
        "index": story.index_md.read_text("utf-8"),
    }
    fake = FakeLLM()
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))

    original = finalize._write_patch
    calls = []

    def flaky(cfg_arg, story_arg, patch):
        calls.append(patch.path)
        if len(calls) == 2:
            raise OSError("đĩa hỏng giữa chừng")
        original(cfg_arg, story_arg, patch)

    monkeypatch.setattr(finalize, "_write_patch", flaky)
    with pytest.raises(OSError):
        finalize.finalize_chapter(
            story, cfg, 2, client=fake, yes=True, out=lambda s: None, today="2026-12-28"
        )

    assert story.draft(2).exists() and not story.chapter(2).exists()
    assert read_doc(story.beats(2)).meta["status"] == "planned"
    for rel, text in before.items():
        path = story.index_md if rel == "index" else story.resolve(rel)
        assert path.read_text("utf-8") == text
    assert load_pending(cfg.cache_dir) == {}
    assert not story.resolve("bible/items/chia-khoa-cu.md").exists()


def test_finalize_phase_b_rolls_back_on_index_failure(project, cfg, monkeypatch):
    story = setup_basic_story(project)
    _prepare_chapter2(story)
    original_threads = story.resolve("state/threads.md").read_text("utf-8")
    fake = FakeLLM()
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))

    def boom(*args, **kwargs):
        raise RuntimeError("index lỗi")

    monkeypatch.setattr(finalize, "rebuild_index", boom)
    with pytest.raises(RuntimeError):
        finalize.finalize_chapter(
            story, cfg, 2, client=fake, yes=True, out=lambda s: None, today="2026-12-28"
        )

    assert story.draft(2).exists() and not story.chapter(2).exists()
    assert story.resolve("state/threads.md").read_text("utf-8") == original_threads
    assert load_pending(cfg.cache_dir) == {}
