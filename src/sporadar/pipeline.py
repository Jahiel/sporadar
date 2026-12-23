"""Runs the whole analysis of one department and writes its result."""

import contextlib
import pickle
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from functools import partial
from pathlib import Path

import numpy as np

from sporadar import check, land, rocks, satellite, season, sightings, spots, store, trees, weather
from sporadar.geo import CELL, TO_DEGREES, Grid
from sporadar.score import Land, basket, habitat, potentials, relief
from sporadar.species import EDIBLE, TOXIC, Edible, Toxic

STEPS = {
    "lidar": "Relief et arbres, LiDAR de l'IGN",
    "forest": "Essences des forêts",
    "geology": "Géologie",
    "zones": "Zones protégées et forêts publiques",
    "satellite": "Images Sentinel-2 de l'été",
    "weather": "Pluie et température depuis 1991",
    "sightings": "Observations de champignons",
    "score": "Calcul du potentiel",
    "spots": "Choix des coins et accès",
}
_WRITE_EVERY = 0.4  # seconds between two progress updates on disk
_REGIONAL_WEIGHT = 0.1  # a sighting around the department counts for a tenth of a local one
_COMMON = 6  # sightings at which a species reaches half its weight
_PRESENT = 0.5  # below this, the species is not said to grow here
_TOXIC_SHOWN = 8
_AUTUMN_MONTHS = (9, 10, 11, 12)
_KEPT = 24 * 3600  # seconds during which the downloads of an interrupted run can be reused
_TREES = 2  # metres: lower plants do not count in the tree height of a spot
_FLAT = 4  # degrees: no aspect below
_WORTH_SHOWING = 12  # index
_ASPECTS = ("nord", "nord-est", "est", "sud-est", "sud", "sud-ouest", "ouest", "nord-ouest")


class Progress:
    """State of each step, mirrored in status.json for the page to read."""

    def __init__(self, path: Path):
        self._path, self._lock, self._written = path, threading.Lock(), 0.0
        self._steps = {k: {"key": k, "label": v, "state": "waiting"} for k, v in STEPS.items()}
        self._write()

    def _write(self) -> None:
        store.write_json(self._path, {"steps": list(self._steps.values())})
        self._written = time.monotonic()

    def advance(self, key: str, done: int, total: int) -> None:
        with self._lock:
            self._steps[key].update(done=done, total=total)
            if time.monotonic() - self._written > _WRITE_EVERY:
                self._write()

    @contextlib.contextmanager
    def step(self, key: str):
        self._set(key, "running")
        try:
            yield lambda done, total: self.advance(key, done, total)
        except BaseException:
            self._set(key, "failed")
            raise
        self._set(key, "done")

    def _set(self, key: str, state: str) -> None:
        with self._lock:
            self._steps[key]["state"] = state
            self._write()


