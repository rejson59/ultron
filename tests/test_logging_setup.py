"""The log must keep evidence and never take the app down with it."""

from __future__ import annotations

import logging
import re
import sys

from ultron.logging_setup import RotatingTextWriter, configure_logging, reveal, rotating_stream


def _reset_state():
    """configure_logging is a singleton; the tests must start from scratch."""
    import ultron.logging_setup as ls

    for stream in list(ls._STREAMS.values()):
        stream.close()
    ls._STREAMS.clear()
    ls._configured_path = None
    sys.excepthook = sys.__excepthook__
    logger = logging.getLogger("ultron")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)


class TestRecords:
    def setup_method(self):
        _reset_state()

    def teardown_method(self):
        _reset_state()

    def test_a_record_lands_with_a_timestamp_and_its_logger(self, tmp_path):
        path = configure_logging(tmp_path)
        logging.getLogger("ultron.test").error("boom in context")
        for handler in logging.getLogger("ultron").handlers:
            handler.flush()
        text = path.read_text(encoding="utf-8")
        assert "boom in context" in text
        assert "ultron.test" in text, "the logger name is the operation context"
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", text), "no timestamp"

    def test_configuring_twice_does_not_stack_handlers(self, tmp_path):
        first = configure_logging(tmp_path)
        second = configure_logging(tmp_path)
        assert first == second
        assert len(logging.getLogger("ultron").handlers) == 1

    def test_an_uncaught_exception_is_written_down(self, tmp_path):
        path = configure_logging(tmp_path)
        try:
            raise RuntimeError("swept under")
        except RuntimeError:
            info = sys.exc_info()
            sys.excepthook(*info)
        for handler in logging.getLogger("ultron").handlers:
            handler.flush()
        text = path.read_text(encoding="utf-8")
        assert "uncaught exception" in text and "swept under" in text


class TestRotation:
    def test_the_file_rolls_over_before_it_grows_unbounded(self, tmp_path):
        path = tmp_path / "ultron.log"
        stream = RotatingTextWriter(path, max_bytes=200, backups=2)
        for i in range(30):
            stream.write(f"line {i} " + "x" * 40 + "\n")
        stream.close()
        assert (tmp_path / "ultron.log.1").exists(), "no backup was made"
        assert path.exists(), "the live log is gone"
        assert path.stat().st_size <= 200 + 80, "rotation came too late"

    def test_old_generations_are_bounded(self, tmp_path):
        path = tmp_path / "ultron.log"
        stream = RotatingTextWriter(path, max_bytes=100, backups=2)
        for i in range(200):
            stream.write(f"line {i} " + "y" * 40 + "\n")
        stream.close()
        assert not (tmp_path / "ultron.log.3").exists(), "backups must stop at the cap"
        assert (tmp_path / "ultron.log.2").exists()


class TestSafety:
    def test_a_log_that_cannot_be_written_swallows_the_error(self, tmp_path):
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("", encoding="utf-8")
        stream = RotatingTextWriter(blocker / "ultron.log")  # must not raise
        assert stream.write("lost, but the app lives") == 23

    def test_a_write_after_close_reopens_or_swallows(self, tmp_path):
        stream = RotatingTextWriter(tmp_path / "ultron.log")
        stream.close()
        assert stream.write("second chance\n") == 14  # must not raise

    def test_reveal_never_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr("subprocess.Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("no display")))
        monkeypatch.setattr(sys, "platform", "linux")
        assert reveal(tmp_path / "ultron.log") is False

    def test_rotating_stream_is_shared(self, tmp_path):
        path = tmp_path / "ultron.log"
        assert rotating_stream(path) is rotating_stream(path)
