"""MCP server (stdio) exposing the forecast database to MCP clients such as Claude Code.

Tools:
- get_forecast: read-only lookup of saved days for a city and date range.
- refresh_forecast: fetch a fresh 7-day forecast from Open-Meteo, upsert it and add it to
  the history, and update the actual temperatures of past days.
- forecast_accuracy: read-only comparison of past forecasts with actual temperatures.

The database path is resolved on every call ($WEATHER_DB, else ./weather.db).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import requests
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from weather_tracker.api import (
    Location,
    add_wave_heights,
    fetch_forecast,
    fetch_marine,
    fetch_observations,
    geocode,
    parse_daily,
    parse_observations,
)
from weather_tracker.storage import (
    connect,
    connect_readonly,
    first_unobserved_day,
    load_accuracy,
    load_range,
    resolve_db_path,
    save_forecast,
    save_observations,
)

FORECAST_DAYS = 7
# Past days fetched again on every refresh, because recent observations get revised.
OBSERVATION_DAYS = 7

server = MCPServer(
    "weather-tracker",
    instructions=(
        "Daily forecasts (max/min temperature, precipitation, UV index, wind, wave "
        "height) saved in a local SQLite database. "
        "Use get_forecast to read saved days; use refresh_forecast to pull fresh data "
        "for a city from Open-Meteo first if nothing is saved or the data is stale. "
        "Use forecast_accuracy to see how far off past temperature forecasts were."
    ),
)


class ForecastDay(BaseModel):
    date: str
    min_temp: float | None
    max_temp: float | None
    precipitation_sum: float | None = Field(description="Total precipitation in mm")
    precipitation_probability_max: float | None = Field(
        description="Highest chance of precipitation that day, in percent"
    )
    uv_index_max: float | None
    wind_speed_10m_max: float | None = Field(description="Max wind speed in km/h")
    wave_height_max: float | None = Field(
        description="Max wave height in m; null if there is no marine data (e.g. an inland city)"
    )
    fetched_at: str


class ForecastRange(BaseModel):
    city: str
    start_date: str
    end_date: str
    days: list[ForecastDay]
    note: str | None = None


class RefreshResult(BaseModel):
    city: str
    fetched_at: str
    days_saved: int
    days: list[ForecastDay]
    observations_saved: int = Field(
        description="Past days whose actual temperatures were saved or updated"
    )
    note: str | None = None


class LeadTimeAccuracy(BaseModel):
    days_ahead: int = Field(description="Days between the pull and the forecast day; 0 = same day")
    forecasts: int = Field(description="Number of saved forecasts compared")
    days: int = Field(description="Number of different days those forecasts were for")
    max_temp_error: float = Field(description="Mean absolute error of the max temperature, °C")
    min_temp_error: float = Field(description="Mean absolute error of the min temperature, °C")
    max_temp_bias: float = Field(
        description="Mean forecast minus actual max temperature, °C; positive = forecast too warm"
    )
    min_temp_bias: float = Field(
        description="Mean forecast minus actual min temperature, °C; positive = forecast too warm"
    )


class ForecastAccuracy(BaseModel):
    city: str
    by_days_ahead: list[LeadTimeAccuracy]
    note: str | None = None


def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{field} must be an ISO date (YYYY-MM-DD), got {value!r}") from None


def _read_rows(load: Callable[..., list[tuple]], *args) -> list[tuple]:
    """Run a storage loader on a read-only connection. No rows if its table doesn't exist
    yet; ToolError if there is no database or it can't be read."""
    path = Path(resolve_db_path())
    if not path.exists():
        raise ToolError(f"No forecast database at {path} yet. Call refresh_forecast first.")
    try:
        with closing(connect_readonly(path)) as conn:
            return load(conn, *args)
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise ToolError(f"Could not read {path}: {exc}") from exc
        return []


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_forecast(city: str, start_date: str, end_date: str) -> ForecastRange:
    """Return the saved daily forecast for a city between start_date and end_date
    inclusive (YYYY-MM-DD): max/min temperature (°C), precipitation sum (mm), max
    precipitation probability (%), max UV index, max wind speed (km/h) and max wave
    height (m). A null value means it was not saved for that day; a null wave height
    on a day that has a wind speed means there is no marine data for the city. Reads
    the local database only; it never calls the weather API. City matching is
    case-insensitive."""
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    if start > end:
        raise ToolError(f"start_date {start} is after end_date {end}")

    rows = _read_rows(load_range, city, start, end)
    days = [
        ForecastDay(
            date=d,
            min_temp=lo,
            max_temp=hi,
            precipitation_sum=precip,
            precipitation_probability_max=prob,
            uv_index_max=uv,
            wind_speed_10m_max=wind,
            wave_height_max=wave,
            fetched_at=f,
        )
        for _, d, lo, hi, f, precip, prob, uv, wind, wave in rows
    ]
    return ForecastRange(
        city=rows[0][0] if rows else city,
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        days=days,
        note=None if days else (
            f"No saved days for {city!r} in this range. "
            "Call refresh_forecast to pull the next 7 days."
        ),
    )


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def forecast_accuracy(city: str) -> ForecastAccuracy:
    """Compare the saved past forecasts for a city with the actual temperatures, and return
    the average max/min temperature error (°C) by how many days ahead the forecast was
    made. Few forecasts or days in a group means its averages aren't reliable yet. Reads
    the local database only; it never calls the weather API. City matching is
    case-insensitive."""
    rows = _read_rows(load_accuracy, city)
    return ForecastAccuracy(
        city=rows[0][0] if rows else city,
        by_days_ahead=[
            LeadTimeAccuracy(
                days_ahead=ahead,
                forecasts=forecasts,
                days=days,
                max_temp_error=round(max_error, 2),
                min_temp_error=round(min_error, 2),
                max_temp_bias=round(max_bias, 2),
                min_temp_bias=round(min_bias, 2),
            )
            for _, ahead, forecasts, days, max_error, min_error, max_bias, min_bias in rows
        ],
        note=None if rows else (
            f"Nothing to compare for {city!r} yet. Call refresh_forecast now to save a "
            "forecast, and again once a forecast day has passed to save its actual temperatures."
        ),
    )


