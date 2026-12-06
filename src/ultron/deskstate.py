"""Your desktop, saved and put back — as a plan you approve, not a surprise.

Brahma has ``flowstate.py``: it enumerates running user applications, scrapes
Chrome/Edge tab URLs and VS Code workspace folders, and on restore relaunches
everything it recorded. It is genuinely useful and it has one flaw that matters
more the longer you use it: restoring *launches programs*. A saved snapshot from
three months ago knows which executables existed then, not which ones you still
want — and a restore that fires twenty applications because it could is not a
convenience, it is a small accident you have to clean up.

So the shape here is different in one place that everything else follows from:
a snapshot records what was open, and a restore produces a **plan** — an ordered
list of actions with reasons — that runs only when asked. ``restore(apply=True)``
is a separate decision from ``restore()``.

What it records, and why each part is worth the complexity:

* **Applications** by executable path, with the window title, so two instances
  of the same editor are visible as two. Only programs a person starts; the
  system's own services are noise, not a workspace.
* **Browser tabs**, where the browser is willing to say. Chromium keeps its
  session in a ``Current Session`` file, which is a binary format that changes
  between versions — this reads the URLs it can find and says how many it
  found, rather than pretending to parse the format. If the file is locked
  (the browser is running) it reads a copy.
* **Editor folders**, from the process command line, because that is where an
  editor puts the project it was opened on.

What it deliberately does not do: it never kills anything, never writes into
another application's profile, and never claims a tab list it could not read.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import paths

#: Programs that are part of the operating system or of Ultron itself. A
#: workspace of thirty svchost.exe entries is not a workspace.
IGNORE_PROCESSES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "svchost.exe", "fontdrvhost.exe",
    "dwm.exe", "memory compression", "spoolsv.exe", "conhost.exe", "cmd.exe",
    "powershell.exe", "taskhostw.exe", "sihost.exe", "shellexperiencehost.exe",
    "searchindexer.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "lockapp.exe", "applicationframehost.exe", "runtimebroker.exe", "ctfmon.exe",
    "dashost.exe", "securityhealthservice.exe", "msmpeng.exe", "wmiprvse.exe",
    "audiodg.exe", "textinputhost.exe", "tabtip.exe", "explorer.exe",
    "python.exe", "python3", "python", "node.exe", "uvicorn",
    "ultron.exe", "ultron", "brahmaevo.exe",
    # Shells and plumbing. A terminal is a workflow, not a window: reopening
    # one reproduces the program, not the work that was in it.
    "bash", "zsh", "sh", "fish", "dash", "envd", "tail", "grep", "sed", "awk",
    "git", "ssh", "tmux", "screen", "watch", "less", "more", "man", "sudo",
    "sudo.exe", "curl", "wget", "htop", "top", "ps", "kill", "cargo", "rustc",
    "npm", "npx", "yarn", "pnpm", "pip", "pip3", "make", "cmake", "gcc", "clang",
}

#: Browsers keep session state in files, not on the command line. Naming them
#: separately is what lets the report say "I read 12 tabs" or "I could not".
_BROWSERS = {
    "chrome": ("Google", "Chrome"),
    "msedge": ("Microsoft", "Edge"),
    "firefox": ("Mozilla", "Firefox"),
    "brave": ("BraveSoftware", "Brave-Browser"),
    "vivaldi": ("Vivaldi", "Vivaldi"),
}

#: Editors that take a folder as an argument, so the project survives a restart.
_EDITORS = {
    "code.exe": "VS Code", "code": "VS Code",
    "code - insiders.exe": "VS Code Insiders",
    "devenv.exe": "Visual Studio",
    "idea64.exe": "IntelliJ IDEA", "idea": "IntelliJ IDEA",
    "pycharm64.exe": "PyCharm", "pycharm": "PyCharm",
    "sublime_text.exe": "Sublime Text",
    "notepad++.exe": "Notepad++",
}

#: URLs that mean nothing after a restart. A new-tab page is not a task.
_JUNK_URL = re.compile(
    r"^(chrome|edge|brave|vivaldi|devtools|file)://"
    r"|^about:"
    r"|^https?://(www\.)?(google|bing|duckduckgo)\.com/?$"
    r"|^https?://(newtab|start)\.(msn|microsoft)\.com"
    r"|^https?://(localhost|127\.0\.0\.1)(:\d+)?/?$",
    re.I,
)


@dataclass
class AppRecord:
    """One program that was open, in a form that can be reopened."""

    name: str
    exe: str
    title: str = ""
    project: str = ""
    pid: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name, "exe": self.exe, "title": self.title,
            "project": self.project, "pid": self.pid,
        }

    def can_reopen(self) -> bool:
        """A path that no longer exists is not a program you can start."""
        return bool(self.exe) and Path(self.exe).exists()


@dataclass
class Snapshot:
    name: str
    created_at: float = 0.0
    created_str: str = ""
    apps: List[AppRecord] = field(default_factory=list)
    tabs: Dict[str, List[str]] = field(default_factory=dict)
    notes: str = ""
    tabs_read: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "created_at": self.created_at,
            "created_str": self.created_str,
            "apps": [a.to_dict() for a in self.apps],
            "tabs": {k: list(v) for k, v in self.tabs.items()},
            "notes": self.notes,
            "tabs_read": self.tabs_read,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Snapshot":
        return cls(
            name=str(data.get("name", "")),
            created_at=float(data.get("created_at", 0.0)),
            created_str=str(data.get("created_str", "")),
            apps=[AppRecord(**{
                "name": a.get("name", ""), "exe": a.get("exe", ""),
                "title": a.get("title", ""), "project": a.get("project", ""),
                "pid": int(a.get("pid", 0)),
            }) for a in data.get("apps", [])],
            tabs={k: list(v) for k, v in (data.get("tabs") or {}).items()},
            notes=str(data.get("notes", "")),
            tabs_read=bool(data.get("tabs_read", False)),
        )

    def summary(self) -> str:
        parts = [f"{len(self.apps)} app(s)"]
        total_tabs = sum(len(v) for v in self.tabs.values())
        if self.tabs_read:
            parts.append(f"{total_tabs} tab(s)")
        else:
            parts.append("tabs not read")
        if self.notes:
            parts.append(self.notes)
        return ", ".join(parts)


@dataclass
class Action:
    """One thing a restore would do. Kept as data so it can be shown first."""

    kind: str            # "app" | "tabs" | "editor"
    target: str
    reason: str
    skipped: bool = False
    skip_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind, "target": self.target, "reason": self.reason,
            "skipped": self.skipped, "skip_reason": self.skip_reason,
        }

    def describe(self) -> str:
        if self.skipped:
            return f"- skip {self.target} ({self.skip_reason})"
        return f"+ {self.target}  ({self.reason})"


@dataclass
class Plan:
    snapshot: str
    actions: List[Action] = field(default_factory=list)

    @property
    def runnable(self) -> List[Action]:
        return [a for a in self.actions if not a.skipped]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "snapshot": self.snapshot,
            "actions": [a.to_dict() for a in self.actions],
            "runnable": len(self.runnable),
        }

    def describe(self) -> str:
        if not self.actions:
            return f"nothing to restore from '{self.snapshot}'"
        lines = [f"restoring '{self.snapshot}' would:"]
        lines += [f"  {a.describe()}" for a in self.actions]
        skipped = len(self.actions) - len(self.runnable)
        if skipped:
            lines.append(f"{skipped} of {len(self.actions)} will be skipped.")
        return "\n".join(lines)


# ── storage ───────────────────────────────────────────────────────────────
def _store_path() -> Path:
    return paths.ultron_home() / "deskstates.json"


def _load_all() -> Dict[str, Any]:
    path = _store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_all(data: Dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write through a temporary file: a crash mid-write must not destroy the
    # other snapshots, which is the whole point of having them.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save(snapshot: Snapshot) -> None:
    data = _load_all()
    data[snapshot.name] = snapshot.to_dict()
    _save_all(data)


def forget(name: str) -> bool:
    data = _load_all()
    if name not in data:
        return False
    del data[name]
    _save_all(data)
    return True


def stored() -> List[str]:
    return sorted(_load_all())


def load(name: str) -> Optional[Snapshot]:
    data = _load_all()
    if name not in data:
        lowered = name.strip().lower()
        for key, value in data.items():
            if key.lower() == lowered or lowered in key.lower():
                return Snapshot.from_dict(value)
        return None
    return Snapshot.from_dict(data[name])


# ── reading the desktop ───────────────────────────────────────────────────
def _is_user_program(exe: str) -> bool:
    """Installed software rather than the system's own machinery."""
    lowered = exe.lower()
    if not lowered:
        return False
    if re.search(r"(\\windows\\system32|\\windows\\syswow64|/system/library/|/usr/libexec|/usr/sbin/)", lowered):
        return False
    # A binary in a temporary directory is something a build produced a minute
    # ago, not an application someone had open. Recording it puts a path in the
    # snapshot that will be gone by the time the snapshot is restored.
    # Directly in a temp root, not somewhere under it: a checkout of an
    # installed app may legitimately live below a temporary path in a test.
    if re.search(r"^(/tmp/|/var/tmp/|/private/tmp/|.*\\temp\\|.*\\tmp\\)[^/\\]+$", lowered):
        return False
    return any(
        marker in lowered
        for marker in ("program files", "appdata\\local", "appdata\\roaming", "\\users\\",
                       "/applications", "/users/", "/opt", "/snap", "/home/", "/usr/bin/")
    )


