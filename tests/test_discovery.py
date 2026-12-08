"""Network discovery, pairing, and the surfaces that use them."""

from __future__ import annotations

import subprocess
import threading

import pytest
from PySide6.QtWidgets import QApplication

from mirror_screen import cli
from mirror_screen.adb import discovery
from mirror_screen.adb.device import Adb, transport_of
from mirror_screen.errors import AdbError, DeviceError
from mirror_screen.ui import main_window

_MDNS = """List of discovered mdns services
adb-AAA\t_adb._tcp\t192.168.0.5:5555
adb-BBB\t_adb-tls-connect._tcp.\t192.168.0.6:37001
adb-BBB\t_adb-tls-pairing._tcp\t192.168.0.6:41234
broken line
adb-CCC\t_http._tcp\t192.168.0.7:80
adb-DDD\t_adb._tcp\t192.168.0.8:99999
"""


def test_parse_mdns_services():
    found = discovery.parse_mdns_services(_MDNS)
    assert [(f.endpoint, f.kind) for f in found] == [
        ("192.168.0.5:5555", "connect"),
        ("192.168.0.6:37001", "connect"),
        ("192.168.0.6:41234", "pairing"),
    ]


def test_scan_covers_only_the_private_slash_24():
    probed: list[str] = []

    def probe(host, port, timeout):
        probed.append(host)
        return host == "192.168.0.9"

    found = discovery.scan_port("192.168.0.2", 5555, probe=probe)
    assert [f.endpoint for f in found] == ["192.168.0.9:5555"]
    assert len(probed) == 253
    assert "192.168.0.2" not in probed
    assert all(host.startswith("192.168.0.") for host in probed)


@pytest.mark.parametrize("address", [None, "203.0.113.4", "127.0.0.1", "169.254.1.1"])
def test_scan_refuses_non_private_addresses(address):
    def probe(*_args):
        raise AssertionError("must not probe")

    assert discovery.scan_port(address, 5555, probe=probe) == []


def test_scan_can_be_cancelled():
    cancel = threading.Event()
    cancel.set()
    assert discovery.scan_port("10.0.0.2", 5555, cancel=cancel, probe=None) == []


def test_discover_merges_without_duplicates():
    def scan(own, port, cancel=None):
        return [
            discovery.Found("192.168.0.5:5555", "connect", "scan"),
            discovery.Found("192.168.0.9:5555", "connect", "scan"),
        ]

    result = discovery.discover(
        lambda: _MDNS,
        5555,
        interfaces=lambda: [discovery.Interface("en0", "192.168.0.2")],
        scan=scan,
    )
    assert result.subnet == "192.168.0.0/24"
    assert len(result.found) == 4
    assert result.found[0].source == "mdns"


def test_one_failing_source_keeps_the_other(caplog):
    def mdns():
        raise AdbError("no mdns")

    result = discovery.discover(
        mdns,
        5555,
        interfaces=lambda: [discovery.Interface("en0", "10.0.0.2")],
        scan=lambda *a, **k: [discovery.Found("10.0.0.3:5555", "connect", "scan")],
    )
    assert [f.endpoint for f in result.found] == ["10.0.0.3:5555"]
    assert result.errors == ["mDNS: no mdns"]
    assert "no mdns" in caplog.text


def _fake_run(calls, stdout, code=0):
    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, code, stdout, "")

    return run


def test_pair_sends_the_code_on_stdin_only(monkeypatch):
    calls: list = []
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, "Successfully paired to x"))
    Adb("adb").pair("192.168.0.6:41234", "123456")
    cmd, kwargs = calls[0]
    assert cmd == ["adb", "pair", "192.168.0.6:41234"]
    assert kwargs["input"] == "123456\n"


