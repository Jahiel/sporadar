"""The analysis grid: 20 m cells in Lambert-93 (EPSG:2154) around one department."""

from dataclasses import dataclass
from functools import cached_property
from math import ceil, floor

import numpy as np
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin

CELL = 20
MARGIN = 600
_NEST = 2 * CELL  # the satellite is read at 40 m: its cells must line up with ours

TO_LAMBERT = Transformer.from_crs(4326, 2154, always_xy=True)
TO_DEGREES = Transformer.from_crs(2154, 4326, always_xy=True)


@dataclass(frozen=True)
class Grid:
    """Row 0 is the northern edge, column 0 the western edge."""

    x0: int
    y1: int
    w: int
    h: int

    @classmethod
    def around(cls, outline) -> "Grid":
        left, bottom, right, top = outline.buffer(MARGIN).bounds
        x0, y0 = floor(left / _NEST) * _NEST, floor(bottom / _NEST) * _NEST
        x1, y1 = ceil(right / _NEST) * _NEST, ceil(top / _NEST) * _NEST
        return cls(x0, y1, (x1 - x0) // CELL, (y1 - y0) // CELL)

    @property
    def shape(self) -> tuple[int, int]:
        return self.h, self.w

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return self.x0, self.y1 - self.h * CELL, self.x0 + self.w * CELL, self.y1

    @cached_property
    def transform(self):
        return from_origin(self.x0, self.y1, CELL, CELL)

    def centre(self, row, col):
        """Lambert-93 coordinates of a cell centre."""
        return self.x0 + CELL * (col + 0.5), self.y1 - CELL * (row + 0.5)

    def latlon(self, row, col) -> tuple[float, float]:
        lon, lat = TO_DEGREES.transform(*self.centre(row, col))
        return round(float(lat), 5), round(float(lon), 5)

    def cells(self, lat, lon):
        """Rows, columns and whether each point falls on the grid."""
        x, y = TO_LAMBERT.transform(np.asarray(lon, "f8"), np.asarray(lat, "f8"))
        col = np.floor((x - self.x0) / CELL).astype(int)
        row = np.floor((self.y1 - y) / CELL).astype(int)
        return row, col, (row >= 0) & (row < self.h) & (col >= 0) & (col < self.w)

    def burn(self, shapes, dtype="u1"):
        """Rasterise (geometry, value) pairs; cells outside every shape are 0."""
        shapes = list(shapes)
        if not shapes:
            return np.zeros(self.shape, dtype)
        return rasterize(shapes, self.shape, transform=self.transform, fill=0, dtype=dtype)
