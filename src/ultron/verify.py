"""Did it actually happen? Check the world, not the return value.

A tool that returns ``{"ok": true}`` has told you that it did not raise. It has
not told you that the file exists, that the process is gone, that the port is
listening, or that memory was freed. Those are different claims, and only the
second one is worth reporting to a person.

Brahma's ``execution_reflection`` has this idea and points it at RAM and
processes. This points it at whatever the action was *about* — and, more
importantly, at what can be checked cheaply and honestly.

**The rule this module exists to enforce: a check that cannot be made says so.**
It does not return "probably fine". An unverifiable action is reported as
unverified, which is a fact, rather than verified, which would be a lie. That is
the difference between a system that can be trusted with autonomy and one that
merely sounds confident.
"""

from __future__ import annotations

import logging
import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class Verification:
    """What could be established about one action."""

    checked: bool
    verified: bool = False
    detail: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "checked": self.checked,
            "verified": self.verified,
            "detail": self.detail,
            "evidence": self.evidence,
        }

    @property
    def unverified(self) -> bool:
        return not self.checked

    def line(self) -> str:
        if not self.checked:
            return f"nie sprawdzono: {self.detail}"
        return ("potwierdzone: " if self.verified else "NIE potwierdzone: ") + self.detail


@dataclass
class Check:
    """A named check with the evidence it gathered."""

    name: str
    passed: Optional[bool]
    detail: str
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "evidence": self.evidence,
        }


# ── individual probes ──────────────────────────────────────────────────────
#
# Each probe returns a Check, or None when it cannot answer. None means "I do
# not know", which is passed through rather than guessed at.


def path_exists(path: str) -> Check:
    if "\x00" in path:
        # pathlib's exists() swallows the NUL and answers "no", which would be a
        # fabricated verdict. A path that cannot be a path is not a fact about
        # the world.
        return Check("path_exists", None, f"to nie jest poprawna ścieżka: {path!r}")
    try:
        exists = Path(path).expanduser().exists()
        kind = "katalog" if exists and Path(path).expanduser().is_dir() else "plik"
        return Check(
            "path_exists",
            exists,
            f"{kind} {'istnieje' if exists else 'nie istnieje'}: {path}",
            {"path": path, "exists": exists},
        )
    except Exception as exc:  # a bad path is not a verdict about the world
        return Check("path_exists", None, f"nie da się sprawdzić {path!r}: {exc}")


def file_size(path: str, expected: int, tolerance: int = 0) -> Check:
    """Whether a file exists and is the size it should be.

    ``path_exists`` answers the easy half. A truncated write — disk full, an
    interrupted process, a text-mode mismatch — leaves the file present and
    wrong, and "the file is there" would report that as a success. Knowing the
    size is what turns a claim into a check.
    """
    probe = path_exists(path)
    if probe.passed is not True:
        return Check("file_size", False if probe.passed is False else None, probe.detail,
                     {"path": path, "exists": probe.passed})
    try:
        actual = Path(path).expanduser().stat().st_size
    except Exception as exc:
        return Check("file_size", None, f"nie da się zmierzyć {path!r}: {exc}")
    ok = abs(actual - expected) <= tolerance
    return Check(
        "file_size",
        ok,
        f"{path}: {actual} B, oczekiwano {expected} B" + ("" if ok else " — NIEZGODNE"),
        {"path": path, "actual": actual, "expected": expected},
    )


def path_absent(path: str) -> Check:
    probe = path_exists(path)
    if probe.passed is None:
        return Check("path_absent", None, probe.detail)
    return Check(
        "path_absent",
        not probe.passed,
        f"{'usunięty' if not probe.passed else 'NADAL istnieje'}: {path}",
        probe.evidence,
    )


def port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> Check:
    """Whether something accepts connections on ``port``.

    Tries to connect rather than to bind: bind says the port is free, which is
    the opposite question.
    """
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return Check(
                "port_listening",
                True,
                f"port {port} przyjmuje połączenia",
                {"port": port, "host": host},
            )
    except (ConnectionRefusedError, socket.timeout, OSError) as exc:
        return Check(
            "port_listening",
            False,
            f"port {port} nie odpowiada ({type(exc).__name__})",
            {"port": port, "host": host},
        )


