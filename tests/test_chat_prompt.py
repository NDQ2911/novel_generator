import httpx
import pytest

from novelharness import cli
from novelharness.config import ConfigError, load_config
from novelharness.default_prompts import DEFAULT_PROMPTS
from novelharness.prompts import (
    CHAT_PROMPT,
    CORE_PROMPT_NAMES,
    SERVER_PROMPT_NAMES,
    ensure_chat_prompt,
    load_prompt,
)
from novelharness.scaffold import init_project
from novelharness.server import doctor as doctor_mod
from novelharness.server.doctor import probe_ollama, story_doctor
from novelharness.story import Story


def _chars(path):
    return path.read_text("utf-8")


def _add_explicit_chat(tmp_path, line):
    cfg_path = tmp_path / "config.toml"
    text = _chars(cfg_path)
    assert "[limits]" in text
    text = text.replace("[limits]", f"{line}\n\n[limits]", 1)
    cfg_path.write_text(text, "utf-8")


def test_default_chat_prompt_is_editorial_assistant():
    assert CHAT_PROMPT == "chat"
    prompt = DEFAULT_PROMPTS["chat"]
    assert "Markdown" in prompt
    assert "<ngu_canh>" in prompt
    assert "tự nhận" in prompt
    assert "sửa" in prompt
    assert "file" in prompt
    assert "tác giả" in prompt


def test_scaffold_creates_chat_prompt(tmp_path):
    created = init_project(tmp_path)
    assert "prompts/chat.md" in created
    assert set(DEFAULT_PROMPTS) == {
        "write", "lookup", "check", "reader", "rewrite",
        "summarize", "state-update", "beats", "chat",
    }
    chat_path = tmp_path / "prompts" / "chat.md"
    assert chat_path.exists()
    assert _chars(chat_path) == DEFAULT_PROMPTS["chat"].rstrip() + "\n"


def test_prompt_names_single_source():
    assert CORE_PROMPT_NAMES == (
        "write", "lookup", "check", "reader", "rewrite",
        "summarize", "state-update", "beats",
    )
    assert SERVER_PROMPT_NAMES == (*CORE_PROMPT_NAMES, "chat")
    assert cli.PROMPT_NAMES == CORE_PROMPT_NAMES
    assert len(cli.PROMPT_NAMES) == 8
    assert len(SERVER_PROMPT_NAMES) == 9


def test_old_project_missing_chat_prompt_gets_default_without_overwrite(tmp_path):
    init_project(tmp_path)
    chat_path = tmp_path / "prompts" / "chat.md"
    chat_path.unlink()
    cfg = load_config(tmp_path)
    result = ensure_chat_prompt(cfg)
    assert result == chat_path
    assert chat_path.exists()
    assert _chars(chat_path) == DEFAULT_PROMPTS["chat"].rstrip() + "\n"
    assert load_prompt(tmp_path, "chat") == DEFAULT_PROMPTS["chat"].strip()

    chat_path.write_text("BẢN SỬA TAY CỦA TÁC GIẢ\n", "utf-8")
    ensure_chat_prompt(cfg)
    assert _chars(chat_path) == "BẢN SỬA TAY CỦA TÁC GIẢ\n"


def test_ensure_chat_prompt_creates_missing_prompts_dir(tmp_path):
    init_project(tmp_path)
    prompts_dir = tmp_path / "prompts"
    for child in prompts_dir.iterdir():
        child.unlink()
    prompts_dir.rmdir()
    cfg = load_config(tmp_path)
    result = ensure_chat_prompt(cfg)
    assert result == tmp_path / "prompts" / "chat.md"
    assert _chars(result) == DEFAULT_PROMPTS["chat"].rstrip() + "\n"


def test_config_old_missing_chat_falls_back_to_writer(tmp_path):
    init_project(tmp_path)
    cfg = load_config(tmp_path)
    writer = cfg.models["writer"]
    assert "chat" in cfg.models
    chat = cfg.models["chat"]
    assert chat is not writer
    assert chat.provider == writer.provider
    assert chat.name == writer.name
    assert chat.temperature == writer.temperature
    assert chat.top_p == writer.top_p
    assert chat.stream == writer.stream


