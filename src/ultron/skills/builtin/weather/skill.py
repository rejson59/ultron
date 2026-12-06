"""Weather as a skill: the reply names the place and admits a missing network."""
from __future__ import annotations

from typing import Any, Dict

from ultron import weather as weather_mod
from ultron.permissions import require


def execute(place: str = "", days: int = 1, remember: bool = False, **_: Any) -> Dict[str, Any]:
    # Asking a weather service is network traffic, so it asks for the permission
    # that means "this app may talk to the internet". A revoked permission
    # surfaces as a refusal the user can act on, not a silent empty answer.
    require("network.read")
    try:
        if place and remember:
            weather_mod.set_place(place)
        data = weather_mod.forecast(place or None, days=int(days or 1))
    except weather_mod.WeatherError as exc:
        # Not an exception path: this sentence *is* the answer.
        return {"ok": False, "error": str(exc), "guessed": False}

    current = data["current"]
    return {
        "place": data["place"],
        "temperature_c": current.get("temperature_c"),
        "feels_like_c": current.get("feels_like_c"),
        "condition": current.get("condition"),
        "wind_kmh": current.get("wind_kmh"),
        "humidity": current.get("humidity"),
        "advice": data["advice"],
        "days": data["days"],
        "summary": weather_mod.summary(place or None),
        "source": data["source"],
        "guessed": False,
    }
