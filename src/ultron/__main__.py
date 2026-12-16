"""Entry point. Deliberately tiny, and deliberately first.

Everything in ``ultron.cli`` — the parser, the settings loader, the skill
registry, ten modules of dependencies — is imported at module import time.
That is why the boot sentry cannot live in there: the failure it exists to
repair is usually an import that no longer works, and code that cannot be
imported cannot run its own rescue.

So this file imports almost nothing and runs two things in order:

1. ``bootsentry.check_and_recover()`` — if the previous run died before it
   finished starting, and a patch had just been applied, undo the patch.
2. ``cli.main()`` — the program, now hopefully in a state that imports.

Neither step may raise past this point. A traceback here is a window that
closes on a double-click with nothing on screen, which is the worst failure
this product can have.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path


def _configure_logging() -> None:
    """Errors and exceptions have a file to live in before anything runs."""
    try:
        from .logging_setup import configure_logging

        configure_logging()
    except Exception:
        pass  # the log is evidence, never a dependency


def _recover() -> str:
    """Run the boot check. Returns a line to print, or an empty string.

    Imported inside the function so that a broken ``bootsentry`` cannot stop
    the program from starting: the sentry is a rescue, not a dependency.
    """
    try:
        from . import bootsentry

        recovery = bootsentry.check_and_recover()
        bootsentry.note_start()
        return recovery.message if recovery.did_something else ""
    except Exception:
        # The sentry failing must never be the reason Ultron does not start.
        return ""


def _report_crash(exc: BaseException) -> None:
    """Leave a record a person can read, and try to put something on screen."""
    details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    # Told to the frozen entry point, which has its own last-resort reporter:
    # one crash should produce one record, not two copies of the same traceback
    # in the same log. Set on the exception because that is what travels.
    try:
        exc._ultron_reported = True  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        from . import bootsentry

        path = bootsentry.write_fatal_log(details)
    except Exception:
        path = None

    if path is not None:
        sys.stderr.write(f"\nUltron crashed while starting.\n{details}\nWrote {path}\n")
    else:
        sys.stderr.write(f"\nUltron crashed while starting.\n{details}\n")

    # `ultron.log` is only written here when stderr is *not* already that file.
    # A packaged build points stderr at ultron.log before anything imports, so
    # writing details again poured the same traceback in twice — the duplicated
    # block in the crash dialog users sent. The comment this replaces called the
    # second copy "for the case where nobody saw the window", which was true of
    # a console build and false of the only build that has a window at all.
    log_path = None
    try:
        from . import paths

        log_path = paths.ultron_home() / "ultron.log"
    except Exception:
        log_path = None

    same_file = False
    if log_path is not None:
        try:
            err = sys.stderr
            same_file = err is not None and Path(getattr(err, "name", "")).resolve() == log_path.resolve()
        except Exception:
            same_file = False

    if log_path is not None and not same_file:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.open("a", encoding="utf-8").write(details)
        except Exception as exc:
            # The traceback is already on stderr above. If even the log fails,
            # the failure itself is the last useful thing we have.
            sys.stderr.write(f"(could not append to ultron.log: {exc})\n")

    # Last resort on Windows: a double-clicked console program that exits with
    # a traceback shows nothing at all, so the window closes on a mystery.
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
                None,
                f"Ultron could not start.\n\n{details[-1200:]}",
                "Ultron",
                0x10,
            )
        except Exception:
            pass


def _run_cli() -> int:
    """Import and run the CLI, in a place a caller can try twice."""
    from .cli import main as cli_main

    result = cli_main()
    return result if isinstance(result, int) else 0


def main() -> int:
    """Start Ultron. Reads ``sys.argv``, which the frozen entry point sets.

    No ``argv`` parameter on purpose: `_run_cli` is monkeypatched by the boot
    sentry tests, and a signature change here broke them for a reason that had
    nothing to do with what those tests check. The entry point sets sys.argv
    instead, which works because `cli.main` reads it when given no argument.
    """
    _configure_logging()
    notice = _recover()
    if notice:
        # Said out loud on purpose. A program that quietly rewrites its own
        # source at startup is indistinguishable from one being tampered with.
        print(f"boot: {notice}", file=sys.stderr)

    try:
        code = _run_cli()
    except SystemExit as done:
        # `--version` and `--help` leave through SystemExit(0), and argparse
        # raises SystemExit(2) for a usage error. Neither is a crash: logging
        # them as one would fill the log with "Ultron crashed while starting"
        # every time somebody asked which version they have, and would make the
        # boot sentry think the last start failed.
        code = done.code
    except BaseException as exc:  # noqa: BLE001 - a crash here must still be logged
        # Record the crash *before* deciding whether to try the rescue, because
        # the rescue reads "the previous run crashed" from that record. Without
        # this the first start fails, the user sees a traceback, and the fix
        # waits for a second start that they have no reason to attempt.
        _report_crash(exc)
        recovered = _recover()
        if not recovered:
            return 1
        print(f"boot: {recovered}", file=sys.stderr)
        print("boot: restarting once with the patch rolled back.", file=sys.stderr)
        try:
            code = _run_cli()
        except BaseException as again:  # noqa: BLE001
            # Twice is enough. A third attempt would be a loop pretending to be
            # persistence.
            _report_crash(again)
            return 1

    try:
        from . import bootsentry

        bootsentry.note_started_ok()
    except Exception:
        pass
    return code if isinstance(code, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
