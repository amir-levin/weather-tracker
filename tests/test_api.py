from datetime import date
from unittest.mock import Mock

import pytest
import requests

from weather_tracker.api import (
    FORECAST_URL,
    GEOCODING_URL,
    TEL_AVIV,
    DailyTemp,
    Location,
    fetch_forecast,
    geocode,
    parse_daily,
    parse_geocode,
)

GEOCODE_PAYLOAD = {
    "results": [
        {
            "id": 293397,
            "name": "Tel Aviv",
            "latitude": 32.08088,
            "longitude": 34.78057,
            "country": "Israel",
            "timezone": "Asia/Jerusalem",
        }
    ]
}


# --- parse_daily: pure function, no mocking needed ---

def test_parse_daily_returns_seven_rows(sample_payload):
    rows = parse_daily(sample_payload)

    assert len(rows) == 7
    assert rows[0] == DailyTemp(date(2026, 12, 17), 19.4, 11.2)
    assert rows[-1] == DailyTemp(date(2026, 12, 23), 20.5, 12.6)


def test_parse_daily_keeps_missing_values_as_none(sample_payload):
    sample_payload["daily"]["temperature_2m_max"][2] = None

    assert parse_daily(sample_payload)[2].max_c is None


def test_parse_daily_missing_daily_block():
    with pytest.raises(ValueError, match="missing"):
        parse_daily({"error": True, "reason": "bad request"})


def test_parse_daily_length_mismatch(sample_payload):
    sample_payload["daily"]["temperature_2m_min"].pop()

    with pytest.raises(ValueError, match="length"):
        parse_daily(sample_payload)


# --- fetch_forecast: inject a fake session instead of hitting the network ---

def _fake_session(payload=None, status_error=None):
    response = Mock()
    response.json.return_value = payload
    response.raise_for_status.side_effect = status_error
    session = Mock()
    session.get.return_value = response
    return session


def test_fetch_forecast_sends_expected_request(sample_payload):
    session = _fake_session(sample_payload)

    result = fetch_forecast(TEL_AVIV, days=7, session=session)

    assert result == sample_payload
    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args[0] == FORECAST_URL
    assert kwargs["params"] == {
        "latitude": 32.0853,
        "longitude": 34.7818,
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Jerusalem",
        "forecast_days": 7,
    }
    assert kwargs["timeout"] > 0


def test_fetch_forecast_raises_on_http_error():
    session = _fake_session(status_error=requests.HTTPError("400 Bad Request"))

    with pytest.raises(requests.HTTPError):
        fetch_forecast(TEL_AVIV, session=session)


# --- geocoding ---

def test_parse_geocode_uses_best_match():
    assert parse_geocode(GEOCODE_PAYLOAD, "tel aviv") == Location(
        "Tel Aviv", 32.08088, 34.78057, "Asia/Jerusalem"
    )


@pytest.mark.parametrize("payload", [{}, {"results": []}, {"generationtime_ms": 0.5}])
def test_parse_geocode_no_results(payload):
    with pytest.raises(ValueError, match="City not found: 'Atlantis'"):
        parse_geocode(payload, "Atlantis")


def test_parse_geocode_missing_field():
    with pytest.raises(ValueError, match="missing"):
        parse_geocode({"results": [{"name": "X", "latitude": 1, "longitude": 2}]}, "X")


def test_geocode_sends_expected_request():
    session = _fake_session(GEOCODE_PAYLOAD)

    location = geocode("tel aviv", session=session)

    assert location.name == "Tel Aviv"
    args, kwargs = session.get.call_args
    assert args[0] == GEOCODING_URL
    assert kwargs["params"] == {"name": "tel aviv", "count": 1, "language": "en", "format": "json"}
    assert kwargs["timeout"] > 0


def test_geocode_raises_on_http_error():
    session = _fake_session(status_error=requests.HTTPError("500 Server Error"))

    with pytest.raises(requests.HTTPError):
        geocode("Tel Aviv", session=session)


def test_network_is_blocked_in_tests():
    with pytest.raises(RuntimeError, match="must not call"):
        fetch_forecast(TEL_AVIV)
