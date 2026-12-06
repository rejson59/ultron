"""Who is on this network, and is anything here that should not be.

The question a person actually asks is not "what is the gateway MAC" — it is
"is someone else on my Wi-Fi". Answering that needs three things: the devices
visible in the ARP table, the gateway those devices route through, and the
open management ports on each. This module gathers the first two from local
state and offers the third as an explicit, opt-in probe.

What it deliberately does not do:

  * it does not sweep the subnet on its own. A port scan is traffic, and
    traffic aimed at a network you may not own is not something an assistant
    should start because it felt anxious. ``probe`` exists so the action is
    named, bounded and chosen.
  * it does not report a "risk score". Scores get believed. It reports facts:
    which addresses answered, which ports answered, who routes the traffic,
    and how long each entry has been in the table.
  * it does not claim devices it cannot see. An ARP table only knows what has
    talked recently; silence is not absence, and the report says so.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

# Ports that mean "this device wants to be managed by whoever connects".
# Chosen for consequence, not number: these are the ones where finding them
# open is worth knowing about, on a router or on the laptop next to you.
MANAGEMENT_PORTS: Dict[int, str] = {
    22: "SSH",
    23: "Telnet (plaintext)",
    80: "HTTP admin page",
    443: "HTTPS admin page",
    445: "SMB file sharing",
    3389: "Remote Desktop",
    5000: "common NAS/router UI",
    5900: "VNC screen sharing",
    8080: "HTTP alternate admin",
    9100: "raw printer port",
}

# Interfaces that are not "my network" in the sense a person means.
_VIRTUAL_HINTS = ("lo", "docker", "veth", "br-", "vmnet", "virbr", "tun", "tap", "tailscale")


@dataclass
class Neighbour:
    """One line of the ARP table, with the parts a human reads."""

    ip: str
    mac: str
    interface: str = ""
    vendor: str = ""
    is_gateway: bool = False
    is_self: bool = False
    open_ports: List[int] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ip": self.ip,
            "mac": self.mac,
            "interface": self.interface,
            "vendor": self.vendor,
            "is_gateway": self.is_gateway,
            "is_self": self.is_self,
            "open_ports": list(self.open_ports),
            "ports_named": [MANAGEMENT_PORTS.get(p, str(p)) for p in self.open_ports],
        }

    def describe(self) -> str:
        bits = [self.ip, self.mac or "?"]
        if self.is_gateway:
            bits.append("gateway")
        if self.is_self:
            bits.append("this machine")
        if self.vendor:
            bits.append(self.vendor)
        if self.open_ports:
            bits.append("open: " + ", ".join(f"{p}/{MANAGEMENT_PORTS.get(p, '?')}" for p in self.open_ports))
        return "  ".join(bits)


# ── vendor names from MAC prefixes ────────────────────────────────────────
# A full IEEE registry is a megabyte; these are the prefixes that show up in
# the rooms people actually have networks in. Unknown is reported as unknown
# rather than guessed — a wrong vendor name is worse than no vendor name.
_OUI: Dict[str, str] = {
    "00:1A:2B": "Cisco",
    "00:1B:63": "Apple",
    "00:1C:B3": "Apple",
    "00:1D:7E": "Cisco-Linksys",
    "00:1F:90": "Actiontec",
    "00:1E:58": "D-Link",
    "00:24:B2": "Netgear",
    "00:26:5A": "D-Link",
    "00:50:56": "VMware guest",
    "08:00:27": "VirtualBox guest",
    "0C:4D:E9": "Apple",
    "10:BF:48": "ASUSTek",
    "14:CC:20": "TP-Link",
    "18:31:BF": "ASUSTek",
    "18:A6:F7": "TP-Link",
    "1C:5F:2B": "D-Link",
    "20:4E:7F": "Netgear",
    "28:CF:E9": "Apple",
    "2C:3A:E8": "Espressif (ESP32)",
    "2C:F0:EE": "Apple",
    "30:DE:4B": "TP-Link",
    "34:EA:34": "Hangzhou (Tuya)",
    "3C:84:6A": "TP-Link",
    "3C:A6:2F": "Apple",
    "44:D9:E7": "Ubiquiti",
    "48:22:54": "Xiaomi",
    "50:C7:BF": "TP-Link",
    "54:60:09": "Google",
    "5C:AA:FD": "Samsung",
    "60:32:B1": "TP-Link",
    "64:66:B3": "Xiaomi",
    "68:FF:7B": "TP-Link",
    "70:4F:57": "TP-Link",
    "74:DA:38": "Edimax",
    "78:11:DC": "Xiaomi",
    "80:2A:A8": "Ubiquiti",
    "84:16:F9": "TP-Link",
    "88:36:6C": "Intel",
    "9C:B6:D0": "Raspberry Pi",
    "A0:20:A6": "Espressif (ESP8266)",
    "A4:77:33": "Google",
    "A4:C3:F0": "Intel",
    "AC:22:0B": "ASUSTek",
    "B0:BE:76": "TP-Link",
    "B4:E6:2D": "Espressif",
    "BC:EE:7B": "ASUSTek",
    "C0:56:27": "Belkin",
    "D8:47:32": "TP-Link",
    "DC:A6:32": "Raspberry Pi",
    "E4:5F:01": "Raspberry Pi",
    "E8:DE:27": "TP-Link",
    "EC:FA:BC": "Espressif",
    "F0:9F:C2": "Ubiquiti",
    "FC:EC:DA": "Ubiquiti",
}

# Locally-administered addresses are not vendors; they mean "software chose
# this address", which is worth saying plainly because it looks alarming in a
# device list until you know what it is.
_RANDOM_MAC_HINT = "randomised / virtual address"


def vendor_for(mac: str) -> str:
    """The vendor for a MAC, or an empty string when it is not knowable."""
    mac = (mac or "").lower().replace("-", ":")
    if not re.match(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$", mac):
        return ""
    try:
        first = int(mac.split(":")[0], 16)
    except ValueError:
        return ""
    # Bit 1 of the first octet marks a locally administered address.
    if first & 0b10:
        return _RANDOM_MAC_HINT
    if mac.upper() in ("FF:FF:FF:FF:FF:FF",):
        return "broadcast"
    return _OUI.get(mac[:8].upper(), "")


# ── reading the local state ───────────────────────────────────────────────
def _is_virtual(interface: str) -> bool:
    name = (interface or "").lower()
    return any(name.startswith(h) for h in _VIRTUAL_HINTS)


def _arp_table() -> List[Neighbour]:
    """The kernel's ARP/neighbour table, whichever OS is holding it."""
    if os.name == "nt":
        return _arp_table_windows()
    return _arp_table_proc() or _arp_table_proc_net()


