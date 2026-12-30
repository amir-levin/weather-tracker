import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
import requests
from mcp.server.mcpserver.exceptions import ToolError

from weather_tracker import mcp_server
from weather_tracker.api import DailyTemp, Location, Observation
from weather_tracker.mcp_server import forecast_accuracy, get_forecast, refresh_forecast, server
from weather_tracker.storage import load_forecast, save_forecast, save_observations

PULL = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
TLV = Location("Tel Aviv", 32.08, 34.78, "Asia/Jerusalem")


@pytest.fixture
def seeded(db):
    """Temp DB with Tel Aviv 2026-12-17..23 and Haifa 2026-12-17."""
    week = [
        DailyTemp(date(2026, 12, 17) + timedelta(days=i), 20.0 + i, 10.0 + i, 0.5 * i, 10 * i, 3.0 + i, 15.0 + i, 0.2 * i)
        for i in range(7)
    ]
    save_forecast(db, "Tel Aviv", week, PULL)
    save_forecast(db, "Haifa", [DailyTemp(date(2026, 12, 17), 17.0, 8.0)], PULL)
    return db


@pytest.fixture
def fake_api(monkeypatch, sample_payload, sample_marine_payload, sample_archive_payload):
    """Replace all Open-Meteo calls; record the cities that were looked up."""
    looked_up = []

    def fake_geocode(name):
        looked_up.append(name)
        if name.lower() != "tel aviv":
            raise ValueError(f"City not found: {name!r}")
        return TLV

    monkeypatch.setattr(mcp_server, "geocode", fake_geocode)
    monkeypatch.setattr(mcp_server, "fetch_forecast", lambda location, days: sample_payload)
    monkeypatch.setattr(mcp_server, "fetch_marine", lambda location, days: sample_marine_payload)
    monkeypatch.setattr(
        mcp_server, "fetch_observations", lambda location, start, end: sample_archive_payload
    )
    return looked_up


@pytest.fixture
def observation_requests(fake_api, monkeypatch, sample_archive_payload):
    """The (start, end) of every observations request that refresh_forecast makes."""
    requested = []

    def fake_fetch(location, start, end):
        requested.append((start, end))
        return sample_archive_payload

    monkeypatch.setattr(mcp_server, "fetch_observations", fake_fetch)
    return requested


# --- get_forecast ---

def test_get_forecast_returns_days_in_range(seeded):
    result = get_forecast("Tel Aviv", "2026-12-18", "2026-12-20")

    assert [d.date for d in result.days] == ["2026-12-18", "2026-12-19", "2026-12-20"]
    first = result.days[0]
    assert (first.min_temp, first.max_temp) == (11.0, 21.0)
    assert first.precipitation_sum == 0.5
    assert first.precipitation_probability_max == 10
    assert first.uv_index_max == 4.0
    assert first.wind_speed_10m_max == 16.0
    assert first.wave_height_max == 0.2
    assert first.fetched_at == "2026-12-17T08:00:00+00:00"
    assert result.note is None


def test_get_forecast_city_is_case_insensitive(seeded):
    result = get_forecast("tel aviv", "2026-12-17", "2026-12-31")

    assert result.city == "Tel Aviv"
    assert len(result.days) == 7


def test_get_forecast_only_returns_requested_city(seeded):
    result = get_forecast("Haifa", "2026-12-01", "2026-12-31")

    assert [(d.date, d.max_temp) for d in result.days] == [("2026-12-17", 17.0)]


def test_get_forecast_unknown_city_returns_empty_with_note(seeded):
    result = get_forecast("Eilat", "2026-12-17", "2026-12-23")

    assert result.days == []
    assert "refresh_forecast" in result.note


def test_get_forecast_missing_db_is_an_error_and_not_created(temp_db_path):
    with pytest.raises(ToolError, match="refresh_forecast"):
        get_forecast("Tel Aviv", "2026-12-17", "2026-12-23")

    assert not temp_db_path.exists()


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        ("17/12/2026", "2026-12-23", "start_date must be an ISO date"),
        ("2026-12-17", "soon", "end_date must be an ISO date"),
        ("2026-12-23", "2026-12-17", "after end_date"),
    ],
)
def test_get_forecast_rejects_bad_dates(seeded, start, end, message):
    with pytest.raises(ToolError, match=message):
        get_forecast("Tel Aviv", start, end)


def test_get_forecast_reads_old_db_with_new_fields_null(old_db_path):
    result = get_forecast("Tel Aviv", "2026-12-16", "2026-12-17")

    assert [(d.date, d.max_temp) for d in result.days] == [("2026-12-16", 18.0), ("2026-12-17", 19.0)]
    for day in result.days:
        assert day.precipitation_sum is None
        assert day.precipitation_probability_max is None
        assert day.uv_index_max is None
        assert day.wind_speed_10m_max is None
        assert day.wave_height_max is None


