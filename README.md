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

## Test

```bash
.venv/bin/pytest
```

Tests never call the real API: parsing and formatting are pure functions tested with a canned JSON payload, the HTTP layer gets a fake session injected, and `tests/conftest.py` blocks every real `requests` call.
