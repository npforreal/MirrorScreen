"""Name of the app currently on the phone screen, using stock ADB only.

No root and no companion app: ``dumpsys`` is read on a background thread, the
resumed/focused component is parsed defensively, and the mapping to a human
name is cached. Every failure is a "no app yet" result, never a session error.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from ..errors import AdbError
from .device import Adb

log = logging.getLogger(__name__)

#: A couple of seconds is enough for a person to notice an app change without
#: turning the phone into a polling workload.
_POLL_INTERVAL_SECONDS = 2.0
_CACHE_LIMIT = 128

# Resumed first (the app the user is in), then focus (dialogs, overlays).
_FOCUS_KEYS = (
    "topResumedActivity",
    "mResumedActivity",
    "ResumedActivity",
    "mCurrentFocus",
    "mFocusedApp",
    "mFocusedWindow",
)
_COMPONENT_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)/([\w.$]+)")
_PACKAGE_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\b")
_IGNORED = frozenset({"android"})
_GENERIC_SUFFIXES = frozenset(
    {"vn", "android", "global", "gp", "kr", "jp", "cn", "tw", "us", "eu"}
)

_APP_NAMES: dict[str, str] = {
    "com.android.chrome": "Chrome",
    "com.chrome.beta": "Chrome Beta",
    "org.mozilla.firefox": "Firefox",
    "com.google.android.youtube": "YouTube",
    "com.spotify.music": "Spotify",
    "com.netflix.mediaclient": "Netflix",
    "com.facebook.katana": "Facebook",
    "com.instagram.android": "Instagram",
    "com.whatsapp": "WhatsApp",
    "com.google.android.apps.maps": "Maps",
    "com.google.android.gm": "Gmail",
    "com.google.android.apps.photos": "Photos",
    "com.google.android.documentsui": "Files",
    "com.android.settings": "Settings",
    "com.android.launcher3": "Home",
    "com.google.android.googlequicksearchbox": "Google",
    "com.google.android.apps.messaging": "Messages",
    "com.android.systemui": "System UI",
    "com.discord": "Discord",
}

_NAME_CACHE: dict[str, str] = {}


def parse_foreground_package(text: str) -> str | None:
    """Extract the package from ``dumpsys activity/window`` output.

    OEMs move the component around and change the label slightly; the key is
    chosen first, then a ``package/component`` token (or a bare package) is
    looked for on that line. Unknown formats simply yield ``None``.
    """
    lines = (text or "").splitlines()
    for key in _FOCUS_KEYS:
        for line in lines:
            if key not in line:
                continue
            match = _COMPONENT_RE.search(line)
            if match is None:
                match = _PACKAGE_RE.search(line)
            if match is not None:
                package = match.group(1)
                if package not in _IGNORED:
                    return package
    return None


def app_display_name(package: str | None) -> str:
    """Short, stable label for a package, with a small bounded cache."""
    if not package:
        return ""
    cached = _NAME_CACHE.get(package)
    if cached is not None:
        return cached
    name = _APP_NAMES.get(package)
    if name is None:
        parts = package.split(".")
        segment = (
            parts[-2]
            if len(parts) >= 3 and parts[-1].lower() in _GENERIC_SUFFIXES
            else parts[-1]
        )
        cleaned = segment.replace("_", " ").strip()
        name = (cleaned.title() if cleaned.islower() else cleaned) or package
    if len(_NAME_CACHE) >= _CACHE_LIMIT:
        _NAME_CACHE.clear()
    _NAME_CACHE[package] = name
    return name


def adb_app_name(adb: Adb) -> str:
    """Display name of the foreground app, or ``""`` when it cannot be read."""
    commands = (
        ("shell", "dumpsys", "activity", "activities"),
        ("shell", "dumpsys", "window", "windows"),
    )
    for command in commands:
        try:
            result = adb.run(*command, check=False, timeout=2)
        except (AdbError, OSError) as exc:
            log.debug("foreground app query failed (%s): %s", command[-1], exc)
            continue
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        package = parse_foreground_package(output)
        if package:
            return app_display_name(package)
    return ""


class ForegroundWatcher(QObject):
    """Poll a name provider off the GUI thread and report changes.

    The provider is a plain callable (usually ``Adb``-backed) so tests and the
    session runner can supply it without a device. Signals are emitted from the
    watcher thread and queued by Qt onto the GUI thread.
    """

    app_changed = Signal(str)
    """Display name of the foreground app; empty when it is unknown."""

    def __init__(
        self,
        provider: Callable[[], str],
        *,
        interval: float = _POLL_INTERVAL_SECONDS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._provider = provider
        self._interval = max(0.05, interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last = ""

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("foreground watcher already started")
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="foreground-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        self._stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=3)

    def stop_nowait(self) -> None:
        """Request a stop without joining (safe to call on the GUI thread).

        The watcher is a daemon thread and checks the event between polls;
        deactivating the receiver bridge drops any signal already queued.
        """
        self._stop.set()
        self._thread = None

    def poll_once(self) -> str:
        """Read once; emit only when the name actually changed."""
        try:
            name = self._provider() or ""
        except Exception as exc:  # noqa: BLE001 - a bad poll must not end the session
            log.debug("foreground poll failed: %s", exc)
            name = ""
        if name == self._last:
            return name
        self._last = name
        if not self._stop.is_set():
            self.app_changed.emit(name)
        return name

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.poll_once()


__all__ = [
    "ForegroundWatcher",
    "adb_app_name",
    "app_display_name",
    "parse_foreground_package",
]