def test_get_forecast_does_not_write(seeded, temp_db_path):
    before = temp_db_path.stat().st_mtime_ns

    get_forecast("Tel Aviv", "2026-12-17", "2026-12-23")

    assert temp_db_path.stat().st_mtime_ns == before


# --- refresh_forecast ---

def test_refresh_saves_under_canonical_name(fake_api, db):
    result = refresh_forecast("tel aviv")

    assert fake_api == ["tel aviv"]
    assert result.city == "Tel Aviv"
    assert result.days_saved == 7
    assert result.days[0].date == "2026-12-17"
    stored = load_forecast(db, "Tel Aviv")
    assert len(stored) == 7
    assert stored[0][:3] == ("2026-12-17", 11.2, 19.4)
    assert {row[3] for row in stored} == {result.fetched_at}


def test_refresh_twice_replaces_rows(fake_api, db, sample_payload):
    refresh_forecast("Tel Aviv")
    sample_payload["daily"]["temperature_2m_max"][0] = 30.0

    refresh_forecast("Tel Aviv")

    stored = load_forecast(db, "Tel Aviv")
    assert len(stored) == 7
    assert stored[0][2] == 30.0


def test_refresh_unknown_city_is_an_error_and_saves_nothing(fake_api, temp_db_path):
    with pytest.raises(ToolError, match="City not found"):
        refresh_forecast("Atlantis")

    assert not temp_db_path.exists()


def test_refresh_network_error_is_a_tool_error(monkeypatch, temp_db_path):
    monkeypatch.setattr(mcp_server, "geocode", lambda name: TLV)

    def boom(location, days):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(mcp_server, "fetch_forecast", boom)

    with pytest.raises(ToolError, match="Open-Meteo request failed: no network"):
        refresh_forecast("Tel Aviv")
    assert not temp_db_path.exists()


def test_refresh_then_get_round_trip(fake_api):
    refreshed = refresh_forecast("Tel Aviv")

    result = get_forecast("Tel Aviv", "2026-12-17", "2026-12-23")

    assert len(result.days) == 7
    assert result.days == refreshed.days
    assert result.days[1].precipitation_sum == 4.2
    assert result.days[1].precipitation_probability_max == 65
    assert result.days[1].uv_index_max == 2.4
    assert result.days[1].wind_speed_10m_max == 31.2
    assert result.days[1].wave_height_max == 1.58


def test_refresh_without_marine_data_saves_null(fake_api, sample_marine_payload):
    sample_marine_payload["daily"]["wave_height_max"] = [None] * 7

    refresh_forecast("Tel Aviv")

    days = get_forecast("Tel Aviv", "2026-12-17", "2026-12-23").days
    assert len(days) == 7
    assert {d.wave_height_max for d in days} == {None}
    assert days[0].wind_speed_10m_max == 14.5


def test_refresh_marine_outage_is_a_tool_error(fake_api, monkeypatch, temp_db_path):
    def boom(location, days):
        raise requests.ConnectionError("marine down")

    monkeypatch.setattr(mcp_server, "fetch_marine", boom)

    with pytest.raises(ToolError, match="marine down"):
        refresh_forecast("Tel Aviv")
    assert not temp_db_path.exists()


def test_refresh_adds_to_history_and_saves_observations(fake_api, db):
    refresh_forecast("Tel Aviv")
    result = refresh_forecast("Tel Aviv")

    assert result.observations_saved == 7
    assert result.note is None
    assert db.execute("SELECT COUNT(*) FROM forecasts").fetchone() == (7,)
    assert db.execute("SELECT COUNT(*) FROM forecast_history").fetchone() == (14,)
    assert db.execute(
        "SELECT city, date, min_temp, max_temp FROM observations ORDER BY date"
    ).fetchall()[0] == ("Tel Aviv", "2026-12-10", 7.3, 18.3)


def test_refresh_requests_the_finished_days_of_last_week(observation_requests):
    refresh_forecast("Tel Aviv")  # the pull's first day, "today", is 2026-12-17

    assert observation_requests == [(date(2026, 12, 10), date(2026, 12, 16))]


def test_refresh_catches_up_on_older_forecast_days(observation_requests, db):
    save_forecast(db, "Tel Aviv", [DailyTemp(date(2026, 11, 20), 20.0, 10.0)], PULL)

    refresh_forecast("Tel Aviv")

    assert observation_requests == [(date(2026, 11, 20), date(2026, 12, 16))]


def test_refresh_never_saves_today_as_observed(fake_api, db, sample_archive_payload):
    sample_archive_payload["daily"]["time"] = [f"2026-12-{d}" for d in range(11, 18)]

    assert refresh_forecast("Tel Aviv").observations_saved == 6
    assert db.execute("SELECT MAX(date) FROM observations").fetchone() == ("2026-12-16",)


