"""Half-month calendars: 24 values, from early January to late December."""

from datetime import date

_MONTHS = ("janv.", "févr.", "mars", "avril", "mai", "juin",
           "juil.", "août", "sept.", "oct.", "nov.", "déc.")  # fmt: skip
_LAST_DAY = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_GOOD = 0.45  # share of the peak: keeps three quarters of the sightings of a species


def half_month(day: date) -> int:
    """0 for 1-15 January, 1 for the rest of January... 23 for the end of December."""
    return (day.month - 1) * 2 + (day.day > 15)


def best_period(values: list[float]) -> str:
    """Good half-months of a smoothed calendar, in French; one weak gap is bridged."""
    if not any(values):
        return ""
    good = [v >= max(values) * _GOOD for v in values]
    good = [g or (0 < i < 23 and good[i - 1] and good[i + 1]) for i, g in enumerate(good)]
    runs, start = [], None
    for i, on in enumerate([*good, False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            runs.append((start, i - 1))
            start = None
    if len(runs) == 1 and runs[0] == (0, 23):
        return "toute l'année"
    if len(runs) > 1 and runs[0][0] == 0 and runs[-1][1] == 23:  # a season across New Year
        runs = [(runs[-1][0], runs[0][1]), *runs[1:-1]]
    return " et ".join(f"{_first(a)} – {_last(b)}" for a, b in runs)


def _first(half: int) -> str:
    return f"{'16' if half % 2 else '1er'} {_MONTHS[half // 2]}"


def _last(half: int) -> str:
    return f"{_LAST_DAY[half // 2] if half % 2 else 15} {_MONTHS[half // 2]}"


def smooth(values: list[float]) -> list[float]:
    """Neighbouring half-months averaged, then scaled so that the peak is 1."""
    around = [(values[i - 1] + 2 * values[i] + values[(i + 1) % 24]) / 4 for i in range(24)]
    peak = max(around)
    return [round(v / peak, 2) if peak else 0.0 for v in around]
