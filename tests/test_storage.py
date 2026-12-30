import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from weather_tracker.api import DailyTemp
from weather_tracker.storage import (
    ADDED_COLUMNS,
    connect,
    connect_readonly,
    load_forecast,
    load_range,
    resolve_db_path,
    save_forecast,
)

FIRST_PULL = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
SECOND_PULL = datetime(2026, 12, 29, 14, 30, tzinfo=UTC)


def _week(start: date, offset: float = 0.0) -> list[DailyTemp]:
    return [
        DailyTemp(
            start + timedelta(days=i), 20.0 + i + offset, 10.0 + i + offset, 1.5 + offset, 40, 3.5,
            15.0, 0.5,
        )
        for i in range(7)
    ]


def test_connect_creates_schema(db):
    columns = [row[1] for row in db.execute("PRAGMA table_info(forecasts)")]

    assert columns == ["city", "date", "min_temp", "max_temp", "fetched_at", *ADDED_COLUMNS]


def test_connect_is_idempotent(temp_db_path):
    connect(temp_db_path).close()
    connect(temp_db_path).close()  # second open must not fail on existing table


def test_save_stores_all_fields(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)

    rows = load_forecast(db, "Tel Aviv")
    assert len(rows) == 7
    assert rows[0] == ("2026-12-29", 10.0, 20.0, "2026-12-29T08:00:00+00:00", 1.5, 40.0, 3.5, 15.0, 0.5)
    assert rows[-1] == ("2027-01-04", 16.0, 26.0, "2026-12-29T08:00:00+00:00", 1.5, 40.0, 3.5, 15.0, 0.5)


def test_new_pull_replaces_old_rows(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29), offset=0.5), SECOND_PULL)

    rows = load_forecast(db, "Tel Aviv")
    assert len(rows) == 7
    assert rows[0] == ("2026-12-29", 10.5, 20.5, "2026-12-29T14:30:00+00:00", 2.0, 40.0, 3.5, 15.0, 0.5)
    assert {r[3] for r in rows} == {"2026-12-29T14:30:00+00:00"}


def test_overlapping_pull_keeps_old_days_and_adds_new(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 31), offset=5), SECOND_PULL)

    rows = load_forecast(db, "Tel Aviv")
    assert [r[0] for r in rows][:3] == ["2026-12-29", "2026-12-30", "2026-12-31"]
    assert len(rows) == 9
    assert rows[0][3] == "2026-12-29T08:00:00+00:00"  # not in 2nd pull: untouched
    assert rows[2] == ("2026-12-31", 15.0, 25.0, "2026-12-29T14:30:00+00:00", 6.5, 40.0, 3.5, 15.0, 0.5)  # replaced
    assert rows[-1][0] == "2027-01-06"  # new day inserted


def test_cities_are_stored_separately(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    save_forecast(db, "Haifa", _week(date(2026, 12, 29), offset=-3), FIRST_PULL)

    assert len(load_forecast(db, "Tel Aviv")) == 7
    assert load_forecast(db, "Haifa")[0][1:3] == (7.0, 17.0)
    assert db.execute("SELECT COUNT(*) FROM forecasts").fetchone() == (14,)


def test_missing_values_stored_as_null(db):
    save_forecast(db, "Tel Aviv", [DailyTemp(date(2026, 12, 29), None, None)], FIRST_PULL)

    assert load_forecast(db, "Tel Aviv") == [
        ("2026-12-29", None, None, "2026-12-29T08:00:00+00:00", *[None] * 5)
    ]


def test_db_path_comes_from_env(temp_db_path):
    assert resolve_db_path() == str(temp_db_path)


def test_db_path_default(monkeypatch):
    monkeypatch.delenv("WEATHER_DB")

    assert resolve_db_path() == "weather.db"


# --- databases created before some of ADDED_COLUMNS existed ---

OLD_ROWS = [
    ("2026-12-16", 9.0, 18.0, "2026-12-16T08:00:00+00:00", *[None] * 5),
    ("2026-12-17", 10.0, 19.0, "2026-12-16T08:00:00+00:00", *[None] * 5),
]


def test_connect_adds_columns_and_keeps_rows(old_db_path):
    for _ in range(2):  # the second open has nothing left to migrate
        with closing(connect(old_db_path)) as conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(forecasts)")]
            assert columns[-5:] == list(ADDED_COLUMNS)
            assert load_forecast(conn, "Tel Aviv") == OLD_ROWS


def test_readonly_load_works_before_migration(old_db_path):
    with closing(connect_readonly(old_db_path)) as conn:
        assert load_forecast(conn, "Tel Aviv") == OLD_ROWS
        assert load_range(conn, "Tel Aviv", date(2026, 12, 17), date(2026, 12, 17)) == [
            ("Tel Aviv", *OLD_ROWS[1])
        ]


# --- read-only access ---

def test_load_range_bounds_are_inclusive_and_ordered(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)

    rows = load_range(db, "Tel Aviv", date(2026, 12, 30), date(2027, 1, 1))

    assert [r[1] for r in rows] == ["2026-12-30", "2026-12-31", "2027-01-01"]


def test_load_range_city_case_insensitive_and_filtered(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    save_forecast(db, "Haifa", _week(date(2026, 12, 29)), FIRST_PULL)

    rows = load_range(db, "TEL AVIV", date(2026, 12, 29), date(2026, 12, 29))

    assert rows == [("Tel Aviv", "2026-12-29", 10.0, 20.0, "2026-12-29T08:00:00+00:00", 1.5, 40.0, 3.5, 15.0, 0.5)]


def test_connect_readonly_reads_but_refuses_writes(db, temp_db_path):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)

    with closing(connect_readonly(temp_db_path)) as ro:
        assert len(load_forecast(ro, "Tel Aviv")) == 7
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            save_forecast(ro, "Tel Aviv", _week(date(2026, 12, 29)), SECOND_PULL)


def test_connect_readonly_does_not_create_missing_file(tmp_path):
    path = tmp_path / "missing.db"

    with pytest.raises(sqlite3.OperationalError):
        connect_readonly(path)

    assert not path.exists()
