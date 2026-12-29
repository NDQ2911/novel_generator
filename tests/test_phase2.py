import json

from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness import cli
from novelharness.checks import build_reader_message, read_report, run_check
from novelharness.config import load_config
from novelharness.context import build_base_context
from novelharness.default_prompts import DEFAULT_PROMPTS
from novelharness.finalize import _proposal_from_dict, _proposal_to_dict, build_patches, parse_state_json, render_patch_diff
from novelharness.frontmatter import Doc, write_doc, write_text_atomic
from novelharness.state_files import (
    ThreadItem,
    add_threads_and_close,
    parse_threads,
    render_threads,
    stale_thread_warnings,
)

STATE_BASE = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư.",
    "su_kien": ["Lâm Thanh phát hiện lá thư"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [{"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}],
    "thuc_the_moi": [],
    "moc_thoi_gian": ["Đêm mưa"],
}
CHAPTER_TEXT = "Lâm Thanh mở ngăn kéo và thấy lá thư."
STATE_WITH_EVIDENCE = {**STATE_BASE, "bang_chung": ["Lâm Thanh mở ngăn kéo", 123, "  "]}


def _prepare_draft(story, chapter=2, text=CHAPTER_TEXT, target=9):
    write_doc(
        story.draft(chapter),
        Doc(
            {
                "chapter": chapter,
                "title": "Lá thư",
                "pov": "Lâm Thanh",
                "status": "draft",
                "words": len(text.split()),
                "sources": ["bible/style.md"],
            },
            text + "\n",
        ),
    )


def test_evidence_optional_parse_validate_diff_and_snapshot(project, cfg):
    story = setup_basic_story(project)
    p = parse_state_json(json.dumps(STATE_WITH_EVIDENCE, ensure_ascii=False), 2)
    assert p.evidence == ["Lâm Thanh mở ngăn kéo"]
    old = parse_state_json(json.dumps(STATE_BASE, ensure_ascii=False), 2)
    assert old.evidence == []

    patches, warns = build_patches(
        story, cfg, 2, p, CHAPTER_TEXT, client=None, today="2026-12-28"
    )
    assert patches and not any("bằng chứng" in w.lower() for w in warns)
    assert all(patch.evidence == p.evidence for patch in patches)
    diff = render_patch_diff(patches[0])
    assert "Bằng chứng" in diff and "Lâm Thanh mở ngăn kéo" in diff

    bad = parse_state_json(
        json.dumps({**STATE_BASE, "bang_chung": ["Câu không hề có trong chương"]}),
        2,
    )
    patches_bad, warns_bad = build_patches(
        story, cfg, 2, bad, CHAPTER_TEXT, client=None, today="2026-12-28"
    )
    assert patches_bad and any("bằng chứng" in w.lower() for w in warns_bad)
    assert "Câu không hề có trong chương" in render_patch_diff(patches_bad[0])

    data = _proposal_to_dict(p)
    assert data["bang_chung"] == ["Lâm Thanh mở ngăn kéo"]
    restored = _proposal_from_dict(data, 2)
    assert restored.evidence == p.evidence and restored.summary == p.summary


def test_reader_prompt_reader_message_and_defaults(project, cfg):
    assert "reader" in DEFAULT_PROMPTS and "reader" in cli.PROMPT_NAMES
    assert (project / "prompts/reader.md").exists()
    assert cfg.require_model("reader").provider == "ollama"

    story = setup_basic_story(project)
    write_text_atomic(story.resolve("bible/rules.md"), "# Quy tắc\n\nKHONG_DUOC_LO\n")
    write_text_atomic(
        story.resolve("state/summary.md"),
        "# Tóm tắt truyện\n\n## Tóm tắt cô đọng (đến chương 0)\nTOM_TAT_CO\n\n"
        "## Các chương gần đây\n### Chương 1\nLâm Thanh ở bến cảng.\n",
    )
    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"],
               "BEAT_BI_MAT\n1. Lâm Thanh về phòng.")
    msg = build_reader_message(story, 2, CHAPTER_TEXT)
    for needle in ["<tom_tat_truyen>", "TOM_TAT_CO", "<doan_truoc>", "Lâm Thanh đứng ở bến cảng",
                   "<chuong_nhap>", CHAPTER_TEXT]:
        assert needle in msg
    for forbidden in ["KHONG_DUOC_LO", "BEAT_BI_MAT", "<quy_tac>"]:
        assert forbidden not in msg


def test_run_check_reader_optional_call_and_report(project, cfg):
    story = setup_basic_story(project)
    _prepare_draft(story)
    fake = FakeLLM()
    fake.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    fake.queue(
        "reader",
        json.dumps(
            {
                "ket_luan": "can_sua",
                "loi": [
                    {"loai": "kho_hieu", "trich_doan": "mở ngăn kéo", "van_de": "Chưa rõ ai mở", "goi_y": "Thêm chủ thể"},
                    {"loai": "la", "trich_doan": "x", "van_de": "y", "goi_y": "z"},
                ],
            },
            ensure_ascii=False,
        ),
    )
    res = run_check(story, cfg, 2, client=fake, reader=True)
    assert [c["role"] for c in fake.calls] == ["check", "reader"]
    assert res.conclusion == "can_sua"
    reader_issues = [i for i in res.issues if i.source == "reader"]
    assert [(i.kind, i.excerpt) for i in reader_issues] == [("kho_hieu", "mở ngăn kéo"), ("khac", "x")]
    reader_msg = fake.calls[1]["messages"][1]["content"]
    assert "<tom_tat_truyen>" in reader_msg and "<doan_truoc>" in reader_msg and "<chuong_nhap>" in reader_msg
    assert "<quy_tac>" not in reader_msg
    back = read_report(story.report(2))
    assert read_report(story.report(2)).conclusion == "can_sua"
    assert any(i.source == "reader" for i in back.issues)

    fake2 = FakeLLM()
    fake2.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    fake2.queue("reader", "không phải json")
    res2 = run_check(story, cfg, 2, client=fake2, reader=True)
    assert [i for i in res2.issues if i.source == "reader"] == []
    assert any("độc giả" in w.lower() for w in res2.warnings)


def test_cli_check_reader_flag(project, monkeypatch, capsys):
    story = setup_basic_story(project)
    _prepare_draft(story)
    fake = FakeLLM()
    fake.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    fake.queue("reader", json.dumps({"ket_luan": "ok", "loi": []}))
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: fake)
    capsys.readouterr()
    assert cli.main(["--root", str(project), "check", "--chapter", "2", "--reader"]) == 0
    assert [c["role"] for c in fake.calls] == ["check", "reader"]
    out = capsys.readouterr().out
    assert "Báo cáo:" in out and story.report(2).exists()


