# weather-tracker

Prints the 7-day max/min temperature forecast (starting today) for Tel Aviv, using the free [Open-Meteo](https://open-meteo.com/) API (no API key needed).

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

Every run also saves the forecast to a local SQLite database, `weather.db` in the current directory (set `WEATHER_DB=/path/to/file.db` to use another file). The `forecasts` table has one row per city and date: `city, date, min_temp, max_temp, fetched_at` (UTC time of the pull). A newer pull replaces the stored values for the days it covers. The database file is git-ignored.

## Test

```bash
.venv/bin/pytest
```

Tests never call the real API: parsing and formatting are pure functions tested with a canned JSON payload, the HTTP layer gets a fake session injected, and `tests/conftest.py` blocks every real `requests` call. Tests also never touch the real `weather.db`: each test gets its own temporary database.
