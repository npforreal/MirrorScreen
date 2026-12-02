"""Find Android devices on the local network.

Two sources are merged: adb's own mDNS browser, and a TCP probe of the
``adb tcpip`` port across the /24 of this computer's private LAN addresses.
Nothing here runs ``adb connect``: an open port is only a candidate.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Literal

from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface

from ..errors import MirrorScreenError

log = logging.getLogger(__name__)

Kind = Literal["connect", "pairing"]

_SERVICE_KINDS: dict[str, Kind] = {
    "_adb._tcp": "connect",
    "_adb-tls-connect._tcp": "connect",
    "_adb-tls-pairing._tcp": "pairing",
}
_PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_SCAN_WORKERS = 64
_MAX_NETWORKS = 2
#: VPN and virtual-machine adapters that do not report point-to-point.
_VIRTUAL_PREFIXES = (
    "utun",
    "tun",
    "tap",
    "ppp",
    "wg",
    "docker",
    "veth",
    "br-",
    "vmnet",
    "vboxnet",
)
_SCAN_TIMEOUT = 0.4


@dataclass(frozen=True, slots=True)
class Found:
    """One endpoint seen on the network."""

    endpoint: str
    kind: Kind
    source: Literal["mdns", "scan"]
    name: str = ""


@dataclass(slots=True)
class Discovery:
    """Merged result, with what was scanned and what went wrong."""

    found: list[Found] = field(default_factory=list)
    subnet: str | None = None
    errors: list[str] = field(default_factory=list)


def parse_mdns_services(text: str) -> list[Found]:
    """Parse ``adb mdns services`` output, skipping malformed lines."""
    results: list[Found] = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        name, service, endpoint = parts
        kind = _SERVICE_KINDS.get(service.rstrip("."))
        if kind is None or not is_endpoint(endpoint):
            continue
        results.append(Found(endpoint, kind, "mdns", name))
    return results


def is_endpoint(text: str) -> bool:
    """True for ``IPv4:port`` with a valid port."""
    host, sep, port = text.rpartition(":")
    if not sep or not port.isdigit() or not 1 <= int(port) <= 65535:
        return False
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Interface:
    """The parts of a network interface that decide whether to scan it."""

    name: str
    address: str
    up: bool = True
    loopback: bool = False
    point_to_point: bool = False


def system_interfaces() -> list[Interface]:
    """Every IPv4 address on this computer, as Qt reports it."""
    flag = QNetworkInterface.InterfaceFlag
    result: list[Interface] = []
    for item in QNetworkInterface.allInterfaces():
        flags = item.flags()
        for entry in item.addressEntries():
            ip = entry.ip()
            if ip.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                continue
            result.append(
                Interface(
                    name=item.name(),
                    address=ip.toString(),
                    up=bool(flags & flag.IsUp) and bool(flags & flag.IsRunning),
                    loopback=bool(flags & flag.IsLoopBack),
                    point_to_point=bool(flags & flag.IsPointToPoint),
                )
            )
    return result


def lan_addresses(interfaces: list[Interface]) -> list[str]:
    """One private address per /24 worth scanning, at most ``_MAX_NETWORKS``.

    Loopback, VPN, virtual and link-local interfaces are left out.
    """
    chosen: dict[ipaddress.IPv4Network, str] = {}
    for item in interfaces:
        if not item.up or item.loopback or item.point_to_point:
            continue
        if item.name.lower().startswith(_VIRTUAL_PREFIXES):
            continue
        network = scan_subnet(item.address)
        if network is not None:
            chosen.setdefault(network, item.address)
    return list(chosen.values())[:_MAX_NETWORKS]


def scan_subnet(address: str | None) -> ipaddress.IPv4Network | None:
    """The /24 around ``address`` if it is a private (RFC 1918) address."""
    if not address:
        return None
    ip = ipaddress.IPv4Address(address)
    if not any(ip in net for net in _PRIVATE_NETWORKS):
        return None
    return ipaddress.IPv4Network(f"{address}/24", strict=False)


def _port_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        # Closed, filtered or absent hosts are the normal case while scanning.
        return False


def scan_port(
    address: str,
    port: int,
    *,
    cancel: threading.Event | None = None,
    timeout: float = _SCAN_TIMEOUT,
    workers: int = _SCAN_WORKERS,
    probe: Callable[[str, int, float], bool] = _port_open,
) -> list[Found]:
    """Probe ``port`` on every other host of ``address``'s private /24."""
    network = scan_subnet(address)
    if network is None:
        return []
    cancel = cancel or threading.Event()
    hosts = [str(host) for host in network.hosts() if str(host) != address]

    def _check(host: str) -> Found | None:
        if cancel.is_set() or not probe(host, port, timeout):
            return None
        return Found(f"{host}:{port}", "connect", "scan")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [item for item in pool.map(_check, hosts) if item is not None]


def merge(*groups: list[Found]) -> list[Found]:
    """Concatenate, keeping the first entry per (endpoint, kind)."""
    unique: dict[tuple[str, str], Found] = {}
    for group in groups:
        for item in group:
            unique.setdefault((item.endpoint, item.kind), item)
    return list(unique.values())


def discover(
    mdns: Callable[[], str],
    port: int,
    *,
    cancel: threading.Event | None = None,
    interfaces: Callable[[], list[Interface]] = system_interfaces,
    scan: Callable[..., list[Found]] = scan_port,
) -> Discovery:
    """Run both sources; one failing never hides the other's results."""
    result = Discovery()
    announced: list[Found] = []
    scanned: list[Found] = []
    try:
        announced = parse_mdns_services(mdns())
    except (MirrorScreenError, OSError) as exc:
        log.warning("mDNS discovery failed: %s", exc)
        result.errors.append(f"mDNS: {exc}")
    try:
        addresses = lan_addresses(interfaces())
        if addresses:
            result.subnet = ", ".join(str(scan_subnet(a)) for a in addresses)
            for own in addresses:
                scanned += scan(own, port, cancel=cancel)
        else:
            result.errors.append("scan: no private IPv4 network")
    except (OSError, ValueError, RuntimeError) as exc:
        log.warning("port scan failed: %s", exc)
        result.errors.append(f"scan: {exc}")
    result.found = merge(announced, scanned)
    return result
