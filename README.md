# weather-tracker

[![Tests](https://github.com/amir-levin/weather-tracker/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/amir-levin/weather-tracker/actions/workflows/tests.yml?query=branch%3Amain)

Prints the 7-day forecast (starting today) for Tel Aviv: max/min temperature, precipitation (total and max probability), max UV index, max wind speed and max wave height, using the free [Open-Meteo](https://open-meteo.com/) forecast and marine APIs (no API key needed).

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

## Run

```bash
.venv/bin/weather-tracker
# or
.venv/bin/python -m weather_tracker.cli
```

## Stored data

Every run also saves the forecast to a local SQLite database, `weather.db` in the current directory (set `WEATHER_DB=/path/to/file.db` to use another file). The `forecasts` table has one row per city and date: `city, date, min_temp, max_temp, fetched_at` (UTC time of the pull), `precipitation_sum` (mm), `precipitation_probability_max` (%), `uv_index_max`, `wind_speed_10m_max` (km/h) and `wave_height_max` (m; NULL if the Marine API has no data for the city, e.g. inland). An older database without some of these columns gets the missing ones added on the next save; its rows keep their data, with NULL in the new columns until a pull covers those days. A newer pull replaces the stored values for the days it covers. The database file is git-ignored.

## MCP server

`weather-tracker-mcp` is an MCP server (stdio) that lets an MCP client such as Claude Code use the database:

- `get_forecast(city, start_date, end_date)`: the saved days for a city between two ISO dates (inclusive). Read-only: it opens the database read-only and never calls the API. City matching is case-insensitive.
- `refresh_forecast(city)`: looks the city up with Open-Meteo's geocoding API (any city, not just Tel Aviv), pulls its 7-day forecast and saves it with the same upsert as the CLI.

Register it in Claude Code for this project only (local scope). The absolute `WEATHER_DB` path makes it use the same database as the CLI:

```bash
claude mcp add weather-tracker --scope local \
  -e WEATHER_DB=/absolute/path/to/weather-tracker/weather.db \
  -- /absolute/path/to/weather-tracker/.venv/bin/weather-tracker-mcp
```

## Test

```bash
.venv/bin/pytest
```

Tests never call the real API: parsing and formatting are pure functions tested with a canned JSON payload, the HTTP layer gets a fake session injected, and `tests/conftest.py` blocks every real `requests` call. Tests also never touch the real `weather.db`: each test gets its own temporary database.
