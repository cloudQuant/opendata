"""Iter4 P0-10: .env updates reject injection and write atomically with 0600."""

from __future__ import annotations

import os
import stat

import pytest

from opendata.api.settings import _update_env_file


def test_updates_existing_and_appends_new_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FOO=old\nBAR=keep\n", encoding="utf-8")

    _update_env_file(env, {"FOO": "new", "BAZ": "added"})

    content = env.read_text(encoding="utf-8")
    assert "FOO=new\n" in content
    assert "BAR=keep\n" in content
    assert "BAZ=added\n" in content


def test_newline_injection_is_rejected(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FOO=old\n", encoding="utf-8")

    with pytest.raises(ValueError, match="illegal control"):
        _update_env_file(env, {"FOO": "value\nEVIL=injected"})
    # Original file untouched.
    assert env.read_text(encoding="utf-8") == "FOO=old\n"


def test_carriage_return_and_control_chars_rejected(tmp_path):
    env = tmp_path / ".env"
    with pytest.raises(ValueError):
        _update_env_file(env, {"FOO": "a\rb"})
    with pytest.raises(ValueError):
        _update_env_file(env, {"FOO": "a\x00b"})


def test_invalid_key_name_rejected(tmp_path):
    env = tmp_path / ".env"
    with pytest.raises(ValueError, match="invalid environment"):
        _update_env_file(env, {"1BAD": "x"})


def test_written_file_is_mode_0600(tmp_path):
    env = tmp_path / ".env"
    _update_env_file(env, {"SECRET": "value"})
    mode = stat.S_IMODE(os.stat(env).st_mode)
    assert mode == 0o600


def test_no_temp_file_left_behind(tmp_path):
    env = tmp_path / ".env"
    _update_env_file(env, {"A": "1"})
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".env.")]
    assert leftovers == []
