"""Open-Meteo client: fetching (I/O) is kept separate from parsing (pure)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
DAILY_FIELDS = (
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "precipitation_probability_max",
    "uv_index_max",
    "wind_speed_10m_max",
)
OBSERVED_FIELDS = ("temperature_2m_max", "temperature_2m_min")
WAVE_FIELD = "wave_height_max"
# The "reason" Open-Meteo gives, with HTTP 400, for a point its models don't cover.
NO_DATA_REASON = "No data is available for this location"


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
    precip_mm: float | None = None
    precip_prob: float | None = None  # percent, 0-100
    uv_max: float | None = None
    wind_kmh: float | None = None
    wave_m: float | None = None  # None if the Marine API has no data (e.g. inland)


@dataclass(frozen=True)
class Observation:
    day: date
    max_c: float
    min_c: float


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


def _get_daily(
    url: str,
    fields: tuple[str, ...],
    location: Location,
    period: dict,
    session: requests.Session | None,
    timeout: float,
) -> requests.Response:
    http = session or requests.Session()
    params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "daily": ",".join(fields),
        "timezone": location.timezone,
        **period,
    }
    return http.get(url, params=params, timeout=timeout)


def fetch_forecast(
    location: Location,
    days: int = 7,
    session: requests.Session | None = None,
    timeout: float = 10,
) -> dict:
    """GET the daily forecast JSON. Day 1 is "today" in the location's timezone."""
    period = {"forecast_days": days}
    response = _get_daily(FORECAST_URL, DAILY_FIELDS, location, period, session, timeout)
    response.raise_for_status()
    return response.json()


def fetch_observations(
    location: Location,
    start: date,
    end: date,
    session: requests.Session | None = None,
    timeout: float = 10,
) -> dict:
    """GET the actual daily temperatures from start to end inclusive (historical API).

    `end` should be a finished day: the API also answers for today, with a value that
    is still partly a forecast.
    """
    period = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    response = _get_daily(ARCHIVE_URL, OBSERVED_FIELDS, location, period, session, timeout)
    response.raise_for_status()
    return response.json()


def fetch_marine(
    location: Location,
    days: int = 7,
    session: requests.Session | None = None,
    timeout: float = 10,
) -> dict:
    """GET the daily wave height JSON from the Marine API.

    A "no data for this location" error is returned as is, for add_wave_heights to
    handle. Any other HTTP error raises, so an outage isn't mistaken for no sea.
    """
    period = {"forecast_days": days}
    response = _get_daily(MARINE_URL, (WAVE_FIELD,), location, period, session, timeout)
    if response.status_code == 400:
        payload = response.json()
        if _is_no_data(payload):
            return payload
    response.raise_for_status()
    return response.json()


def _is_no_data(payload: dict) -> bool:
    return NO_DATA_REASON in str(payload.get("reason"))


def _daily_columns(payload: dict, fields: tuple[str, ...]) -> list[tuple]:
    """The response's daily arrays as one (date, *fields) tuple per day."""
    try:
        daily = payload["daily"]
        dates = daily["time"]
        columns = [daily[field] for field in fields]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unexpected Open-Meteo response: missing {exc}") from exc

    if any(len(column) != len(dates) for column in columns):
        raise ValueError("Unexpected Open-Meteo response: daily arrays differ in length")

    return [(date.fromisoformat(d), *values) for d, *values in zip(dates, *columns)]


def parse_daily(payload: dict) -> list[DailyTemp]:
    """Turn an Open-Meteo response into a list of DailyTemp rows."""
    return [DailyTemp(*values) for values in _daily_columns(payload, DAILY_FIELDS)]


def parse_observations(payload: dict) -> list[Observation]:
    """Turn a historical API response into Observations, skipping days it has no data for yet."""
    return [
        Observation(day, hi, lo)
        for day, hi, lo in _daily_columns(payload, OBSERVED_FIELDS)
        if hi is not None and lo is not None
    ]


def add_wave_heights(rows: list[DailyTemp], payload: dict) -> list[DailyTemp]:
    """Return `rows` with wave_m filled in, by date, from a Marine API response.

    Days without marine data (all of them, for an inland city) get None.
    """
    if _is_no_data(payload):
        return [replace(row, wave_m=None) for row in rows]
    try:
        dates = payload["daily"]["time"]
        heights = payload["daily"][WAVE_FIELD]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unexpected Open-Meteo marine response: missing {exc}") from exc
    if len(heights) != len(dates):
        raise ValueError("Unexpected Open-Meteo marine response: daily arrays differ in length")

    by_date = dict(zip(dates, heights))
    return [replace(row, wave_m=by_date.get(row.day.isoformat())) for row in rows]
