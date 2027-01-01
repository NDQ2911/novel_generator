from novelharness.config import load_config
from novelharness.runs import mask_secrets
from novelharness.scaffold import init_project


def test_ordinary_text_unchanged():
    text = "Lâm Thanh mở lá thư trong ngăn kéo. Trời vẫn mưa."
    assert mask_secrets(text) == text
    assert mask_secrets(text, env={}) == text


def test_env_values_with_secret_suffix_are_masked():
    env = {
        "MY_API_KEY": "alpha-secret",
        "SOME_TOKEN": "beta-secret",
        "OTHER_VAR": "gamma-secret",
    }
    text = "a=alpha-secret b=alpha-secret c=beta-secret d=gamma-secret"
    assert mask_secrets(text, env=env) == "a=*** b=*** c=*** d=gamma-secret"


def test_short_env_values_are_not_masked():
    env = {"SHORT_API_KEY": "abcde", "SHORT_TOKEN": "12345"}
    text = "abcde 12345"
    assert mask_secrets(text, env=env) == text


def test_default_env_uses_os_environ(monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_API_KEY", "from-os-env-secret")
    monkeypatch.setenv("NOVEL_TEST_TOKEN", "token-from-os-secret")
    text = "x from-os-env-secret y token-from-os-secret"
    assert mask_secrets(text) == "x *** y ***"


def test_cfg_provider_api_key_env_is_masked(tmp_path):
    init_project(tmp_path)
    cfg_path = tmp_path / "config.toml"
    text = cfg_path.read_text("utf-8")
    text = text.replace(
        'api_key_env = "OPENROUTER_API_KEY"',
        'api_key_env = "MY_CUSTOM_SECRET"',
        1,
    )
    cfg_path.write_text(text, "utf-8")
    cfg = load_config(tmp_path)
    env = {"MY_CUSTOM_SECRET": "opaque-value-987"}
    assert mask_secrets("key=opaque-value-987!", cfg, env=env) == "key=***!"


def test_cfg_provider_api_key_env_missing_from_env_is_safe(tmp_path):
    init_project(tmp_path)
    cfg = load_config(tmp_path)
    assert mask_secrets("không có gì", cfg, env={}) == "không có gì"


def test_longer_env_values_replaced_before_shorter_overlap():
    env = {"LONG_API_KEY": "longsecretvalue", "SHORT_API_KEY": "longsecret"}
    assert mask_secrets("longsecretvalue", env=env) == "***"


def test_sk_and_aiza_patterns_are_masked():
    text = (
        "sk-abcdefgh12345 AIzaSyA1234567890abcdefghij "
        "sk-abc AIza123"
    )
    masked = mask_secrets(text, env={})
    assert "sk-abcdefgh12345" not in masked
    assert "AIzaSyA1234567890abcdefghij" not in masked
    assert masked == "*** *** sk-abc AIza123"


def test_bearer_pattern_preserves_prefix_case_insensitively():
    text = "Bearer abcdefgh1234 | bearer abc.def-ghi_j | BEARER 12345678 | Bearer short"
    masked = mask_secrets(text, env={})
    assert masked == "Bearer *** | bearer *** | BEARER *** | Bearer short"


def test_multiple_occurrences_and_mixed_secrets():
    env = {"OPENROUTER_API_KEY": "or-secret-123456"}
    text = (
        "sk-1234567890abc lại sk-1234567890abc; "
        "Bearer or-secret-123456 và or-secret-123456"
    )
    assert mask_secrets(text, env=env) == "*** lại ***; Bearer *** và ***"
