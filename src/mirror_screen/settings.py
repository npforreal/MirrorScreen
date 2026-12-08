"""Small local preferences store for the setup window.

Only non-secret presentation choices live here: the Discord Rich Presence
switch and application id. The file sits in the per-user cache directory, so a
source checkout never carries a person's choices. A missing, unreadable or
corrupt file is ignored; saving failures only log at debug level because
presence is best effort.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import SessionConfig

log = logging.getLogger(__name__)

SETTINGS_FILENAME = "settings.json"
_MAX_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class SavedSettings:
    """Presence choices persisted from the setup window."""

    discord_presence: bool
    discord_client_id: str


def settings_path(cache_dir: Path | str) -> Path:
    """Return the settings file inside ``cache_dir``."""
    return Path(cache_dir) / SETTINGS_FILENAME


def load_settings(cache_dir: Path | str) -> SavedSettings | None:
    """Read saved choices, or ``None`` when there is nothing usable."""
    path = settings_path(cache_dir)
    try:
        if path.stat().st_size > _MAX_BYTES:
            log.debug("ignoring oversized settings file: %s", path)
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    presence = data.get("discord_presence")
    client_id = data.get("discord_client_id")
    if not isinstance(presence, bool) or not isinstance(client_id, str):
        return None
    client_id = client_id.strip()
    if client_id and not client_id.isalnum():
        log.debug("ignoring settings with an invalid Discord client id")
        return None
    return SavedSettings(presence, client_id)


def save_settings(
    cache_dir: Path | str,
    *,
    discord_presence: bool,
    discord_client_id: str,
) -> bool:
    """Persist the presence choices atomically; ``False`` when unwritable."""
    path = settings_path(cache_dir)
    payload = {
        "discord_presence": bool(discord_presence),
        "discord_client_id": (discord_client_id or "").strip(),
    }
    temp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(
            prefix=f".{SETTINGS_FILENAME}.", suffix=".tmp", dir=path.parent
        )
        temp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.chmod(temp, 0o600)
        os.replace(temp, path)
        return True
    except OSError as exc:
        log.debug("could not save settings to %s: %s", path, exc)
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def apply_saved_settings(
    config: SessionConfig,
    *,
    cache_dir: Path | str,
    explicit_presence: bool,
    explicit_client_id: bool,
) -> None:
    """Merge saved choices into ``config`` where no CLI flag was given."""
    saved = load_settings(cache_dir)
    if saved is None:
        return
    if not explicit_presence:
        config.discord_presence = saved.discord_presence
    if not explicit_client_id:
        config.discord_client_id = saved.discord_client_id


__all__ = [
    "SETTINGS_FILENAME",
    "SavedSettings",
    "apply_saved_settings",
    "load_settings",
    "save_settings",
    "settings_path",
]
