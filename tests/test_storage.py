import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from weather_tracker.api import DailyTemp, Observation
from weather_tracker.storage import (
    ADDED_COLUMNS,
    connect,
    connect_readonly,
    first_unobserved_day,
    load_accuracy,
    load_forecast,
    load_range,
    resolve_db_path,
    save_forecast,
    save_observations,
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


# --- forecast_history ---

def _history(db, city="Tel Aviv"):
    return db.execute(
        "SELECT date, days_ahead, max_temp, fetched_at FROM forecast_history"
        " WHERE city = ? ORDER BY id",
        (city,),
    ).fetchall()


def test_every_pull_is_added_to_history(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    first = _history(db)
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29), offset=0.5), SECOND_PULL)
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29), offset=1), SECOND_PULL)  # same second

    rows = _history(db)
    assert len(rows) == 21
    assert rows[:7] == first
    assert [r[2] for r in rows[::7]] == [20.0, 20.5, 21.0]
    assert len(load_forecast(db, "Tel Aviv")) == 7


def test_history_stores_all_fields(db):
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)

    columns = ("date", "min_temp", "max_temp", "fetched_at", *ADDED_COLUMNS)
    rows = db.execute(f"SELECT {', '.join(columns)} FROM forecast_history ORDER BY id").fetchall()
    assert rows == load_forecast(db, "Tel Aviv")


def test_days_ahead_counts_from_the_local_day(db):
    # 23:00 UTC on the 28th is already the 29th in Tel Aviv.
    late = datetime(2026, 12, 28, 23, 0, tzinfo=UTC)
    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), late)

    assert [r[1] for r in _history(db)] == list(range(7))


def test_save_empty_forecast_does_nothing(db):
    save_forecast(db, "Tel Aviv", [], FIRST_PULL)

    assert _history(db) == []


# --- observations and accuracy ---

def test_new_observations_replace_old_ones(db):
    day = date(2026, 12, 28)
    save_observations(db, "Tel Aviv", [Observation(day, 17.0, 14.1)], FIRST_PULL)
    save_observations(db, "Tel Aviv", [Observation(day, 17.4, 14.0)], SECOND_PULL)

    assert db.execute("SELECT * FROM observations").fetchall() == [
        ("Tel Aviv", "2026-12-28", 14.0, 17.4, "2026-12-29T14:30:00+00:00")
    ]


def test_first_unobserved_day(db):
    assert first_unobserved_day(db, "Tel Aviv", before=date(2026, 12, 31)) is None

    save_forecast(db, "Tel Aviv", _week(date(2026, 12, 29)), FIRST_PULL)
    save_observations(db, "Haifa", [Observation(date(2026, 12, 29), 1.0, 1.0)], FIRST_PULL)

    assert first_unobserved_day(db, "Tel Aviv", before=date(2026, 12, 29)) is None
    assert first_unobserved_day(db, "Tel Aviv", before=date(2026, 12, 31)) == date(2026, 12, 29)

    save_observations(db, "Tel Aviv", [Observation(date(2026, 12, 29), 1.0, 1.0)], FIRST_PULL)
    assert first_unobserved_day(db, "Tel Aviv", before=date(2026, 12, 31)) == date(2026, 12, 30)


def test_load_accuracy_averages_by_days_ahead(db):
    def day(d, hi, lo):
        return DailyTemp(date(2026, 12, d), hi, lo)

    save_forecast(db, "Tel Aviv", [day(20, 20, 10), day(21, 23, 11), day(22, 30, 30)], FIRST_PULL)
    save_forecast(db, "Tel Aviv", [day(21, 21, 10), day(22, None, 12)], FIRST_PULL)
    save_forecast(db, "Haifa", [day(20, 0, 0)], FIRST_PULL)
    save_observations(
        db,
        "Tel Aviv",
        [Observation(date(2026, 12, 20), 22, 10), Observation(date(2026, 12, 21), 20, 13)],
        SECOND_PULL,
    )

    # The 22nd has no observation. Errors don't cancel out, biases do.
    assert load_accuracy(db, "tel aviv") == [
        ("Tel Aviv", 0, 2, 2, 1.5, 1.5, -0.5, -1.5),
        ("Tel Aviv", 1, 1, 1, 3.0, 2.0, 3.0, -2.0),
    ]


def test_load_accuracy_ignores_null_forecasts(db):
    save_forecast(db, "Tel Aviv", [DailyTemp(date(2026, 12, 20), None, 10)], FIRST_PULL)
    save_observations(db, "Tel Aviv", [Observation(date(2026, 12, 20), 22, 10)], SECOND_PULL)

    assert load_accuracy(db, "Tel Aviv") == []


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
            assert _history(conn) == []
            assert load_accuracy(conn, "Tel Aviv") == []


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
