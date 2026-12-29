"""SQLite storage for forecasts: one row per (city, date), newest pull wins."""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

from weather_tracker.api import DailyTemp

DEFAULT_DB_PATH = "weather.db"
DB_PATH_ENV = "WEATHER_DB"

SCHEMA = """
CREATE TABLE IF NOT EXISTS forecasts (
    city       TEXT NOT NULL,
    date       TEXT NOT NULL,   -- ISO yyyy-mm-dd
    min_temp   REAL,            -- °C, NULL if Open-Meteo returned null
    max_temp   REAL,
    fetched_at TEXT NOT NULL,   -- ISO-8601 UTC timestamp of the pull
    PRIMARY KEY (city, date)
)
"""

UPSERT = """
INSERT INTO forecasts (city, date, min_temp, max_temp, fetched_at)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT (city, date) DO UPDATE SET
    min_temp   = excluded.min_temp,
    max_temp   = excluded.max_temp,
    fetched_at = excluded.fetched_at
"""


def resolve_db_path() -> str:
    """The DB file to use: $WEATHER_DB if set, else weather.db in the current directory."""
    return os.environ.get(DB_PATH_ENV, DEFAULT_DB_PATH)


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and make sure the schema exists."""
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    conn.commit()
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
    """Insert or replace each day's row for `city` in a single transaction."""
    stamp = fetched_at.isoformat(timespec="seconds")
    with conn:
        conn.executemany(
            UPSERT,
            [(city, r.day.isoformat(), r.min_c, r.max_c, stamp) for r in rows],
        )


def load_forecast(conn: sqlite3.Connection, city: str) -> list[tuple]:
    """Stored rows for `city` as (date, min_temp, max_temp, fetched_at), oldest date first."""
    return conn.execute(
        "SELECT date, min_temp, max_temp, fetched_at FROM forecasts"
        " WHERE city = ? ORDER BY date",
        (city,),
    ).fetchall()


def load_range(
    conn: sqlite3.Connection, city: str, start: date, end: date
) -> list[tuple]:
    """Rows for `city` (case-insensitive) with start <= date <= end, as
    (city, date, min_temp, max_temp, fetched_at), oldest date first."""
    return conn.execute(
        "SELECT city, date, min_temp, max_temp, fetched_at FROM forecasts"
        " WHERE city = ? COLLATE NOCASE AND date BETWEEN ? AND ? ORDER BY date",
        (city, start.isoformat(), end.isoformat()),
    ).fetchall()
