"""System awareness: CPU, memory, disk, processes, network, windows.

Read-only by default. The two mutating helpers (``kill_process`` and
``open_path``) are explicit opt-ins exposed as separate tools, so the model
cannot silently destroy something while "checking status".
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class SystemSnapshot:
    platform: str
    hostname: str
    python: str
    cpu_percent: Optional[float]
    load_avg: Optional[List[float]]
    memory: Dict[str, Any]
    disks: List[Dict[str, Any]] = field(default_factory=list)
    uptime_s: Optional[float] = None
    battery: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "hostname": self.hostname,
            "python": self.python,
            "cpu_percent": self.cpu_percent,
            "load_avg": self.load_avg,
            "memory": self.memory,
            "disks": self.disks,
            "uptime_s": self.uptime_s,
            "battery": self.battery,
        }


def _cpu_percent() -> Optional[float]:
    try:
        import psutil

        return psutil.cpu_percent(interval=0.2)
    except Exception:
        pass
    try:
        load = os.getloadavg()
        cores = os.cpu_count() or 1
        return round(min(100.0, load[0] / cores * 100), 1)
    except (AttributeError, OSError):
        return None


def _memory() -> Dict[str, Any]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        return {"total_mb": round(vm.total / 2**20), "available_mb": round(vm.available / 2**20), "percent": vm.percent}
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            return {}
        info: Dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            info[key] = int(rest.strip().split()[0])
        total = info.get("MemTotal", 0)
        available = info.get("MemAvailable", info.get("MemFree", 0))
        return {
            "total_mb": round(total / 1024),
            "available_mb": round(available / 1024),
            "percent": round((total - available) / total * 100, 1) if total else None,
        }
    except Exception:
        return {}


def _battery() -> Optional[Dict[str, Any]]:
    try:
        import psutil

        battery = psutil.sensors_battery()
        if battery is None:
            return None
        return {"percent": battery.percent, "plugged": battery.power_plugged}
    except Exception:
        return None


def _mount_points() -> List[str]:
    """Every real filesystem this machine has, not just the root.

    The snapshot used to report one disk: ``os.sep``. On a laptop with a second
    drive, an SD card or an external SSD that is the wrong answer, and on
    Windows it is plainly wrong — C: is rarely the only volume. Brahma reports
    all of them; there is no reason to report fewer.

    Only real filesystems are kept: psutil lists pseudo-mounts (snap loops,
    proc, tmpfs) that would fill the list with numbers nobody wants and, worse,
    would make "the disk is full" point at a 60 MB squashfs image.
    """
    found: List[str] = []
    try:
        import psutil

        for part in psutil.disk_partitions(all=False):
            mount = part.mountpoint
            # A drive that cannot be stat'ed (an unready optical disc, a stale
            # network mount) is not a disk this machine can use right now.
            try:
                shutil.disk_usage(mount)
            except OSError:
                continue
            if mount not in found:
                found.append(mount)
    except Exception:
        pass
    if not found:
        found = [os.path.abspath(os.sep)]
    return found


def snapshot(disk_paths: Optional[List[str]] = None) -> SystemSnapshot:
    disks: List[Dict[str, Any]] = []
    for target in disk_paths or _mount_points():
        try:
            usage = shutil.disk_usage(target)
            disks.append(
                {
                    "path": target,
                    "total_gb": round(usage.total / 2**30, 1),
                    "free_gb": round(usage.free / 2**30, 1),
                    "percent": round(usage.used / usage.total * 100, 1),
                }
            )
        except OSError:
            continue
    uptime = None
    try:
        import psutil

        uptime = round(time.time() - psutil.boot_time())
    except Exception:
        if sys.platform != "win32":
            try:
                uptime = round(time.time() - float(Path("/proc/uptime").read_text().split()[0]))
            except Exception:
                uptime = None
    return SystemSnapshot(
        platform=f"{platform.system()} {platform.release()} ({platform.machine()})",
        hostname=socket.gethostname(),
        python=platform.python_version(),
        cpu_percent=_cpu_percent(),
        load_avg=list(os.getloadavg()) if hasattr(os, "getloadavg") else None,
        memory=_memory(),
        disks=disks,
        uptime_s=uptime,
        battery=_battery(),
    )


def list_processes(limit: int = 15, sort_by: str = "cpu") -> List[Dict[str, Any]]:
    try:
        import psutil
    except ImportError:
        return _list_processes_ps(limit)
    procs = []
    for process in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            info = process.info
            rss = getattr(info.get("memory_info"), "rss", 0) or 0
            procs.append(
                {
                    "pid": info["pid"],
                    "name": info.get("name") or "?",
                    "cpu_percent": info.get("cpu_percent") or 0.0,
                    "rss_mb": round(rss / 2**20, 1),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    key = "rss_mb" if sort_by == "memory" else "cpu_percent"
    procs.sort(key=lambda p: p[key], reverse=True)
    return procs[:limit]


def _list_processes_ps(limit: int) -> List[Dict[str, Any]]:
    try:
        out = subprocess.run(
            ["ps", "-eo", "pid,comm,%cpu,rss", "--sort=-%cpu"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.splitlines()[1 : limit + 1]
        return [
            {"pid": int(parts[0]), "name": parts[1], "cpu_percent": float(parts[2]), "rss_mb": round(int(parts[3]) / 1024, 1)}
            for parts in (line.split(None, 3) for line in out)
            if len(parts) == 4
        ]
    except Exception:
        return []


def network_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {"hostname": socket.gethostname(), "interfaces": {}}
    try:
        import psutil

        addrs = psutil.net_if_addrs()
        for name, entries in addrs.items():
            addresses = [a.address for a in entries if a.family in (socket.AF_INET, socket.AF_INET6)]
            if addresses:
                info["interfaces"][name] = addresses
    except Exception:
        try:
            info["interfaces"]["default"] = [socket.gethostbyname(socket.gethostname())]
        except OSError:
            pass
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=2).close()
        info["internet"] = True
    except OSError:
        info["internet"] = False
    return info


def lan_endpoints(port: int) -> List[str]:
    """Best-effort URLs a phone on the same Wi-Fi could use."""
    urls: List[str] = []
    try:
        import psutil

        for name, entries in psutil.net_if_addrs().items():
            if name.lower().startswith(("lo", "docker", "veth", "br-")):
                continue
            for entry in entries:
                if entry.family == socket.AF_INET and not entry.address.startswith("127."):
                    urls.append(f"http://{entry.address}:{port}")
    except Exception:
        pass
    if not urls:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                urls.append(f"http://{sock.getsockname()[0]}:{port}")
        except OSError:
            pass
    return urls


# ── mutating helpers (explicit tools only) ────────────────────────────────
def kill_process(pid: int, force: bool = False) -> Dict[str, Any]:
    if pid <= 1:
        return {"ok": False, "error": "refusing to kill PID <= 1"}
    if pid == os.getpid():
        return {"ok": False, "error": "refusing to kill myself"}
    try:
        import psutil

        process = psutil.Process(pid)
        name = process.name()
        process.kill() if force else process.terminate()
        return {"ok": True, "pid": pid, "name": name, "signal": "kill" if force else "terminate"}
    except ImportError:
        try:
            os.kill(pid, 9 if force else 15)
            return {"ok": True, "pid": pid, "signal": "kill" if force else "terminate"}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def open_path(path: str) -> Dict[str, Any]:
    target = Path(path).expanduser()
    if not target.exists():
        return {"ok": False, "error": f"path does not exist: {target}"}
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(target)], check=True, timeout=20)
        else:
            subprocess.run(["xdg-open", str(target)], check=True, timeout=20)
        return {"ok": True, "opened": str(target)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def notify(title: str, message: str) -> Dict[str, Any]:
    """Cross-platform desktop notification, best effort, never raises."""
    try:
        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            subprocess.run(["notify-send", title, message], check=False, timeout=10)
            return {"ok": True, "backend": "notify-send"}
        if sys.platform == "darwin":
            script = f'display notification "{message}" with title "{title}"'
            subprocess.run(["osascript", "-e", script], check=False, timeout=10)
            return {"ok": True, "backend": "osascript"}
        if sys.platform.startswith("win"):
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null;"
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                f"$t.GetElementsByTagName('text')[0].AppendChild($t.CreateTextNode('{title}')) | Out-Null;"
                f"$t.GetElementsByTagName('text')[1].AppendChild($t.CreateTextNode('{message}')) | Out-Null;"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Ultron').Show([Windows.UI.Notifications.ToastNotification]::new($t))"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, timeout=15, capture_output=True)
            return {"ok": True, "backend": "toast"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "no notification backend on this platform"}
