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


@pytest.fixture
def sample_payload():
    """Trimmed copy of a real Open-Meteo /v1/forecast response."""
    return {
        "latitude": 32.08,
        "longitude": 34.78,
        "timezone": "Asia/Jerusalem",
        "daily_units": {"time": "iso8601", "temperature_2m_max": "°C", "temperature_2m_min": "°C"},
        "daily": {
            "time": [f"2026-12-{d}" for d in range(17, 24)],
            "temperature_2m_max": [19.4, 20.1, 18.7, 17.9, 21.0, 22.3, 20.5],
            "temperature_2m_min": [11.2, 12.0, 10.8, 9.9, 12.4, 13.1, 12.6],
        },
    }
