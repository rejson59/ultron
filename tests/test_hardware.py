"""Hardware control: the change is real, reversible, or declined.

Every helper is stubbed, because the tests must not turn a runner's speakers down
— but the stubs are checked for the right argv, which is the part that breaks.
"""

from __future__ import annotations

import pytest

from ultron import hardware, undo


@pytest.fixture(autouse=True)
def clean_undo():
    undo.clear()
    yield
    undo.clear()


# ── volume on macOS, where the command line is stable ─────────────────────


def test_reading_volume_speaks_osascript(monkeypatch):
    seen = []

    def fake_run(argv, timeout=0):
        seen.append(argv)
        return "42"

    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", fake_run)

    assert hardware.get_volume()["percent"] == 42
    assert "output volume of (get volume settings)" in " ".join(seen[0])


def test_setting_volume_reports_what_was_actually_set(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: "30")

    result = hardware.set_volume(55)
    assert result["ok"] is True
    assert result["percent"] == 55
    assert result["previous"] == 30


def test_volume_is_clamped_and_the_caller_is_told(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: "30")

    result = hardware.set_volume(150)
    assert result["percent"] == 100
    assert "poza zakresem" in result["note"], "obcięcie zakresu nie może być ciche"


def test_negative_volume_is_zero(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: "30")
    assert hardware.set_volume(-20)["percent"] == 0


def test_the_previous_volume_is_registered_for_undo(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    values = iter(["30", "70", "30"])
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: next(values, "30"))

    hardware.set_volume(70)
    assert undo.peek()["label"] == "głośność → 70%"

    outcome = undo.undo()
    assert outcome["ok"] is True
    assert "30%" in outcome["undone"][0]["result"]


def test_undo_is_not_registered_when_the_value_did_not_change(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: "50")

    hardware.set_volume(50)
    assert undo.can_undo() is False, "bez zmiany nie ma czego cofać"


def test_a_failed_set_is_not_reported_as_success(monkeypatch):
    """The failure this module exists to avoid: silence pretending to work."""
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "_run", lambda argv, timeout=0: None)

    result = hardware.set_volume(40)
    assert result["ok"] is False
    assert "osascript" in result["error"]
    assert undo.can_undo() is False


# ── Linux, where the mixer is discovered ───────────────────────────────────


def test_pactl_is_preferred_and_parsed(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "pactl" else None)

    def fake_run(argv, timeout=0):
        if "get-sink-volume" in argv:
            return "Volume: front-left: 32768 /  50% / -6.02 dB"
        if "get-sink-mute" in argv:
            return "Mute: no"
        return ""

    monkeypatch.setattr(hardware, "_run", fake_run)
    result = hardware.get_volume()
    assert result["percent"] == 50
    assert result["muted"] is False


def test_amixer_is_used_when_pactl_is_absent(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/amixer" if name == "amixer" else None)
    monkeypatch.setattr(
        hardware, "_run", lambda argv, timeout=0: "Front Left: Playback 40 [80%] [on]"
    )
    assert hardware.get_volume()["percent"] == 80


def test_no_mixer_at_all_names_the_packages(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)

    result = hardware.get_volume()
    assert result["ok"] is False
    assert "pactl" in result["error"] and "amixer" in result["error"]


# ── brightness ─────────────────────────────────────────────────────────────


def test_brightness_writes_the_sysfs_ratio(monkeypatch, tmp_path):
    device = tmp_path / "backlight" / "intel_backlight"
    device.mkdir(parents=True)
    (device / "max_brightness").write_text("1000", encoding="ascii")
    (device / "brightness").write_text("500", encoding="ascii")

    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr("glob.glob", lambda pattern: [str(device)])

    assert hardware.get_brightness()["percent"] == 50
    assert hardware.set_brightness(25)["percent"] == 25
    assert (device / "brightness").read_text().strip() == "250"


def test_brightness_registers_undo(monkeypatch, tmp_path):
    device = tmp_path / "backlight" / "acpi_video0"
    device.mkdir(parents=True)
    (device / "max_brightness").write_text("100", encoding="ascii")
    (device / "brightness").write_text("80", encoding="ascii")

    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr("glob.glob", lambda pattern: [str(device)])

    hardware.set_brightness(20)
    assert undo.peek()["label"] == "jasność → 20%"
    undo.undo()
    assert (device / "brightness").read_text().strip() == "80"


def test_a_machine_without_a_backlight_says_so(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "linux")
    monkeypatch.setattr("glob.glob", lambda pattern: [])
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)

    result = hardware.get_brightness()
    assert result["ok"] is False
    assert "jasności" in result["error"]


def test_macos_brightness_without_the_tool_explains_the_install(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)

    result = hardware.get_brightness()
    assert result["ok"] is False
    assert "brew install brightness" in result["error"]


# ── capabilities ───────────────────────────────────────────────────────────


def test_capabilities_report_the_reason_not_just_false(monkeypatch):
    monkeypatch.setattr(hardware, "get_volume", lambda: {"ok": False, "error": "brak miksera"})
    monkeypatch.setattr(hardware, "get_brightness", lambda: {"ok": True, "percent": 50})

    caps = hardware.capabilities()
    assert caps["volume"] == {"available": False, "reason": "brak miksera"}
    assert caps["brightness"]["available"] is True


def test_mute_toggles_rather_than_sets(monkeypatch):
    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    state = {"muted": "false"}

    def fake_run(argv, timeout=0):
        joined = " ".join(argv)
        if "output muted of" in joined:
            return state["muted"]
        if "set volume output muted true" in joined:
            state["muted"] = "true"
            return ""
        return ""

    monkeypatch.setattr(hardware, "_run", fake_run)
    assert hardware.toggle_mute()["muted"] is True
    assert hardware.toggle_mute()["muted"] is False
