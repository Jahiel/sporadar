"""Chooses the spots: best patches, clear of closed ground, houses and railways, easy to reach."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import hypot

import numpy as np
from scipy.ndimage import maximum_filter, uniform_filter
from shapely.geometry import Point, shape

from sporadar import config
from sporadar.geo import CELL, TO_DEGREES, Grid
from sporadar.land import NO_GO
from sporadar.net import Progress, bbox, wfs_all, wfs_page
from sporadar.score import BROADLEAF, CONIFER, HABITATS, MEADOW, RIVER

_TOTAL_WOOD = 24  # spots shared between conifer and broadleaf woods, by area
_WOOD_RANGE = (4, 20)
_WANTED = {RIVER: 3, MEADOW: 2}
_TRIES = 3  # candidates examined for each spot wanted
_CLOSED_MARGIN = 160  # metres kept from any no-go zone
_PATCH = 9  # cells: a spot is judged on the 180 m around it
_MIN_INDEX = 25
_MIN_COVER = 0.35  # mean tree cover of a wood worth the walk
_PRIVATE_MALUS = 20  # index points: public forest first, private land only when clearly better
_CANDIDATE_GAP = 1600  # metres
_GAP = {CONIFER: 4000, BROADLEAF: 3500, RIVER: 8000, MEADOW: 8000}
_GAP_OTHER_HABITAT = 1300
_MAX_ROAD, _MAX_PATH = 1400, 170
_ROAD_MALUS = 0.008  # index points per metre to the road
_QUIET = {"batiment": 110, "troncon_de_voie_ferree": 150}
_MOTORWAY_GAP = 200

_ROADS = ("Route à 1 chaussée", "Route à 2 chaussées", "Rond-point")
_PATHS = ("Sentier", "Chemin", "Route empierrée")


@dataclass
class Board:
    """Full-grid layers used to choose spots."""

    index: np.ndarray
    habitat: np.ndarray
    no_go: np.ndarray
    public: np.ndarray
    cover: np.ndarray


def wanted(habitats: np.ndarray) -> dict[int, int]:
    """Number of spots per habitat: woods share theirs by area."""
    conifer, broadleaf = ((habitats == code).sum() for code in (CONIFER, BROADLEAF))
    share = conifer / max(conifer + broadleaf, 1)
    pines = int(np.clip(round(_TOTAL_WOOD * share), *_WOOD_RANGE))
    return {CONIFER: pines, BROADLEAF: _TOTAL_WOOD - pines, **_WANTED}


def candidates(board: Board, counts: dict[int, int]) -> list[dict]:
    """Best patches of each habitat, at least _CANDIDATE_GAP apart."""
    margin = 2 * (_CLOSED_MARGIN // CELL) + 1
    free = ~maximum_filter(board.no_go > 0, margin)
    wooded = uniform_filter(np.nan_to_num(board.cover, nan=0.7), _PATCH) >= _MIN_COVER
    gap = _CANDIDATE_GAP // CELL
    found = []
    for code, count in counts.items():
        usable = free & (board.habitat == code)
        if code != MEADOW:
            usable &= wooded
        values = np.where(usable, board.index, 0).astype("f4")
        patch = uniform_filter(values, _PATCH)
        patch[board.public == 0] -= _PRIVATE_MALUS
        patch[~usable] = -np.inf
        fine = uniform_filter(values, 3)
        for _ in range(count * _TRIES):
            row, col = np.unravel_index(patch.argmax(), patch.shape)
            private = board.public[row, col] == 0
            index = patch[row, col] + _PRIVATE_MALUS * private
            if index < _MIN_INDEX:
                break
            # The spot itself is the best 60 m inside the patch.
            top, left = max(0, row - 4), max(0, col - 4)
            near = np.where(usable, fine, -1)[top : row + 5, left : col + 5]
            r, c = np.unravel_index(near.argmax(), near.shape)
            found.append(
                {
                    "code": code,
                    "row": int(top + r),
                    "col": int(left + c),
                    "index": round(float(index)),
                    "rank": float(patch[row, col]),
                }
            )
            patch[max(0, row - gap) : row + gap + 1, max(0, col - gap) : col + gap + 1] = -np.inf
    return found


def _around(layer: str, point: Point, reach: float) -> list[tuple[float, dict, object]]:
    """Distance, properties and geometry of the BD TOPO features within reach, nearest first."""
    features = wfs_all(f"BDTOPO_V3:{layer}", point.buffer(reach).bounds)
    shapes = [(shape(f["geometry"]), f["properties"]) for f in features]
    measured = [(geometry.distance(point), props, geometry) for geometry, props in shapes]
    return sorted((m for m in measured if m[0] <= reach), key=lambda m: m[0])


def _reach(spot: dict, grid: Grid) -> dict | None:
    """Adds road and path distances, or None when the place is out of reach or disturbed."""
    point = Point(grid.centre(spot["row"], spot["col"]))
    ways = _around("troncon_de_route", point, _MAX_ROAD)
    if any(d < _MOTORWAY_GAP and p["nature"] == "Type autoroutier" for d, p, _ in ways):
        return None
    road = next(
        (
            d
            for d, p, _ in ways
            if p["nature"] in _ROADS and p["acces_vehicule_leger"] == "Libre" and not p["prive"]
        ),
        None,
    )
    path = next((d for d, p, _ in ways if p["nature"] in _PATHS), None)
    if road is None or path is None or path > _MAX_PATH:
        return None
    if any(_around(layer, point, reach) for layer, reach in _QUIET.items()):
        return None
    return {**spot, "road": round(road), "path": round(path)}


def choose(found: list[dict], counts: dict[int, int], grid: Grid, progress: Progress) -> list[dict]:
    """Keeps the reachable candidates, best first, spread over the department."""
    kept: list[dict] = []
    with ThreadPoolExecutor(8) as pool:
        reachable = []
        for done, spot in enumerate(pool.map(lambda s: _reach(s, grid), found), 1):
            progress(done, len(found))
            if spot:
                reachable.append(spot)
    for spot in sorted(reachable, key=lambda s: s["road"] * _ROAD_MALUS - s["rank"]):
        code = spot["code"]
        if sum(k["code"] == code for k in kept) >= counts[code]:
            continue
        if all(
            CELL * hypot(spot["row"] - k["row"], spot["col"] - k["col"])
            >= (_GAP[code] if k["code"] == code else _GAP_OTHER_HABITAT)
            for k in kept
        ):
            kept.append(spot)
    return sorted(kept, key=lambda s: (s["code"], -s["index"]))


def describe(spot: dict, grid: Grid, board: Board, forests: list[str]) -> dict:
    """Location, names and access of a chosen spot, as sent to the page."""
    row, col = spot["row"], spot["col"]
    point = Point(grid.centre(row, col))
    lat, lon = grid.latlon(row, col)
    # The service answers with every commune whose bounding box holds the point.
    towns = wfs_page(config.COMMUNE, BBOX=bbox(point.buffer(1).bounds))["features"]
    town = next((t for t in towns if shape(t["geometry"]).contains(point)), None)
    parking = next(
        (
            (d, geometry)
            for d, p, geometry in _around("equipement_de_transport", point, 1500)
            if p["nature"] == "Parking"
        ),
        None,
    )
    named = [
        (d, p["toponyme"])
        for layer in ("lieu_dit_non_habite", "detail_orographique")
        for d, p, _ in _around(layer, point, 1500)
        if p["toponyme"]
    ]
    place = min(named)[1] if named else ""
    result = {
        "habitat": HABITATS[spot["code"]],
        "index": spot["index"],
        "lat": lat,
        "lon": lon,
        "commune": town["properties"]["nom_officiel"] if town else "",
        "place": place[:1].upper() + place[1:],
        "forest": forests[board.public[row, col]],
        "road": spot["road"],
        "path": spot["path"],
        "parking": None,
        "protected": _nearest_no_go(board.no_go, row, col),
    }
    if parking:
        away, geometry = parking
        x, y = geometry.centroid.coords[0]
        park_lon, park_lat = TO_DEGREES.transform(x, y)
        result["parking"] = {
            "distance": round(away),
            "lat": round(park_lat, 5),
            "lon": round(park_lon, 5),
        }
    return result


def _nearest_no_go(no_go: np.ndarray, row: int, col: int, reach: int = 30) -> dict | None:
    """Closest protected or military zone within 600 m."""
    top, left = max(0, row - reach), max(0, col - reach)
    window = no_go[top : row + reach + 1, left : col + reach + 1] & sum(NO_GO)
    rows, cols = np.nonzero(window)
    if not len(rows):
        return None
    away = np.hypot(rows + top - row, cols + left - col)
    i = int(away.argmin())
    bits = int(window[rows[i], cols[i]])
    label = next(name for bit, name in NO_GO.items() if bits & bit)
    return {"distance": round(float(away[i]) * CELL, -1), "label": label}
