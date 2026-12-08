"""Foreground app detection: parsing, naming and background polling."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from mirror_screen.adb import foreground
from mirror_screen.adb.foreground import (
    ForegroundWatcher,
    adb_app_name,
    app_display_name,
    parse_foreground_package,
)
from mirror_screen.errors import AdbError


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            (
                "mResumedActivity: ActivityRecord{abc u0 "
                "com.android.chrome/com.android.chrome.Main t1 d0}"
            ),
            "com.android.chrome",
        ),
        (
            (
                "topResumedActivity=ActivityRecord{abc u0 "
                "com.spotify.music/.MainActivity}"
            ),
            "com.spotify.music",
        ),
        (
            (
                "mCurrentFocus=Window{abc u0 "
                "com.google.android.youtube/com.google.android.apps.youtube.app.WatchWhileActivity}"
            ),
            "com.google.android.youtube",
        ),
        ("mFocusedApp=ActivityRecord{abc u0 com.foo.bar/.Main}", "com.foo.bar"),
        ("mResumedActivity: null", None),
        ("random dumpsys noise", None),
        ("", None),
    ],
)
def test_parse_foreground_package(text, expected):
    assert parse_foreground_package(text) == expected


def test_prefers_the_resumed_app_over_a_focused_window():
    text = (
        "mCurrentFocus=Window{abc u0 com.android.systemui/...}\n"
        "mResumedActivity: ActivityRecord{abc u0 com.android.chrome/.Main}"
    )
    assert parse_foreground_package(text) == "com.android.chrome"


def test_display_names_and_fallback():
    assert app_display_name("com.android.chrome") == "Chrome"
    assert app_display_name("com.example.my_app") == "My App"
    assert app_display_name(None) == ""


def test_display_name_is_cached(monkeypatch):
    monkeypatch.setitem(foreground._NAME_CACHE, "com.cached.app", "Cached")
    assert app_display_name("com.cached.app") == "Cached"


class FakeAdb:
    def __init__(self, replies: dict, failures: set | None = None) -> None:
        self.replies = replies
        self.failures = failures or set()
        self.calls: list[tuple] = []

    def run(self, *args, check=True, timeout=None):
        self.calls.append(args)
        if args in self.failures:
            raise AdbError("device offline")
        return SimpleNamespace(stdout=self.replies.get(args, ""), stderr="")


def test_adb_app_name_reads_the_activity_dump():
    adb = FakeAdb(
        {
            (
                "shell",
                "dumpsys",
                "activity",
                "activities",
            ): "topResumedActivity=... com.spotify.music/.Main"
        }
    )
    assert adb_app_name(adb) == "Spotify"
    assert adb.calls == [("shell", "dumpsys", "activity", "activities")]


def test_adb_app_name_falls_back_to_the_window_dump():
    adb = FakeAdb(
        {
            ("shell", "dumpsys", "window", "windows"): (
                "mCurrentFocus=Window{abc u0 com.google.android.youtube/.Main}"
            )
        }
    )
    assert adb_app_name(adb) == "YouTube"
    assert len(adb.calls) == 2


def test_adb_app_name_ignores_adb_failures():
    adb = FakeAdb({}, failures={("shell", "dumpsys", "activity", "activities")})
    assert adb_app_name(adb) == ""


def test_display_name_skips_generic_region_suffix():
    assert app_display_name("com.ChillyRoom.DungeonShooter.vn") == "DungeonShooter"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_watcher_emits_only_on_change(qapp):
    names = ["Chrome", "Chrome", "", "Settings"]
    index = 0

    def provide() -> str:
        nonlocal index
        value = names[min(index, len(names) - 1)]
        index += 1
        return value

    watcher = ForegroundWatcher(provide, interval=0.02)
    seen: list[str] = []
    watcher.app_changed.connect(seen.append)
    watcher.start()
    deadline = time.monotonic() + 3.0
    while len(seen) < 3 and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    watcher.stop()
    qapp.processEvents()
    assert seen == ["Chrome", "", "Settings"]


def test_stop_nowait_does_not_wait_for_an_in_flight_poll():
    started = threading.Event()
    release = threading.Event()

    def slow() -> str:
        started.set()
        release.wait(2)
        return "Chrome"

    watcher = ForegroundWatcher(slow, interval=0.01)
    watcher.start()
    assert started.wait(1)
    begun = time.monotonic()
    watcher.stop_nowait()
    elapsed = time.monotonic() - begun
    release.set()
    watcher.stop()
    assert elapsed < 0.2, elapsed


def test_watcher_swallows_provider_errors():
    def broken():
        raise RuntimeError("adb gone")

    watcher = ForegroundWatcher(broken)
    assert watcher.poll_once() == ""