@pytest.mark.parametrize("error", [requests.ConnectionError("archive down"), ValueError("archive down")])
def test_refresh_keeps_forecast_when_observations_fail(fake_api, monkeypatch, db, error):
    def boom(location, start, end):
        raise error

    monkeypatch.setattr(mcp_server, "fetch_observations", boom)

    result = refresh_forecast("Tel Aviv")

    assert result.days_saved == 7
    assert result.observations_saved == 0
    assert "archive down" in result.note
    assert len(load_forecast(db, "Tel Aviv")) == 7
    assert db.execute("SELECT COUNT(*) FROM forecast_history").fetchone() == (7,)


# --- forecast_accuracy ---

@pytest.fixture
def observed(seeded):
    """The seeded week, plus what the first two days turned out to be."""
    save_observations(
        seeded,
        "Tel Aviv",
        [Observation(date(2026, 12, 17), 21.0, 10.0), Observation(date(2026, 12, 18), 18.5, 11.256)],
        PULL + timedelta(days=2),
    )
    return seeded


def test_forecast_accuracy_by_days_ahead(observed):
    result = forecast_accuracy("tel aviv")

    assert result.city == "Tel Aviv"
    assert result.note is None
    assert [r.model_dump() for r in result.by_days_ahead] == [
        {
            "days_ahead": 0, "forecasts": 1, "days": 1,
            "max_temp_error": 1.0, "min_temp_error": 0.0,
            "max_temp_bias": -1.0, "min_temp_bias": 0.0,
        },
        {
            "days_ahead": 1, "forecasts": 1, "days": 1,
            "max_temp_error": 2.5, "min_temp_error": 0.26,
            "max_temp_bias": 2.5, "min_temp_bias": -0.26,
        },
    ]


def test_forecast_accuracy_without_observations_has_note(seeded):
    result = forecast_accuracy("Tel Aviv")

    assert result.by_days_ahead == []
    assert "refresh_forecast" in result.note


def test_forecast_accuracy_reads_old_db_without_the_tables(old_db_path):
    before = old_db_path.read_bytes()

    result = forecast_accuracy("Tel Aviv")

    assert result.by_days_ahead == []
    assert "refresh_forecast" in result.note
    assert old_db_path.read_bytes() == before


def test_forecast_accuracy_missing_db_is_an_error_and_not_created(temp_db_path):
    with pytest.raises(ToolError, match="refresh_forecast"):
        forecast_accuracy("Tel Aviv")

    assert not temp_db_path.exists()


def test_forecast_accuracy_does_not_write(observed, temp_db_path):
    before = temp_db_path.read_bytes()

    forecast_accuracy("Tel Aviv")

    assert temp_db_path.read_bytes() == before


# --- through the MCP server (in-process, same path a client call takes) ---

def test_tools_are_listed_with_annotations():
    tools = {t.name: t for t in asyncio.run(server.list_tools())}

    assert set(tools) == {"get_forecast", "refresh_forecast", "forecast_accuracy"}
    assert tools["forecast_accuracy"].annotations.read_only_hint is True
    assert tools["forecast_accuracy"].annotations.open_world_hint is False
    assert tools["forecast_accuracy"].input_schema["required"] == ["city"]
    assert tools["refresh_forecast"].annotations.idempotent_hint is False
    assert tools["get_forecast"].annotations.read_only_hint is True
    assert tools["get_forecast"].annotations.open_world_hint is False
    assert tools["refresh_forecast"].annotations.read_only_hint is False
    assert tools["refresh_forecast"].annotations.destructive_hint is False
    assert set(tools["get_forecast"].input_schema["required"]) == {"city", "start_date", "end_date"}


def test_call_tool_returns_structured_content(seeded):
    result = asyncio.run(server.call_tool(
        "get_forecast",
        {"city": "Tel Aviv", "start_date": "2026-12-17", "end_date": "2026-12-18"},
    ))

    assert result.is_error is False
    assert [d["date"] for d in result.structured_content["days"]] == ["2026-12-17", "2026-12-18"]
    second = result.structured_content["days"][1]
    assert second["precipitation_sum"] == 0.5
    assert second["precipitation_probability_max"] == 10
    assert second["uv_index_max"] == 4.0
    assert second["wind_speed_10m_max"] == 16.0
    assert second["wave_height_max"] == 0.2


def test_call_forecast_accuracy_returns_structured_content(observed):
    result = asyncio.run(server.call_tool("forecast_accuracy", {"city": "Tel Aviv"}))

    assert result.is_error is False
    groups = result.structured_content["by_days_ahead"]
    assert [(g["days_ahead"], g["max_temp_error"]) for g in groups] == [(0, 1.0), (1, 2.5)]


def test_call_tool_reports_tool_error(seeded):
    with pytest.raises(ToolError, match="after end_date"):
        asyncio.run(server.call_tool(
            "get_forecast",
            {"city": "Tel Aviv", "start_date": "2026-12-20", "end_date": "2026-12-17"},
        ))
