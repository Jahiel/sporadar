"""Results on disk: one folder per department with result.json and its map layers."""

import contextlib
import io
import json
import os
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT

from sporadar import config
from sporadar.geo import CELL, Grid

_TILE_PIXELS = 256
_REDUCED = [2, 4, 8, 16, 32]  # sizes of the copies kept for the low zooms
_WORLD = 20037508.342789244  # half the width of the Web Mercator square, in metres

# (value, red, green, blue, opacity) stops of each colour scale.
_HEAT = [(0, 240, 112, 58, 0), (22, 240, 112, 58, 0), (45, 236, 104, 52, 130),
         (70, 246, 128, 66, 215), (100, 255, 206, 160, 250)]  # fmt: skip
_SCALES = {
    "canopy": [(0, 40, 90, 60, 0), (2, 66, 128, 94, 130), (6, 104, 172, 106, 210),
               (14, 176, 220, 128, 240), (28, 252, 252, 214, 255)],
    "leaves": [(0, 0, 0, 0, 0), (1, 196, 164, 110, 190), (40, 226, 222, 190, 205),
               (70, 96, 176, 208, 220), (100, 24, 86, 160, 240)],
    "no_go": [(0, 150, 28, 52, 0), (1, 150, 28, 52, 120)],
}  # fmt: skip


def folder(code: str) -> Path:
    return config.DATA_DIR / code


def _insist(action, *args, **options):
    """Windows refuses to replace, delete or open a file that another process is handling."""
    for _ in range(40):
        try:
            return action(*args, **options)
        except PermissionError:
            time.sleep(0.05)
    return action(*args, **options)


def write_json(path: Path, value) -> None:
    """Replaces the file in one step, so that a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    _insist(os.replace, draft, path)


def read_json(path: Path):
    """Content of the file, or None when it does not exist."""
    try:
        return json.loads(_insist(path.read_text, encoding="utf-8"))
    except FileNotFoundError:
        return None


def delete(path: Path) -> None:
    _insist(path.unlink, missing_ok=True)


def save_layers(path: Path, grid: Grid, layers: dict[str, Callable[[], np.ndarray]]) -> None:
    """One GeoTIFF, one named band per layer, with reduced copies for the low zooms.

    Each layer is made when its turn comes: together they can weigh 1.5 GB.
    """
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=grid.w,
        height=grid.h,
        count=len(layers),
        dtype="uint8",
        crs="EPSG:2154",
        transform=grid.transform,
        tiled=True,
        compress="deflate",
        interleave="band",
        num_threads="all_cpus",
    ) as target:
        for band, (name, make) in enumerate(layers.items(), 1):
            target.write(make(), band)
            target.set_band_description(band, name)
        target.build_overviews(_REDUCED, Resampling.average)


def remove_old_layers(code: str, keep: str) -> None:
    for path in folder(code).glob("layers-*.tif"):
        if path.name != keep:
            with contextlib.suppress(PermissionError):  # still being read: next time
                path.unlink()


@lru_cache
def _palette(name: str) -> bytes:
    stops = np.array(_SCALES.get(name, _HEAT), "f4")
    levels = np.arange(256)
    channels = [np.interp(levels, stops[:, 0], stops[:, i]) for i in range(1, 5)]
    return np.stack(channels, -1).astype("u1").tobytes()


def tile(path: Path, layer: str, z: int, x: int, y: int) -> bytes:
    """PNG tile of a layer in the usual web map scheme. Raises KeyError for an unknown layer."""
    size = 2 * _WORLD / 2**z
    west, north = x * size - _WORLD, _WORLD - y * size
    # The reduced copy just finer than the screen: GDAL would warp the full image otherwise.
    halvings = int(np.clip(np.log2(size / _TILE_PIXELS / CELL), 0, len(_REDUCED)))
    with rasterio.open(path) as full:
        if layer not in full.descriptions:
            raise KeyError(layer)
        band = full.descriptions.index(layer) + 1  # the reduced copies carry no names
    with (
        rasterio.open(path, **({"overview_level": halvings - 1} if halvings else {})) as source,
        WarpedVRT(
            source,
            crs="EPSG:3857",
            transform=from_bounds(west, north - size, west + size, north, *[_TILE_PIXELS] * 2),
            width=_TILE_PIXELS,
            height=_TILE_PIXELS,
            resampling=Resampling.bilinear,
        ) as warped,
    ):
        values = warped.read(band)
    image = Image.fromarray(values, "P")
    image.putpalette(_palette(layer), "RGBA")
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
