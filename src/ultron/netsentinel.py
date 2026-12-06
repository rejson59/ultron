"""Watch the local network for changes, not for a list.

A scan tells you what is on the network now. It cannot tell you that a device
appeared while you were out, or that the router changed, or that a laptop that
was on the network every day for a month came back with a different MAC — and
those are the questions people actually ask of a network tool.

This module remembers. Each scan is compared against the last one, and the diff
is the product: what appeared, what disappeared, what changed its address, and
what changed its identity. Four kinds of change, four different meanings:

* **New** — a phone joined. Usually fine, sometimes the answer to "who is using
  my wifi".
* **Gone** — a device stopped answering. ARP entries expire, so this is weak
  evidence and is labelled as such rather than as an alarm.
* **Moved** — the same MAC with a new IP. DHCP doing its job, and worth knowing
  because a bookmark to an IP will break.
* **Renamed** — the same IP with a new MAC. This is the one that matters: a
  device that was at 192.168.1.50 yesterday and is something else today may have
  been replaced, or may be a spoof. The tool does not guess which; it says what
  it saw.

The first scan has nothing to compare against, and says so instead of reporting
every device as new.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .paths import ultron_home


@dataclass
class Device:
    ip: str
    mac: str
    vendor: str = ""
    interface: str = ""

    def key(self) -> str:
        """Identity is the MAC: an IP is a lease, a MAC is a piece of hardware."""
        return self.mac.lower() or f"ip:{self.ip}"

    def to_dict(self) -> Dict[str, Any]:
        return {"ip": self.ip, "mac": self.mac, "vendor": self.vendor, "interface": self.interface}


@dataclass
class Change:
    kind: str  # new | gone | moved | renamed
    device: Device
    detail: str = ""

    def sentence(self) -> str:
        if self.kind == "new":
            return f"pojawiło się: {self.device.ip} ({self.device.mac}{', ' + self.device.vendor if self.device.vendor else ''})"
        if self.kind == "gone":
            return f"zniknęło: {self.device.ip} ({self.device.mac}) — ARP wygasa, więc to słaby dowód"
        if self.kind == "moved":
            return f"ten sam sprzęt, nowy adres: {self.device.mac} przeniósł się na {self.device.ip}"
        return f"ten sam adres, inny sprzęt: {self.device.ip} ma teraz {self.device.mac} zamiast {self.detail}"

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "device": self.device.to_dict(), "detail": self.detail,
                "sentence": self.sentence()}


@dataclass
class Comparison:
    changes: List[Change] = field(default_factory=list)
    first_scan: bool = False
    scanned_at: str = ""
    previous_at: Optional[str] = None
    #: Devices seen now, and devices seen before — the counts a person checks
    #: before reading the diff.
    now: int = 0
    before: int = 0

    @property
    def serious(self) -> List[Change]:
        """The changes worth mentioning: a novel identity or a swapped one.

        ``gone`` is excluded on purpose. ARP entries expire on their own, so a
        device missing from one scan is the normal case, and reporting it with
        the same weight as a spoof teaches people to ignore both.
        """
        return [c for c in self.changes if c.kind in {"new", "renamed"}]

    def summary(self) -> str:
        if self.first_scan:
            return (
                f"Pierwszy skan: {self.now} urządzeń. Zapisałem obraz sieci — następny skan "
                f"porówna się z tym, więc będzie wiadomo, co się zmieniło."
            )
        if not self.changes:
            return f"Bez zmian: {self.now} urządzeń, tyle samo co poprzednio."
        parts = []
        counts = {}
        for change in self.changes:
            counts[change.kind] = counts.get(change.kind, 0) + 1
        for kind, label in (("renamed", "inny sprzęt pod tym samym adresem"),
                            ("new", "nowe"),
                            ("moved", "zmieniło adres"),
                            ("gone", "zniknęło")):
            if counts.get(kind):
                parts.append(f"{counts[kind]} {label}")
        return f"{self.now} urządzeń. Zmiany: " + ", ".join(parts) + "."

    def to_dict(self) -> Dict[str, Any]:
        return {
            "first_scan": self.first_scan,
            "scanned_at": self.scanned_at,
            "previous_at": self.previous_at,
            "now": self.now,
            "before": self.before,
            "summary": self.summary(),
            "changes": [c.to_dict() for c in self.changes],
        }


# ── the memory ────────────────────────────────────────────────────────
def _state_path():
    return ultron_home() / "network_baseline.json"


def load_baseline() -> Optional[Dict[str, Any]]:
    path = _state_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # A corrupt baseline is not a reason to fail a scan; it is a reason to
        # take a fresh one. Reporting it as an error would make the tool useless
        # on exactly the machine where something went wrong.
        return None


def save_baseline(devices: List[Device], at: Optional[str] = None) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "at": at or time.strftime("%Y-%m-%d %H:%M"),
        "devices": [d.to_dict() for d in devices],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def forget_baseline() -> bool:
    path = _state_path()
    if path.is_file():
        path.unlink()
        return True
    return False


def devices_from_report(report: Any) -> List[Device]:
    """Adapt a ``netwatch.NetworkReport`` (or its dict) into this module's shape."""
    neighbours = getattr(report, "neighbours", None)
    if neighbours is None:
        neighbours = (report or {}).get("neighbours", []) if isinstance(report, dict) else []
    out: List[Device] = []
    for neighbour in neighbours:
        get = neighbour.get if isinstance(neighbour, dict) else lambda k, d=None, n=neighbour: getattr(n, k, d)
        ip = get("ip", "") or ""
        mac = get("mac", "") or ""
        if not ip:
            continue
        out.append(Device(ip=ip, mac=mac, vendor=get("vendor", "") or "", interface=get("interface", "") or ""))
    return out


