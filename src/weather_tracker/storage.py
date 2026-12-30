"""SQLite storage.

- forecasts: one row per (city, date), newest pull wins.
- forecast_history: every day of every pull, append-only.
- observations: actual temperatures of past days, one row per (city, date).
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

from weather_tracker.api import DailyTemp, Observation

DEFAULT_DB_PATH = "weather.db"
DB_PATH_ENV = "WEATHER_DB"

SCHEMA = """
CREATE TABLE IF NOT EXISTS forecasts (
    city       TEXT NOT NULL,
    date       TEXT NOT NULL,   -- ISO yyyy-mm-dd
    min_temp   REAL,            -- °C, NULL if Open-Meteo returned null
    max_temp   REAL,
    fetched_at TEXT NOT NULL,   -- ISO-8601 UTC timestamp of the pull
    precipitation_sum             REAL,   -- mm
    precipitation_probability_max REAL,   -- percent
    uv_index_max                  REAL,
    wind_speed_10m_max            REAL,   -- km/h
    wave_height_max               REAL,   -- m, NULL if the Marine API has no data
    PRIMARY KEY (city, date)
)
"""

# No unique key on (city, date, fetched_at): nothing here may ever replace a row.
HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS forecast_history (
    id         INTEGER PRIMARY KEY,
    city       TEXT NOT NULL,
    date       TEXT NOT NULL,      -- the day the forecast is for
    days_ahead INTEGER NOT NULL,   -- date minus the pull's local date; 0 = same day
    min_temp   REAL,
    max_temp   REAL,
    fetched_at TEXT NOT NULL,
    precipitation_sum             REAL,
    precipitation_probability_max REAL,
    uv_index_max                  REAL,
    wind_speed_10m_max            REAL,
    wave_height_max               REAL
)
"""

OBSERVATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    city       TEXT NOT NULL,
    date       TEXT NOT NULL,
    min_temp   REAL NOT NULL,
    max_temp   REAL NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (city, date)
)
"""

# Columns added to forecasts after the first release. connect() adds them to older databases,
# where existing rows get NULL.
ADDED_COLUMNS = (
    "precipitation_sum",
    "precipitation_probability_max",
    "uv_index_max",
    "wind_speed_10m_max",
    "wave_height_max",
)

UPSERT = """
INSERT INTO forecasts (
    city, date, min_temp, max_temp, fetched_at,
    precipitation_sum, precipitation_probability_max, uv_index_max,
    wind_speed_10m_max, wave_height_max
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (city, date) DO UPDATE SET
    min_temp   = excluded.min_temp,
    max_temp   = excluded.max_temp,
    fetched_at = excluded.fetched_at,
    precipitation_sum             = excluded.precipitation_sum,
    precipitation_probability_max = excluded.precipitation_probability_max,
    uv_index_max                  = excluded.uv_index_max,
    wind_speed_10m_max            = excluded.wind_speed_10m_max,
    wave_height_max               = excluded.wave_height_max
"""

INSERT_HISTORY = """
INSERT INTO forecast_history (
    city, date, min_temp, max_temp, fetched_at,
    precipitation_sum, precipitation_probability_max, uv_index_max,
    wind_speed_10m_max, wave_height_max, days_ahead
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

UPSERT_OBSERVATION = """
INSERT INTO observations (city, date, min_temp, max_temp, fetched_at)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT (city, date) DO UPDATE SET
    min_temp   = excluded.min_temp,
    max_temp   = excluded.max_temp,
    fetched_at = excluded.fetched_at
"""


def resolve_db_path() -> str:
    """The DB file to use: $WEATHER_DB if set, else weather.db in the current directory."""
    return os.environ.get(DB_PATH_ENV, DEFAULT_DB_PATH)


def _missing_columns(conn: sqlite3.Connection) -> list[str]:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(forecasts)")}
    return [name for name in ADDED_COLUMNS if name not in existing]


def _migrate(conn: sqlite3.Connection) -> None:
    """Add any missing columns, keeping all existing rows."""
    if not _missing_columns(conn):
        return
    with conn:
        # Take the write lock, then look again: another process may have just migrated.
        conn.execute("BEGIN IMMEDIATE")
        for name in _missing_columns(conn):
            conn.execute(f"ALTER TABLE forecasts ADD COLUMN {name} REAL")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and bring its schema up to date."""
    conn = sqlite3.connect(path)
    try:
        for schema in (SCHEMA, HISTORY_SCHEMA, OBSERVATIONS_SCHEMA):
            conn.execute(schema)
        conn.commit()
        _migrate(conn)
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    """Open an existing database read-only. Never creates the file or the schema.

    Raises sqlite3.OperationalError if the file doesn't exist; writes on the
    returned connection raise sqlite3.OperationalError too.
    """
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def save_forecast(
    conn: sqlite3.Connection,
    city: str,
    rows: list[DailyTemp],
    fetched_at: datetime,
) -> None:
    """Save one pull in a single transaction: insert or replace each day's row for `city`
    in forecasts, and add every day to forecast_history.

    `rows` must be a whole pull: its first day is "today" in the city, which is what
    days_ahead counts from. (fetched_at is UTC, so its date can be a day off.)
    """
    if not rows:
        return
    stamp = fetched_at.isoformat(timespec="seconds")
    today = min(r.day for r in rows)
    values = [
        (
            city, r.day.isoformat(), r.min_c, r.max_c, stamp,
            r.precip_mm, r.precip_prob, r.uv_max, r.wind_kmh, r.wave_m,
        )
        for r in rows
    ]
    with conn:
        conn.executemany(UPSERT, values)
        conn.executemany(
            INSERT_HISTORY,
            [(*v, (r.day - today).days) for v, r in zip(values, rows)],
        )


def save_observations(
    conn: sqlite3.Connection,
    city: str,
    observations: list[Observation],
    fetched_at: datetime,
) -> None:
    """Insert or replace the actual temperatures of past days (recent ones get revised)."""
    stamp = fetched_at.isoformat(timespec="seconds")
    with conn:
        conn.executemany(
            UPSERT_OBSERVATION,
            [(city, o.day.isoformat(), o.min_c, o.max_c, stamp) for o in observations],
        )


def first_unobserved_day(conn: sqlite3.Connection, city: str, before: date) -> date | None:
    """The earliest day before `before` that has a forecast in history but no observation."""
    (day,) = conn.execute(
        "SELECT MIN(h.date) FROM forecast_history h"
        " LEFT JOIN observations o ON o.city = h.city AND o.date = h.date"
        " WHERE h.city = ? AND h.date < ? AND o.date IS NULL",
        (city, before.isoformat()),
    ).fetchone()
    return date.fromisoformat(day) if day else None


def load_accuracy(conn: sqlite3.Connection, city: str) -> list[tuple]:
    """Forecast temperatures against observations for `city` (case-insensitive), as
    (city, days_ahead, forecasts, days, max_temp_error, min_temp_error, max_temp_bias,
    min_temp_bias), fewest days ahead first. Errors are mean absolute differences;
    biases are mean forecast-minus-actual. Every saved forecast counts once."""
    return conn.execute(
        "SELECT MAX(h.city), h.days_ahead, COUNT(*), COUNT(DISTINCT h.date),"
        " AVG(ABS(h.max_temp - o.max_temp)), AVG(ABS(h.min_temp - o.min_temp)),"
        " AVG(h.max_temp - o.max_temp), AVG(h.min_temp - o.min_temp)"
        " FROM forecast_history h"
        " JOIN observations o ON o.city = h.city AND o.date = h.date"
        " WHERE h.city = ? COLLATE NOCASE"
        " AND h.max_temp IS NOT NULL AND h.min_temp IS NOT NULL"
        " GROUP BY h.days_ahead ORDER BY h.days_ahead",
        (city,),
    ).fetchall()


def _added_columns_sql(conn: sqlite3.Connection) -> str:
    """Select list for ADDED_COLUMNS, with NULL for those the table lacks: a read-only
    connection can't migrate a database written by an older version."""
    missing = _missing_columns(conn)
    return ", ".join(f"NULL AS {c}" if c in missing else c for c in ADDED_COLUMNS)


def load_forecast(conn: sqlite3.Connection, city: str) -> list[tuple]:
    """Stored rows for `city` as (date, min_temp, max_temp, fetched_at, precipitation_sum,
    precipitation_probability_max, uv_index_max, wind_speed_10m_max, wave_height_max),
    oldest date first."""
    return conn.execute(
        f"SELECT date, min_temp, max_temp, fetched_at, {_added_columns_sql(conn)} FROM forecasts"
        " WHERE city = ? ORDER BY date",
        (city,),
    ).fetchall()


def load_range(
    conn: sqlite3.Connection, city: str, start: date, end: date
) -> list[tuple]:
    """Rows for `city` (case-insensitive) with start <= date <= end, as
    (city, date, min_temp, max_temp, fetched_at, precipitation_sum,
    precipitation_probability_max, uv_index_max, wind_speed_10m_max, wave_height_max),
    oldest date first."""
    return conn.execute(
        f"SELECT city, date, min_temp, max_temp, fetched_at, {_added_columns_sql(conn)}"
        " FROM forecasts"
        " WHERE city = ? COLLATE NOCASE AND date BETWEEN ? AND ? ORDER BY date",
        (city, start.isoformat(), end.isoformat()),
    ).fetchall()