@pytest.mark.parametrize(
    ("endpoint", "code"),
    [("192.168.0.6", "123456"), ("-x", "123456"), ("h:1", "12345"), ("h:1", "abcdef")],
)
def test_pair_rejects_bad_input_before_running_adb(monkeypatch, endpoint, code):
    calls: list = []
    monkeypatch.setattr(subprocess, "run", _fake_run(calls, ""))
    with pytest.raises(DeviceError):
        Adb("adb").pair(endpoint, code)
    assert calls == []


def test_pair_failure_is_reported_without_the_code(monkeypatch):
    # adb exits 0 even when the code is wrong.
    monkeypatch.setattr(subprocess, "run", _fake_run([], "Failed: 123456"))
    with pytest.raises(DeviceError) as info:
        Adb("adb").pair("192.168.0.6:41234", "123456")
    assert "failed" in str(info.value).lower()
    assert "123456" not in str(info.value)


def test_mdns_serials_are_wireless():
    assert transport_of("adb-R5CX-a1b2._adb-tls-connect._tcp") == "tcp"
    assert transport_of("adb-R5CX-a1b2._adb-tls-connect._tcp.") == "tcp"
    assert transport_of("R5CX1234") == "usb"


def test_cli_scan_lists_results(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "ensure_adb", lambda *a, **k: tmp_path / "adb")
    monkeypatch.setattr(
        cli,
        "discover",
        lambda *a, **k: discovery.Discovery(
            found=discovery.parse_mdns_services(_MDNS), subnet="192.168.0.0/24"
        ),
    )
    assert cli.main(["devices", "--scan"]) == 0
    out = capsys.readouterr().out
    assert "--tcp 192.168.0.5:5555" in out
    assert "--pair 192.168.0.6:41234" in out


def test_cli_pair_prompts_for_the_code(monkeypatch, tmp_path):
    paired: list = []
    monkeypatch.setattr(cli, "ensure_adb", lambda *a, **k: tmp_path / "adb")
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: "123456")
    monkeypatch.setattr(Adb, "pair", lambda self, e, c: paired.append((e, c)))
    assert cli.main(["devices", "--pair", "192.168.0.6:41234"]) == 0
    assert paired == [("192.168.0.6:41234", "123456")]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_choosing_a_row_selects_the_phone(qapp):
    window = main_window.MainWindow()
    window.transport_tcp.setChecked(True)
    window._on_search_finished(
        discovery.Discovery(found=discovery.parse_mdns_services(_MDNS))
    )
    assert window.found_list.count() == 3
    window._on_found_selected(window.found_list.item(1))
    assert window.build_config().tcp_host == window.found_list.item(1).data(256)
    # A single click on a pairing row never replaces the connection address.
    chosen = window.tcp_host.text()
    window._on_found_selected(window.found_list.item(2))
    assert window.tcp_host.text() == chosen
    window.close()


def test_empty_search_explains_what_to_check(qapp):
    window = main_window.MainWindow()
    window._on_search_finished(discovery.Discovery(subnet="10.0.0.0/24"))
    assert "10.0.0.0/24" in window.found_list.item(0).text()
    window._on_search_finished(discovery.Discovery())
    assert "chưa có mạng" in window.found_list.item(0).text()
    window.close()


def test_choosing_wifi_searches_only_in_a_visible_window(qapp, monkeypatch):
    searches: list = []
    monkeypatch.setattr(main_window.MainWindow, "scan_devices", lambda self: None)
    monkeypatch.setattr(
        main_window.MainWindow, "search_network", lambda self: searches.append(1)
    )
    window = main_window.MainWindow()
    window.transport_tcp.setChecked(True)
    assert searches == []
    window.transport_usb.setChecked(True)
    window.show()
    window.transport_tcp.setChecked(True)
    assert searches == [1]
    window.close()


