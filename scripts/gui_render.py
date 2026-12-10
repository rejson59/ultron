"""Render the window, and if it cannot, write down why in a file that travels.

The CI log endpoint and the artifact store are both behind hosts a restricted
environment may not reach, so a traceback printed to the log is a traceback
nobody reads. Writing it into ``site/assets/gui-error.txt`` and committing it
back means the failure is readable with a plain ``git pull``.
"""
from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ERROR_FILE = os.environ.get("GUI_ERROR_FILE", "site/assets/gui-error.txt")


def write_error(stage: str, exc: BaseException) -> None:
    try:
        os.makedirs(os.path.dirname(ERROR_FILE) or ".", exist_ok=True)
        with open(ERROR_FILE, "w", encoding="utf-8") as handle:
            handle.write(f"stage: {stage}\n\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=handle)
    except Exception:
        pass


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "shot"
    lang = sys.argv[2] if len(sys.argv) > 2 else "pl"
    stage = "import"

    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication(sys.argv[:1])

        from ultron.gui import i18n, theme

        # The window is styled through the application, so a renderer that
        # skips this photographs an unstyled window.
        theme.apply(app)

        from ultron.gui.app import UltronWindow

        os.environ["ULTRON_LANG"] = lang
        i18n._CACHE = None

        stage = "build window"
        window = UltronWindow()
        window.resize(1220, 860)
        window.show()
        for _ in range(40):
            app.processEvents()

        stage = "grab idle"
        window.grab().save(f"{out}-idle.png")
        print(f"saved {out}-idle.png  lang={i18n.current_language()}")

        stage = "busy frame"
        window.welcome.hide()
        window.starters.hide()
        window.transcript.show()
        window.trace.show()
        window.transcript.add_user("Co zajmuje dysk?")

        # The frame is built by feeding the same `_on_event` the agent feeds at
        # runtime, with the same shapes `Agent.chat` notes. Setting the orb and
        # the counter by hand produced a picture of a HUD doing work that no
        # handler had reported — a mock dressed as evidence, and it could not
        # show the trace panel at all.
        events = [
            {"kind": "intent", "intent": "chat", "t": 0.01},
            {"kind": "tool_call", "tool": "disk_report", "t": 0.12,
             "args": {"path": "C:/", "top": 10}},
            {"kind": "tool_result", "tool": "disk_report", "ok": True, "t": 0.30},
            {"kind": "tool_call", "tool": "system_info", "t": 0.35,
             "args": {"metric": "cpu"}},
            {"kind": "tool_result", "tool": "system_info", "ok": True, "t": 0.52,
             "result": "cpu 12% · 8 rdzeni"},
            # A third tool that fails, so the frame proves a failure is shown as
            # one (red, ✗) rather than as another green tick.
            {"kind": "tool_call", "tool": "file_read", "t": 0.60,
             "args": {"path": "C:/brak.txt"}},
            {"kind": "tool_error", "tool": "file_read", "t": 0.64,
             "error": "no such file: C:/brak.txt"},
        ]
        for event in events:
            window._on_event(event)

        # The frame is only honest if the handler actually reacted. This is the
        # check that a screenshot cannot make for itself: the previous run
        # showed "0 zdarzeń" over a trace full of events, because the orb and
        # the counter listened for an event name the agent never sends.
        if window.counter.value() != 3:
            raise RuntimeError(
                f"counter says {window.counter.value()}, expected 3 — "
                "the event handler is not wired to what the agent emits"
            )
        if window.orb.state() != "thinking":
            raise RuntimeError(
                f"orb is {window.orb.state()!r} after the turn, expected 'thinking'"
            )
        # Three tools ran, so three finished cards — not six. Every anchor is
        # consumed by the update that finishes it, so a card left behind shows
        # up right here as an anchor nobody asked for.
        steps = window.steps.steps
        leftover = len(window.transcript._step_anchors)
        if len(steps) != 3 or leftover != 0:
            raise RuntimeError(
                f"tracker has {len(steps)} steps and {leftover} unclaimed cards — "
                "update_step is not replacing what add_step wrote"
            )
        # Nothing is patched in afterwards: `t` on each event is the turn's own
        # clock, so the cards already say what the trace says. The earlier
        # version rewrote the times by hand and appended a second card per step,
        # which is precisely the shape of a mock — and it showed on the picture.
        window.transcript.add_ultron("Najwięcej zajmuje cache przeglądarki — 2,1 GB.")
        for _ in range(40):
            app.processEvents()

        stage = "grab busy"
        window.grab().save(f"{out}-busy.png")
        print(f"saved {out}-busy.png  orb={window.orb.state()} counter={window.counter.value()}")

    except BaseException as exc:  # noqa: BLE001 - any failure is the thing to report
        write_error(stage, exc)
        print(f"FAILED at stage: {stage}", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        # A successful run must not leave a stale error file behind: an old
        # traceback next to a working build is worse than no file.
        if stage == "grab busy" and os.path.exists(ERROR_FILE):
            os.remove(ERROR_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