def test_config_explicit_chat_is_honored(tmp_path):
    init_project(tmp_path)
    _add_explicit_chat(
        tmp_path,
        'chat = { provider = "openrouter", name = "custom/chat-model", '
        'temperature = 0.3, top_p = 0.8, stream = true }',
    )
    cfg = load_config(tmp_path)
    chat = cfg.models["chat"]
    assert chat.provider == "openrouter"
    assert chat.name == "custom/chat-model"
    assert chat.temperature == 0.3
    assert chat.top_p == 0.8
    assert chat.stream is True
    assert cfg.models["writer"].provider == "gemini"


def test_config_still_requires_writer(tmp_path):
    init_project(tmp_path)
    cfg_path = tmp_path / "config.toml"
    lines = [
        line for line in _chars(cfg_path).splitlines()
        if not line.lstrip().startswith("writer")
    ]
    cfg_path.write_text("\n".join(lines) + "\n", "utf-8")
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_cli_doctor_still_checks_eight_prompts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok")
    init_project(tmp_path)
    capsys.readouterr()

    # chat.md hiện có nhưng CLI doctor chỉ đếm 8 prompt lõi.
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "prompts: OK (8/8)" in out
    assert "(9/9)" not in out

    # Project cũ thiếu chat.md vẫn qua doctor CLI (8 prompt lõi đủ).
    (tmp_path / "prompts" / "chat.md").unlink()
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "prompts: OK (8/8)" in out


def _doctor_project(tmp_path, monkeypatch, *, gemini_key="test-gemini-key"):
    init_project(tmp_path)
    if gemini_key is None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("GEMINI_API_KEY", gemini_key)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    cfg = load_config(tmp_path)
    return cfg, Story(cfg.story_dir)


def test_story_doctor_old_project_missing_chat_then_ensured(tmp_path, monkeypatch):
    cfg, story = _doctor_project(tmp_path, monkeypatch)
    (tmp_path / "prompts" / "chat.md").unlink()
    probed = []

    def fake_probe(base_url):
        probed.append(base_url)
        return "ok"

    result = story_doctor(story, cfg, probe=fake_probe)
    assert set(result) == {"ok", "prompts", "models", "providers"}
    assert [p["name"] for p in result["prompts"]] == list(SERVER_PROMPT_NAMES)
    assert len(result["prompts"]) == 9
    by_name = {p["name"]: p["present"] for p in result["prompts"]}
    assert by_name["chat"] is False
    assert all(by_name[n] is True for n in CORE_PROMPT_NAMES)
    assert result["ok"] is False

    # Chỉ provider không có api_key_env (ollama) mới bị probe.
    assert probed == [cfg.providers["ollama"].base_url]

    ensure_chat_prompt(cfg)
    result2 = story_doctor(story, cfg, probe=fake_probe)
    assert all(p["present"] is True for p in result2["prompts"])
    assert len(result2["prompts"]) == 9
    assert result2["ok"] is True

    models = {m["role"]: m for m in result2["models"]}
    assert set(models) == set(cfg.models)
    assert models["writer"] == {
        "role": "writer",
        "provider": "gemini",
        "name": "gemini-2.5-flash",
        "api_key_env": "GEMINI_API_KEY",
        "key_present": True,
    }
    assert models["chat"] == {
        "role": "chat",
        "provider": "gemini",
        "name": "gemini-2.5-flash",
        "api_key_env": "GEMINI_API_KEY",
        "key_present": True,
    }
    assert models["check"] == {
        "role": "check",
        "provider": "ollama",
        "name": "qwen2.5:3b-instruct",
        "api_key_env": "",
        "key_present": True,
    }
    assert models["lookup"]["key_present"] is True

    providers = {p["name"]: p for p in result2["providers"]}
    assert set(providers) == set(cfg.providers)
    assert providers["gemini"] == {
        "name": "gemini",
        "base_url": cfg.providers["gemini"].base_url,
        "api_key_env": "GEMINI_API_KEY",
        "key_present": True,
        "status": "key_ok",
    }
    assert providers["openrouter"]["key_present"] is False
    assert providers["openrouter"]["status"] == "key_missing"
    assert providers["ollama"] == {
        "name": "ollama",
        "base_url": cfg.providers["ollama"].base_url,
        "api_key_env": "",
        "key_present": True,
        "status": "ok",
    }


