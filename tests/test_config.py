import pytest
from novelharness.config import load_config
from novelharness.story import Story
from novelharness.prompts import load_prompt
from novelharness.scaffold import init_project
from novelharness.errors import ConfigError

def test_init_is_idempotent_and_creates_layout(tmp_path):
    created = init_project(tmp_path)
    assert "config.toml" in created and "prompts/write.md" in created
    assert "story/state/threads.md" in created
    timeline = (tmp_path / "story/bible/timeline.md").read_text("utf-8")
    assert "<!-- harness:moc-thoi-gian -->" in timeline and "<!-- /harness -->" in timeline
    (tmp_path / "story/bible/premise.md").write_text("TÁC GIẢ SỬA", "utf-8")
    assert init_project(tmp_path) == []
    assert (tmp_path / "story/bible/premise.md").read_text("utf-8") == "TÁC GIẢ SỬA"

def test_load_config(project):
    cfg = load_config(project)
    assert cfg.story_dir == project / "story" and cfg.cache_dir == project / ".harness"
    assert cfg.language == "vi" and cfg.check_auto is True
    assert cfg.models["writer"].provider == "gemini" and cfg.models["writer"].name == "gemini-2.5-flash"
    assert cfg.models["embed"].name == "bge-m3"
    assert cfg.budget.lookup_max_files == 5 and cfg.limits.max_api_calls_per_command == 6
    assert cfg.provider_for(cfg.models["writer"]).api_key_env == "GEMINI_API_KEY"
    assert cfg.require_model("check").provider == "ollama"

def test_story_paths(project):
    s = Story(project / "story")
    assert s.beats(7).name == "ch-007.beats.md" and s.draft(7).name == "ch-007.draft.md"
    assert s.report(7).name == "ch-007.report.md"
    assert s.rel(s.chapter(7)) == "chapters/ch-007.md"
    assert s.resolve("bible/style.md") == project / "story/bible/style.md"

def test_config_errors(tmp_path, project):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "chua-co-config")  # chưa có config.toml
    text = (project / "config.toml").read_text("utf-8")
    (project / "config.toml").write_text(text.replace('provider = "gemini"', 'provider = "khongco"', 1), "utf-8")
    with pytest.raises(ConfigError):
        load_config(project)                      # provider lạ
    with pytest.raises(ConfigError):
        load_prompt(project, "khong-ton-tai")
