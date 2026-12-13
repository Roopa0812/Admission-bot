"""Phase 11.1: outside dev mode the app refuses placeholder and short SECRET_KEY values."""

import pytest

import app.main as main
from app.core.config import MIN_SECRET_KEY_LENGTH, Settings, secret_key_problem

GOOD = "q7Vn3-Tz9LmXe2_RbYh8KdWp4SaJc6UfGo1NiAx0MtE"  # 43 random-looking characters


@pytest.mark.parametrize(
    "key",
    [
        "change-me",  # the built-in default
        "change-me-to-a-long-random-string",  # the text from .env.example (33 characters)
        "CHANGE-ME-to-a-long-random-string",  # any capitalisation
        "my-very-long-secret-but-change-me-later-please",  # placeholder inside a long text
        "changeme" + "x" * 30,
        "change_me" + "x" * 30,
        "",
        "short",
        "x" * (MIN_SECRET_KEY_LENGTH - 1),
        " " * 40 + "abc",  # padding does not count as length
    ],
)
def test_bad_keys_are_rejected(key):
    assert secret_key_problem(key) is not None


@pytest.mark.parametrize("key", [GOOD, "x" * MIN_SECRET_KEY_LENGTH, "a1" * 40])
def test_acceptable_keys(key):
    assert secret_key_problem(key) is None


def test_the_boundary_is_32_characters():
    assert secret_key_problem("k" * 31) is not None
    assert secret_key_problem("k" * 32) is None


def test_env_example_placeholder_cannot_start_in_prod():
    # the exact line from .env.example
    placeholder = "change-me-to-a-long-random-string"
    with pytest.raises(RuntimeError, match="placeholder"):
        main.check_secret_key(Settings(app_env="prod", secret_key=placeholder))


def test_short_key_cannot_start_in_prod_and_message_helps():
    with pytest.raises(RuntimeError) as e:
        main.check_secret_key(Settings(app_env="prod", secret_key="abc123"))
    msg = str(e.value)
    assert "too short (6 characters" in msg and "token_urlsafe" in msg and "DEPLOY.md" in msg


def test_error_message_never_contains_the_key():
    secret = "change-me-super-private-text"
    with pytest.raises(RuntimeError) as e:
        main.check_secret_key(Settings(app_env="prod", secret_key=secret))
    assert secret not in str(e.value)


@pytest.mark.parametrize("env", ["prod", "production", "staging"])
def test_every_non_dev_mode_is_checked(env):
    with pytest.raises(RuntimeError):
        main.check_secret_key(Settings(app_env=env, secret_key="change-me"))


def test_dev_mode_keeps_working_with_the_placeholder():
    main.check_secret_key(Settings(app_env="dev", secret_key="change-me"))


def test_prod_with_a_good_key_is_fine():
    main.check_secret_key(Settings(app_env="prod", secret_key=GOOD))


def test_create_app_refuses_to_start(monkeypatch):
    bad = Settings(app_env="prod", secret_key="change-me-to-a-long-random-string")
    monkeypatch.setattr(main, "get_settings", lambda: bad)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        main.create_app()
    good = Settings(app_env="prod", secret_key=GOOD, purge_interval_minutes=0)
    monkeypatch.setattr(main, "get_settings", lambda: good)
    assert main.create_app() is not None
