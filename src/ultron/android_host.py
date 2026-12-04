"""Runs inside the APK: the agent, on the phone, with no computer involved.

Chaquopy calls :func:`start`, which builds the same object graph the desktop
uses — same skills, same memory, same permissions file — and serves the PWA from
127.0.0.1. The difference is the platform layer: :class:`AndroidBridge` provides
the capabilities Android can give a Python process, so the built-in skills work
here too instead of degrading to errors.

What Android can and cannot do is stated honestly, because a capability that
silently fails is worse than one that explains itself:

* Battery, storage, model, Android version — yes, via the standard library and
  ``java.lang``/``android.os`` classes exposed through JNI.
* Files in the app's own storage and shared Downloads — yes, once the setup
  screen granted it.
* Office documents — yes, ``python-docx``/``openpyxl``/``python-pptx`` are
  pure Python; PDF needs ``fpdf2``, also pure Python.
* Screen reading and tapping — only through the AccessibilityService, which the
  user enabled from Android Settings.
* Launching a *desktop* app — not applicable; launching an Android intent is.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any, Dict, List

BRIDGE_ERROR = "Android UI bridge is unavailable (accessibility service not enabled)"


class AndroidBridge:
    """Thin wrapper over the JVM so the rest of the code stays platform-neutral."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self._context = None
        self._service = None
        try:  # only inside Chaquopy
            from java import jclass  # type: ignore

            activity = jclass("org.chaquo.python.android.PyApplication")
            context = jclass("android.app.ActivityThread").currentApplication()
            self._context = context or activity
            self._service = jclass("dev.ultron.app.UltronAccessibilityService")
        except Exception:
            self._context = None
            self._service = None

    # ── telemetry ───────────────────────────────────────────────────────
    def device(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "platform": "android",
            "hostname": socket.gethostname(),
            "home": str(self.home),
        }
        if not self._context:
            return info
        try:
            from java import jclass  # type: ignore

            version = jclass("android.os.Build$VERSION")
            build = jclass("android.os.Build")
            info.update({
                "android": str(version.RELEASE),
                "sdk": int(version.SDK_INT),
                "model": str(build.MODEL),
                "manufacturer": str(build.MANUFACTURER),
            })
            battery = jclass("android.os.BatteryManager")
            manager = self._context.getSystemService("batterymanager")
            info["battery_percent"] = int(manager.getIntProperty(battery.EXTRA_LEVEL))
            info["charging"] = bool(manager.isCharging())
            storage = jclass("android.os.StatFs")
            stats = storage(str(self._context.getFilesDir().getAbsolutePath()))
            free = int(stats.getAvailableBlocksLong()) * int(stats.getBlockSizeLong())
            total = int(stats.getBlockCountLong()) * int(stats.getBlockSizeLong())
            info["storage"] = {"free_gb": round(free / 1e9, 1), "total_gb": round(total / 1e9, 1)}
        except Exception as exc:
            info["detail_error"] = f"{type(exc).__name__}: {exc}"
        return info

    # ── UI control ──────────────────────────────────────────────────────
    def enabled(self) -> bool:
        if not self._service:
            return False
        try:
            return bool(self._service.screenSummary()) and "not enabled" not in str(self._service.screenSummary())
        except Exception:
            return False

    def screen(self) -> Dict[str, Any]:
        if not self._service:
            return {"error": BRIDGE_ERROR}
        try:
            return json.loads(str(self._service.screenSummary()))
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def tap(self, label: str) -> Dict[str, Any]:
        if not self._service:
            return {"error": BRIDGE_ERROR}
        try:
            return {"ok": bool(self._service.tapLabel(label))}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def global_action(self, action: str) -> Dict[str, Any]:
        if not self._service:
            return {"error": BRIDGE_ERROR}
        try:
            return {"ok": bool(self._service.globalAction(action))}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # ── Android intents ─────────────────────────────────────────────────
    def open_intent(self, target: str) -> Dict[str, Any]:
        """Open a URL or another app on the phone."""
        if not self._context:
            return {"error": "no Android context"}
        try:
            from java import jclass  # type: ignore

            intent_cls = jclass("android.content.Intent")
            uri = jclass("android.net.Uri").parse(target)
            intent = intent_cls(intent_cls.ACTION_VIEW, uri)
            self._context.startActivity(intent.addFlags(intent_cls.FLAG_ACTIVITY_NEW_TASK))
            return {"opened": target}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def list_apps(self, limit: int = 40) -> List[Dict[str, str]]:
        if not self._context:
            return []
        try:
            manager = self._context.getPackageManager()
            intent_cls = self.class_for("android.content.Intent")
            intent = intent_cls(intent_cls.ACTION_MAIN).addCategory(intent_cls.CATEGORY_LAUNCHER)
            resolved = manager.queryIntentActivities(intent, 0)
            apps = []
            for index, row in enumerate(resolved):
                if index >= limit:
                    break
                apps.append({
                    "label": str(row.loadLabel(manager)),
                    "package": str(row.activityInfo.packageName),
                })
            return apps
        except Exception:
            return []

    @staticmethod
    def class_for(name: str):
        from java import jclass  # type: ignore

        return jclass(name)


def build_run_task(ultron: Any):
    """Adapt the agent to the companion server's callback shape."""

    def run_task(task: str, context: Dict[str, Any]) -> Dict[str, Any]:
        turn = ultron.agent.chat(task, [])
        return {"text": turn.text, "events": turn.events, "elapsed_s": round(turn.elapsed_s, 2)}

    return run_task


_servers: List[Any] = []


def start(files_dir: str = "") -> int:
    """Called from Kotlin. Returns the port the PWA is served on."""
    home = Path(files_dir or os.environ.get("ULTRON_HOME") or "/data/data/dev.ultron.app/files")
    os.environ.setdefault("ULTRON_HOME", str(home))
    os.environ.setdefault("ULTRON_HEADLESS", "1")   # no desktop screen to capture
    home.mkdir(parents=True, exist_ok=True)

    from .bootstrap import build_ultron
    from .companion import CompanionServer

    ultron = build_ultron()
    bridge = AndroidBridge(home)
    ultron.android = bridge           # skills that care can find it

    server = CompanionServer(build_run_task(ultron), host="127.0.0.1", port=8770)
    server.start()
    _servers.append(server)
    return server.port
