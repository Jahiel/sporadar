"""Ground, trees, rocks and protected areas of a department, burnt onto the grid."""

import threading
from math import hypot
from pathlib import Path

import numpy as np
import pyogrio
import shapely
from shapely.geometry import box, shape

from sporadar import config, rocks, trees
from sporadar.geo import CELL, MARGIN, TO_DEGREES, Grid
from sporadar.net import (
    Progress,
    SourceError,
    bbox,
    elevation,
    fetch,
    in_parallel,
    wfs_all,
    wfs_count,
    wfs_page,
    wfs_starts,
)

TILE = 10_000  # metres
_TILE_CELLS = TILE // CELL
_TREE = 3  # metres: anything taller counts as tree cover
_TOWNS, _TOWN_GAP = 14, 12_000  # names on the map, and metres between two of them
_EDGE = 40  # metres added around closed zones: phones are that imprecise under trees

# Bits of the no-go mask that deserve a warning when a spot is near, as worded on the page.
NO_GO = {
    1: "réserve naturelle ou biologique",
    2: "zone sous arrêté de protection",
    4: "terrain militaire",
    8: "cœur de parc national",
    16: "terrain du Conservatoire du littoral",
}
_BUILT = 32  # stadiums, water plants, cemeteries: no spot there, but nothing to warn about
_PROTECTED = {
    "patrinat_rnn:rnn": 1,
    "patrinat_rnr:rnr": 1,
    "patrinat_rb:rb": 1,
    "patrinat_ripn:ripn": 1,
    "patrinat_apb:apb": 2,
    "patrinat_aphn:aphn": 2,
    "patrinat_pn2:pn": 8,
    "patrinat_cdl2:cdl": 16,
}
_SITES = "BDTOPO_V3:zone_d_activite_ou_d_interet"


def outline(code: str):
    """Department polygon in Lambert-93."""
    found = wfs_page(config.DEPARTMENT, CQL_FILTER=f"code_insee='{code}'")["features"]
    if len(found) != 1:
        raise SourceError(f"L'IGN ne renvoie pas le contour du département {code}.")
    return shape(found[0]["geometry"])


def towns(code: str) -> list[dict]:
    """The largest towns, far enough apart for their names to fit on the map."""
    largest = wfs_page(
        config.COMMUNE,
        CQL_FILTER=f"code_insee_du_departement='{code}'",
        SORTBY="population D",
        COUNT=60,
    )["features"]
    codes = [f["properties"]["code_insee"] for f in largest]
    listed = ",".join(f"'{c}'" for c in codes)
    centres = wfs_page(config.TOWN_CENTRE, CQL_FILTER=f"code_insee_de_la_commune IN ({listed})")
    by_code = {f["properties"]["code_insee_de_la_commune"]: f for f in centres["features"]}
    kept: list[dict] = []
    for centre in (by_code[c] for c in codes if c in by_code):
        x, y = centre["geometry"]["coordinates"]
        if all(hypot(x - k["x"], y - k["y"]) > _TOWN_GAP for k in kept):
            kept.append({"name": centre["properties"]["nom_officiel"], "x": x, "y": y})
    places = []
    for town in kept[:_TOWNS]:
        lon, lat = TO_DEGREES.transform(town["x"], town["y"])
        places.append({"name": town["name"], "lat": round(lat, 4), "lon": round(lon, 4)})
    return places


