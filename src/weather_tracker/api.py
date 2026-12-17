"""Open-Meteo client: fetching (I/O) is kept separate from parsing (pure)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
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
