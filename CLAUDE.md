# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Workflow

Never commit or push directly to `main`: all changes reach `main` through pull requests. Work on a feature branch, push it and open a PR.

## Commands

The virtualenv lives at `.venv/` (Python 3.14; project requires >=3.12). Use its binaries directly.

```bash
.venv/bin/pip install -e '.[dev]'                  # install (editable) with pytest
.venv/bin/weather-tracker                          # run the CLI (or: .venv/bin/python -m weather_tracker.cli)
.venv/bin/weather-tracker-mcp                      # run the MCP server on stdio (normally launched by the client)
.venv/bin/pytest                                   # all tests
.venv/bin/pytest tests/test_api.py::test_parse_daily_length_mismatch   # single test
```

No linter or formatter is configured.

## Architecture

A small `src/`-layout package (`weather_tracker`) that prints a 7-day daily table (max/min temperature, precipitation sum and max probability, max UV index, max wind speed, max wave height) for Tel Aviv from the Open-Meteo forecast API (`https://api.open-meteo.com/v1/forecast`, no API key) and its Marine API (`https://marine-api.open-meteo.com/v1/marine`, waves only) and saves it to SQLite.

- `api.py` also has `geocode(name)` / pure `parse_geocode` (Open-Meteo geocoding API), which turn any city name into a `Location`. The geocoder's canonical name (e.g. "Tel Aviv") is what gets stored. `api.py` keeps network I/O apart from parsing: `fetch_forecast(location, days, session=None)` and `fetch_marine` (same signature) do HTTP and return raw JSON; `parse_daily(payload)` is pure and turns it into `DailyTemp` rows, raising `ValueError` on malformed responses; pure `add_wave_heights(rows, payload)` fills in `wave_m` by date. No marine data (nulls, or HTTP 400 "No data is available for this location") becomes None/NULL, but any other marine failure is an error like a forecast failure, so an outage never overwrites saved waves with NULL. `fetch_observations(location, start, end, session=None)` / pure `parse_observations` get the actual max/min temperatures of past days from the historical API (`https://archive-api.open-meteo.com/v1/archive`); it also answers for today, partly with forecast values, so only ask for finished days. `Location` carries its own IANA timezone, which is sent as Open-Meteo's `timezone` param so the first row is "today" in that city. `TEL_AVIV` is currently the only location.
- `storage.py` (stdlib `sqlite3`) holds the `forecasts` table, keyed by `PRIMARY KEY (city, date)`. `save_forecast` upserts with `ON CONFLICT ... DO UPDATE`, so a newer pull replaces every value and `fetched_at` for the days it covers and leaves other days alone. In the same transaction it appends every day to `forecast_history`, which is never updated; `days_ahead` is counted from the pull's first day (local "today"), so always pass a whole pull. `observations` (`PRIMARY KEY (city, date)`, upserted by `save_observations`) holds actual temperatures; `load_accuracy` joins the two. `connect` creates missing tables and also migrates older databases by adding any missing `ADDED_COLUMNS` (existing rows get NULL). Read-only connections can't migrate, so the loaders select NULL for columns the table lacks. Dates are stored as ISO strings and `fetched_at` as an ISO UTC timestamp. The DB path is `$WEATHER_DB`, or `weather.db` in the current directory by default (git-ignored via `*.db`).
- `cli.py` has the pure `format_table(rows)` and `main(db_path=None, now=None)`, which runs fetch (forecast, then marine) → parse → print → save. It returns an exit code: 1 on `requests.RequestException` / `ValueError` (nothing saved) or on `sqlite3.Error` (the table has already been printed). Messages go to stderr. It is the `weather-tracker` console-script entry point.
- `mcp_server.py` is the `weather-tracker-mcp` stdio server, built on the MCP Python SDK **2.x** (`mcp.server.mcpserver.MCPServer`; `FastMCP` no longer exists in 2.x). Tools return pydantic models, so they get structured output. Expected failures raise `ToolError` so the message reaches the model; any other exception shows up only as a generic "Error executing tool". `get_forecast` and `forecast_accuracy` are read-only: they go through `_read_rows`, which uses `storage.connect_readonly` (SQLite `mode=ro` URI, never creates the file), with `load_range` and `load_accuracy` (case-insensitive city). `refresh_forecast` runs geocode → fetch (forecast, then marine) → parse → `save_forecast`, then fetches and saves observations for the last 7 finished days, or from the oldest history day still lacking one. An observations failure only sets the result's `note`, because they can be fetched later but a lost forecast can't. The CLI doesn't fetch observations. The DB path is resolved per call with `resolve_db_path()`, never at import. The server is registered in Claude Code with local scope (in `~/.claude.json`, not in the repo), with an absolute `WEATHER_DB`.

## Testing conventions

Tests must never hit the real API. `tests/conftest.py` has an autouse fixture that patches `requests.Session.request` to raise, so any accidental network call fails. It also provides `sample_payload`, a trimmed Open-Meteo response, `sample_marine_payload`, its Marine API counterpart, `sample_archive_payload`, observations for the week before, and `old_db_path`, a temp database for migration tests, parametrized over each earlier schema.

- Pure functions (`parse_daily`, `parse_observations`, `add_wave_heights`, `format_table`) are tested directly with those payloads.
- `fetch_forecast`, `fetch_marine` and `fetch_observations` are tested by injecting a `unittest.mock.Mock` session through their `session=` parameter.
- `main()` is tested by monkeypatching `cli.fetch_forecast` and `cli.fetch_marine`, which works because `cli` imports the name directly, and by checking output with `capsys`. Pass `db_path=tmp_path / ...` and a fixed `now=` to check what was stored.
- MCP tools are tested in two ways. The decorated functions are plain functions, so tests call them directly, with `geocode`/`fetch_forecast`/`fetch_marine`/`fetch_observations` monkeypatched on `mcp_server`. Tests also go through the protocol layer in-process with `asyncio.run(server.list_tools())` / `server.call_tool(...)`, so no extra pytest plugin is needed.

Tests must never touch the real `weather.db`. An autouse fixture in `conftest.py` (`temp_db_path`) points `$WEATHER_DB` at a per-test temp file, and the `db` fixture gives an open connection to it.

Keep new I/O behind an injectable parameter like this rather than adding mocking libraries.