def lidar(grid: Grid, department, progress: Progress) -> dict[str, np.ndarray]:
    """Ground height, mean tree height and tree cover (0-1); NaN where nothing is published.

    Tree height is read at 10 m, because at 20 m the service returns samples, not means:
    cover then matches 1 m data at 0.86-0.94 instead of 0.96-0.98.
    """
    area = department.buffer(MARGIN)
    left, bottom, right, top = (int(v // TILE) * TILE for v in area.bounds)
    corners = [
        (x, y)
        for x in range(left, right + TILE, TILE)
        for y in range(bottom, top + TILE, TILE)
        if area.intersects(box(x, y, x + TILE, y + TILE))
    ]
    ground, canopy, cover = (np.full(grid.shape, np.nan, "f4") for _ in range(3))

    def place(target, tile, x, y):
        row, col = (grid.y1 - y - TILE) // CELL, (x - grid.x0) // CELL
        r0, c0 = max(0, row), max(0, col)
        r1, c1 = min(grid.h, row + _TILE_CELLS), min(grid.w, col + _TILE_CELLS)
        if r0 < r1 and c0 < c1:
            target[r0:r1, c0:c1] = tile[r0 - row : r1 - row, c0 - col : c1 - col]

    def read(job):
        kind, x, y = job
        bounds = (x, y, x + TILE, y + TILE)
        if kind == "ground":
            tile = elevation(config.LIDAR_GROUND, bounds, _TILE_CELLS)
            hole = np.isnan(tile)
            if hole.any():
                backup = elevation(config.GROUND_BACKUP, bounds, _TILE_CELLS)
                tile[hole] = backup[hole]
            place(ground, tile, x, y)
        else:
            tile = np.clip(elevation(config.LIDAR_CANOPY, bounds, 2 * _TILE_CELLS), 0, 45)
            quads = tile.reshape(_TILE_CELLS, 2, _TILE_CELLS, 2)
            place(canopy, quads.mean((1, 3)), x, y)
            tall = np.where(np.isnan(quads), np.nan, quads > _TREE)
            place(cover, tall.mean((1, 3)), x, y)

    jobs = [(kind, *corner) for corner in corners for kind in ("ground", "canopy")]
    in_parallel(read, jobs, 8, progress)
    return {"ground": ground, "canopy": canopy, "cover": cover}


def forest(grid: Grid, progress: Progress) -> np.ndarray:
    """Tree class of each cell (see trees.py), 0 outside the national forest map."""
    result = np.zeros(grid.shape, "u1")
    lock = threading.Lock()

    def read(start):
        # Burnt page by page: a wooded department holds up to a gigabyte of polygons.
        page = wfs_page(config.FOREST, start, BBOX=bbox(grid.bounds))["features"]
        part = grid.burn((f["geometry"], trees.classify(f["properties"])) for f in page)
        with lock:
            np.copyto(result, part, where=part > 0)

    in_parallel(read, wfs_starts(wfs_count(config.FOREST, grid.bounds)), 5, progress)
    return result


# The BRGM groups two regions in a single file.
_GEOLOGY_AREAS = {
    **dict.fromkeys(("59", "62"), "059_062"),
    **dict.fromkeys(
        ("75", "77", "78", "91", "92", "93", "94", "95"),
        "075_077_078_091_092_093_094_095",
    ),
}


def geology(code: str, grid: Grid, folder: Path) -> np.ndarray:
    """Rock class of each cell (see rocks.py), 0 where the map says nothing usable."""
    area = _GEOLOGY_AREAS.get(code, code.zfill(3))
    archive = folder / "geology.zip"
    archive.write_bytes(fetch(config.GEOLOGY_ZIP.format(area=area), timeout=180).content)
    try:
        source = f"/vsizip/{archive.as_posix()}"
        layers = [n for n in pyogrio.list_layers(source)[:, 0] if "S_FGEOL" in n]
        if not layers:
            raise SourceError(f"Carte géologique illisible pour le département {code}.")
        _, _, shapes, (text,) = pyogrio.raw.read(source, layer=layers[0], columns=["DESCR"])
    finally:
        archive.unlink(missing_ok=True)
    return grid.burn(zip(shapely.from_wkb(shapes), map(rocks.classify, text), strict=True))


def _is_military(nature: str | None) -> bool:
    return nature is not None and ("militaire" in nature or nature == "Champ de tir")


def zones(grid: Grid) -> dict:
    """No-go mask (see NO_GO), public forest index and the matching forest names."""
    no_go = np.zeros(grid.shape, "u1")
    for layer, bit in _PROTECTED.items():
        features = wfs_all(layer, grid.bounds)
        if bit == 8:  # the outer "adhesion" area of a park has no picking rule of its own
            features = [f for f in features if "dhésion" not in f["properties"]["nom_site"]]
        no_go |= grid.burn((shape(f["geometry"]).buffer(_EDGE), bit) for f in features)
    sites = wfs_all(_SITES, grid.bounds)
    military = [f for f in sites if _is_military(f["properties"]["nature"])]
    no_go |= grid.burn((shape(f["geometry"]).buffer(_EDGE), _BUILT) for f in sites)
    no_go |= grid.burn((shape(f["geometry"]).buffer(_EDGE), 4) for f in military)
    forests = wfs_all("BDTOPO_V3:foret_publique", grid.bounds)
    names = [""] + [f["properties"]["toponyme"] or "Forêt publique" for f in forests]
    public = grid.burn(((f["geometry"], i) for i, f in enumerate(forests, 1)), "u2")
    return {"no_go": no_go, "public": public, "names": names}
