"""Save where you were, and put it back — the honest version.

The watcher has offered "zapisz stan pracy" since it was written, and nothing
answered it. Brahma's ``flowstate.py`` is the answer there: 470 lines that read
every window title on Windows, match them against a list of known applications,
and relaunch them. It works, and it is the wrong shape for this codebase, twice
over:

* Window titles are content. "Save my workspace" must not quietly become "record
  every document I had open". Brahma's version reads titles to guess the app;
  here the applications are **named** by the caller instead.
* Restoring by relaunching a list of guessed processes produces a desktop that
  looks similar and a working set that is not the same.

So a workspace here is what we can actually honour: web pages, files, folders,
applications and commands — a declarative record that can be printed, reviewed,
edited, and refused. It restores by launching exactly those things and by
**reporting what it could not reopen**, because a restore that silently drops
half of it is worse than one that says so.

Nothing is captured automatically. ``capture()`` takes the list you give it.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: What a workspace entry can be. Deliberately closed: an unknown kind is a
#: refusal, not a guess, because restoring a guess runs something.
KINDS = ("url", "path", "app", "command")


@dataclass
class Entry:
    """One thing to reopen."""

    kind: str
    target: str
    label: str = ""
    """What a person would call this. Optional; the target is always shown."""
    args: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def describe(self) -> str:
        return self.label or self.target


@dataclass
class Workspace:
    name: str
    entries: List[Entry] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "entries": [e.to_dict() for e in self.entries],
            "created_at": self.created_at,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Workspace":
        entries = [
            Entry(
                kind=str(raw.get("kind", "")),
                target=str(raw.get("target", "")),
                label=str(raw.get("label", "")),
                args=[str(a) for a in raw.get("args", [])],
            )
            for raw in data.get("entries", [])
        ]
        return cls(
            name=str(data.get("name", "")),
            entries=entries,
            created_at=float(data.get("created_at", time.time())),
            note=str(data.get("note", "")),
        )


class WorkspaceError(ValueError):
    """The workspace cannot be understood, or cannot be saved."""


# ── validation ─────────────────────────────────────────────────────────────


def validate(entries: List[Entry]) -> List[Entry]:
    """Refuse what cannot be restored, before anything is saved.

    A workspace with a broken entry is a promise that will fail at the worst
    possible moment — tomorrow morning, when the person is trying to get back to
    work. It is refused now, when fixing it is easy.
    """
    clean: List[Entry] = []
    for index, entry in enumerate(entries, start=1):
        if entry.kind not in KINDS:
            raise WorkspaceError(
                f"wpis {index}: nieznany rodzaj {entry.kind!r}; dozwolone: {', '.join(KINDS)}"
            )
        if not entry.target.strip():
            raise WorkspaceError(f"wpis {index} ({entry.kind}): pusty cel")
        if entry.kind == "url" and not entry.target.startswith(("http://", "https://")):
            raise WorkspaceError(
                f"wpis {index}: adres {entry.target!r} nie zaczyna się od http(s)://"
            )
        if entry.kind == "path":
            # A path that does not exist now will not exist tomorrow either, and
            # a restore that reports three missing files is a restore nobody
            # trusts. Warn at save time instead.
            if not Path(entry.target).expanduser().exists():
                raise WorkspaceError(f"wpis {index}: ścieżka nie istnieje: {entry.target}")
        clean.append(entry)
    if not clean:
        raise WorkspaceError("pusty stan pracy nie jest stanem pracy")
    return clean


# ── storage ────────────────────────────────────────────────────────────────


def _store_dir() -> Path:
    from .paths import ultron_home

    path = ultron_home() / "workspaces"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_name(name: str) -> str:
    """A filename that a person can recognise: words joined by single hyphens."""
    words = "".join(c if (c.isalnum() or c in "-_ ") else " " for c in name).split()
    if not words:
        raise WorkspaceError("nazwa stanu pracy musi mieć litery albo cyfry")
    return "-".join(words).lower()


def save(workspace: Workspace) -> Path:
    """Write a workspace to disk. Refuses an invalid one."""
    workspace.entries = validate(workspace.entries)
    target = _store_dir() / f"{_safe_name(workspace.name)}.json"
    target.write_text(
        json.dumps(workspace.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


def load(name: str) -> Workspace:
    path = _store_dir() / f"{_safe_name(name)}.json"
    if not path.is_file():
        raise WorkspaceError(f"nie ma stanu pracy o nazwie {name!r}")
    try:
        return Workspace.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise WorkspaceError(f"plik stanu pracy jest uszkodzony: {exc}") from exc


def list_saved() -> List[Dict[str, Any]]:
    out = []
    for path in sorted(_store_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append(
            {
                "name": data.get("name", path.stem),
                "entries": len(data.get("entries", [])),
                "created_at": data.get("created_at"),
            }
        )
    return out


def delete(name: str) -> bool:
    path = _store_dir() / f"{_safe_name(name)}.json"
    if path.is_file():
        path.unlink()
        return True
    return False


# ── restore ────────────────────────────────────────────────────────────────


def _open_url(url: str) -> None:
    import webbrowser

    if not webbrowser.open(url):
        raise RuntimeError("nie udało się otworzyć przeglądarki")


def _open_path(path: str) -> None:
    target = Path(path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"nie ma już {target}")
    if sys.platform.startswith("win"):
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def _launch_app(entry: Entry) -> None:
    # app_launch resolves names, paths and URLs per platform; reusing it means a
    # restore behaves exactly like the user typing the same command.
    from .skills.builtin.app_launch.skill import execute as launch

    result = launch(target=entry.target)
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(str(result["error"]))


def _run_command(entry: Entry) -> None:
    argv = [entry.target, *entry.args]
    if shutil.which(argv[0]) is None:
        raise FileNotFoundError(f"nie ma polecenia {argv[0]!r} w PATH")
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def restore(
    workspace: Workspace,
    *,
    dry_run: bool = True,
    opener: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Reopen everything, or say what would happen.

    ``dry_run`` defaults to **True**: reopening a dozen windows is disruptive and
    is not something to do because a function was called. The caller — the user,
    through the skill — passes ``dry_run=False``.

    Returns what reopened, what was skipped, and what failed, by name. Partial
    success is reported as partial, never rounded up.
    """
    handlers = {
        "url": _open_url,
        "path": _open_path,
        "app": _launch_app,
        "command": _run_command,
    }
    if opener is not None:
        handlers.update(opener)

    opened: List[str] = []
    skipped: List[Dict[str, str]] = []
    failed: List[Dict[str, str]] = []

    for entry in workspace.entries:
        if dry_run:
            skipped.append({"entry": entry.describe(), "why": "próba na sucho"})
            continue
        try:
            if entry.kind == "url":
                handlers["url"](entry.target)
            elif entry.kind == "path":
                handlers["path"](entry.target)
            elif entry.kind == "app":
                handlers["app"](entry)
            elif entry.kind == "command":
                handlers["command"](entry)
            else:  # validate() refuses these, so reaching here is a bug
                skipped.append({"entry": entry.describe(), "why": f"nieznany rodzaj {entry.kind}"})
                continue
            opened.append(entry.describe())
        except Exception as exc:
            failed.append({"entry": entry.describe(), "why": f"{type(exc).__name__}: {exc}"})

    return {
        "ok": not failed,
        "complete": not failed and not skipped,
        "dry_run": dry_run,
        "opened": opened,
        "skipped": skipped,
        "failed": failed,
        "summary": _summarise(workspace.name, opened, skipped, failed, dry_run),
    }


def _summarise(
    name: str, opened: List[str], skipped: List[Dict[str, str]], failed: List[Dict[str, str]], dry_run: bool
) -> str:
    if dry_run:
        return f'Stan "{name}": próba na sucho — otworzyłoby się {len(opened) + len(skipped)} pozycji.'
    parts = [f'Stan "{name}": otwarto {len(opened)}']
    if skipped:
        parts.append(f"pominięto {len(skipped)}")
    if failed:
        parts.append(f"nie udało się {len(failed)}: " + "; ".join(f["entry"] for f in failed[:3]))
    return ", ".join(parts) + "."
