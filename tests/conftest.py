import sqlite3
from contextlib import closing

import pytest
import requests

from weather_tracker.storage import DB_PATH_ENV, connect


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Safety net: any real HTTP call through requests fails the test."""

    def _blocked(*args, **kwargs):
        raise RuntimeError("Tests must not call the real API")

    monkeypatch.setattr(requests.Session, "request", _blocked)


@pytest.fixture(autouse=True)
def temp_db_path(tmp_path, monkeypatch):
    """Safety net: point $WEATHER_DB at a per-test temp file, never the real weather.db."""
    path = tmp_path / "test.db"
    monkeypatch.setenv(DB_PATH_ENV, str(path))
    return path


@pytest.fixture
def db(temp_db_path):
    """An open connection to the per-test temporary database."""
    with closing(connect(temp_db_path)) as conn:
        yield conn


@pytest.fixture(
    params=[(), ("precipitation_sum", "precipitation_probability_max", "uv_index_max")],
    ids=["first-release", "before-wind-and-waves"],
)
def old_db_path(request, temp_db_path):
    """The per-test database as each earlier version left it, with the later columns missing."""
    with closing(sqlite3.connect(temp_db_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE forecasts (city TEXT NOT NULL, date TEXT NOT NULL, min_temp REAL,"
            " max_temp REAL, fetched_at TEXT NOT NULL, PRIMARY KEY (city, date))"
        )
        conn.executemany(
            "INSERT INTO forecasts VALUES ('Tel Aviv', ?, ?, ?, '2026-12-16T08:00:00+00:00')",
            [("2026-12-16", 9.0, 18.0), ("2026-12-17", 10.0, 19.0)],
        )
        for column in request.param:
            conn.execute(f"ALTER TABLE forecasts ADD COLUMN {column} REAL")
    return temp_db_path


@pytest.fixture
def sample_payload():
    """Trimmed copy of a real Open-Meteo /v1/forecast response."""
    return {
        "latitude": 32.08,
        "longitude": 34.78,
        "timezone": "Asia/Jerusalem",
        "daily_units": {
            "time": "iso8601",
            "temperature_2m_max": "°C",
            "temperature_2m_min": "°C",
            "precipitation_sum": "mm",
            "precipitation_probability_max": "%",
            "uv_index_max": "",
            "wind_speed_10m_max": "km/h",
        },
        "daily": {
            "time": [f"2026-12-{d}" for d in range(17, 24)],
            "temperature_2m_max": [19.4, 20.1, 18.7, 17.9, 21.0, 22.3, 20.5],
            "temperature_2m_min": [11.2, 12.0, 10.8, 9.9, 12.4, 13.1, 12.6],
            "precipitation_sum": [0.0, 4.2, 12.6, 0.3, 0.0, 0.0, 1.1],
            "precipitation_probability_max": [3, 65, 98, 20, 0, 1, 40],
            "uv_index_max": [3.15, 2.4, 1.05, 2.9, 3.3, 3.25, 2.75],
            "wind_speed_10m_max": [14.5, 31.2, 42.8, 18.8, 5.1, 7.1, 11.1],
        },
    }


@pytest.fixture
def sample_archive_payload():
    """Trimmed copy of a real Open-Meteo /v1/archive response, for the week before."""
    return {
        "latitude": 32.09139,
        "longitude": 34.782608,
        "timezone": "Asia/Jerusalem",
        "daily_units": {
            "time": "iso8601",
            "temperature_2m_max": "°C",
            "temperature_2m_min": "°C",
        },
        "daily": {
            "time": [f"2026-12-{d}" for d in range(10, 17)],
            "temperature_2m_max": [18.3, 19.6, 21.0, 20.9, 22.0, 23.4, 19.5],
            "temperature_2m_min": [7.3, 7.5, 7.3, 8.4, 13.7, 14.6, 13.4],
        },
    }


@pytest.fixture
def sample_marine_payload():
    """Trimmed copy of a real Open-Meteo /v1/marine response, for the same days."""
    return {
        "latitude": 32.083336,
        "longitude": 34.66667,
        "timezone": "Asia/Jerusalem",
        "daily_units": {"time": "iso8601", "wave_height_max": "m"},
        "daily": {
            "time": [f"2026-12-{d}" for d in range(17, 24)],
            "wave_height_max": [0.64, 1.58, 2.8, 1.14, 0.38, 0.36, 0.48],
        },
    }
