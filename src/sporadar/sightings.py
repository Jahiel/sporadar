"""Dated mushroom sightings from GBIF: when each species is seen, and where in the department."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from sporadar import config
from sporadar.geo import TO_DEGREES, Grid
from sporadar.net import Progress, fetch_json
from sporadar.season import half_month

_PAGE = 300
_MAX_RECORDS = 3000  # per species: enough for every test, and GBIF stalls on deep pages
_ENOUGH = 40  # dated sightings needed to draw a calendar
_KM = 1000
# Around the department, then wider, then the whole country.
_RADII_KM = (60, 200, 1500)
# Import tools write a date without a day as the first of the month, or as the end of the year:
# such dates say nothing. Two years, because a leap day shifts the count.
_VAGUE_DAYS = {date(y, m, 1).timetuple().tm_yday for y in (2023, 2024) for m in range(1, 13)}
_VAGUE_DAYS |= {365, 366}


@dataclass
class Sightings:
    """What GBIF knows about one species."""

    halves: list[int]  # sightings per half-month, January to December
    radius_km: int  # how far around the department they were collected
    local: list[dict] = field(default_factory=list)  # inside the department


def _halves(facets: list[dict]) -> list[int]:
    counts = Counter()
    for item in facets[0]["counts"] if facets else []:
        day = int(item["name"])
        if day not in _VAGUE_DAYS:
            counts[half_month(date(2024, 12, 31) + timedelta(min(day, 365)))] += item["count"]
    return [counts[i] for i in range(24)]


def _day(row: dict) -> date | None:
    """Exact day of a sighting. GBIF leaves `day` out when the date is a period."""
    if row.get("day", 1) == 1:
        return None
    return date(row["year"], row["month"], row["day"])


def _search(taxa: list[int], box: dict, **query) -> dict:
    return fetch_json(
        f"{config.SIGHTINGS}/occurrence/search",
        {"taxonKey": taxa, "country": "FR", "hasGeospatialIssue": "false", **box, **query},
    )


def _box(grid: Grid, margin_km: int) -> dict:
    left, bottom, right, top = grid.bounds
    pad = margin_km * _KM
    west, south, east, north = TO_DEGREES.transform_bounds(
        left - pad, bottom - pad, right + pad, top + pad
    )
    return {
        "decimalLatitude": f"{south:.3f},{north:.3f}",
        "decimalLongitude": f"{west:.3f},{east:.3f}",
    }


def collect(
    names: dict[str, list[str]], grid: Grid, inside: np.ndarray, progress: Progress
) -> dict:
    """Sightings of each species; `names` maps our key to its scientific names."""

    def one(item) -> tuple[str, Sightings]:
        key, latin = item
        matches = [
            fetch_json(f"{config.SIGHTINGS}/species/match", {"name": n, "kingdom": "Fungi"})
            for n in latin
        ]
        taxa = [m["usageKey"] for m in matches if m.get("matchType") == "EXACT"]
        if not taxa:
            return key, Sightings([0] * 24, _RADII_KM[-1])
        for radius in _RADII_KM:
            answer = _search(
                taxa, _box(grid, radius), limit=0, facet="startDayOfYear", facetLimit=366
            )
            halves = _halves(answer["facets"])
            if sum(halves) >= _ENOUGH:
                break
        return key, Sightings(halves, radius, _local(taxa))

    def _local(taxa) -> list[dict]:
        rows, box = [], _box(grid, 0)
        while len(rows) < _MAX_RECORDS:
            page = _search(taxa, box, limit=_PAGE, offset=len(rows))
            rows += page["results"]
            if page["endOfRecords"]:
                break
        if not rows:
            return []
        row, col, valid = grid.cells(
            [r["decimalLatitude"] for r in rows], [r["decimalLongitude"] for r in rows]
        )
        valid &= inside[row.clip(0, grid.h - 1), col.clip(0, grid.w - 1)]
        return [
            {
                "row": int(row[i]),
                "col": int(col[i]),
                "date": _day(rows[i]),
                "precision": rows[i].get("coordinateUncertaintyInMeters"),
            }
            for i in np.flatnonzero(valid)
        ]

    result = {}
    with ThreadPoolExecutor(6) as pool:
        for key, found in pool.map(one, names.items()):
            result[key] = found
            progress(len(result), len(names))
    return result