def run(code: str, name: str) -> None:
    """Analyses a department: writes result.json and its map layers."""
    home = store.folder(code)
    work = home / "work"
    work.mkdir(parents=True, exist_ok=True)
    progress = Progress(home / "status.json")
    today = date.today()
    department = land.outline(code)
    grid = Grid.around(department)
    inside = grid.burn([(department, 1)]) > 0

    data = _download(code, department, grid, inside, work, today, progress)
    no_go, public, forests = (data["zones"][key] for key in ("no_go", "public", "names"))
    canopy, cover = data["lidar"]["canopy"], data["lidar"]["cover"]
    records, seen = data["weather"], data["sightings"]

    with progress.step("score"):
        natural = inside & (data["forest"] > 0) & ~np.isnan(data["lidar"]["ground"])
        cells = np.flatnonzero(natural)
        view = _land(grid, cells, data)
        summer = data.pop("satellite")["dates"].tolist()  # frees up to 400 MB
        scores = potentials(view)
        habitats = habitat(view)
        presence = {key: _presence(found) for key, found in seen.items()}
        by_presence = sorted(seen, key=lambda key: -presence[key])
        present = [k for k in by_presence if k in EDIBLE and presence[k] >= _PRESENT]
        toxic = [k for k in by_presence if k in TOXIC and presence[k] >= _PRESENT]
        weights = {k: EDIBLE[k].value * presence[k] / (presence[k] + _COMMON) for k in present}

        def full(values):
            plane = np.zeros(grid.shape, "u1")
            plane.ravel()[cells] = values
            return plane

        index = full(basket(scores, weights, habitats))
        checks = {k: check.compare(full(scores[k]), natural, seen[k].local) for k in present}
        layers = {
            "index": lambda: index,
            **{key: partial(full, scores[key]) for key in present},
            "canopy": lambda: np.nan_to_num(canopy).astype("u1") * inside,
            "leaves": lambda: full(np.clip((np.nan_to_num(view.ndmi) + 0.12) * 200, 1, 100)),
            "no_go": lambda: ((no_go > 0) & inside).astype("u1"),
        }
        layers_file = f"layers-{datetime.now():%Y%m%d%H%M%S}.tif"
        store.save_layers(home / layers_file, grid, layers)

    with progress.step("spots") as report:
        board = spots.Board(index, full(habitats), no_go, public, cover)
        counts = spots.wanted(habitats)
        chosen = spots.choose(spots.candidates(board, counts), counts, grid, report)
        with ThreadPoolExecutor(6) as pool:
            places = pool.map(lambda spot: spots.describe(spot, grid, board, forests), chosen)
            described = []
            for number, (spot, place) in enumerate(zip(chosen, places, strict=True), 1):
                here, near = _cells_around(cells, grid, spot["row"], spot["col"])
                ground = _ground(view, here, near, scores, present)
                described.append({"id": number, **place, **ground})

    bands = weather.altitude_bands(view.altitude, records)
    shares = weather.calendar(records, bands)
    result = {
        "code": code,
        "name": name,
        "date": today.isoformat(),
        "layers": layers_file,
        "bounds": _bounds(department),
        "towns": land.towns(code),
        "spots": described,
        "species": {
            key: {
                "name": EDIBLE[key].name,
                "latin": EDIBLE[key].latin,
                "where": EDIBLE[key].where,
                "beware": EDIBLE[key].beware,
                "season": season.smooth(seen[key].halves),
                "check": checks[key],
                **_calendar(EDIBLE[key], seen[key]),
            }
            for key in present
        },
        "toxic": {key: _calendar(TOXIC[key], seen[key]) for key in toxic[:_TOXIC_SHOWN]},
        "climate": {"bands": bands, "shares": shares},
        "period": season.best_period(_overall(weights, seen, shares)),
        "rule": {
            "mm": weather.RAIN_MM,
            "days": weather.RAIN_DAYS,
            "temp": weather.MEAN_TEMP,
            "test": weather.check_rule(records, _dated(seen, present, grid)),
        },
        "sources": {
            "lidar": round(float((~np.isnan(view.canopy)).mean()), 2),
            "sentinel": summer,
            "stations": len(records.lat),
            "measured_until": str(records.days()[-1]),
            "natural_km2": round(len(cells) * (CELL / 1000) ** 2),
        },
    }
    store.write_json(home / "result.json", result)
    store.remove_old_layers(code, keep=layers_file)
    store.delete(home / "outlook.json")
    shutil.rmtree(work)  # our own downloads: up to a gigabyte that a new analysis would refresh


def _download(code, department, grid, inside, work: Path, today: date, progress: Progress) -> dict:
    """Reads every source at once. What an interrupted run got less than a day ago is reused."""

    def saved(key, read):
        path = work / f"{key}.pkl"
        with progress.step(key) as report:
            if path.exists() and time.time() - path.stat().st_mtime < _KEPT:
                return pickle.loads(path.read_bytes())  # noqa: S301 - written by us just below
            value = read(report)
            draft = path.with_suffix(".tmp")
            draft.write_bytes(pickle.dumps(value, protocol=5))
            draft.replace(path)
            return value

    names = {key: list(kind.taxa) for key, kind in {**EDIBLE, **TOXIC}.items()}
    sources = {
        "lidar": lambda report: land.lidar(grid, department, report),
        "forest": lambda report: land.forest(grid, report),
        "geology": lambda _: land.geology(code, grid, work),
        "zones": lambda _: land.zones(grid),
        "satellite": lambda report: satellite.vegetation(grid, department, today, work, report),
        "weather": lambda _: weather.stations(code, weather.FIRST_DAY, today),
        "sightings": lambda report: sightings.collect(names, grid, inside, report),
    }
    with ThreadPoolExecutor(len(sources)) as pool:
        futures = {key: pool.submit(saved, key, read) for key, read in sources.items()}
        return {key: future.result() for key, future in futures.items()}


