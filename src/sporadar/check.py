"""Tests the index on real sightings: does it do better than a random point?"""

import numpy as np

_PRECISE = 150  # metres
_MIN_SIGHTINGS = 8
_RANDOM_POINTS = 6000
_DRAWS = 200


def _around(plane: np.ndarray, row, col) -> np.ndarray:
    """Best of the 3 x 3 cells around each point: sightings are no more precise than that."""
    return np.max([plane[row + i, col + j] for i in (-1, 0, 1) for j in (-1, 0, 1)], 0)


def compare(index: np.ndarray, natural: np.ndarray, local: list[dict]) -> dict:
    """Chance that a place where the species was seen beats a random natural place (0.5 = luck)."""
    precise = {
        (s["row"] // 2, s["col"] // 2): (s["row"], s["col"])  # one per 40 m
        for s in local
        if s["precision"] is not None and s["precision"] <= _PRECISE
    }
    places = [p for p in precise.values() if _around(natural, *p)]
    if len(places) < _MIN_SIGHTINGS:
        return {"n": len(places)}
    seen = _around(index, *np.array(places).T)
    random = np.random.default_rng(1)
    cells = random.choice(np.flatnonzero(natural), _RANDOM_POINTS)
    ground = np.sort(_around(index, *np.divmod(cells, index.shape[1])))

    def wins(sample):
        below = np.searchsorted(ground, sample, "left")
        ties = np.searchsorted(ground, sample, "right") - below
        return float((below + ties / 2).mean() / len(ground))

    low, high = np.percentile(
        [wins(random.choice(seen, len(seen))) for _ in range(_DRAWS)], (5, 95)
    )
    return {
        "n": len(seen),
        "wins": round(wins(seen), 2),
        "low": round(float(low), 2),
        "high": round(float(high), 2),
    }
