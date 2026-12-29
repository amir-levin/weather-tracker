"""Open-Meteo client: fetching (I/O) is kept separate from parsing (pure)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
DAILY_FIELDS = ("temperature_2m_max", "temperature_2m_min")


@dataclass(frozen=True)
class Location:
    name: str
    latitude: float
    longitude: float
    timezone: str


TEL_AVIV = Location("Tel Aviv", 32.0853, 34.7818, "Asia/Jerusalem")


@dataclass(frozen=True)
class DailyTemp:
    day: date
    max_c: float | None
    min_c: float | None


def geocode(
    name: str,
    session: requests.Session | None = None,
    timeout: float = 10,
) -> Location:
    """Look up a city by name with Open-Meteo's geocoding API (best match only)."""
    http = session or requests.Session()
    params = {"name": name, "count": 1, "language": "en", "format": "json"}
    response = http.get(GEOCODING_URL, params=params, timeout=timeout)
    response.raise_for_status()
    return parse_geocode(response.json(), name)


def parse_geocode(payload: dict, query: str) -> Location:
    """Build a Location from a geocoding response; ValueError if nothing matched."""
    results = payload.get("results") or []
    if not results:
        raise ValueError(f"City not found: {query!r}")
    best = results[0]
    try:
        return Location(best["name"], best["latitude"], best["longitude"], best["timezone"])
    except KeyError as exc:
        raise ValueError(f"Unexpected geocoding response: missing {exc}") from exc


def fetch_forecast(
    location: Location,
    days: int = 7,
    session: requests.Session | None = None,
    timeout: float = 10,
) -> dict:
    """GET the daily forecast JSON. Day 1 is "today" in the location's timezone."""
    http = session or requests.Session()
    params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "daily": ",".join(DAILY_FIELDS),
        "timezone": location.timezone,
        "forecast_days": days,
    }
    response = http.get(FORECAST_URL, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()


def parse_daily(payload: dict) -> list[DailyTemp]:
    """Turn an Open-Meteo response into a list of DailyTemp rows."""
    try:
        daily = payload["daily"]
        dates = daily["time"]
        maxes = daily["temperature_2m_max"]
        mins = daily["temperature_2m_min"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unexpected Open-Meteo response: missing {exc}") from exc

    if not (len(dates) == len(maxes) == len(mins)):
        raise ValueError("Unexpected Open-Meteo response: daily arrays differ in length")

    return [
        DailyTemp(date.fromisoformat(d), hi, lo)
        for d, hi, lo in zip(dates, maxes, mins)
    ]
