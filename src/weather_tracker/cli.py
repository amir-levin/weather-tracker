"""Command-line entry point: print the daily forecast table and save it."""

from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import requests

from weather_tracker.api import (
    TEL_AVIV,
    DailyTemp,
    add_wave_heights,
    fetch_forecast,
    fetch_marine,
    parse_daily,
)
from weather_tracker.storage import connect, resolve_db_path, save_forecast


def _fmt(value: float | None, decimals: int = 1) -> str:
    return "n/a" if value is None else f"{value:.{decimals}f}"


def format_table(rows: list[DailyTemp]) -> str:
    lines = [
        f"{'Date':<10}  {'Max (°C)':>8}  {'Min (°C)':>8}"
        f"  {'Precip (mm)':>11}  {'Precip (%)':>10}  {'UV max':>6}"
        f"  {'Wind (km/h)':>11}  {'Waves (m)':>9}"
    ]
    lines.append("-" * len(lines[0]))
    for row in rows:
        lines.append(
            f"{row.day.isoformat():<10}  {_fmt(row.max_c):>8}  {_fmt(row.min_c):>8}"
            f"  {_fmt(row.precip_mm):>11}  {_fmt(row.precip_prob, 0):>10}  {_fmt(row.uv_max):>6}"
            f"  {_fmt(row.wind_kmh):>11}  {_fmt(row.wave_m, 2):>9}"
        )
    return "\n".join(lines)


def main(db_path: str | Path | None = None, now: datetime | None = None) -> int:
    location = TEL_AVIV
    fetched_at = now or datetime.now(UTC)
    try:
        rows = parse_daily(fetch_forecast(location, days=7))
        rows = add_wave_heights(rows, fetch_marine(location, days=7))
    except (requests.RequestException, ValueError) as exc:
        print(f"Error fetching forecast: {exc}", file=sys.stderr)
        return 1

    print(f"7-day forecast for {location.name}")
    print(format_table(rows))

    path = db_path or resolve_db_path()
    try:
        with closing(connect(path)) as conn:
            save_forecast(conn, location.name, rows, fetched_at)
    except sqlite3.Error as exc:
        print(f"Error saving forecast to {path}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