def _update_observations(
    conn: sqlite3.Connection, location: Location, today: date, fetched_at: datetime
) -> int:
    """Save the actual temperatures of the last days before `today` (which isn't over yet),
    going further back if older forecast days still lack them. Returns the days saved."""
    start = today - timedelta(days=OBSERVATION_DAYS)
    start = min(start, first_unobserved_day(conn, location.name, before=today) or start)
    payload = fetch_observations(location, start, today - timedelta(days=1))
    observations = [o for o in parse_observations(payload) if o.day < today]
    save_observations(conn, location.name, observations, fetched_at)
    return len(observations)


@server.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,  # every call adds to the forecast history
        open_world_hint=True,
    )
)
def refresh_forecast(city: str) -> RefreshResult:
    """Pull a fresh 7-day forecast (starting today, local time) for a city from
    Open-Meteo and save it. Replaces any saved values for those days, and also keeps
    every pull in a history. Updates the actual temperatures of past days too, for
    forecast_accuracy; if only that part fails, the forecast is still saved and `note`
    says so."""
    try:
        location = geocode(city)
        rows = parse_daily(fetch_forecast(location, days=FORECAST_DAYS))
        rows = add_wave_heights(rows, fetch_marine(location, days=FORECAST_DAYS))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except requests.RequestException as exc:
        raise ToolError(f"Open-Meteo request failed: {exc}") from exc

    fetched_at = datetime.now(UTC)
    path = resolve_db_path()
    observations_saved = 0
    note = None
    try:
        with closing(connect(path)) as conn:
            save_forecast(conn, location.name, rows, fetched_at)
            # A forecast not saved now is lost, but observations can be fetched later.
            try:
                if rows:
                    today = min(r.day for r in rows)
                    observations_saved = _update_observations(conn, location, today, fetched_at)
            except (requests.RequestException, ValueError) as exc:
                note = (
                    f"The forecast was saved, but updating past days' actual temperatures "
                    f"failed: {exc}. The next refresh will try again."
                )
    except sqlite3.Error as exc:
        raise ToolError(f"Could not save to {path}: {exc}") from exc

    stamp = fetched_at.isoformat(timespec="seconds")
    return RefreshResult(
        city=location.name,
        fetched_at=stamp,
        days_saved=len(rows),
        days=[
            ForecastDay(
                date=r.day.isoformat(),
                min_temp=r.min_c,
                max_temp=r.max_c,
                precipitation_sum=r.precip_mm,
                precipitation_probability_max=r.precip_prob,
                uv_index_max=r.uv_max,
                wind_speed_10m_max=r.wind_kmh,
                wave_height_max=r.wave_m,
                fetched_at=stamp,
            )
            for r in rows
        ],
        observations_saved=observations_saved,
        note=note,
    )


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
