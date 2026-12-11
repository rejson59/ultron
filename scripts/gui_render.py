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


def _demo_image():
    """A QImage to draw in the camera preview, painted by Qt.

    Not a JPEG, and not encoded. `image.save(QBuffer, "JPEG")` kills the process
    on this runner — no exception, no traceback, exit code 0 — which took a
    stack of marks on disk to find. `QPixmap.fromImage` is how the panel would
    draw a real frame anyway, so a demo that goes through it exercises what a
    person sees.
    """
    from PyQt6.QtGui import QColor, QFont, QImage, QPainter

    image = QImage(1280, 720, QImage.Format.Format_RGB32)
    image.fill(QColor("#1b2430"))
    painter = QPainter(image)
    painter.fillRect(140, 120, 1000, 480, QColor("#f4f1e8"))
    font = QFont("DejaVu Sans")
    font.setPointSize(40)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#20242c"))
    painter.drawText(240, 330, "backlog: 3")
    painter.setPen(QColor("#c8452f"))
    painter.drawLine(250, 400, 950, 400)
    painter.drawText(240, 540, "-> ship on Friday")
    painter.end()
    return image


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "shot"
    lang = sys.argv[2] if len(sys.argv) > 2 else "pl"
    stage = "import"

    try:
        from PyQt6.QtWidgets import QApplication, QScrollArea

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

        # Give the sidebar something true to show: the events table is the same
        # one the audit trail reads, so this is real usage and the rows prove
        # the wiring rather than a number drawn beside it.
        for _ in range(12):
            window.memory.record_event("skill:daily_briefing", "render")
        window.memory.record_event("skill:file_search", "render")
        window._refresh_skills()

        # The welcome panel must actually contain its three columns. Clearing a
        # live layout twice produced two sets drawn on top of each other and
        # then none at all — both times the source looked right and only the
        # picture showed it.
        from PyQt6.QtWidgets import QLabel

        # `findChildren(object)` matches nothing: `object` is a Python type, not
        # a QObject subclass, so the check counted zero labels and failed on a
        # window whose columns were in fact there.
        columns = window.welcome.findChildren(QLabel)
        # Visible in its parent chain, not on screen: `isVisible()` is False for
        # every widget until the window is shown, so the earlier version of this
        # check reported an empty panel for a panel that was complete and correct
        # (35 skills, 74 tools, all three columns present). `isHidden()` is the
        # honest question — was this widget explicitly hidden or never added.
        # And it must still be *attached*: the first version of this check found
        # three labels inside widgets that had been detached from the panel, so a
        # rebuild that threw the columns away would have passed. Walking up the
        # parent chain to the panel is what "present" actually means.
        def attached(widget) -> bool:
            node = widget.parent()
            while node is not None:
                if node is window.welcome:
                    return True
                node = node.parent()
            return False

        headings = [w for w in columns if hasattr(w, "text") and callable(w.text)
                    and w.text() in (i18n.t("welcome.col.can"),
                                     i18n.t("welcome.col.start"),
                                     i18n.t("welcome.col.wont"))
                    and not w.isHidden() and attached(w)]
        if len(headings) != 3:
            labels = [(w.text(), w.isHidden()) for w in columns]
            raise RuntimeError(
                f"welcome panel has {len(headings)} column headings, expected 3 — "
                f"counts={getattr(window.welcome, '_counts', None)} "
                f"host={getattr(window.welcome, '_columns_host', None)} "
                f"labels={labels}"
            )

        host = window.welcome._columns_host
        parent = host.parentWidget()
        if host.height() <= 4 or (parent is not None and parent.height() <= 4):
            raise RuntimeError(
                "the welcome columns have no height: "
                f"host={host.width()}x{host.height()} "
                f"parent={getattr(parent, 'width', lambda: -1)()}x{getattr(parent, 'height', lambda: -1)()} "
                f"panel={window.welcome.width()}x{window.welcome.height()} "
                f"children={host.children()}"
            )

        stage = "grab idle"
        window.grab().save(f"{out}-idle.png")
        print(f"saved {out}-idle.png  lang={i18n.current_language()}")

        # The microphone has to be in the window and reachable. A bar built and
        # forgotten is the failure mode this job exists to see.
        if not hasattr(window, "voice") or window.voice.btn_mic.text() == "":
            raise RuntimeError("the voice bar is missing from the input row")

        # The documents tab must exist, and the check that it does runs before
        # the picture so a missing tab fails the job instead of changing it.
        if not hasattr(window, "tabs") or not hasattr(window, "docs"):
            raise RuntimeError("the documents tab is missing from the window")

        # The meter must be in the header and must draw a frame. Feeding it a
        # real tone is the only way to see whether nine bars fit: an empty bar
        # area looks the same as a missing one on a dark screenshot.
        if not hasattr(window, "spectrum"):
            raise RuntimeError("the spectrum bar is missing from the header")
        import math
        import struct

        from ultron.voice import spectrum_levels

        n = 512
        pcm = struct.pack(
            f"<{n}h",
            *[int(9000 * math.sin(2 * math.pi * 700 * i / 16000)) for i in range(n)],
        )
        window.spectrum.set_levels(spectrum_levels(pcm))
        if max(window.spectrum.levels()) <= 0.0:
            raise RuntimeError("the spectrum bar accepted a tone and drew nothing")
        for _ in range(10):
            app.processEvents()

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
        # Three tools ran, so three cards — not six. The transcript holds the
        # cards in a list, so this count is exact rather than inferred from a
        # document layout.
        steps = window.steps.steps
        shown = window.transcript.steps_shown()
        if len(steps) != 3 or shown != 3:
            raise RuntimeError(
                f"tracker has {len(steps)} steps but the transcript shows {shown} cards — "
                "a finished step left its running copy behind"
            )
        # Nothing is patched in afterwards: `t` on each event is the turn's own
        # clock, so the cards already say what the trace says. The earlier
        # version rewrote the times by hand and appended a second card per step,
        # which is precisely the shape of a mock — and it showed on the picture.
        window.transcript.add_ultron("Najwięcej zajmuje cache przeglądarki — 2,1 GB.")
        for _ in range(40):
            app.processEvents()

        # The details switch, on: every card must now show its full result, so
        # the picture proves the button does something rather than only existing.
        if not getattr(window, "btn_details", None):
            raise RuntimeError("the details button is missing from the console")
        window.btn_details.setChecked(True)
        for _ in range(10):
            app.processEvents()
        if not window.transcript.details_visible:
            raise RuntimeError("the details button did not expand the transcript")
        # Qt re-serialises the document, so the marker arrives as "result" in
        # its own block, not as the literal "result<br>".
        rendered = window.transcript.toHtml()
        if "result" not in rendered or "arguments" not in rendered:
            raise RuntimeError(
                "no step shows its full result after expanding: " + rendered[:400]
            )
        window.btn_details.setChecked(False)

        stage = "grab busy"
        window.grab().save(f"{out}-busy.png")
        print(f"saved {out}-busy.png  orb={window.orb.state()} counter={window.counter.value()}")

        # The documents tab: a page in the window that produces a real file
        # without a model. Photographed with a title and a body filled in, and
        # a file actually made, so the picture shows a result line and not an
        # empty form pretending to work.
        stage = "documents tab"
        window.tabs.setCurrentIndex(3)
        for _ in range(10):
            app.processEvents()
        tab_titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        if i18n.t("tab.docs") not in tab_titles:
            raise RuntimeError(f"the documents tab is not in the strip: {tab_titles}")
        window.docs.kind.setCurrentIndex(0)  # Word
        window.docs.title.setText("Raport z nocy")
        window.docs.body.setPlainText(
            "Co się zmieniło\n\nTrzy karty kroków mają teraz tło zależne od wyniku.\n\n"
            "Co dalej\n\nMikrofon i widmo czekają na kartę dźwiękową."
        )
        window.docs._make()
        for _ in range(20):
            app.processEvents()
        if not window.docs.btn_open.isEnabled():
            raise RuntimeError("the documents tab did not produce a file: " + window.docs.result.text())
        stage = "grab documents"
        window.grab().save(f"{out}-documents.png")
        print(f"saved {out}-documents.png  result={window.docs.result.text()[:80]}")

        # The camera tab: one frame, drawn, with an answer beside it.
        #
        # No CI machine has a webcam, and a screenshot of "camera unavailable"
        # would prove only that the tab exists. A frame is handed to the panel
        # instead, so the picture shows what a person sees when the camera
        # works — and the run fails if the preview stayed empty, which is the
        # one failure a status line cannot catch.
        stage = "camera tab"

        tab_titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        if i18n.t("tab.camera") not in tab_titles:
            raise RuntimeError(f"the camera tab is not in the strip: {tab_titles}")
        # The index, not parentWidget(): the panel's parent is a layout-managed
        # widget whose identity is not something a renderer should depend on.
        window.tabs.setCurrentIndex(tab_titles.index(i18n.t("tab.camera")))
        for _ in range(10):
            app.processEvents()

        from ultron import camera as _camera

        demo = _demo_image()
        _fake = _camera.CameraFrame(
            data=b"", backend="demo", width=1280, height=720
        )
        window.camera_panel._frame = _fake
        # Through the panel's own path, so the status line says what the picture
        # shows. The first screenshot had the photo on screen and "camera
        # unavailable" underneath it, because the demo drew the pixmap itself and
        # never touched the line a person reads.
        if not window.camera_panel._show_image(demo, _fake):
            raise RuntimeError("the camera panel refused the demo frame")
        window.camera_panel.question.setText(i18n.t("camera.screenshot.question"))
        window.camera_panel._on_answer(
            {"ok": True, "answer": i18n.t("camera.screenshot.answer")}
        )
        if window.camera_panel.preview.pixmap() is None:
            raise RuntimeError("the camera preview stayed empty after a frame was handed to it")
        if window.camera_panel.preview.pixmap().isNull():
            raise RuntimeError("the camera preview is a null pixmap — it draws nothing")
        stage = "grab camera"
        window.grab().save(f"{out}-camera.png")
        print(f"saved {out}-camera.png  answer={window.camera_panel.answer.text()[:60]}")
        window.tabs.setCurrentIndex(0)
        for _ in range(10):
            app.processEvents()

        # The settings screen, photographed as it opens. It is the one screen
        # where a missing widget is invisible in source and obvious here, and it
        # is the feature Brahma had and this window did not.
        # The plugins tab: a list with a switch on each row, photographed with
        # one entry switched off, because a switch whose two states look alike
        # is the thing to check in a picture rather than in a test.
        stage = "plugins tab"
        tab_titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        if i18n.t("tab.plugins") not in tab_titles:
            raise RuntimeError(f"the plugins tab is not in the strip: {tab_titles}")
        window.tabs.setCurrentIndex(tab_titles.index(i18n.t("tab.plugins")))
        for _ in range(10):
            app.processEvents()
        from ultron import plugins as _plugins

        _plugins.set_enabled("weather", False)
        window.plugins_panel.refresh()
        for _ in range(10):
            app.processEvents()
        if window.plugins_panel.list.count() < 10:
            raise RuntimeError(
                f"the plugins list shows {window.plugins_panel.list.count()} rows — it is not populated"
            )
        stage = "grab plugins"
        window.grab().save(f"{out}-plugins.png")
        print(f"saved {out}-plugins.png  rows={window.plugins_panel.list.count()}")
        # Put the machine back: a screenshot run must not leave a skill switched
        # off on the developer's machine.
        _plugins.set_enabled("weather", True)
        window.plugins_panel.refresh()
        window.tabs.setCurrentIndex(0)

        stage = "settings frame"
        from ultron.gui.widgets import SettingsDialog

        dialog = SettingsDialog(window.settings, window)
        dialog.resize(660, 760)
        dialog.show()
        for _ in range(40):
            app.processEvents()
        stage = "grab settings"
        dialog.grab().save(f"{out}-settings.png")
        print(f"saved {out}-settings.png  cards={len(dialog._cards)}")

        # The update section: version, mode, and a check. Photographed after a
        # real check against GitHub, so the picture shows the answer and not an
        # empty line — but a failed check is expected here (the runner has no
        # route to every host), so the assertion is that the section rendered,
        # not that a release was found.
        stage = "settings scrolled to update"
        if not getattr(dialog, "update_version", None):
            raise RuntimeError("the settings dialog has no update section")
        dialog._check_update_now()
        for _ in range(20):
            app.processEvents()
        if not dialog.update_version.text().strip():
            raise RuntimeError("the update section rendered no version line")
        if not dialog.update_hint.text().strip():
            raise RuntimeError("the update section rendered no mode line")
        # Scroll to the section itself, not to the bottom. `maximum()` puts the
        # footer buttons in frame and the update block off the top, which is how
        # the first picture of this section showed everything except it.
        scroller = dialog.findChild(QScrollArea)
        if scroller is not None:
            scroller.ensureWidgetVisible(dialog.update_version, 0, 40)
            app.processEvents()
            bar = scroller.verticalScrollBar()
            bar.setValue(min(bar.value() + 120, bar.maximum()))
        for _ in range(20):
            app.processEvents()
        stage = "grab settings update"
        dialog.grab().save(f"{out}-settings-update.png")
        print(
            f"saved {out}-settings-update.png  "
            f"mode_line={dialog.update_hint.text()[:50]}"
        )

        # The MCP section sits below the provider cards, so the first picture is
        # all keys and no servers — the part that was invisible in the window
        # before this round. Scroll to it and photograph it on its own.
        stage = "settings scrolled to MCP"
        scroll = dialog.findChild(QScrollArea)
        if scroll is None:
            raise RuntimeError("the settings dialog has no scroll area")
        bar = scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        for _ in range(20):
            app.processEvents()
        if not dialog.mcp_rows and dialog._mcp is not None:
            # No servers configured on the runner: the section must still say so
            # rather than vanish. The empty line is the proof it rendered.
            text = dialog.mcp_hint.text() + " " + dialog.mcp_hint.text()
            if not text.strip():
                raise RuntimeError("the MCP section rendered nothing at all")
        stage = "grab settings mcp"
        dialog.grab().save(f"{out}-settings-mcp.png")
        print(f"saved {out}-settings-mcp.png  servers={len(dialog.mcp_rows)}")

        # Permissions: thirteen checkboxes, and the screen every refusal message
        # points at. It is the section that did not exist when the messages were
        # written.
        stage = "settings scrolled to permissions"
        if not getattr(dialog, "permission_boxes", None):
            raise RuntimeError(
                "no permission checkboxes were built; the section is missing or threw"
            )
        from ultron.permissions import CATALOG

        if len(dialog.permission_boxes) != len(CATALOG):
            raise RuntimeError(
                f"{len(dialog.permission_boxes)} permission boxes for {len(CATALOG)} permissions"
            )
        bar = scroll.verticalScrollBar()
        # The permissions sit above MCP; a third of the way down puts them in frame.
        bar.setValue(int(bar.maximum() * 0.62))
        for _ in range(20):
            app.processEvents()
        stage = "grab settings permissions"
        dialog.grab().save(f"{out}-settings-permissions.png")
        print(f"saved {out}-settings-permissions.png  boxes={len(dialog.permission_boxes)}")
        dialog.close()

        # The save must reach a file. A settings screen that only edits the
        # running process looks identical in a screenshot and is worthless.
        from pathlib import Path as _Path
        probe = _Path(out + "-probe.env")
        written = window.settings.save_env({"openai_model": "render-probe"}, env_file=probe)
        if not written.is_file() or "ULTRON_OPENAI_MODEL=render-probe" not in written.read_text():
            raise RuntimeError("settings.save_env did not write the file")
        written.unlink()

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