def _land(grid: Grid, cells: np.ndarray, data: dict) -> Land:
    def pick(plane):
        return plane.ravel()[cells]

    ground = data["lidar"]["ground"]
    altitude = pick(ground)
    latitude = grid.latlon(grid.h // 2, grid.w // 2)[0]
    return Land(
        trees=pick(data["forest"]),
        rocks=pick(data["geology"]),
        altitude=altitude,
        **relief(ground, latitude, cells),
        canopy=pick(data["lidar"]["canopy"]),
        cover=pick(data["lidar"]["cover"]),
        ndvi=pick(data["satellite"]["ndvi"]),
        ndmi=pick(data["satellite"]["ndmi"]),
        moisture=weather.moisture(data["weather"], grid, altitude, *np.divmod(cells, grid.w)),
    )


def _presence(found: sightings.Sightings) -> float:
    regional = 0 if found.radius_km > 500 else sum(found.halves)
    return len(found.local) + _REGIONAL_WEIGHT * regional


def _calendar(kind: Edible | Toxic, found: sightings.Sightings) -> dict:
    return {
        "short": kind.short,
        "halves": found.halves,
        "radius_km": found.radius_km,
        "seen": len(found.local),
        "best": season.best_period(found.halves),
    }


def _overall(weights: dict, seen: dict, shares: list[list[float]]) -> list[float]:
    """Half-month value of an outing: what is in season, times the odds of good weather."""
    climate = np.mean(shares, 0)
    total = np.zeros(24)
    for key, weight in weights.items():
        total += weight * np.array(season.smooth(seen[key].halves))
    return (total * climate).tolist()


def _dated(seen: dict, present: list[str], grid: Grid) -> list[tuple[date, float, float]]:
    """Autumn sightings with a full date, one per day and square kilometre."""
    unique = {
        (s["date"], s["row"] // 50, s["col"] // 50): s
        for key in present
        for s in seen[key].local
        if s["date"] and s["date"].month in _AUTUMN_MONTHS
    }
    return [(s["date"], *grid.latlon(s["row"], s["col"])) for s in unique.values()]


def _cells_around(cells: np.ndarray, grid: Grid, row: int, col: int) -> tuple[int, np.ndarray]:
    """Positions in `cells` of a spot, and of the natural cells of the 5 x 5 square around it."""
    square = [(r * grid.w + c) for r in range(row - 2, row + 3) for c in range(col - 2, col + 3)]
    found = np.searchsorted(cells, square).clip(max=len(cells) - 1)
    return int(np.searchsorted(cells, row * grid.w + col)), found[cells[found] == square]


def _ground(view: Land, here: int, near: np.ndarray, scores: dict, present: list[str]) -> dict:
    """What the ground looks like at a spot and in the natural cells near it."""
    tree, slope = view.trees[here], float(view.slope[near].mean())
    downhill = np.radians(view.aspect[near])
    facing = np.degrees(np.arctan2(np.sin(downhill).mean(), np.cos(downhill).mean())) % 360
    tall = view.canopy[near][view.canopy[near] > _TREES]
    cover, leaf = view.cover[near].mean(), view.ndmi[near].mean()
    same_trees = view.ndmi[view.trees == tree]
    values = {key: round(float(scores[key][near].mean())) for key in present}
    return {
        "scores": {key: value for key, value in values.items() if value >= _WORTH_SHOWING},
        "trees": trees.NAMES[tree],
        "rock": rocks.NAMES[view.rocks[here]],
        "z": round(float(view.altitude[here])),
        "slope": round(slope),
        "aspect": _ASPECTS[int((facing + 22.5) // 45) % 8] if slope >= _FLAT else None,
        "height": round(float(np.percentile(tall, 75))) if len(tall) else None,
        "cover": None if np.isnan(cover) else round(100 * float(cover)),
        # Share of the same trees whose leaves are drier.
        "leaves": None
        if np.isnan(leaf)
        else int(np.clip(100 * np.nanmean(same_trees < leaf), 1, 99)),
    }


def _bounds(department) -> list[list[float]]:
    west, south, east, north = TO_DEGREES.transform_bounds(*department.bounds)
    return [[round(south, 4), round(west, 4)], [round(north, 4), round(east, 4)]]
