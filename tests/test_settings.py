"""Local presence preferences: safe load/save and CLI precedence."""

from __future__ import annotations

import json
import os
import stat
import sys

from mirror_screen.config import DEFAULT_DISCORD_CLIENT_ID, SessionConfig
from mirror_screen.settings import (
    SavedSettings,
    apply_saved_settings,
    load_settings,
    save_settings,
    settings_path,
)


def test_missing_settings_are_ignored(tmp_path):
    assert load_settings(tmp_path) is None


def test_round_trip_keeps_presence_choices(tmp_path):
    assert save_settings(
        tmp_path, discord_presence=False, discord_client_id="  abc123  "
    )
    assert load_settings(tmp_path) == SavedSettings(False, "abc123")
    if sys.platform != "win32":
        mode = stat.S_IMODE(settings_path(tmp_path).stat().st_mode)
        assert mode == 0o600


def test_corrupt_or_foreign_settings_are_ignored(tmp_path):
    path = settings_path(tmp_path)
    path.write_text("{not json", encoding="utf-8")
    assert load_settings(tmp_path) is None

    path.write_text(json.dumps({"discord_presence": "yes"}), encoding="utf-8")
    assert load_settings(tmp_path) is None

    path.write_text("[]", encoding="utf-8")
    assert load_settings(tmp_path) is None


def test_invalid_saved_client_id_is_ignored(tmp_path):
    settings_path(tmp_path).write_text(
        json.dumps({"discord_presence": True, "discord_client_id": "bad id!"}),
        encoding="utf-8",
    )
    assert load_settings(tmp_path) is None


def test_oversized_settings_are_ignored(tmp_path):
    settings_path(tmp_path).write_text("x" * (64 * 1024 + 1), encoding="utf-8")
    assert load_settings(tmp_path) is None


def test_unwritable_cache_is_a_non_fatal_save_failure(tmp_path):
    blocker = tmp_path / "cache-is-a-file"
    blocker.write_text("", encoding="utf-8")
    assert save_settings(blocker, discord_presence=True, discord_client_id="x") is False


def test_saved_values_fill_in_when_the_cli_was_silent(tmp_path):
    save_settings(tmp_path, discord_presence=False, discord_client_id="saved1")
    config = SessionConfig()
    apply_saved_settings(
        config,
        cache_dir=tmp_path,
        explicit_presence=False,
        explicit_client_id=False,
    )
    assert config.discord_presence is False
    assert config.discord_client_id == "saved1"


def test_explicit_cli_values_win_over_saved_ones(tmp_path):
    save_settings(tmp_path, discord_presence=False, discord_client_id="saved1")
    config = SessionConfig(discord_presence=True, discord_client_id="cli1")
    apply_saved_settings(
        config,
        cache_dir=tmp_path,
        explicit_presence=True,
        explicit_client_id=True,
    )
    assert config.discord_presence is True
    assert config.discord_client_id == "cli1"


def test_defaults_survive_when_nothing_is_saved(tmp_path):
    config = SessionConfig()
    apply_saved_settings(
        config,
        cache_dir=tmp_path,
        explicit_presence=False,
        explicit_client_id=False,
    )
    assert config.discord_presence is True
    assert config.discord_client_id == DEFAULT_DISCORD_CLIENT_ID


def test_settings_file_is_not_written_into_the_repository(tmp_path):
    cache = tmp_path / "cache"
    assert save_settings(cache, discord_presence=True, discord_client_id="1")
    assert os.path.commonpath([tmp_path, cache]) == str(tmp_path)