def _project_from_cmdline(cmdline: List[str]) -> str:
    """The folder an editor was pointed at, if it was pointed anywhere."""
    for arg in cmdline[1:]:
        if not arg or arg.startswith("-"):
            continue
        candidate = Path(arg.strip('"'))
        try:
            if candidate.is_dir():
                return str(candidate)
        except OSError:
            continue
    return ""


def running_apps() -> List[AppRecord]:
    """Programs a person would recognise as "what I had open"."""
    found: List[AppRecord] = []
    seen: set[tuple[str, int]] = set()
    try:
        import psutil
    except Exception:
        return found

    for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            info = proc.info
            name = (info.get("name") or "").lower()
            exe = info.get("exe") or ""
            if not name or name in IGNORE_PROCESSES or not _is_user_program(exe):
                continue
            key = (exe, info.get("pid") or 0)
            if key in seen:
                continue
            seen.add(key)
            cmdline = info.get("cmdline") or []
            title = ""
            try:
                title = proc.name()
            except Exception:
                title = name
            found.append(
                AppRecord(
                    name=name, exe=exe, title=title,
                    project=_project_from_cmdline(cmdline), pid=info.get("pid") or 0,
                )
            )
        except Exception:
            continue
    return found


def _copy_if_locked(path: Path) -> Optional[Path]:
    """Read a file another process holds open.

    Chromium keeps its session file locked while running, which is exactly when
    a snapshot is most useful. Copying it is the only way to read it without
    asking the user to close the browser.
    """
    if not path.is_file():
        return None
    try:
        with open(path, "rb"):
            pass
        return path
    except OSError:
        pass
    try:
        handle, tmp_name = tempfile.mkstemp(suffix=".session")
        os.close(handle)
        shutil.copyfile(path, tmp_name)
        return Path(tmp_name)
    except OSError:
        return None


