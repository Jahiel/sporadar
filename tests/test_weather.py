from datetime import date

import numpy as np
import pytest

from sporadar.season import best_period, half_month, smooth
from sporadar.sightings import _halves
from sporadar.weather import RAIN_DAYS, RAIN_MM, Stations, _parse, calendar, check_rule, favourable


def test_rule_counts_only_the_rain_of_its_window() -> None:
    rain, temp = np.zeros((1, 120)), np.full((1, 120), 12.0)
    rain[0, 50] = RAIN_MM
    met, known = favourable(rain, temp)
    nearest, farthest = RAIN_DAYS
    assert np.flatnonzero(met[0]).tolist() == list(range(50 + nearest, 50 + farthest + 1))
    assert np.flatnonzero(known[0])[0] == farthest


@pytest.mark.parametrize("temperature", [5.0, 25.0])
def test_rule_needs_mild_weather(temperature: float) -> None:
    met, _ = favourable(np.full((1, 60), 10.0), np.full((1, 60), temperature))
    assert not met.any()


def test_a_missing_day_makes_the_rule_unknown() -> None:
    rain, temp = np.full((1, 60), 10.0), np.full((1, 60), 12.0)
    rain[0, 20] = np.nan
    met, known = favourable(rain, temp)
    assert not known[0, 30:55].any()
    assert not met[0, 30:55].any()
    assert known[0, 55]


def test_station_files_are_read_by_column_name() -> None:
    content = (
        b"NUM_POSTE;NOM_USUEL;LAT;LON;ALTI;AAAAMMJJ;RR;TN;TX\n"
        b"13001005;AIX;43.5;5.4;173;20251231;9.9;1;2\n"
        b"13001005;AIX;43.5;5.4;173;20260101;4.2;2;8\n"
        b"13001005;AIX;43.5;5.4;173;20260103;;3;9\n"
    )
    records = _parse([content], date(2026, 1, 1), 3)
    np.testing.assert_allclose(records.rain, [[4.2, np.nan, np.nan]], rtol=1e-6)
    np.testing.assert_allclose(records.temp, [[5, np.nan, 6]])
    assert records.alt.tolist() == [173]


@pytest.fixture
def wet_octobers() -> Stations:
    """One station, 2001-2010, with enough rain for the rule every second October."""
    first = date(2001, 1, 1)
    days = (date(2011, 1, 1) - first).days
    rain, temp = np.zeros((1, days)), np.full((1, days), 12.0)
    for year in range(2001, 2011, 2):
        rain[0, (date(year, 9, 25) - first).days] = 80
    return Stations(np.array([43.0]), np.array([5.0]), np.array([100]), rain, temp, first)


def test_calendar_gives_the_share_of_good_years(wet_octobers: Stations) -> None:
    ((*shares,),) = calendar(wet_octobers, [(0, 9999)])
    assert shares[half_month(date(2001, 10, 10))] == pytest.approx(0.5 * 11 / 15, abs=0.01)
    assert shares[half_month(date(2001, 7, 10))] == 0


def test_rule_check_compares_with_the_same_dates_of_other_years(wet_octobers: Stations) -> None:
    seen = [(date(2003, 10, 8 + i % 14), 43.0, 5.0) for i in range(20)]
    assert check_rule(wet_octobers, seen[:5]) is None
    result = check_rule(wet_octobers, seen)
    assert result == {
        "n": 20,
        "met": 1.0,
        "usual": pytest.approx(4 / 9, abs=0.01),
        "useful": True,
    }
    every_year = [(date(2001 + i % 10, 10, 8), 43.0, 5.0) for i in range(20)]
    assert not check_rule(wet_octobers, every_year)["useful"]


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([0] * 18 + [4, 9, 9, 5, 0, 0], "16 oct. – 30 nov."),  # 4 of 9 is too low, 5 is enough
        ([0] * 18 + [9, 1, 9, 0, 0, 0], "1er oct. – 15 nov."),  # one weak half-month is bridged
        ([9, 9] + [0] * 20 + [9, 9], "1er déc. – 31 janv."),
        ([0] * 7 + [9] + [0] * 10 + [9] + [0] * 5, "16 avril – 30 avril et 1er oct. – 15 oct."),
        ([5] * 24, "toute l'année"),
        ([0] * 24, ""),
    ],
)
def test_best_period(values: list[int], expected: str) -> None:
    assert best_period(values) == expected


def test_smoothing_keeps_the_peak_at_one() -> None:
    values = smooth([0] * 10 + [8] + [0] * 13)
    assert values[9:12] == [0.5, 1.0, 0.5]
    assert smooth([0] * 24) == [0.0] * 24


def test_default_dates_are_not_sightings() -> None:
    counts = [{"name": day, "count": 5} for day in ("1", "92", "275", "280", "366")]
    halves = _halves([{"counts": counts}])
    assert sum(halves) == 5
    assert halves[half_month(date(2024, 10, 6))] == 5
