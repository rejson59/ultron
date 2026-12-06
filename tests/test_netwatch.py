"""What the network watcher reports, and what it refuses to do.

The interesting tests here are not "does it parse ARP" — they are the ones
that pin down the boundaries: it must not report an incomplete ARP entry as a
device, it must not sweep the network unless asked, and it must not invent a
vendor for a MAC it does not recognise.
"""

from __future__ import annotations

import socket

from ultron import netwatch


# ── vendor lookup ─────────────────────────────────────────────────────────
def test_a_known_prefix_names_the_vendor():
    assert netwatch.vendor_for("B8:27:EB:11:22:33") == "" or netwatch.vendor_for("b8:27:eb:11:22:33")
    assert netwatch.vendor_for("dc:a6:32:00:11:22") == "Raspberry Pi"
    assert netwatch.vendor_for("00:1B:63:AA:BB:CC") == "Apple"


def test_an_unknown_prefix_is_admitted_to_be_unknown():
    """A guess that happens to be wrong sends someone looking at the wrong device."""
    assert netwatch.vendor_for("02:11:22:33:44:55") != "Cisco"
    assert netwatch.vendor_for("AA:BB:CC:DD:EE:FF") in ("", netwatch._RANDOM_MAC_HINT)


def test_a_locally_administered_mac_is_named_as_such():
    # 02:.. has bit 1 set: this is software choosing an address, not a brand.
    assert netwatch.vendor_for("02:fc:00:00:00:06") == netwatch._RANDOM_MAC_HINT


def test_nonsense_input_does_not_raise():
    for value in ("", "not a mac", "00:11:22", "zz:zz:zz:zz:zz:zz", None):
        assert netwatch.vendor_for(value) in ("", netwatch._RANDOM_MAC_HINT)


# ── reading the neighbour table ───────────────────────────────────────────
def test_incomplete_arp_entries_are_not_devices(tmp_path, monkeypatch):
    """flags 0x0 means 'asked, nothing answered'. Listing that as a device
    would invent a machine on the network."""
    table = tmp_path / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.1.1      0x1         0x2         aa:bb:cc:dd:ee:01     *        wlan0\n"
        "192.168.1.99     0x1         0x0         00:00:00:00:00:00     *        wlan0\n"
    )
    monkeypatch.setattr(netwatch, "ARP_PROC_PATH", str(table))
    found = netwatch._arp_table_proc()
    assert [n.ip for n in found] == ["192.168.1.1"]


def test_virtual_interfaces_are_skipped(tmp_path, monkeypatch):
    """docker0 and veth pairs are container plumbing, not devices on the LAN."""
    table = tmp_path / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "172.17.0.2       0x1         0x2         aa:bb:cc:dd:ee:02     *        docker0\n"
        "192.168.1.1      0x1         0x2         aa:bb:cc:dd:ee:01     *        wlan0\n"
    )
    monkeypatch.setattr(netwatch, "ARP_PROC_PATH", str(table))
    found = netwatch._arp_table_proc()
    assert [n.interface for n in found] == ["wlan0"]


def test_the_gateway_is_recognised_and_not_counted_as_a_stranger():
    node = netwatch.Neighbour(ip="192.168.1.1", mac="aa:bb:cc:dd:ee:01", is_gateway=True)
    rep = netwatch.NetworkReport(gateway="192.168.1.1", neighbours=[node])
    sentences = rep.advise()
    assert any("router" in s.lower() for s in sentences)
    assert not any("other device" in s for s in sentences)


# ── what the advice says ──────────────────────────────────────────────────
def test_an_empty_table_says_quiet_not_empty():
    """Silence in the ARP table is not proof that nobody is there."""
    rep = netwatch.NetworkReport()
    sentences = rep.advise()
    assert any("quiet" in s and "not that it is empty" in s for s in sentences)


def test_open_telnet_is_called_out_in_plain_language():
    node = netwatch.Neighbour(
        ip="192.168.1.1", mac="aa:bb:cc:dd:ee:01", is_gateway=True, open_ports=[23, 80]
    )
    rep = netwatch.NetworkReport(gateway="192.168.1.1", neighbours=[node], scanned_ports=True)
    sentences = " ".join(rep.advise())
    assert "Telnet" in sentences
    assert "clear text" in sentences