def _chrome_profile_dirs() -> List[Path]:
    """Directories a Chromium session file could be in, for the browser asked.

    Kept apart from the parser so the parser can be tested on one machine and
    the bookkeeping stays where the platform differences actually live.
    """
    home = Path.home()
    if os.name == "nt":
        return [Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))]
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support"]
    return [home / ".config"]


def _read_chromium_tabs(browser: str) -> List[str]:
    """URLs from a Chromium session file.

    The format is an internal one that changes between versions. Rather than
    write a parser that will be wrong in six months, this scans for printable
    URL strings and filters them. It reports what it found, and the report says
    when it found nothing — a tab list that is quietly empty is worse than one
    that admits it could not read the file.
    """
    brand, folder = _BROWSERS.get(browser, ("", ""))
    if not folder:
        return []

    candidates: List[Path] = []
    for root in _chrome_profile_dirs():
        base = root / brand / folder
        candidates += [
            base / "Default" / "Sessions" / "Current Session",
            base / "Default" / "Current Session",
        ]
    urls: List[str] = []
    for candidate in candidates:
        source = _copy_if_locked(candidate)
        if not source:
            continue
        try:
            raw = source.read_bytes()
        except OSError:
            continue
        finally:
            if source != candidate:
                source.unlink(missing_ok=True)
        for match in re.finditer(rb"https?://[ -~]{8,2000}", raw):
            text = match.group(0).decode("utf-8", "ignore")
            # The session is a length-prefixed record; the URL stops at the
            # first control character. Trimming here is what keeps the list
            # from containing half of the next field.
            text = text.split("\x00")[0].rstrip("\"'<>,;:)")
            if _JUNK_URL.search(text):
                continue
            if text not in urls:
                urls.append(text)
        break
    return urls[:500]