def port_closed(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> Check:
    probe = port_listening(port, host, timeout)
    return Check(
        "port_closed",
        not probe.passed,
        f"port {port} {'zamknięty' if not probe.passed else 'NADAL otwarty'}",
        probe.evidence,
    )


def process_running(pid: int) -> Check:
    """Whether ``pid`` is alive. Uses a signal-0 probe, which asks without acting."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return Check("process_running", False, f"proces {pid} nie żyje", {"pid": pid})
    except OSError as exc:
        # Windows has no ESRCH: asking about a pid that cannot exist raises
        # OSError with WinError 87 ("the parameter is incorrect"). That is the
        # same answer as "no such process", not a probe that failed.
        if getattr(exc, "winerror", None) == 87 or exc.errno == 22:
            return Check("process_running", False, f"proces {pid} nie istnieje", {"pid": pid})
        return Check("process_running", None, f"nie da się sprawdzić procesu {pid}: {exc}")
    except PermissionError:
        # It exists; we simply may not signal it.
        return Check("process_running", True, f"proces {pid} żyje (bez prawa sygnału)", {"pid": pid})
    except Exception as exc:
        return Check("process_running", None, f"nie da się sprawdzić procesu {pid}: {exc}")
    return Check("process_running", True, f"proces {pid} żyje", {"pid": pid})


def process_gone(pid: int) -> Check:
    probe = process_running(pid)
    if probe.passed is None:
        return Check("process_gone", None, probe.detail)
    return Check(
        "process_gone",
        not probe.passed,
        f"proces {pid} {'zakończony' if not probe.passed else 'NADAL działa'}",
        probe.evidence,
    )


def memory_freed(before_mb: float, threshold_mb: float = 1.0) -> Check:
    """Whether free memory rose by a meaningful amount since ``before_mb``.

    Deliberately conservative: memory moves for reasons unrelated to the action,
    so a small change is not evidence of anything.
    """
    try:
        from . import system

        after = float(system.snapshot().memory.get("available_mb") or 0)
    except Exception as exc:
        return Check("memory_freed", None, f"nie da się odczytać pamięci: {exc}")
    delta = round(after - before_mb, 1)
    passed = delta >= threshold_mb
    return Check(
        "memory_freed",
        passed,
        f"wolna pamięć {before_mb:.0f} → {after:.0f} MB ({delta:+.0f})",
        {"before_mb": before_mb, "after_mb": after, "delta_mb": delta},
    )


# ── composition ────────────────────────────────────────────────────────────


def verify(checks: List[Check], *, require_all: bool = True) -> Verification:
    """Combine probes into one verdict.

    ``require_all`` is the honest default: two checks that disagree are not a
    partial success, they are a contradiction someone should look at.
    """
    usable = [c for c in checks if c.passed is not None]
    if not usable:
        reasons = "; ".join(c.detail for c in checks) or "brak sprawdzeń"
        return Verification(checked=False, detail=reasons)
    if require_all:
        verified = all(c.passed for c in usable)
    else:
        verified = any(c.passed for c in usable)
    # Every check appears in the detail, including the ones that could not
    # answer: silence about a gap reads as coverage.
    detail = "; ".join(c.detail for c in checks)
    return Verification(
        checked=True,
        verified=verified,
        detail=detail,
        evidence={"checks": [c.to_dict() for c in checks]},
    )


def verify_after(action: str, result: Any, *, timeout_s: float = 0.0) -> Verification:
    """Check the outcome of a dispatched action, when the action says how.

    A tool can report its own post-condition by returning ``{"verify": {...}}``
    — a small spec, not a callable, so nothing arbitrary runs here. Recognised
    keys:

    ``{"path": p}`` / ``{"size_bytes": n, "path": p}`` / ``{"absent": p}``
    / ``{"port": n}`` / ``{"closed_port": n}``
    / ``{"pid": n}`` / ``{"gone_pid": n}`` / ``{"memory_before_mb": n}``

    Anything else, and the verdict is "unverified" — which is the truth, and is
    reported as such instead of being rounded up to success.
    """
    if timeout_s:
        time.sleep(min(timeout_s, 10.0))
    if not isinstance(result, dict):
        return Verification(checked=False, detail="akcja nie podała warunku do sprawdzenia")
    spec = result.get("verify")
    if not isinstance(spec, dict) or not spec:
        return Verification(checked=False, detail="akcja nie podała warunku do sprawdzenia")

    checks: List[Check] = []
    for key, value in spec.items():
        try:
            if key == "path":
                checks.append(path_exists(str(value)))
            elif key == "size_bytes":
                # Read the path from the same spec: a size with no file to
                # measure is a malformed spec, not an unverified success.
                checks.append(
                    file_size(str(spec.get("path", "")), int(value))
                    if spec.get("path")
                    else Check("file_size", None, "size_bytes bez path")
                )
            elif key == "absent":
                checks.append(path_absent(str(value)))
            elif key == "port":
                checks.append(port_listening(int(value)))
            elif key == "closed_port":
                checks.append(port_closed(int(value)))
            elif key == "pid":
                checks.append(process_running(int(value)))
            elif key == "gone_pid":
                checks.append(process_gone(int(value)))
            elif key == "memory_before_mb":
                checks.append(memory_freed(float(value)))
            else:
                checks.append(Check(str(key), None, f"nieznany warunek {key!r}"))
        except Exception as exc:
            checks.append(Check(str(key), None, f"sprawdzenie {key!r} zawiodło: {exc}"))

    if not checks:
        return Verification(checked=False, detail="akcja nie podała warunku do sprawdzenia")
    return verify(checks)


def probe(spec: Dict[str, Any]) -> Verification:
    """Verify a bare spec, for callers that have no action result to read."""
    return verify_after("", {"verify": spec})


def summarise(verifications: List[Verification]) -> str:
    """One line per action, for a report."""
    if not verifications:
        return "nic nie sprawdzono"
    confirmed = sum(1 for v in verifications if v.verified)
    unverified = sum(1 for v in verifications if v.unverified)
    return f"{confirmed} potwierdzonych, {len(verifications) - confirmed - unverified} niepotwierdzonych, {unverified} bez sprawdzenia"
