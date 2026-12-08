"""Small Discord Rich Presence client over the local IPC socket.

Only the standard library is used: JSON payloads behind an 8-byte header
(little-endian opcode + payload length). Nothing here can fail a mirroring
session - if Discord is closed, the socket is missing or the id is empty, the
presence silently stays unavailable.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import socket
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
_HEADER = struct.Struct("<II")
_MAX_PAYLOAD = 64 * 1024
_DEFAULT_TIMEOUT = 2.0

SocketFactory = Callable[[str], socket.socket]


def encode_frame(opcode: int, payload: dict) -> bytes:
    """Serialize one Discord IPC frame."""
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if len(data) > _MAX_PAYLOAD:
        raise ValueError("Discord IPC payload is too large")
    return _HEADER.pack(opcode, len(data)) + data


def decode_header(header: bytes) -> tuple[int, int]:
    """Validate the 8-byte frame header; return ``(opcode, length)``."""
    if len(header) != _HEADER.size:
        raise ValueError("short Discord IPC header")
    opcode, length = _HEADER.unpack(header)
    if length > _MAX_PAYLOAD:
        raise ValueError("Discord IPC payload is too large")
    return opcode, length


def ipc_paths() -> list[str]:
    """Candidate IPC socket paths, nearest (and fastest) first."""
    if sys.platform == "win32":
        # The standard library has no named-pipe client; presence is skipped.
        return []
    dirs: list[str] = []
    for var in ("XDG_RUNTIME_DIR", "TMPDIR", "TEMP", "TMP"):
        value = os.environ.get(var)
        if value:
            dirs.append(value.rstrip("/"))
    dirs.append("/tmp")
    if sys.platform == "darwin":
        dirs.append(
            str(Path.home() / "Library/Containers/com.discordapp.Discord/Data/tmp")
        )
    paths: list[str] = []
    for directory in dict.fromkeys(dirs):
        paths.extend(f"{directory}/discord-ipc-{i}" for i in range(10))
    if sys.platform == "darwin":
        for match in sorted(glob.glob("/var/folders/*/*/T/discord-ipc-*")):
            if match not in paths:
                paths.append(match)
    return paths


def _unix_socket(path: str) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(path)
    except BaseException:
        sock.close()
        raise
    return sock


class DiscordPresence:
    """Best-effort publisher of the currently mirrored app to Discord."""

    def __init__(
        self,
        client_id: str,
        *,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self.client_id = (client_id or "").strip()
        self._timeout = timeout
        self._sock: socket.socket | None = None
        self._started = int(time.time())
        self._warned_unavailable = False

    @property
    def available(self) -> bool:
        return self._sock is not None

    def connect(
        self,
        *,
        socket_factory: SocketFactory | None = None,
        paths: list[str] | None = None,
    ) -> bool:
        """Handshake with a local Discord client; ``False`` when unavailable."""
        if not self.client_id or self._sock is not None:
            return False
        factory = socket_factory or _unix_socket
        candidates = ipc_paths() if paths is None else paths
        if socket_factory is None:
            # The socket only appears while Discord runs. Skipping absent
            # entries makes a closed client fail immediately instead of
            # waiting on a connect timeout for every candidate.
            candidates = [path for path in candidates if os.path.exists(path)]
        last_error: BaseException | None = None
        for path in candidates:
            sock: socket.socket | None = None
            try:
                sock = factory(path)
                sock.settimeout(self._timeout)
                self._send(sock, OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
                _opcode, reply = self._read(sock)
                if reply.get("evt") == "ERROR" or reply.get("code", 0):
                    raise OSError(f"handshake rejected: {reply}")
                self._sock = sock
                log.info("Discord Rich Presence connected")
                return True
            except (OSError, ValueError, TypeError, TimeoutError) as exc:
                last_error = exc
                log.debug("Discord IPC at %s unavailable: %s", path, exc)
                if sock is not None:
                    self._close_socket(sock)
        if not candidates:
            if sys.platform == "win32":
                # The standard library has no named-pipe client.
                log.debug("Discord Rich Presence is not supported on Windows")
            else:
                self._warn_unavailable("no Discord IPC socket found")
        elif last_error is not None:
            self._warn_unavailable(str(last_error))
        return False

    def _warn_unavailable(self, reason: str) -> None:
        """Warn once per session; presence retries must not spam the log."""
        if self._warned_unavailable:
            return
        self._warned_unavailable = True
        log.warning("Discord Rich Presence unavailable: %s", reason)

    def update(
        self, app_name: str, device_name: str, *, transport: str | None = None
    ) -> bool:
        """Publish what is on the phone; ``False`` if there is no live socket."""
        if self._sock is None or not app_name:
            return False
        subject = f"{app_name} trên {device_name}" if device_name else app_name
        state = "Đang mirror"
        if transport:
            state += " · " + ("USB" if transport == "usb" else "Wi-Fi")
        activity = {
            "details": subject,
            "state": state,
            "timestamps": {"start": self._started},
        }
        payload = {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": str(time.time_ns()),
        }
        try:
            assert self._sock is not None
            self._send(self._sock, OP_FRAME, payload)
            self._read(self._sock)  # drain the acknowledgement
        except (OSError, ValueError, TypeError, TimeoutError) as exc:
            log.debug("Discord presence update failed: %s", exc)
            self.close()
            return False
        return True

    def close(self) -> None:
        """Drop the connection; safe to call repeatedly."""
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                self._send(sock, OP_CLOSE, {"v": 1})
            except OSError:
                pass
            self._close_socket(sock)

    # -- framing -------------------------------------------------------------
    @staticmethod
    def _send(sock: socket.socket, opcode: int, payload: dict) -> None:
        sock.sendall(encode_frame(opcode, payload))

    @staticmethod
    def _recv_exact(sock: socket.socket, count: int) -> bytes:
        chunks: list[bytes] = []
        remaining = count
        while remaining:
            chunk = sock.recv(remaining)
            if not chunk:
                raise OSError("Discord IPC socket closed")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read(self, sock: socket.socket) -> tuple[int, dict]:
        opcode, length = decode_header(self._recv_exact(sock, _HEADER.size))
        data = self._recv_exact(sock, length)
        if not data:
            return opcode, {}
        result = json.loads(data.decode("utf-8"))
        if not isinstance(result, dict):
            raise TypeError("Discord IPC reply is not an object")
        return opcode, result

    @staticmethod
    def _close_socket(sock: socket.socket) -> None:
        try:
            sock.close()
        except OSError:
            pass


__all__ = [
    "DiscordPresence",
    "decode_header",
    "encode_frame",
    "ipc_paths",
]
