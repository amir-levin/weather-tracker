"""Command-line entry point: print a date / max / min table."""

from __future__ import annotations

import sys

import requests

from weather_tracker.api import TEL_AVIV, DailyTemp, fetch_forecast, parse_daily


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def format_table(rows: list[DailyTemp]) -> str:
    lines = [f"{'Date':<10}  {'Max (°C)':>8}  {'Min (°C)':>8}"]
    lines.append("-" * len(lines[0]))
    for row in rows:
        lines.append(f"{row.day.isoformat():<10}  {_fmt(row.max_c):>8}  {_fmt(row.min_c):>8}")
    return "\n".join(lines)


def main() -> int:
    location = TEL_AVIV
    try:
        rows = parse_daily(fetch_forecast(location, days=7))
    except (requests.RequestException, ValueError) as exc:
        print(f"Error fetching forecast: {exc}", file=sys.stderr)
        return 1

    print(f"7-day forecast for {location.name}")
    print(format_table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
