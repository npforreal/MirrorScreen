"""App presence: window title, setup-window badge and config round-trip."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from mirror_screen import cli
from mirror_screen.app import _PresenceBridge
from mirror_screen.config import DEFAULT_DISCORD_CLIENT_ID, SessionConfig
from mirror_screen.settings import SavedSettings, load_settings, save_settings
from mirror_screen.ui.main_window import MainWindow
from mirror_screen.ui.stream_palette import PaletteMetrics
from mirror_screen.ui.window import MirrorWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_window_title_includes_app_then_device_and_fps(qapp):
    win = MirrorWindow(
        QWidget(),
        SessionConfig(),
        device_name="connecting",
        commands=None,
        metrics_provider=lambda: PaletteMetrics(fps=58.2, transport="usb"),
    )
    win.set_device_name("SM-A176B")
    win._update_status()
    assert win.windowTitle() == "Mirror Screen — SM-A176B · 58 fps"

    win.set_app_name("Chrome")
    win._update_status()
    assert win.windowTitle() == "Mirror Screen — Chrome · SM-A176B · 58 fps"

    win.set_app_name("")
    win._update_status()
    assert win.windowTitle() == "Mirror Screen — SM-A176B · 58 fps"


def test_setup_window_badge_shows_and_restores(qapp):
    window = MainWindow()
    assert window.live_badge.isHidden()
    window.set_state("streaming", "Đang mirror")
    window.set_streaming_app("Chrome", "SM-A176B")
    assert window.live_badge.text() == "Chrome · SM-A176B"
    assert not window.live_badge.isHidden()

    window.set_state("idle", "Đã dừng mirror.")
    assert window.live_badge.isHidden()
    assert window.live_badge.text() == ""
    window.close()


def test_presence_bridge_marshals_state_onto_the_gui_thread(qapp):
    class Runner:
        device_name = "SM-A176B"
        transport = "usb"

    class Publisher:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, str | None]] = []

        def publish(self, app: str, device: str, transport: str | None) -> None:
            self.calls.append((app, device, transport))

    window = MirrorWindow(
        QWidget(), SessionConfig(), device_name="connecting", commands=None
    )
    control = MainWindow()
    publisher = Publisher()
    bridge = _PresenceBridge(qapp, control, window, Runner(), publisher, qapp)
    try:
        assert bridge.thread() == qapp.thread()
        bridge.device_ready("SM-A176B")
        assert window.windowTitle() == "Mirror Screen — SM-A176B"
        bridge.app_changed("Chrome")
        assert window.windowTitle() == "Mirror Screen — Chrome · SM-A176B"
        assert control.live_badge.text() == "Chrome · SM-A176B"
        assert qapp.applicationDisplayName() == "Mirror Screen — Chrome"
        assert publisher.calls == [
            ("", "SM-A176B", "usb"),
            ("Chrome", "SM-A176B", "usb"),
        ]

        bridge.deactivate()
        bridge.app_changed("Stale")
        assert qapp.applicationDisplayName() == "Mirror Screen — Chrome"
        assert len(publisher.calls) == 2
    finally:
        qapp.setApplicationDisplayName("Mirror Screen")
        window.close()
        control.close()


def test_cli_presence_flags_round_trip():
    parser = cli.build_parser()
    args = parser.parse_args(["run", "--discord-client-id", "abc123"])
    config = cli._config_from_args(args)
    assert config.discord_presence is True
    assert config.discord_client_id == "abc123"

    args = parser.parse_args(
        ["run", "--no-discord-presence", "--discord-client-id", "xyz789"]
    )
    config = cli._config_from_args(args)
    assert config.discord_presence is False
    assert config.discord_client_id == "xyz789"


def test_setup_window_presence_settings_round_trip(qapp):
    incoming = SessionConfig(discord_presence=False, discord_client_id="abc123")
    window = MainWindow(incoming)
    built = window.build_config()
    assert built.discord_presence is False
    assert built.discord_client_id == "abc123"

    window.discord_presence.setChecked(True)
    window.discord_client_id.setText("xyz789")
    built = window.build_config()
    assert built.discord_presence is True
    assert built.discord_client_id == "xyz789"
    window.close()


def test_empty_client_id_is_valid_and_disables_publishing():
    config = SessionConfig(discord_client_id="")
    config.validate()
    assert config.discord_presence is True
    assert config.discord_client_id == ""


def test_cli_uses_the_shipped_client_id_by_default():
    config = cli._config_from_args(cli.build_parser().parse_args(["run"]))
    assert config.discord_presence is True
    assert config.discord_client_id == DEFAULT_DISCORD_CLIENT_ID


def test_cli_explicit_empty_client_id_disables_publishing():
    config = cli._config_from_args(
        cli.build_parser().parse_args(["run", "--discord-client-id", ""])
    )
    assert config.discord_client_id == ""


def test_cli_applies_saved_presence_only_without_flags(tmp_path):
    save_settings(tmp_path, discord_presence=False, discord_client_id="saved1")
    parser = cli.build_parser()

    args = parser.parse_args(["run"])
    args.cache_dir = tmp_path
    config = cli._config_from_args(args)
    cli._apply_saved_presence(config, args)
    assert config.discord_presence is False
    assert config.discord_client_id == "saved1"

    args = parser.parse_args(["run", "--discord-client-id", "cli1"])
    args.cache_dir = tmp_path
    config = cli._config_from_args(args)
    cli._apply_saved_presence(config, args)
    assert config.discord_client_id == "cli1"


def test_start_persists_presence_choices(qapp, tmp_path):
    window = MainWindow(SessionConfig(cache_dir=tmp_path))
    try:
        window.discord_presence.setChecked(False)
        window.discord_client_id.setText("cli1")
        window._on_action_clicked()
        assert load_settings(tmp_path) == SavedSettings(False, "cli1")
    finally:
        window.close()