def browser_tabs(browsers: Iterable[str] = ("chrome", "msedge", "brave")) -> tuple[Dict[str, List[str]], bool]:
    """Tabs per browser, and whether any browser was readable at all."""
    found: Dict[str, List[str]] = {}
    read_anything = False
    for browser in browsers:
        if browser not in _BROWSERS:
            continue
        tabs = _read_chromium_tabs(browser)
        if tabs:
            found[browser] = tabs
            read_anything = True
    return found, read_anything


# ── snapshot and restore ──────────────────────────────────────────────────
def snapshot(name: str = "default", notes: str = "", read_tabs: bool = True) -> Snapshot:
    """Record the desktop as it is now, and save it under a name."""
    apps = running_apps()
    tabs: Dict[str, List[str]] = {}
    tabs_read = False
    if read_tabs:
        tabs, tabs_read = browser_tabs()
    snap = Snapshot(
        name=name.strip() or "default",
        created_at=time.time(),
        created_str=time.strftime("%Y-%m-%d %H:%M:%S"),
        apps=apps,
        tabs=tabs,
        notes=notes,
        tabs_read=tabs_read,
    )
    save(snap)
    return snap


def plan(name: str) -> Optional[Plan]:
    """What restoring this snapshot would do — without doing any of it."""
    snap = load(name)
    if snap is None:
        return None
    result = Plan(snapshot=snap.name)

    for app in snap.apps:
        if not app.exe:
            result.actions.append(
                Action("app", app.name, "reopen", skipped=True, skip_reason="no executable path recorded")
            )
            continue
        if not app.can_reopen():
            result.actions.append(
                Action("app", app.exe, "reopen", skipped=True, skip_reason="the program is no longer installed here")
            )
            continue
        if app.project:
            result.actions.append(Action("editor", f'{app.exe} "{app.project}"', f'{app.title} on {app.project}'))
        else:
            result.actions.append(Action("app", app.exe, f'{app.title} was open'))

    for browser, urls in snap.tabs.items():
        if not urls:
            continue
        result.actions.append(
            Action("tabs", browser, f"{len(urls)} tab(s) recorded — opening them is one action you can decline")
        )

    if not snap.tabs_read:
        result.actions.append(
            Action("tabs", "browser session", "not recorded", skipped=True,
                   skip_reason="the browser's session file could not be read when the snapshot was taken")
        )
    return result


def _launch(command: List[str]) -> bool:
    """Start a program without a console window and without waiting for it."""
    kwargs: Dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x00000008
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(command, **kwargs)
        return True
    except (OSError, ValueError):
        return False


def restore(name: str, apply: bool = False) -> tuple[Plan, List[str]]:
    """Return the plan, and run it only when ``apply`` is true.

    The two are deliberately separate arguments rather than one function that
    asks: a caller that cannot ask (the agent, a cron-like routine) gets the
    plan and must make a second, explicit call to launch anything.
    """
    result = plan(name)
    if result is None:
        return Plan(snapshot=name), [f"no snapshot called '{name}'"]
    if not apply:
        return result, [result.describe()]

    log: List[str] = []
    for action in result.runnable:
        if action.kind == "tabs":
            urls = load(name).tabs.get(action.target, []) if load(name) else []
            if urls:
                ok = _launch([action.target, *urls]) or _launch(["open", *urls])
                log.append(f"opened {len(urls)} tab(s) in {action.target}" if ok
                           else f"could not start {action.target}")
            continue
        command = [action.target] if action.kind == "app" else _split_target(action.target)
        if not command:
            log.append(f"skipped malformed action {action.target}")
            continue
        log.append(f"started {command[0]}" if _launch(command) else f"could not start {command[0]}")
    return result, log


def _split_target(target: str) -> List[str]:
    """Turn ``C:\\Path\\app.exe "D:\\project"`` back into an argv.

    The quoted second half is optional, and so is the extension: an editor on
    Windows is ``Code.exe`` and on Linux it is ``code``. Matching only ``.exe``
    silently returned the whole string as one command, which launches nothing.
    """
    match = re.match(r'^(.*?)\s+"(.*)"$', target)
    if match:
        return [match.group(1), match.group(2)]
    return [target]


def summary(name: Optional[str] = None) -> str:
    """One screen: what is stored, and what it contains."""
    names = stored() if name is None else [name]
    if not names:
        return "no desktop snapshots saved"
    lines: List[str] = []
    for item in names:
        snap = load(item)
        if snap is None:
            lines.append(f"  {item}: missing")
            continue
        lines.append(f"  {snap.name}  ({snap.created_str})  {snap.summary()}")
    return "\n".join(lines)
