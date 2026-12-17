from datetime import date

import requests

from weather_tracker import cli
from weather_tracker.api import DailyTemp


def test_format_table():
    table = cli.format_table([
        DailyTemp(date(2026, 12, 17), 19.4, 11.2),
        DailyTemp(date(2026, 12, 18), None, 9.94),
    ])

    lines = table.splitlines()
    assert lines[0].split() == ["Date", "Max", "(°C)", "Min", "(°C)"]
    assert lines[2].split() == ["2026-12-17", "19.4", "11.2"]
    assert lines[3].split() == ["2026-12-18", "n/a", "9.9"]


def test_main_prints_table(monkeypatch, capsys, sample_payload):
    monkeypatch.setattr(cli, "fetch_forecast", lambda location, days: sample_payload)

    assert cli.main() == 0

    out = capsys.readouterr().out
    assert "Tel Aviv" in out
    assert "2026-12-17" in out and "2026-12-23" in out
    assert len([line for line in out.splitlines() if line.startswith("2026-")]) == 7


def test_main_reports_network_error(monkeypatch, capsys):
    def boom(location, days):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(cli, "fetch_forecast", boom)

    assert cli.main() == 1
    assert "no network" in capsys.readouterr().err