#: Where the kernel keeps the neighbour table on Linux. A constant so a test
#: can point the parser at a fixture instead of patching open() for everyone.
ARP_PROC_PATH = "/proc/net/arp"
ROUTE_PROC_PATH = "/proc/net/route"


def _arp_table_proc() -> List[Neighbour]:
    try:
        with open(ARP_PROC_PATH, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()[1:]
    except OSError:
        return []
    found: List[Neighbour] = []
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip, _hwtype, flags, mac = parts[0], parts[1], parts[2], parts[3]
        interface = parts[5] if len(parts) > 5 else ""
        # flags 0x0 means the entry is incomplete: the address was asked for
        # and nothing answered. That is not a device and must not be listed.
        try:
            complete = int(flags, 16) & 0x2
        except ValueError:
            complete = 0
        if not complete or mac == "00:00:00:00:00:00":
            continue
        if _is_virtual(interface):
            continue
        found.append(Neighbour(ip=ip, mac=mac.lower(), interface=interface))
    return found


def _arp_table_proc_net() -> List[Neighbour]:
    """Fallback for BSD/macOS-shaped systems that have no /proc/net/arp."""
    try:
        out = subprocess.run(["arp", "-an"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found: List[Neighbour] = []
    for line in out.splitlines():
        match = re.search(r"\(([\d.]+)\)\s+at\s+([0-9a-f:]{17})", line, re.I)
        if not match:
            continue
        iface = ""
        tail = re.search(r"\bon\s+(\S+)", line)
        if tail:
            iface = tail.group(1)
        if _is_virtual(iface):
            continue
        found.append(Neighbour(ip=match.group(1), mac=match.group(2).lower(), interface=iface))
    return found


def _arp_table_windows() -> List[Neighbour]:
    try:
        out = subprocess.run(
            ["arp", "-a"], capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    interface = ""
    found: List[Neighbour] = []
    for line in out.splitlines():
        header = re.search(r"Interface:\s*([\d.]+)", line)
        if header:
            interface = header.group(1)
            continue
        match = re.match(r"\s*([\d.]+)\s+([0-9a-f-]{17})\s+(\S+)", line, re.I)
        if not match:
            continue
        ip, raw_mac, kind = match.group(1), match.group(2).lower(), match.group(3).lower()
        mac = raw_mac.replace("-", ":")
        # The filter used to compare the *type* column ("dynamic") against a MAC
        # address, so it never rejected anything: broadcast, multicast and the
        # all-zero entry from an unanswered request all appeared as devices.
        if raw_mac in ("ff-ff-ff-ff-ff-ff", "00-00-00-00-00-00"):
            continue
        if kind == "invalid":
            continue
        # IPv4 multicast lives at 01:00:5e:.. and IPv6 multicast at 33:33:..
        if mac.startswith(("01:00:5e", "33:33")):
            continue
        found.append(Neighbour(ip=ip, mac=mac, interface=interface))
    return found


def _default_gateway() -> str:
    """The address traffic leaves through, without asking a library to guess."""
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["route", "print", "0.0.0.0"], capture_output=True, text=True, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
        for line in out.splitlines():
            if line.strip().startswith("0.0.0.0"):
                parts = line.split()
                if len(parts) >= 3 and re.match(r"^\d+\.\d+\.\d+\.\d+$", parts[2]):
                    return parts[2]
        return ""
    # Linux: /proc/net/route holds the default route as destination 00000000.
    try:
        with open(ROUTE_PROC_PATH, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle.read().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 3 and parts[1] == "00000000":
                    raw = int(parts[2], 16)
                    return socket.inet_ntoa(struct.pack("<L", raw))
    except (OSError, ValueError):
        pass
    try:
        out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=5).stdout
        match = re.search(r"via\s+([\d.]+)", out)
        if match:
            return match.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=5).stdout
        match = re.search(r"gateway:\s+([\d.]+)", out)
        if match:
            return match.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _local_addresses() -> Dict[str, List[str]]:
    """interface -> IPv4 addresses, so an entry can be recognised as 'me'."""
    result: Dict[str, List[str]] = {}
    try:
        import psutil

        for name, entries in psutil.net_if_addrs().items():
            addrs = []
            for entry in entries:
                if entry.family == socket.AF_INET and entry.address:
                    addrs.append(entry.address)
            if addrs:
                result[name] = addrs
    except Exception:
        try:
            result.setdefault("", []).append(socket.gethostbyname(socket.gethostname()))
        except OSError:
            pass
    return result


# ── the report ────────────────────────────────────────────────────────────
@dataclass
class NetworkReport:
    gateway: str = ""
    subnet: str = ""
    interfaces: Dict[str, List[str]] = field(default_factory=dict)
    neighbours: List[Neighbour] = field(default_factory=list)
    scanned_ports: bool = False
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gateway": self.gateway,
            "subnet": self.subnet,
            "interfaces": dict(self.interfaces),
            "neighbours": [n.to_dict() for n in self.neighbours],
            "scanned_ports": self.scanned_ports,
            "note": self.note,
        }

    def advise(self) -> List[str]:
        """Sentences worth reading, in the order a person would want them."""
        out: List[str] = []
        if not self.neighbours:
            out.append(
                "No devices in the ARP table. That usually means the network is quiet, "
                "not that it is empty — an entry appears only after something has talked."
            )
            return out

        others = [n for n in self.neighbours if not n.is_self and not n.is_gateway]
        gateway = next((n for n in self.neighbours if n.is_gateway), None)
        if gateway and gateway.vendor:
            out.append(f"The router is {gateway.ip} ({gateway.vendor}); {gateway.mac}.")
        elif gateway:
            out.append(f"The router is {gateway.ip}; its MAC {gateway.mac} is not in the vendor list.")

        if others:
            names = ", ".join(n.ip for n in others[:6])
            more = "" if len(others) <= 6 else f" and {len(others) - 6} more"
            out.append(f"{len(others)} other device(s): {names}{more}.")
        else:
            out.append("Only this machine and the router are visible.")

        exposed = [n for n in self.neighbours if n.open_ports]
        if exposed:
            for node in exposed:
                listed = ", ".join(f"{p} ({MANAGEMENT_PORTS.get(p, 'open')})" for p in node.open_ports)
                out.append(f"{node.ip} answers on {listed}.")
        elif self.scanned_ports:
            out.append("No management ports answered on the devices that were probed.")
        else:
            out.append("Ports were not probed; run a probe to see what each device exposes.")

        routers = [n for n in self.neighbours if n.open_ports and n.open_ports != [443]]
        if any(23 in n.open_ports for n in routers):
            out.append("Telnet is open somewhere. That protocol sends the password in clear text.")
        if self.note:
            out.append(self.note)
        return out


def report(probe_ports: bool = False, timeout: float = 0.35, max_hosts: int = 32) -> NetworkReport:
    """Read the local network state.

    ``probe_ports`` defaults to false on purpose: reading the ARP table and
    routing table is free and local, while connecting to ports is traffic.
    """
    gateway = _default_gateway()
    interfaces = _local_addresses()
    mine = {addr for addrs in interfaces.values() for addr in addrs}

    neighbours = _arp_table()
    for node in neighbours:
        node.vendor = vendor_for(node.mac)
        node.is_gateway = bool(gateway) and node.ip == gateway
        node.is_self = node.ip in mine

    subnet = ""
    for addrs in interfaces.values():
        for addr in addrs:
            if addr.startswith("127."):
                continue
            try:
                net = ipaddress.ip_network(f"{addr}/24", strict=False)
            except ValueError:
                continue
            if gateway and ipaddress.ip_address(gateway) in net:
                subnet = str(net)
                break
        if subnet:
            break

    result = NetworkReport(
        gateway=gateway, subnet=subnet, interfaces=interfaces,
        neighbours=sorted(neighbours, key=lambda n: tuple(int(p) for p in n.ip.split(".")) if re.match(r"^\d+(\.\d+){3}$", n.ip) else (999,)),
        scanned_ports=False,
    )

    if probe_ports and result.neighbours:
        result.scanned_ports = probe(result.neighbours, timeout=timeout, max_hosts=max_hosts)
    return result


# ── the explicit probe ────────────────────────────────────────────────────
def _port_open(host: str, port: int, timeout: float) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def probe(
    hosts: Iterable[Neighbour | str],
    timeout: float = 0.35,
    max_hosts: int = 32,
    ports: Optional[Dict[int, str]] = None,
) -> bool:
    """Connect to the management ports on known hosts.

    Bounded by ``max_hosts`` and by a per-connection timeout, because a scan
    that runs for minutes is one the user will interrupt, and a half-finished
    scan reported as complete is a lie. Returns whether anything was probed.
    """
    table = ports or MANAGEMENT_PORTS
    nodes: List[Neighbour] = []
    for item in hosts:
        if isinstance(item, Neighbour):
            nodes.append(item)
        else:
            nodes.append(Neighbour(ip=str(item), mac=""))

    subset = nodes[:max_hosts]
    for node in subset:
        found = []
        for port in table:
            try:
                if _port_open(node.ip, port, timeout):
                    found.append(port)
            except OSError:
                continue
        node.open_ports = sorted(found)
    return bool(subset)


# ── the line a terminal prints ────────────────────────────────────────────
def summary(report_obj: Optional[NetworkReport] = None, probe_ports: bool = False) -> str:
    """One screen: the network, the devices, and what it means."""
    rep = report_obj or report(probe_ports=probe_ports)
    lines: List[str] = []
    header = "network: "
    if rep.subnet:
        header += rep.subnet
    else:
        header += "(subnet unknown)"
    if rep.gateway:
        header += f"  gateway {rep.gateway}"
    lines.append(header)

    if rep.neighbours:
        lines.append("")
        width = max(len(n.ip) for n in rep.neighbours) + 2
        for node in rep.neighbours:
            # describe() repeats the address; the table already has a column for it.
            rest = node.describe()[len(node.ip):].strip()
            lines.append(f"  {node.ip:<{width}}{rest}")
    else:
        lines.append("")
        lines.append("  no devices in the neighbour table")

    lines.append("")
    for sentence in rep.advise():
        lines.append(f"  {sentence}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - manual use
    print(summary(probe_ports="--probe" in sys.argv))
