from datetime import date
from unittest.mock import Mock

import pytest
import requests

from weather_tracker.api import (
    ARCHIVE_URL,
    FORECAST_URL,
    GEOCODING_URL,
    MARINE_URL,
    TEL_AVIV,
    DailyTemp,
    Location,
    Observation,
    add_wave_heights,
    fetch_forecast,
    fetch_marine,
    fetch_observations,
    geocode,
    parse_daily,
    parse_geocode,
    parse_observations,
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

NO_MARINE_DATA = {"error": True, "reason": "No data is available for this location"}


# --- parse_daily: pure function, no mocking needed ---

def test_parse_daily_returns_seven_rows(sample_payload):
    rows = parse_daily(sample_payload)

    assert len(rows) == 7
    assert rows[0] == DailyTemp(date(2026, 12, 17), 19.4, 11.2, 0.0, 3, 3.15, 14.5)
    assert rows[-1] == DailyTemp(date(2026, 12, 23), 20.5, 12.6, 1.1, 40, 2.75, 11.1)


@pytest.mark.parametrize(
    ("field", "attribute"),
    [
        ("temperature_2m_max", "max_c"),
        ("precipitation_sum", "precip_mm"),
        ("precipitation_probability_max", "precip_prob"),
        ("uv_index_max", "uv_max"),
        ("wind_speed_10m_max", "wind_kmh"),
    ],
)
def test_parse_daily_keeps_missing_values_as_none(sample_payload, field, attribute):
    sample_payload["daily"][field][2] = None

    assert getattr(parse_daily(sample_payload)[2], attribute) is None


def test_parse_daily_missing_daily_block():
    with pytest.raises(ValueError, match="missing"):
        parse_daily({"error": True, "reason": "bad request"})


def test_parse_daily_missing_field(sample_payload):
    del sample_payload["daily"]["uv_index_max"]

    with pytest.raises(ValueError, match="missing 'uv_index_max'"):
        parse_daily(sample_payload)


@pytest.mark.parametrize("field", ["temperature_2m_min", "precipitation_sum", "wind_speed_10m_max"])
def test_parse_daily_length_mismatch(sample_payload, field):
    sample_payload["daily"][field].pop()

    with pytest.raises(ValueError, match="length"):
        parse_daily(sample_payload)


# --- parse_observations: pure ---

def test_parse_observations(sample_archive_payload):
    observations = parse_observations(sample_archive_payload)

    assert len(observations) == 7
    assert observations[0] == Observation(date(2026, 12, 10), max_c=18.3, min_c=7.3)


@pytest.mark.parametrize("field", ["temperature_2m_max", "temperature_2m_min"])
def test_parse_observations_skips_days_without_data(sample_archive_payload, field):
    sample_archive_payload["daily"][field][-1] = None

    assert [o.day.day for o in parse_observations(sample_archive_payload)] == list(range(10, 16))


def test_parse_observations_malformed(sample_archive_payload):
    del sample_archive_payload["daily"]["temperature_2m_min"]

    with pytest.raises(ValueError, match="missing 'temperature_2m_min'"):
        parse_observations(sample_archive_payload)


# --- add_wave_heights: pure ---

def test_add_wave_heights(sample_payload, sample_marine_payload):
    rows = parse_daily(sample_payload)

    result = add_wave_heights(rows, sample_marine_payload)

    assert [r.wave_m for r in result] == [0.64, 1.58, 2.8, 1.14, 0.38, 0.36, 0.48]
    assert result[0] == DailyTemp(date(2026, 12, 17), 19.4, 11.2, 0.0, 3, 3.15, 14.5, 0.64)


def test_add_wave_heights_matches_by_date(sample_payload, sample_marine_payload):
    for values in sample_marine_payload["daily"].values():
        del values[0]

    result = add_wave_heights(parse_daily(sample_payload), sample_marine_payload)

    assert [r.wave_m for r in result][:2] == [None, 1.58]


def test_add_wave_heights_inland_nulls(sample_payload, sample_marine_payload):
    sample_marine_payload["daily"]["wave_height_max"] = [None] * 7

    result = add_wave_heights(parse_daily(sample_payload), sample_marine_payload)

    assert result == parse_daily(sample_payload)


def test_add_wave_heights_no_data_error(sample_payload):
    result = add_wave_heights(parse_daily(sample_payload), NO_MARINE_DATA)

    assert result == parse_daily(sample_payload)


@pytest.mark.parametrize("payload", [{}, {"daily": {"time": []}}, {"error": True, "reason": "bad"}])
def test_add_wave_heights_malformed(sample_payload, payload):
    with pytest.raises(ValueError, match="marine response: missing"):
        add_wave_heights(parse_daily(sample_payload), payload)


def test_add_wave_heights_length_mismatch(sample_payload, sample_marine_payload):
    sample_marine_payload["daily"]["wave_height_max"].pop()

    with pytest.raises(ValueError, match="length"):
        add_wave_heights(parse_daily(sample_payload), sample_marine_payload)


# --- fetch_*: inject a fake session instead of hitting the network ---

def _fake_session(payload=None, status_error=None, status=200):
    response = Mock(status_code=status)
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
        "daily": (
            "temperature_2m_max,temperature_2m_min,"
            "precipitation_sum,precipitation_probability_max,uv_index_max,wind_speed_10m_max"
        ),
        "timezone": "Asia/Jerusalem",
        "forecast_days": 7,
    }
    assert kwargs["timeout"] > 0


def test_fetch_forecast_raises_on_http_error():
    session = _fake_session(status_error=requests.HTTPError("400 Bad Request"))

    with pytest.raises(requests.HTTPError):
        fetch_forecast(TEL_AVIV, session=session)


def test_fetch_marine_sends_expected_request(sample_marine_payload):
    session = _fake_session(sample_marine_payload)

    assert fetch_marine(TEL_AVIV, days=7, session=session) == sample_marine_payload

    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args[0] == MARINE_URL
    assert kwargs["params"] == {
        "latitude": 32.0853,
        "longitude": 34.7818,
        "daily": "wave_height_max",
        "timezone": "Asia/Jerusalem",
        "forecast_days": 7,
    }
    assert kwargs["timeout"] > 0


def test_fetch_marine_returns_no_data_error():
    session = _fake_session(NO_MARINE_DATA, requests.HTTPError("400 Bad Request"), status=400)

    assert fetch_marine(TEL_AVIV, session=session) == NO_MARINE_DATA


@pytest.mark.parametrize("status", [400, 500])
def test_fetch_marine_raises_on_other_http_errors(status):
    session = _fake_session({"error": True, "reason": "oops"}, requests.HTTPError("failed"), status)

    with pytest.raises(requests.HTTPError):
        fetch_marine(TEL_AVIV, session=session)


def test_fetch_observations_sends_expected_request(sample_archive_payload):
    session = _fake_session(sample_archive_payload)

    result = fetch_observations(TEL_AVIV, date(2026, 12, 10), date(2026, 12, 16), session=session)

    assert result == sample_archive_payload
    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args[0] == ARCHIVE_URL
    assert kwargs["params"] == {
        "latitude": 32.0853,
        "longitude": 34.7818,
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Jerusalem",
        "start_date": "2026-12-10",
        "end_date": "2026-12-16",
    }
    assert kwargs["timeout"] > 0


def test_fetch_observations_raises_on_http_error():
    session = _fake_session(status_error=requests.HTTPError("400 Bad Request"))

    with pytest.raises(requests.HTTPError):
        fetch_observations(TEL_AVIV, date(2026, 12, 10), date(2026, 12, 16), session=session)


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
