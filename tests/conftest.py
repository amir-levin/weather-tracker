import pytest
import requests


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Safety net: any real HTTP call through requests fails the test."""

    def _blocked(*args, **kwargs):
        raise RuntimeError("Tests must not call the real API")

    monkeypatch.setattr(requests.Session, "request", _blocked)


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
