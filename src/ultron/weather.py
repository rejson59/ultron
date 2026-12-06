"""Weather without an API key, and without pretending when there is no network.

Brahma's ``weather_report.py`` is 4.6 kB wrapping one paid service. This is
built around three decisions that matter more than the provider:

* **No key, no account, no sign-up.** The forecast comes from Open-Meteo, which
  publishes a free endpoint for non-commercial use. A weather question should
  not require the user to create a fourth account.
* **A missing network is an answer, not an exception.** Every failure returns
  ``ok: False`` with a sentence a person can act on ("no network"), never a
  traceback and never an invented temperature. A fabricated forecast is worse
  than no forecast: you would take an umbrella you did not need, or leave one
  you did.
* **The place is named in the reply.** "18 °C" is not an answer; "18 °C in
  Kraków, right now" is. The module therefore resolves a city name to
  coordinates once and keeps it, instead of asking every time.

What it deliberately does not do: radar images, hourly history, or "feels like"
word-smithing. The question a person asks out loud is "do I need a jacket", and
that is answerable with the current temperature, the wind and the odds of rain.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

#: Default place, used when the user has not named one. Kraków because that is
#: where this project is written and tested; it is stored in the state file the
#: first time someone asks for a different city, and then never defaulted again.
DEFAULT_PLACE = "Kraków"

#: How long a resolved place name stays valid. Coordinates do not move; this is
#: only here so a wrong lookup does not stay wrong forever.
GEOCODE_TTL_S = 30 * 24 * 3600
FORECAST_TTL_S = 10 * 60


class WeatherError(RuntimeError):
    """Something the user needs to read, not decode."""


# ── state ─────────────────────────────────────────────────────────────
def _state_path():
    from .paths import ultron_home

    return ultron_home() / "weather.json"


def _load_state() -> Dict[str, Any]:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    try:
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # a cache that cannot be written must not break a forecast


# ── network, with the failure written down ────────────────────────────
def _get_json(url: str, *, timeout: float = 12.0) -> Dict[str, Any]:
    """Fetch JSON, or raise WeatherError with a sentence worth reading."""
    request = urllib.request.Request(url, headers={"User-Agent": "ultron-weather/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        raise WeatherError(
            f"the weather service answered {exc.code}. Trying again in a minute usually works."
        ) from exc
    except urllib.error.URLError as exc:  # type: ignore[attr-defined]
        raise WeatherError(
            "no network. Ultron will not guess a temperature — connect and ask again."
        ) from exc
    except (TimeoutError, ValueError, OSError) as exc:
        raise WeatherError(f"could not read the weather answer ({type(exc).__name__}).") from exc


# ── places ────────────────────────────────────────────────────────────
def resolve_place(name: str) -> Dict[str, Any]:
    """Turn a city name into coordinates, remembering the answer.

    The geocoder returns several places with the same name. The first result is
    taken, and the country is reported next to the city so a wrong one is
    visible rather than silent: "Kraków, Poland" is checkable, "Kraków" is not.
    """
    name = (name or "").strip() or DEFAULT_PLACE
    state = _load_state()
    cached = state.get("place") or {}
    if (
        cached.get("name", "").strip().lower() == name.lower()
        and time.time() - cached.get("resolved_at", 0) < GEOCODE_TTL_S
    ):
        return cached

    query = urllib.parse.urlencode({"name": name, "count": 1, "language": "pl", "format": "json"})
    payload = _get_json(f"{GEOCODE_URL}?{query}")
    results: List[Dict[str, Any]] = payload.get("results") or []
    if not results:
        raise WeatherError(
            f"nie znalazłem miejsca o nazwie „{name}”. Podaj miasto i kraj, np. „Kraków, PL”."
        )
    first = results[0]
    place = {
        "name": first.get("name") or name,
        "country": first.get("country") or "",
        "latitude": float(first["latitude"]),
        "longitude": float(first["longitude"]),
        "resolved_at": time.time(),
    }
    state["place"] = place
    _save_state(state)
    return place


def set_place(name: str) -> Dict[str, Any]:
    """Change the remembered place, with the same lookup the forecast uses."""
    place = resolve_place(name)
    return {"ok": True, "place": place}


def current_place() -> Dict[str, Any]:
    """The remembered place, or the default, without touching the network."""
    cached = (_load_state().get("place") or {})
    if cached.get("name"):
        return cached
    return {"name": DEFAULT_PLACE, "country": "", "latitude": None, "longitude": None}


# ── the forecast ──────────────────────────────────────────────────────
#: WMO weather codes, in the words a person would use rather than "code 61".
WMO = {
    0: ("bezchmurnie", "clear"),
    1: ("głównie bezchmurnie", "mainly clear"),
    2: ("częściowe zachmurzenie", "partly cloudy"),
    3: ("zachmurzenie", "overcast"),
    45: ("mgła", "fog"),
    48: ("mgła osadzająca szadź", "depositing rime fog"),
    51: ("lekka mżawka", "light drizzle"),
    53: ("mżawka", "drizzle"),
    55: ("gęsta mżawka", "dense drizzle"),
    56: ("marznąca mżawka", "freezing drizzle"),
    57: ("gęsta marznąca mżawka", "dense freezing drizzle"),
    61: ("lekki deszcz", "light rain"),
    63: ("deszcz", "rain"),
    65: ("ulewa", "heavy rain"),
    66: ("marznący deszcz", "freezing rain"),
    67: ("gęsty marznący deszcz", "heavy freezing rain"),
    71: ("lekki śnieg", "light snow"),
    73: ("śnieg", "snow"),
    75: ("intensywny śnieg", "heavy snow"),
    77: ("ziarna śniegu", "snow grains"),
    80: ("przelotny deszcz", "rain showers"),
    81: ("przelotne opady", "moderate rain showers"),
    82: ("gwałtowne opady", "violent rain showers"),
    85: ("przelotny śnieg", "snow showers"),
    86: ("intensywne opady śniegu", "heavy snow showers"),
    95: ("burza", "thunderstorm"),
    96: ("burza z gradem", "thunderstorm with hail"),
    99: ("silna burza z gradem", "thunderstorm with heavy hail"),
}


def describe_code(code: Optional[int], *, language: str = "pl") -> str:
    """A weather code in words. Unknown codes say so instead of inventing one."""
    pair = WMO.get(int(code) if code is not None else -1)
    if not pair:
        return "nieznane warunki" if language == "pl" else "unknown conditions"
    return pair[0] if language == "pl" else pair[1]


def _advice(temperature: Optional[float], wind: Optional[float], rain: Optional[float], *, language: str = "pl") -> str:
    """One sentence about what to wear or carry.

    This is the part a person actually wanted. It is deliberately conservative:
    it says "weź kurtkę" only when the numbers justify it, because advice that
    is wrong twice stops being read at all.
    """
    notes: List[str] = []
    if temperature is not None:
        if temperature <= 0:
            notes.append("mróz — czapka i rękawiczki" if language == "pl" else "freezing — hat and gloves")
        elif temperature <= 8:
            notes.append("zimno — weź kurtkę" if language == "pl" else "cold — take a coat")
        elif temperature >= 27:
            notes.append("gorąco — woda i cień" if language == "pl" else "hot — water and shade")
    if rain is not None and rain >= 40:
        notes.append("weź parasol" if language == "pl" else "take an umbrella")
    if wind is not None and wind >= 40:
        notes.append("silny wiatr" if language == "pl" else "strong wind")
    if not notes:
        return "nic specjalnego nie trzeba" if language == "pl" else "nothing special needed"
    return ", ".join(notes)


def forecast(place_name: Optional[str] = None, *, days: int = 1, language: str = "pl", timeout: float = 12.0) -> Dict[str, Any]:
    """Current conditions and a short daily outlook.

    Returns ``{"ok": True, ...}`` or raises :class:`WeatherError`. The caller is
    expected to show the message, not to catch and replace it: the sentence is
    the feature.
    """
    days = max(1, min(int(days or 1), 7))
    place = resolve_place(place_name) if place_name else current_place()
    if place.get("latitude") is None:
        place = resolve_place(place.get("name") or DEFAULT_PLACE)

    params = {
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": days,
    }
    payload = _get_json(f"{FORECAST_URL}?{urllib.parse.urlencode(params)}", timeout=timeout)

    current = payload.get("current") or {}
    daily = payload.get("daily") or {}
    temperature = current.get("temperature_2m")
    wind = current.get("wind_speed_10m")
    rain = (daily.get("precipitation_probability_max") or [None])[0]
    code = current.get("weather_code")

    label = place.get("name", DEFAULT_PLACE)
    if place.get("country"):
        label = f"{label}, {place['country']}"

    days_out: List[Dict[str, Any]] = []
    dates = daily.get("time") or []
    for index, date in enumerate(dates):
        days_out.append(
            {
                "date": date,
                "condition": describe_code((daily.get("weather_code") or [None])[index], language=language),
                "high_c": (daily.get("temperature_2m_max") or [None])[index],
                "low_c": (daily.get("temperature_2m_min") or [None])[index],
                "rain_chance": (daily.get("precipitation_probability_max") or [None])[index],
            }
        )

    return {
        "ok": True,
        "place": label,
        "current": {
            "temperature_c": temperature,
            "feels_like_c": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind_kmh": wind,
            "condition": describe_code(code, language=language),
            "code": code,
        },
        "advice": _advice(temperature, wind, rain, language=language),
        "days": days_out,
        "source": "open-meteo.com (no key)",
    }


def summary(place_name: Optional[str] = None, *, language: str = "pl") -> str:
    """One line fit for a chat reply, or the reason there is nothing to say."""
    try:
        data = forecast(place_name, language=language)
    except WeatherError as exc:
        return str(exc)
    current = data["current"]
    temperature = current.get("temperature_c")
    if temperature is None:
        return "the forecast came back without a temperature; nothing to report"
    if language == "pl":
        return (
            f"{data['place']}: {temperature:g}°C, {current['condition']}, "
            f"wiatr {current.get('wind_kmh')} km/h. {data['advice']}."
        )
    return (
        f"{data['place']}: {temperature:g}°C, {current['condition']}, "
        f"wind {current.get('wind_kmh')} km/h. {data['advice']}."
    )
