from contextlib import closing
from datetime import UTC, date, datetime

import pytest
import requests

from weather_tracker import cli
from weather_tracker.api import DailyTemp
from weather_tracker.storage import connect, load_forecast

FIRST_PULL = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
SECOND_PULL = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)


@pytest.fixture
def fake_fetch(monkeypatch, sample_payload, sample_marine_payload):
    monkeypatch.setattr(cli, "fetch_forecast", lambda location, days: sample_payload)
    monkeypatch.setattr(cli, "fetch_marine", lambda location, days: sample_marine_payload)
    return sample_payload


def _stored(path):
    with closing(connect(path)) as conn:
        return load_forecast(conn, "Tel Aviv")


def test_format_table():
    table = cli.format_table([
        DailyTemp(date(2026, 12, 17), 19.4, 11.2, 4.25, 65, 3.15, 14.5, 1.04),
        DailyTemp(date(2026, 12, 18), None, 9.94),
    ])

    lines = table.splitlines()
    assert lines[0].split() == [
        "Date", "Max", "(°C)", "Min", "(°C)", "Precip", "(mm)", "Precip", "(%)", "UV", "max",
        "Wind", "(km/h)", "Waves", "(m)",
    ]
    assert lines[2].split() == ["2026-12-17", "19.4", "11.2", "4.2", "65", "3.1", "14.5", "1.04"]
    assert lines[3].split() == ["2026-12-18", "n/a", "9.9", *["n/a"] * 5]
    assert len({len(line) for line in lines}) == 1  # columns line up


def test_main_prints_table(fake_fetch, capsys, tmp_path):
    assert cli.main(db_path=tmp_path / "w.db") == 0

    out = capsys.readouterr().out
    assert "Tel Aviv" in out
    assert "2026-12-17" in out and "2026-12-23" in out
    assert len([line for line in out.splitlines() if line.startswith("2026-")]) == 7


def test_main_saves_forecast(fake_fetch, tmp_path):
    path = tmp_path / "w.db"

    assert cli.main(db_path=path, now=FIRST_PULL) == 0

    rows = _stored(path)
    assert len(rows) == 7
    assert rows[0] == ("2026-12-17", 11.2, 19.4, "2026-12-17T08:00:00+00:00", 0.0, 3.0, 3.15, 14.5, 0.64)


def test_main_twice_replaces_rows(fake_fetch, tmp_path):
    path = tmp_path / "w.db"
    cli.main(db_path=path, now=FIRST_PULL)
    fake_fetch["daily"]["temperature_2m_max"][0] = 25.0

    assert cli.main(db_path=path, now=SECOND_PULL) == 0

    rows = _stored(path)
    assert len(rows) == 7
    assert rows[0] == ("2026-12-17", 11.2, 25.0, "2026-12-17T20:00:00+00:00", 0.0, 3.0, 3.15, 14.5, 0.64)


def test_main_upgrades_old_db_and_fills_days_it_covers(fake_fetch, old_db_path):
    assert cli.main(db_path=old_db_path, now=FIRST_PULL) == 0

    rows = _stored(old_db_path)
    assert len(rows) == 8
    # Before the pull's first day: kept as it was, new fields NULL.
    assert rows[0] == ("2026-12-16", 9.0, 18.0, "2026-12-16T08:00:00+00:00", *[None] * 5)
    assert rows[1] == ("2026-12-17", 11.2, 19.4, "2026-12-17T08:00:00+00:00", 0.0, 3.0, 3.15, 14.5, 0.64)


def test_main_uses_env_db_by_default(fake_fetch, temp_db_path):
    assert cli.main(now=FIRST_PULL) == 0

    assert len(_stored(temp_db_path)) == 7


def test_main_db_error_still_prints_table(fake_fetch, capsys, tmp_path):
    assert cli.main(db_path=tmp_path) == 1  # a directory can't be opened as a DB

    captured = capsys.readouterr()
    assert "2026-12-17" in captured.out
    assert "Error saving forecast" in captured.err


def test_main_reports_network_error_and_saves_nothing(monkeypatch, capsys, tmp_path):
    def boom(location, days):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(cli, "fetch_forecast", boom)
    path = tmp_path / "w.db"

    assert cli.main(db_path=path) == 1
    assert "no network" in capsys.readouterr().err
    assert not path.exists()


def test_main_without_marine_data_saves_null(fake_fetch, sample_marine_payload, capsys, tmp_path):
    sample_marine_payload["daily"]["wave_height_max"] = [None] * 7
    path = tmp_path / "w.db"

    assert cli.main(db_path=path, now=FIRST_PULL) == 0

    assert [row[-2:] for row in _stored(path)][:2] == [(14.5, None), (31.2, None)]
    assert "n/a" in capsys.readouterr().out


def test_main_marine_outage_keeps_saved_waves(fake_fetch, monkeypatch, capsys, tmp_path):
    path = tmp_path / "w.db"
    cli.main(db_path=path, now=FIRST_PULL)
    before = _stored(path)

    def boom(location, days):
        raise requests.ConnectionError("marine down")

    monkeypatch.setattr(cli, "fetch_marine", boom)

    assert cli.main(db_path=path, now=SECOND_PULL) == 1
    assert "marine down" in capsys.readouterr().err
    assert _stored(path) == before
