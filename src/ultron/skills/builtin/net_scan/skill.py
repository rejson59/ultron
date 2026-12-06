"""Local network reconnaissance."""
from __future__ import annotations

import concurrent.futures
import ipaddress
import platform
import re
import shutil
import subprocess
import socket
from typing import Any, Dict, List

from ultron import system as system_mod
from ultron.permissions import require


def _ping(host: str) -> bool:
    flag = "-n" if platform.system() == "Windows" else "-c"
    try:
        return subprocess.run(["ping", flag, "1", "-w", "600", str(host)],
                              capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _sweep(subnet: str) -> List[str]:
    network = ipaddress.ip_network(subnet, strict=False)
    hosts = list(network.hosts())[:254]
    alive: List[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=48) as pool:
        for host, ok in zip(hosts, pool.map(_ping, hosts)):
            if ok:
                alive.append(str(host))
    return alive


def execute(deep: bool = False, watch: bool = True, **_: Any) -> Dict[str, Any]:
    require("network.read")
    info = system_mod.network_info()
    result: Dict[str, Any] = {"interface": info}

    addresses: List[str] = []
    for row in info.get("addresses", []) if isinstance(info, dict) else []:
        address = row.get("address") if isinstance(row, dict) else None
        if address and address.count(".") == 3 and not address.startswith("127."):
            addresses.append(address)

    if not addresses:
        hostname = socket.gethostname()
        try:
            addresses = [socket.gethostbyname(hostname)]
        except OSError:
            addresses = []

    result["local_ip"] = addresses
    if deep and addresses:
        require("network.lan")
        subnet = ".".join(addresses[0].split(".")[:3]) + ".0/24"
        alive = _sweep(subnet)
        result["sweep"] = {"subnet": subnet, "alive": alive, "count": len(alive)}

    if shutil.which("arp"):
        try:
            table = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=10).stdout
            result["arp"] = [line.strip() for line in table.splitlines()[:40] if re.search(r"\d+\.\d+\.\d+\.\d+", line)]
        except (OSError, subprocess.TimeoutExpired):
            pass

    if watch:
        # A list answers "what is on the network"; a diff answers "did anything
        # change", which is the question people actually ask. The comparison is
        # best-effort: a scan that cannot remember must still report what it saw.
        from ultron import netwatch, netsentinel

        try:
            report = netwatch.report()
            comparison = netsentinel.scan_and_compare(report)
            result["changes"] = comparison.to_dict()
            result["changes"]["advice"] = netsentinel.advise(comparison)
        except Exception as exc:  # noqa: BLE001 - reporting beats raising here
            result["changes"] = {"error": f"{type(exc).__name__}: {exc}"[:160]}
    return result