def compare(devices: List[Device], baseline: Optional[Dict[str, Any]],
            *, at: Optional[str] = None) -> Comparison:
    """The diff between this scan and the remembered one."""
    stamp = at or time.strftime("%Y-%m-%d %H:%M")
    if not baseline:
        return Comparison(first_scan=True, scanned_at=stamp, now=len(devices))

    previous = [Device(**d) for d in baseline.get("devices", []) if isinstance(d, dict) and d.get("ip")]
    now_by_key = {d.key(): d for d in devices}
    before_by_key = {d.key(): d for d in previous}
    before_by_ip = {d.ip: d for d in previous}

    changes: List[Change] = []
    for key, device in now_by_key.items():
        if key not in before_by_key:
            # Same IP, different identity: the MAC changed under a stable lease.
            if device.ip in before_by_ip:
                changes.append(Change("renamed", device, detail=before_by_ip[device.ip].mac))
            else:
                changes.append(Change("new", device))
        else:
            old = before_by_key[key]
            if old.ip != device.ip:
                changes.append(Change("moved", device, detail=old.ip))

    # An identity that changed under a stable IP is not also a disappearance.
    # The first version reported the router twice — once as "different hardware
    # at 192.168.1.1" and once as "the old router is gone" — which is one event
    # told as two, and the kind of noise that teaches people to skim.
    renamed_ips = {c.device.ip for c in changes if c.kind == "renamed"}
    moved_keys = {c.device.key() for c in changes if c.kind == "moved"}
    for key, old in before_by_key.items():
        if key in now_by_key:
            continue
        if old.ip in renamed_ips:
            continue
        if key in moved_keys:
            continue
        changes.append(Change("gone", old))

    # A device that moved is not also "new": same hardware, different lease.
    kinds = {(c.kind, c.device.ip) for c in changes}
    changes = [c for c in changes
               if not (c.kind == "new" and ("moved", c.device.ip) in kinds)]

    return Comparison(
        changes=changes,
        scanned_at=stamp,
        previous_at=baseline.get("at"),
        now=len(devices),
        before=len(previous),
    )


def scan_and_compare(report: Any, *, remember: bool = True) -> Comparison:
    """Compare a fresh report with the baseline, then remember this one."""
    devices = devices_from_report(report)
    comparison = compare(devices, load_baseline())
    if remember:
        save_baseline(devices, at=comparison.scanned_at)
    return comparison


def advise(comparison: Comparison) -> List[str]:
    """What to do about the diff, if anything."""
    if comparison.first_scan:
        return ["To jest punkt odniesienia. Uruchom `ultron network --watch` później, żeby zobaczyć zmiany."]
    out: List[str] = []
    renamed = [c for c in comparison.changes if c.kind == "renamed"]
    if renamed:
        out.append(
            f"{len(renamed)} adres(ów) ma teraz inny sprzęt. To może być wymienione urządzenie, "
            f"a może podrobiony adres — narzędzie mówi, co widziało, nie zgaduje dlaczego."
        )
    new = [c for c in comparison.changes if c.kind == "new"]
    if new:
        out.append(
            f"{len(new)} nowych urządzeń. Jeśli nie poznajesz żadnego, sprawdź hasło do wifi — "
            f"to jedyne miejsce, w którym ta informacja coś zmienia."
        )
    if not comparison.serious:
        out.append("Nic, co wymaga reakcji. Zmiany adresów to zwykle DHCP.")
    return out
