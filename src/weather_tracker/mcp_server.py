"""MCP server (stdio) exposing the forecast database to MCP clients such as Claude Code.

Tools:
- get_forecast: read-only lookup of saved days for a city and date range.
- refresh_forecast: fetch a fresh 7-day forecast from Open-Meteo and upsert it.

The database path is resolved on every call ($WEATHER_DB, else ./weather.db).
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

import requests
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from weather_tracker.api import (
    add_wave_heights,
    fetch_forecast,
    fetch_marine,
    geocode,
    parse_daily,
)
from weather_tracker.storage import (
    connect,
    connect_readonly,
    load_range,
    resolve_db_path,
    save_forecast,
)

FORECAST_DAYS = 7

server = MCPServer(
    "weather-tracker",
    instructions=(
        "Daily forecasts (max/min temperature, precipitation, UV index, wind, wave "
        "height) saved in a local SQLite database. "
        "Use get_forecast to read saved days; use refresh_forecast to pull fresh data "
        "for a city from Open-Meteo first if nothing is saved or the data is stale."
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


def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{field} must be an ISO date (YYYY-MM-DD), got {value!r}") from None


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

    path = Path(resolve_db_path())
    if not path.exists():
        raise ToolError(f"No forecast database at {path} yet. Call refresh_forecast first.")

    try:
        with closing(connect_readonly(path)) as conn:
            rows = load_range(conn, city, start, end)
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise ToolError(f"Could not read {path}: {exc}") from exc
        rows = []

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


@server.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def refresh_forecast(city: str) -> RefreshResult:
    """Pull a fresh 7-day forecast (starting today, local time) for a city from
    Open-Meteo and save it. Replaces any saved values for those days."""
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
    try:
        with closing(connect(path)) as conn:
            save_forecast(conn, location.name, rows, fetched_at)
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
    )


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