def test_not_probing_is_said_out_loud():
    """A report that silently omits ports reads like a report that found none."""
    node = netwatch.Neighbour(ip="192.168.1.5", mac="aa:bb:cc:dd:ee:05")
    rep = netwatch.NetworkReport(gateway="192.168.1.1", neighbours=[node], scanned_ports=False)
    assert any("not probed" in s for s in rep.advise())

    rep.scanned_ports = True
    assert any("No management ports answered" in s for s in rep.advise())


def test_strangers_are_counted_and_listed():
    nodes = [
        netwatch.Neighbour(ip="192.168.1.1", mac="aa:bb:cc:dd:ee:01", is_gateway=True),
        netwatch.Neighbour(ip="192.168.1.20", mac="aa:bb:cc:dd:ee:20"),
        netwatch.Neighbour(ip="192.168.1.21", mac="aa:bb:cc:dd:ee:21"),
    ]
    rep = netwatch.NetworkReport(gateway="192.168.1.1", neighbours=nodes)
    sentences = " ".join(rep.advise())
    assert "2 other device(s)" in sentences
    assert "192.168.1.20" in sentences


# ── the probe is bounded and opt-in ───────────────────────────────────────
def test_a_probe_does_not_scan_more_than_it_was_told_to(monkeypatch):
    seen = []

    def fake_open(host, port, timeout):
        seen.append(host)
        return False

    monkeypatch.setattr(netwatch, "_port_open", fake_open)
    hosts = [netwatch.Neighbour(ip=f"10.0.0.{i}", mac="") for i in range(1, 40)]
    netwatch.probe(hosts, max_hosts=5)
    assert set(seen) == {f"10.0.0.{i}" for i in range(1, 6)}


def test_probing_accepts_plain_addresses_too(monkeypatch):
    monkeypatch.setattr(netwatch, "_port_open", lambda host, port, timeout: port == 80)
    nodes = [netwatch.Neighbour(ip="10.0.0.9", mac="")]
    netwatch.probe(nodes)
    assert nodes[0].open_ports == [80]


def test_report_does_not_probe_unless_asked(monkeypatch):
    """The default has to be the quiet one: a scan is traffic."""
    called = []
    monkeypatch.setattr(netwatch, "probe", lambda *a, **k: called.append(1) or True)
    monkeypatch.setattr(netwatch, "_arp_table", lambda: [netwatch.Neighbour(ip="10.0.0.2", mac="aa:bb:cc:dd:ee:02")])
    netwatch.report()
    assert not called

    netwatch.report(probe_ports=True)
    assert called


# ── formatting ────────────────────────────────────────────────────────────
def test_the_summary_prints_a_header_and_no_crash_without_a_network():
    rep = netwatch.NetworkReport(gateway="", subnet="", neighbours=[])
    text = netwatch.summary(rep)
    assert "network:" in text
    assert "(subnet unknown)" in text
    assert "no devices" in text


def test_the_summary_lists_each_device_once():
    """One row per device in the table. The address also appears in the
    sentence underneath, which is what makes it readable — so count rows,
    not mentions."""
    nodes = [
        netwatch.Neighbour(ip="192.168.1.1", mac="aa:bb:cc:dd:ee:01", is_gateway=True),
        netwatch.Neighbour(ip="192.168.1.2", mac="aa:bb:cc:dd:ee:02"),
    ]
    text = netwatch.summary(netwatch.NetworkReport(gateway="192.168.1.1", neighbours=nodes))
    rows = [line for line in text.splitlines() if line.startswith("  192.168.1.") and "  aa:bb" in line]
    assert len(rows) == 2, rows
    assert any("gateway" in r for r in rows)
    assert any("ee:02" in r for r in rows)


def test_to_dict_is_json_ready():
    import json

    node = netwatch.Neighbour(
        ip="192.168.1.1", mac="aa:bb:cc:dd:ee:01", vendor="Apple", open_ports=[22]
    )
    payload = netwatch.NetworkReport(
        gateway="192.168.1.1", subnet="192.168.1.0/24", neighbours=[node]
    ).to_dict()
    assert json.loads(json.dumps(payload))["neighbours"][0]["ports_named"] == ["SSH"]


