"""Weather must never invent a temperature.

The interesting cases are all failures: no network, an unknown place, a service
that answers 500. Each must produce a sentence a person can act on, and none may
produce a number — a fabricated forecast is worse than no forecast, because you
would act on it.

The tests inject the HTTP layer rather than calling open-meteo, so they are
deterministic and run offline. One test does check the parsing against a
recorded shape of the real response.
"""

from __future__ import annotations

import json

import pytest

from ultron import weather


# The shared conftest already points every state path at a temp home; these
# tests rely on that fixture instead of inventing a second notion of "home".


def _fake_get(payload, *, error: Exception | None = None):
    """Replace the one network call with a recorded answer."""

    def fake(url: str, *, timeout: float = 12.0):
        if error is not None:
            raise error
        return payload

    return fake


GEOCODE = {"results": [{"name": "Kraków", "country": "Polska", "latitude": 50.06, "longitude": 19.94}]}

FORECAST = {
    "current": {
        "temperature_2m": 4.5,
        "apparent_temperature": 1.0,
        "relative_humidity_2m": 80,
        "wind_speed_10m": 45.0,
        "weather_code": 61,
    },
    "daily": {
        "time": ["2026-12-06", "2026-12-07"],
        "weather_code": [61, 3],
        "temperature_2m_max": [6.0, 5.0],
        "temperature_2m_min": [1.0, -1.0],
        "precipitation_probability_max": [70, 20],
    },
}


def test_a_forecast_reads_the_shape_open_meteo_actually_returns(monkeypatch):
    """Parsing, against the real response shape rather than a convenient one."""
    calls = []

    def fake(url, *, timeout=12.0):
        calls.append(url)
        return GEOCODE if "geocoding" in url else FORECAST

    monkeypatch.setattr(weather, "_get_json", fake)
    data = weather.forecast("Kraków", days=2)

    assert data["ok"] is True
    assert data["place"] == "Kraków, Polska"
    assert data["current"]["temperature_c"] == 4.5
    assert data["current"]["condition"] == "lekki deszcz"
    assert data["current"]["wind_kmh"] == 45.0
    assert len(data["days"]) == 2
    assert data["days"][0]["high_c"] == 6.0
    assert data["days"][0]["rain_chance"] == 70


def test_no_network_is_a_sentence_not_a_traceback(monkeypatch):
    """The most common failure in the real world, and the one worth wording."""
    monkeypatch.setattr(
        weather, "_get_json", _fake_get(None, error=weather.WeatherError("no network. Ultron will not guess a temperature — connect and ask again."))
    )
    with pytest.raises(weather.WeatherError) as info:
        weather.forecast("Kraków")
    assert "no network" in str(info.value)
    assert "guess" in str(info.value)


def test_the_summary_returns_the_reason_instead_of_raising(monkeypatch):
    """A chat reply must be a string in every case, including failure."""
    monkeypatch.setattr(weather, "_get_json", _fake_get(None, error=weather.WeatherError("no network.")))
    text = weather.summary("Kraków")
    assert text == "no network."
    assert "°C" not in text, "a failed forecast must not contain a temperature"


def test_an_unknown_place_says_what_to_type_instead(monkeypatch):
    monkeypatch.setattr(weather, "_get_json", _fake_get({"results": []}))
    with pytest.raises(weather.WeatherError) as info:
        weather.forecast("Xyzzy")
    assert "nie znalazłem" in str(info.value)
    assert "Kraków, PL" in str(info.value), "the message must say what a good answer looks like"


def test_a_place_is_resolved_once_and_then_remembered(monkeypatch):
    """The second question must not cost a second geocoding round-trip."""
    calls = {"geocode": 0}

    def fake(url, *, timeout=12.0):
        if "geocoding" in url:
            calls["geocode"] += 1
            return GEOCODE
        return FORECAST

    monkeypatch.setattr(weather, "_get_json", fake)
    weather.forecast("Kraków")
    weather.forecast("Kraków")
    assert calls["geocode"] == 1, "the place should be cached, not looked up twice"
    assert weather.current_place()["name"] == "Kraków"


def test_advice_is_earned_by_the_numbers(monkeypatch):
    """'Take a coat' must follow from the temperature, not from optimism."""
    assert "kurtkę" in weather._advice(5.0, 10.0, 10.0)
    assert "parasol" in weather._advice(15.0, 5.0, 80.0)
    assert "czapka" in weather._advice(-3.0, 5.0, 0.0)
    assert "nic specjalnego" in weather._advice(18.0, 5.0, 10.0)


def test_unknown_weather_codes_are_admitted(monkeypatch):
    """A code this build has never seen must not be guessed at."""
    assert weather.describe_code(12345) == "nieznane warunki"
    assert weather.describe_code(None) == "nieznane warunki"
    assert weather.describe_code(0) == "bezchmurnie"


def test_the_summary_names_the_place(monkeypatch):
    """'4.5 °C' is not an answer; '4.5 °C in Kraków' is."""
    monkeypatch.setattr(
        weather, "_get_json",
        lambda url, *, timeout=12.0: GEOCODE if "geocoding" in url else FORECAST,
    )
    text = weather.summary("Kraków")
    assert "Kraków" in text
    assert "4.5" in text
    assert "parasol" in text.lower() or "wiatr" in text.lower()


def test_the_cache_file_is_written_and_read_back(isolated_home, monkeypatch):
    """State survives a restart, so the place is asked for once ever."""
    monkeypatch.setattr(
        weather, "_get_json",
        lambda url, *, timeout=12.0: GEOCODE if "geocoding" in url else FORECAST,
    )
    weather.forecast("Kraków")
    stored = json.loads((isolated_home / "weather.json").read_text(encoding="utf-8"))
    assert stored["place"]["latitude"] == 50.06
    assert stored["place"]["name"] == "Kraków"