def test_story_doctor_probe_failure_makes_not_ok(tmp_path, monkeypatch):
    cfg, story = _doctor_project(tmp_path, monkeypatch)
    result = story_doctor(
        story, cfg, probe=lambda base_url: "không kết nối được (refused)"
    )
    providers = {p["name"]: p for p in result["providers"]}
    assert providers["ollama"]["status"] == "không kết nối được (refused)"
    assert providers["gemini"]["status"] == "key_ok"
    assert result["ok"] is False


def test_story_doctor_writer_missing_key_makes_not_ok(tmp_path, monkeypatch):
    cfg, story = _doctor_project(tmp_path, monkeypatch, gemini_key=None)
    result = story_doctor(story, cfg, probe=lambda base_url: "ok")
    providers = {p["name"]: p for p in result["providers"]}
    assert providers["gemini"]["key_present"] is False
    assert providers["gemini"]["status"] == "key_missing"
    models = {m["role"]: m for m in result["models"]}
    assert models["writer"]["key_present"] is False
    assert models["chat"]["key_present"] is False
    assert models["check"]["key_present"] is True
    assert result["ok"] is False


def test_story_doctor_writer_missing_key_even_if_other_provider_ok(tmp_path, monkeypatch):
    cfg, story = _doctor_project(tmp_path, monkeypatch, gemini_key=None)
    # Writer chuyển sang ollama (không cần key) nhưng một provider có key khác thiếu
    # không được làm ok=False; chỉ writer provider thiếu key mới fail.
    cfg_path = tmp_path / "config.toml"
    text = _chars(cfg_path)
    text = text.replace(
        'writer = { provider = "gemini"',
        'writer = { provider = "ollama"',
        1,
    )
    cfg_path.write_text(text, "utf-8")
    cfg = load_config(tmp_path)
    result = story_doctor(story, cfg, probe=lambda base_url: "ok")
    providers = {p["name"]: p for p in result["providers"]}
    assert providers["gemini"]["status"] == "key_missing"
    # Writer dùng ollama, không có api_key_env, probe ok → ok True theo quy tắc brief.
    assert result["ok"] is True


def test_story_doctor_missing_writer_model_not_ok(tmp_path, monkeypatch):
    cfg, story = _doctor_project(tmp_path, monkeypatch)
    cfg.models.pop("writer")
    result = story_doctor(story, cfg, probe=lambda base_url: "ok")
    assert result["ok"] is False


def test_probe_ollama_success_and_failure(monkeypatch):
    calls = []

    class FakeResp:
        def __init__(self, status_code):
            self.status_code = status_code

    def fake_get(url, timeout=None):
        calls.append((url, timeout))
        return FakeResp(200)

    monkeypatch.setattr(doctor_mod.httpx, "get", fake_get)
    assert probe_ollama("http://localhost:11434/v1/") == "ok"
    assert calls == [("http://localhost:11434/v1/models", 3)]

    monkeypatch.setattr(
        doctor_mod.httpx, "get", lambda url, timeout=None: FakeResp(503)
    )
    status = probe_ollama("http://localhost:11434/v1")
    assert status.startswith("không kết nối được (")
    assert "503" in status

    def boom(url, timeout=None):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(doctor_mod.httpx, "get", boom)
    status = probe_ollama("http://localhost:11434/v1")
    assert status.startswith("không kết nối được (")
    assert "refused" in status
