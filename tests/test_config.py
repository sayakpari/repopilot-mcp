from pathlib import Path

import pytest

from repopilot.config import (
    ConfigError,
    check_startup_mode,
    load_settings,
    read_dotenv,
)


def test_defaults_are_safe():
    s = load_settings({})
    assert s.transport == "stdio"
    assert s.public_demo is False
    assert s.allowed_repos == ()
    assert s.github_token is None
    assert s.host == "127.0.0.1"
    assert s.cache_ttl_seconds == 0


def test_allowed_repos_are_parsed_and_normalised():
    s = load_settings({"REPOPILOT_ALLOWED_REPOS": " Octo/Hello , octo/hello,octo/other "})
    assert s.allowed_repos == ("octo/hello", "octo/other")


@pytest.mark.parametrize("bad", ["octo", "octo/hello/extra", "../etc", "octo/re po", "-bad/x"])
def test_invalid_repo_names_are_rejected(bad):
    with pytest.raises(ConfigError):
        load_settings({"REPOPILOT_ALLOWED_REPOS": bad})


def test_token_is_never_in_repr_or_errors():
    secret = "ghp_" + "a" * 36
    s = load_settings({"GITHUB_TOKEN": secret})
    assert secret not in repr(s)
    assert secret not in str(s.model_dump())
    assert s.github_token is not None and s.github_token.get_secret_value() == secret
    with pytest.raises(ConfigError) as info:
        load_settings({"GITHUB_TOKEN": secret, "LOG_LEVEL": "LOUD"})
    assert secret not in str(info.value)


def test_bad_transport_and_bool():
    with pytest.raises(ConfigError):
        load_settings({"REPOPILOT_TRANSPORT": "sse"})
    with pytest.raises(ConfigError):
        load_settings({"REPOPILOT_PUBLIC_DEMO": "maybe"})


def test_http_requires_public_demo():
    with pytest.raises(ConfigError, match="REPOPILOT_PUBLIC_DEMO=true"):
        check_startup_mode(load_settings({"REPOPILOT_TRANSPORT": "http"}))
    demo = load_settings({"REPOPILOT_TRANSPORT": "http", "REPOPILOT_PUBLIC_DEMO": "true"})
    check_startup_mode(demo)
    assert demo.host == "0.0.0.0"
    assert demo.cache_ttl_seconds > 0


def test_read_dotenv(tmp_path: Path):
    f = tmp_path / ".env"
    f.write_text("# comment\nA=1\nexport B='two'\nC=\"three\"\nbadline\n", encoding="utf-8")
    assert read_dotenv(f) == {"A": "1", "B": "two", "C": "three"}
    assert read_dotenv(tmp_path / "missing") == {}


def test_env_file_variable_points_to_dotenv(tmp_path: Path, monkeypatch):
    f = tmp_path / "custom.env"
    f.write_text("REPOPILOT_ALLOWED_REPOS=x/y\n", encoding="utf-8")
    monkeypatch.setenv("REPOPILOT_ENV_FILE", str(f))
    monkeypatch.delenv("REPOPILOT_ALLOWED_REPOS", raising=False)
    monkeypatch.chdir(tmp_path)
    assert load_settings().allowed_repos == ("x/y",)


def test_real_environment_beats_dotenv(tmp_path: Path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("LOG_LEVEL=DEBUG\nREPOPILOT_ALLOWED_REPOS=a/b\n", encoding="utf-8")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.delenv("REPOPILOT_ALLOWED_REPOS", raising=False)
    s = load_settings(dotenv_path=f)
    assert s.log_level == "WARNING"
    assert s.allowed_repos == ("a/b",)


def test_dotenv_with_utf8_bom(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"\xef\xbb\xbfGITHUB_TOKEN=abc123\nREPOPILOT_ALLOWED_REPOS=a/b\n")
    values = read_dotenv(env_file)
    assert values["GITHUB_TOKEN"] == "abc123"
    assert values["REPOPILOT_ALLOWED_REPOS"] == "a/b"


def test_dotenv_utf16_from_powershell(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_bytes("GITHUB_TOKEN=abc123\r\nLOG_LEVEL=DEBUG\r\n".encode("utf-16"))
    values = read_dotenv(env_file)
    assert values == {"GITHUB_TOKEN": "abc123", "LOG_LEVEL": "DEBUG"}