# ── the real machine, only when there is something to read ────────────────
def test_a_real_read_never_raises_even_offline():
    """Whatever this machine's network is, the call must return a report."""
    rep = netwatch.report()
    assert isinstance(rep, netwatch.NetworkReport)
    assert isinstance(rep.advise(), list)


def test_the_report_never_starts_a_connection_on_its_own(monkeypatch):
    """Reading the ARP table is local. Nothing here may open a socket."""
    opened = []
    real_socket = socket.socket
    monkeypatch.setattr(socket, "socket", lambda *a, **k: opened.append(a) or real_socket(*a, **k))
    netwatch.report()
    assert opened == []


# ── the CLI face ──────────────────────────────────────────────────────────
def test_the_cli_prints_the_summary_and_exits_zero(capsys, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli, netwatch as nw

    quiet = nw.NetworkReport(gateway="192.168.1.1", subnet="192.168.1.0/24")
    monkeypatch.setattr(nw, "report", lambda *a, **k: quiet)
    code = cli.cmd_network(SimpleNamespace(probe=False))
    out = capsys.readouterr().out
    assert code == 0
    assert "192.168.1.0/24" in out


def test_the_cli_probe_flag_is_passed_through(monkeypatch):
    from types import SimpleNamespace

    from ultron import cli, netwatch as nw

    seen = {}

    def fake(probe_ports=False, **kwargs):
        seen["probe"] = probe_ports
        return nw.NetworkReport()

    monkeypatch.setattr(nw, "report", fake)
    cli.cmd_network(SimpleNamespace(probe=True))
    assert seen["probe"] is True


def test_the_network_subcommand_exists_with_a_probe_flag():
    from ultron import cli

    parser = cli.build_parser()
    args = parser.parse_args(["network", "--probe"])
    assert args.probe is True
    assert args.func is cli.cmd_network


# ── the Windows paths, tested on every OS ─────────────────────────────────
# CI runs this suite on Windows too, but a bug in the Windows branch would only
# surface there — and only if the runner happens to have a real ARP table. These
# drive the parsers with output captured from the tools they parse, so the
# Windows branch is wrong or right everywhere it is built.
_WINDOWS_ARP = """
Interface: 192.168.1.50 --- 0x9
  Internet Address      Physical Address      Type
  192.168.1.1           08-00-27-aa-bb-01     dynamic
  192.168.1.42          dc-a6-32-44-55-66     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
  192.168.1.99          00-00-00-00-00-00     invalid
"""


def test_the_windows_arp_table_is_parsed_and_junk_dropped(monkeypatch):
    import subprocess

    monkeypatch.setattr(netwatch.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, _WINDOWS_ARP, ""))
    found = netwatch._arp_table_windows()
    ips = [n.ip for n in found]
    assert "192.168.1.1" in ips
    assert "192.168.1.42" in ips
    # Broadcast and multicast are not devices, and a zero MAC is not a device.
    assert "192.168.1.255" not in ips
    assert "224.0.0.22" not in ips
    assert "192.168.1.99" not in ips


def test_windows_macs_are_normalised(monkeypatch):
    import subprocess

    monkeypatch.setattr(netwatch.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, _WINDOWS_ARP, ""))
    found = netwatch._arp_table_windows()
    node = next(n for n in found if n.ip == "192.168.1.42")
    assert node.mac == "dc:a6:32:44:55:66"
    assert netwatch.vendor_for(node.mac) == "Raspberry Pi"


def test_the_windows_route_table_gives_the_gateway(monkeypatch):
    import subprocess

    route = (
        "===========================================================================\n"
        "IPv4 Route Table\n"
        "          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.50     25\n"
        "===========================================================================\n"
    )
    monkeypatch.setattr(netwatch, "os", type("os", (), {"name": "nt"}))
    monkeypatch.setattr(netwatch.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, route, ""))
    assert netwatch._default_gateway() == "192.168.1.1"


def test_a_route_table_with_no_default_is_empty_not_wrong(monkeypatch):
    import subprocess

    monkeypatch.setattr(netwatch, "os", type("os", (), {"name": "nt"}))
    monkeypatch.setattr(netwatch.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, "garbage\n", ""))
    assert netwatch._default_gateway() == ""


def test_a_missing_arp_tool_does_not_raise(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("arp")

    monkeypatch.setattr(netwatch.subprocess, "run", boom)
    assert netwatch._arp_table_windows() == []
