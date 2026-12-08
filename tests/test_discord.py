"""Discord IPC framing and lifecycle (no real Discord needed)."""

from __future__ import annotations

import json
import logging
import struct
import sys
import time

import pytest

from mirror_screen.discord import (
    OP_CLOSE,
    OP_FRAME,
    OP_HANDSHAKE,
    DiscordPresence,
    decode_header,
    encode_frame,
    ipc_paths,
)


class FakeSocket:
    """In-memory stand-in with preloaded reply frames."""

    def __init__(self, replies: bytes = b"") -> None:
        self.sent: list[bytes] = []
        self.inbox = bytearray(replies)
        self.closed = False
        self.timeout: float | None = None

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, count: int) -> bytes:
        if not self.inbox:
            raise OSError("socket closed")
        chunk = bytes(self.inbox[:count])
        del self.inbox[:count]
        return chunk

    def close(self) -> None:
        self.closed = True


def _reply(opcode: int, payload: dict) -> bytes:
    return encode_frame(opcode, payload)


def _connect(presence: DiscordPresence, sock: FakeSocket) -> bool:
    return presence.connect(socket_factory=lambda _path: sock, paths=["fake-ipc"])


def test_frame_round_trip():
    frame = encode_frame(OP_HANDSHAKE, {"v": 1, "client_id": "abc123"})
    opcode, length = decode_header(frame[:8])
    assert (opcode, length) == (OP_HANDSHAKE, len(frame) - 8)
    assert json.loads(frame[8:]) == {"v": 1, "client_id": "abc123"}


def test_header_rejects_bad_sizes():
    with pytest.raises(ValueError):
        decode_header(b"short")
    with pytest.raises(ValueError):
        decode_header(struct.pack("<II", OP_FRAME, 999_999))


def test_connect_handshakes_and_becomes_available():
    sock = FakeSocket(_reply(OP_HANDSHAKE, {"v": 1}))
    presence = DiscordPresence("client123")
    assert _connect(presence, sock)
    assert presence.available
    assert sock.timeout is not None
    opcode, _ = decode_header(sock.sent[0][:8])
    assert opcode == OP_HANDSHAKE
    assert json.loads(sock.sent[0][8:])["client_id"] == "client123"


def test_missing_client_id_never_touches_a_socket():
    paths: list[str] = []
    presence = DiscordPresence("")
    assert (
        presence.connect(
            socket_factory=lambda path: paths.append(path) or FakeSocket(), paths=["x"]
        )
        is False
    )
    assert paths == []
    assert not presence.available


def test_absent_or_rejected_discord_is_silent():
    def missing(_path):
        raise FileNotFoundError("no discord")

    assert (
        DiscordPresence("abc123").connect(socket_factory=missing, paths=["x"]) is False
    )

    rejected = FakeSocket(_reply(OP_HANDSHAKE, {"evt": "ERROR", "code": 4000}))
    presence = DiscordPresence("abc123")
    assert _connect(presence, rejected) is False
    assert not presence.available
    assert rejected.closed


def test_update_publishes_the_app_and_device():
    sock = FakeSocket(
        _reply(OP_HANDSHAKE, {"v": 1}) + _reply(OP_FRAME, {"cmd": "SET_ACTIVITY"})
    )
    presence = DiscordPresence("client123")
    assert _connect(presence, sock)
    assert presence.update("Chrome", "SM-A176B", transport="usb")

    opcode, _ = decode_header(sock.sent[1][:8])
    assert opcode == OP_FRAME
    payload = json.loads(sock.sent[1][8:])
    assert payload["cmd"] == "SET_ACTIVITY"
    activity = payload["args"]["activity"]
    assert activity["details"] == "Chrome trên SM-A176B"
    assert "USB" in activity["state"]
    assert "start" in activity["timestamps"]


def test_update_without_a_socket_or_app_is_a_noop():
    presence = DiscordPresence("abc123")
    assert presence.update("Chrome", "Phone") is False
    sock = FakeSocket(_reply(OP_HANDSHAKE, {"v": 1}))
    assert _connect(presence, sock)
    assert presence.update("", "Phone") is False
    assert len(sock.sent) == 1  # handshake only


def test_broken_update_closes_the_socket():
    sock = FakeSocket(_reply(OP_HANDSHAKE, {"v": 1}))  # no acknowledgement
    presence = DiscordPresence("abc123")
    assert _connect(presence, sock)
    assert presence.update("Chrome", "Phone") is False
    assert not presence.available
    assert sock.closed
    assert decode_header(sock.sent[-1][:8])[0] == OP_CLOSE


def test_malformed_reply_is_treated_as_unavailable():
    sock = FakeSocket(encode_frame(OP_HANDSHAKE, [1, 2, 3]))
    presence = DiscordPresence("abc123")
    assert _connect(presence, sock) is False
    assert not presence.available
    assert sock.closed


def test_malformed_acknowledgement_closes_the_socket():
    sock = FakeSocket(
        _reply(OP_HANDSHAKE, {"v": 1}) + encode_frame(OP_FRAME, [1, 2, 3])
    )
    presence = DiscordPresence("abc123")
    assert _connect(presence, sock)
    assert presence.update("Chrome", "Phone") is False
    assert not presence.available


def test_close_is_idempotent():
    sock = FakeSocket(_reply(OP_HANDSHAKE, {"v": 1}))
    presence = DiscordPresence("abc123")
    assert _connect(presence, sock)
    presence.close()
    presence.close()
    assert sock.closed
    assert not presence.available


def test_ipc_paths_includes_tmpdir(monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("TMPDIR", "/var/folders/demo/T/")
    paths = ipc_paths()
    if sys.platform == "win32":
        assert paths == []
    else:
        assert "/var/folders/demo/T/discord-ipc-0" in paths
        assert "/tmp/discord-ipc-0" in paths


def test_ipc_paths_falls_back_to_var_folders_when_tmpdir_missing(monkeypatch):
    if sys.platform != "darwin":
        return
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.setattr(
        "mirror_screen.discord.glob.glob",
        lambda _pattern: ["/var/folders/aa/bb/T/discord-ipc-0"],
    )
    paths = ipc_paths()
    assert "/var/folders/aa/bb/T/discord-ipc-0" in paths


def test_absent_discord_fails_fast_and_warns_once(tmp_path, caplog):
    presence = DiscordPresence("abc123")
    with caplog.at_level(logging.WARNING, logger="mirror_screen.discord"):
        started = time.monotonic()
        assert presence.connect(paths=[str(tmp_path / "discord-ipc-0")]) is False
        elapsed = time.monotonic() - started
        assert presence.connect(paths=[str(tmp_path / "discord-ipc-1")]) is False

    assert elapsed < 0.5
    warnings = [
        record
        for record in caplog.records
        if record.name == "mirror_screen.discord" and record.levelno >= logging.WARNING
    ]
    assert len(warnings) == 1


def test_existing_socket_is_used_without_the_absence_filter(tmp_path):
    sock = FakeSocket(_reply(OP_HANDSHAKE, {"v": 1}))
    presence = DiscordPresence("abc123")
    assert presence.connect(socket_factory=lambda _path: sock, paths=["missing"])
    assert presence.available