def test_thread_deadline_parse_render_close_backward_compatible():
    old = (
        "# Mối dây\n\n- [ ] T1 | ai gửi thư | mở ở chương 1\n"
        "- [x] T2 | mất tích | mở ở chương 1 | đóng ở chương 2\n"
    )
    items = parse_threads(old)
    assert [(i.thread_id, i.text, i.opened_chapter, i.closed_chapter, i.han_chuong) for i in items] == [
        ("T1", "ai gửi thư", 1, None, None),
        ("T2", "mất tích", 1, 2, None),
    ]
    assert render_threads(items).splitlines()[0] == "- [ ] T1 | ai gửi thư | mở ở chương 1"
    assert render_threads(items).splitlines()[1] == "- [x] T2 | mất tích | mở ở chương 1 | đóng ở chương 2"

    text = (
        "# Mối dây\n\n"
        "- [ ] T1 | Ai gửi thư? | mở ở chương 2 | hạn chương 5\n"
        "- [ ] T2 | Bức ảnh | mở ở chương 1 | han_chuong 3\n"
        "- [x] T3 | Mất tích | mở ở chương 1 | hạn chương 4 | đóng ở chương 2\n"
    )
    parsed = parse_threads(text)
    assert [(t.thread_id, t.han_chuong, t.closed_chapter) for t in parsed] == [
        ("T1", 5, None), ("T2", 3, None), ("T3", 4, 2)
    ]
    rendered = render_threads(parsed)
    assert "- [ ] T1 | Ai gửi thư? | mở ở chương 2 | hạn chương 5" in rendered
    assert "- [ ] T2 | Bức ảnh | mở ở chương 1 | hạn chương 3" in rendered
    assert "- [x] T3 | Mất tích | mở ở chương 1 | đóng ở chương 2 | hạn chương 4" in rendered
    closed, opened, warns = add_threads_and_close(text, 6, ["Mối mới"], ["T1"])
    assert "- [x] T1 | Ai gửi thư? | mở ở chương 2 | đóng ở chương 6 | hạn chương 5" in closed
    assert opened == ["T4"] and warns == []


def test_thread_deadline_warning_in_context_and_check(project, cfg):
    story = setup_basic_story(project)
    write_text_atomic(
        story.resolve("state/threads.md"),
        "# Mối dây\n\n- [ ] T1 | Ai gửi thư? | mở ở chương 1 | hạn chương 2\n"
        "- [ ] T2 | Mối còn hạn | mở ở chương 1 | hạn chương 5\n"
        "- [x] T3 | Đã đóng | mở ở chương 1 | đóng ở chương 2 | hạn chương 2\n",
    )
    direct = stale_thread_warnings(
        story.resolve("state/threads.md").read_text("utf-8"),
        current_chapter=3,
        threshold=15,
    )
    assert len(direct) == 1 and "T1" in direct[0] and "quá hạn" in direct[0]

    write_beat(project, 3, "Lá thư", "Lâm Thanh", ["Bến Cảng"], "1. Lâm Thanh về phòng.", target=9)
    ctx = build_base_context(story, cfg, 3)
    assert any("T1" in w and "quá hạn" in w for w in ctx.warnings)
    assert not any("T2" in w or "T3" in w for w in ctx.warnings)

    _prepare_draft(story, chapter=3)
    fake = FakeLLM()
    fake.queue("check", json.dumps({"ket_luan": "ok", "loi": []}))
    res = run_check(story, cfg, 3, client=fake)
    assert res.conclusion == "ok"
    assert any("T1" in w and "quá hạn" in w for w in res.warnings)


def test_reader_model_fallback_for_old_config(project):
    config_path = project / "config.toml"
    lines = [
        line for line in config_path.read_text("utf-8").splitlines()
        if not line.lstrip().startswith("reader")
    ]
    config_path.write_text("\n".join(lines) + "\n", "utf-8")
    cfg = load_config(project)
    assert cfg.require_model("reader").name == cfg.require_model("check").name
