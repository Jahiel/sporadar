"""Leaf greenness (NDVI) and moisture (NDMI) from the clearest Sentinel-2 scenes of a summer."""

import threading
from datetime import date
from pathlib import Path

import numpy as np
import rasterio
import shapely
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import Window
from shapely.geometry import mapping, shape

from sporadar import config
from sporadar.geo import CELL, TO_DEGREES, Grid
from sporadar.net import Progress, SourceError, fetch_json, gdal_options, in_parallel

_PIXEL = 2 * CELL
# Overview of each file that has 40 m pixels: a quarter of the download, and leaf moisture is only
# compared between stands, never between neighbouring cells.
_BANDS = {"red": 1, "nir08": 0, "swir16": 0, "scl": 0}
_CLEAR = (2, 4, 5, 6, 7)  # scene classes kept: dark, vegetation, bare, water, unclassified
_LOOKS = 2  # scenes wanted over each point
_NEGLIGIBLE = 0.01  # share of the department


def last_summer(today: date) -> int:
    """Year of the latest summer whose images are all available."""
    return today.year if today >= date(today.year, 9, 20) else today.year - 1


def choose_scenes(scenes: list[dict], area) -> list[dict]:
    """Clearest scenes first, keeping only those that add ground not yet seen twice."""
    chosen, missing = [], [area] * _LOOKS
    for scene in sorted(scenes, key=lambda s: s["properties"]["eo:cloud_cover"]):
        footprint = shape(scene["geometry"])
        for look, rest in enumerate(missing):
            if rest.intersection(footprint).area > _NEGLIGIBLE * area.area:
                missing[look] = rest.difference(footprint)
                chosen.append(scene)
                break
    return chosen


def _search(department, year: int) -> list[dict]:
    area = shapely.transform(department.simplify(1000), lambda p: np.c_[TO_DEGREES.transform(*p.T)])
    answer = fetch_json(
        config.SENTINEL_SEARCH,
        json={
            "collections": ["sentinel-2-l2a"],
            "intersects": mapping(area.envelope),
            "datetime": f"{year}-07-01T00:00:00Z/{year}-09-15T23:59:59Z",
            "query": {"eo:cloud_cover": {"lt": 40}},
            "limit": 500,
        },
    )
    return choose_scenes(answer["features"], area)


def vegetation(
    grid: Grid, department, today: date, folder: Path, progress: Progress
) -> dict[str, np.ndarray]:
    """Mean NDVI and NDMI on the grid (NaN where always cloudy) and the dates used."""
    scenes = _search(department, last_summer(today))
    if not scenes:
        raise SourceError("Aucune image Sentinel-2 exploitable pour l'été dernier.")
    options = gdal_options(folder)
    h, w = grid.h // 2, grid.w // 2
    transform = from_origin(grid.x0, grid.y1, _PIXEL, _PIXEL)

    def read(scene, band):
        with (
            rasterio.Env(**options),
            rasterio.open(
                "/vsicurl/" + scene["assets"][band]["href"], overview_level=_BANDS[band]
            ) as source,
        ):
            left, bottom, right, top = transform_bounds(source.crs, "EPSG:2154", *source.bounds)
            c0, c1 = max(0, int((left - grid.x0) / _PIXEL)), min(w, int((right - grid.x0) / _PIXEL))
            r0, r1 = max(0, int((grid.y1 - top) / _PIXEL)), min(h, int((grid.y1 - bottom) / _PIXEL))
            with WarpedVRT(
                source,
                crs="EPSG:2154",
                transform=transform,
                width=w,
                height=h,
                resampling=Resampling.nearest if band == "scl" else Resampling.bilinear,
            ) as warped:
                values = warped.read(1, window=Window(c0, r0, c1 - c0, r1 - r0))
        return (slice(r0, r1), slice(c0, c1)), values

    total = {"ndvi": np.zeros((h, w), "f4"), "ndmi": np.zeros((h, w), "f4")}
    seen = np.zeros((h, w), "u1")
    lock = threading.Lock()

    def add(scene):
        where, red = read(scene, "red")
        near, short, kind = (read(scene, band)[1] for band in ("nir08", "swir16", "scl"))
        clear = np.isin(kind, _CLEAR) & (red > 0) & (near > 0) & (short > 0)
        # Files from before the archive was reprocessed still carry the +1000 sensor offset.
        offset = 0 if scene["properties"].get("earthsearch:boa_offset_applied") else 1000
        red, near, short = (np.maximum(v.astype("f4") - offset, 1) for v in (red, near, short))
        with lock:
            total["ndvi"][where] += np.where(clear, (near - red) / (near + red), 0)
            total["ndmi"][where] += np.where(clear, (near - short) / (near + short), 0)
            seen[where] += clear

    # Each thread holds one scene, about 100 MB.
    in_parallel(add, scenes, 8, progress)
    result = {
        name: np.where(seen > 0, value / np.maximum(seen, 1), np.nan)
        .astype("f4")
        .repeat(2, 0)
        .repeat(2, 1)
        for name, value in total.items()
    }
    dates = sorted({scene["properties"]["datetime"][:10] for scene in scenes})
    return {**result, "dates": np.array(dates)}