def test_search_runs_off_the_gui_thread(qapp, monkeypatch):
    done = threading.Event()
    threads: list[str] = []

    def fake_discover(*_args, **_kwargs):
        threads.append(threading.current_thread().name)
        done.set()
        return discovery.Discovery()

    monkeypatch.setattr(main_window, "ensure_adb", lambda *a, **k: "adb")
    monkeypatch.setattr(main_window, "discover", fake_discover)
    window = main_window.MainWindow()
    window.search_network()
    assert done.wait(2.0)
    assert threads == ["network-search"]
    window.close()


def test_lan_addresses_skip_vpn_link_local_and_cap_networks():
    make = discovery.Interface
    interfaces = [
        make("lo0", "127.0.0.1", loopback=True),
        make("utun3", "10.8.0.2"),
        make("ppp0", "10.9.0.2", point_to_point=True),
        make("en1", "192.168.5.2", up=False),
        make("en0", "169.254.3.4"),
        make("en2", "192.168.0.2"),
        make("en3", "192.168.0.3"),
        make("en4", "10.0.0.2"),
        make("en5", "172.16.0.2"),
    ]
    assert discovery.lan_addresses(interfaces) == ["192.168.0.2", "10.0.0.2"]


@pytest.mark.parametrize(
    "name",
    [
        "vEthernet (WSL)",
        "vEthernet (Default Switch)",
        "Hyper-V Virtual Ethernet Adapter",
        "VMware Virtual Ethernet Adapter for VMnet8",
        "VirtualBox Host-Only Ethernet Adapter",
        "TAP-Windows Adapter V9",
        "OpenVPN Wintun",
        "WireGuard Tunnel",
        "Cisco AnyConnect Secure Mobility Client",
        "NordVPN Tap Adapter",
        "utun4",
        "wg0",
        "docker0",
    ],
)
def test_virtual_adapter_names_are_recognised(name):
    assert discovery.is_virtual_interface(name), name


@pytest.mark.parametrize("name", ["Wi-Fi", "Ethernet", "en0", "wlan0", "eth0"])
def test_real_adapter_names_are_kept(name):
    assert not discovery.is_virtual_interface(name), name


def test_windows_virtual_adapters_do_not_take_a_scan_slot():
    make = discovery.Interface
    # Reuse the placeholder addresses already present in this file: every
    # virtual adapter must be dropped before the two-network cap is applied.
    interfaces = [
        make("vEthernet (WSL)", "172.16.0.2"),
        make("Hyper-V Virtual Ethernet Adapter", "192.168.5.2"),
        make("VMware Virtual Ethernet Adapter for VMnet8", "192.168.0.3"),
        make("VirtualBox Host-Only Ethernet Adapter", "192.168.5.2"),
        make("TAP-Windows Adapter V9", "10.8.0.2"),
        make("Wi-Fi", "192.168.0.2"),
    ]
    assert discovery.lan_addresses(interfaces) == ["192.168.0.2"]


def test_link_local_addresses_are_collected_but_not_scanned():
    make = discovery.Interface
    interfaces = [
        make("en0", "169.254.3.4"),
        make("lo0", "169.254.1.1", loopback=True),
        make("en1", "192.168.1.20"),
    ]
    assert discovery.link_local_addresses(interfaces) == ["169.254.3.4"]
    assert discovery.lan_addresses(interfaces) == ["192.168.1.20"]


def test_discover_reports_link_local_without_a_subnet():
    result = discovery.discover(
        lambda: "",
        5555,
        interfaces=lambda: [discovery.Interface("en0", "169.254.3.4")],
        scan=lambda *a, **k: pytest.fail("link-local must never be scanned"),
    )
    assert result.link_local == ["169.254.3.4"]
    assert result.subnet is None


def test_link_local_search_explains_the_missing_dhcp_lease(qapp):
    window = main_window.MainWindow()
    window._on_search_finished(
        discovery.Discovery(
            link_local=["169.254.3.4"], errors=["scan: no private IPv4 network"]
        )
    )
    text = window.found_list.item(0).text()
    assert "169.254" in text and "DHCP" in text
    window.close()
