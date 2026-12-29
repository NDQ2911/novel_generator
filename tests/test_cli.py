import json
import os
import subprocess
import sys
from novelharness import cli
from fakes import FakeLLM
from conftest import setup_basic_story

STATE_OK = {"tom_tat": "Lâm Thanh đọc thư.", "su_kien": ["Đọc thư"], "day_moi": [{"mo_ta": "Thư của ai?"}],
            "day_dong": [], "trang_thai_thay_doi": [], "thuc_the_moi": [], "moc_thoi_gian": []}


def test_cli_missing_config_is_clean_error(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "index"]) == 1
    _, err = capsys.readouterr()
    assert err.startswith("Lỗi:") and "config.toml" in err


def test_cli_init_doctor_index_context(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok (giả lập)")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    assert (tmp_path / "story/index.md").exists() and (tmp_path / "prompts/write.md").exists()
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "config: OK" in out and "writer" in out
    setup_basic_story(tmp_path)
    assert cli.main(["--root", str(tmp_path), "index"]) == 0
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "context", "--chapter", "2"]) == 0
    out = capsys.readouterr().out
    assert "Chương 2" in out and "bible/characters/lam-thanh.md" in out and "lookup" in out.lower()


def test_cli_write_dry_run_makes_no_calls(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    story = setup_basic_story(tmp_path)
    fake = FakeLLM()
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: fake)
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "write", "--chapter", "2", "--dry-run", "--lookup", "off"]) == 0
    assert fake.calls == [] and not story.draft(2).exists()
    assert "Chương 2" in capsys.readouterr().out


def test_cli_end_to_end_with_fake_client(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    story = setup_basic_story(tmp_path)
    fake = FakeLLM()
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: fake)
    capsys.readouterr()
    fake.queue("writer", "1. Lâm Thanh tìm chìa khóa.\n2. Cô mở cửa.")
    assert cli.main(["--root", str(tmp_path), "beats", "--chapter", "3"]) == 0 and story.beats(3).exists()
    fake.queue("lookup", '{"files": []}')
    fake.queue("writer", "Lâm Thanh mở ngăn kéo. Cô thấy lá thư.")
    fake.queue("check", '{"ket_luan":"ok","loi":[]}')
    assert cli.main(["--root", str(tmp_path), "write", "--chapter", "2"]) == 0
    assert story.draft(2).exists() and story.report(2).exists()
    fake.queue("writer", "Lâm Thanh mở ngăn kéo và đọc lá thư rất lâu.")
    assert cli.main(["--root", str(tmp_path), "rewrite", "--chapter", "2"]) == 0
    assert "đọc lá thư" in story.draft(2).read_text("utf-8")
    fake.queue("summary", "Tóm tắt chương 2.")
    fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    assert cli.main(["--root", str(tmp_path), "finalize", "--chapter", "2", "--yes"]) == 0
    assert story.chapter(2).exists() and not story.draft(2).exists()
    assert "T1 | Thư của ai?" in story.resolve("state/threads.md").read_text("utf-8")
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "search", "Lâm Thanh"]) == 0
    assert "bible/characters/lam-thanh.md" in capsys.readouterr().out


def test_cli_loads_dotenv_from_project_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text('# key local\nGEMINI_API_KEY="from-dotenv"\n', "utf-8")
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "GEMINI_API_KEY: đã đặt" in out
    assert os.environ.get("GEMINI_API_KEY") == "from-dotenv"


def test_cli_dotenv_does_not_override_existing_env(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    (tmp_path / ".env").write_text("GEMINI_API_KEY=from-dotenv\n", "utf-8")
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    assert os.environ["GEMINI_API_KEY"] == "from-env"


def test_cli_help_survives_non_utf8_stdio():
    # Windows: khi stdout bị chuyển hướng, Python mặc định dùng code page (vd cp1252)
    # không mã hoá được tiếng Việt trong --help -> phải tự chuyển sang UTF-8.
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    proc = subprocess.run(
        [sys.executable, "-m", "novelharness", "--help"],
        capture_output=True, env=env,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    out = proc.stdout.decode("utf-8")
    for command in ("init", "doctor", "write", "check", "rewrite", "finalize", "beats", "search"):
        assert command in out
