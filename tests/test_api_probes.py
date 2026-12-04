"""What a phone sees when the desktop is slow, hung, or cannot answer at all.

A request that blocks forever is the worst outcome: the user gets a spinner and
no way to tell "still working" from "gone". These tests pin the difference.
"""

from __future__ import annotations

import threading
import time

from ultron.api import _Handler


class FakeHandler(_Handler):
    """Borrow just enough of the handler to call run_blocking."""

    def __init__(self):  # noqa: D401 - deliberately not calling the base init
        pass


def test_a_slow_probe_returns_a_value_when_it_finishes():
    handler = FakeHandler()

    started = time.monotonic()
    result = handler.run_blocking(lambda: {"verdict": "ready"}, timeout=5.0)

    assert result == {"verdict": "ready"}
    assert time.monotonic() - started < 1.0


def test_a_hung_probe_times_out_instead_of_hanging_the_request():
    handler = FakeHandler()
    release = threading.Event()

    def never():
        release.wait(30)
        return "spóźnione"

    started = time.monotonic()
    result = handler.run_blocking(never, timeout=0.2)
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 2.0, "the request must not wait for the probe"
    assert result["ok"] is False
    assert result["timeout"] is True
    assert "nie odpowiada" in result["error"]


def test_an_exception_is_reported_not_raised_into_the_socket():
    handler = FakeHandler()

    def broken():
        raise RuntimeError("port zamknięty")

    result = handler.run_blocking(broken, timeout=2.0)

    assert result["ok"] is False
    assert "port zamknięty" in result["error"]
    assert "timeout" not in result


def test_preview_never_consumes_a_cooldown():
    """Checking what the watcher would say must not silence the watcher."""
    from ultron.api import attention_preview

    first = attention_preview()
    second = attention_preview()

    assert set(first) == {"state", "would_say"}
    assert isinstance(second["would_say"], list)
