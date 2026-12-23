"""Habitat potential, 0-100, of every species on every cell of natural land."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import uniform_filter
from scipy.stats import rankdata

from sporadar import trees
from sporadar.geo import CELL
from sporadar.species import EDIBLE, Edible

_SUN_DECLINATION = np.radians(-18)  # mid-November
_HOLLOW_CELLS = 31  # 620 m: a dip or a rise compared with this neighbourhood
_ROCK_CLASSES = 16

# Habitat of a cell, used to spread the spots and to draw them.
CONIFER, BROADLEAF, RIVER, MEADOW = 1, 2, 3, 4
HABITATS = {CONIFER: "conifere", BROADLEAF: "feuillu", RIVER: "riviere", MEADOW: "prairie"}
_ALLUVIUM = 6


@dataclass
class Land:
    """One value per cell of natural land."""

    trees: np.ndarray
    rocks: np.ndarray
    altitude: np.ndarray
    slope: np.ndarray  # degrees
    aspect: np.ndarray  # degrees clockwise from north, downslope
    sun: np.ndarray  # November sunshine, 1 on flat ground
    rise: np.ndarray  # metres above the neighbourhood, negative in hollows
    canopy: np.ndarray  # mean tree height in metres, NaN without LiDAR
    cover: np.ndarray  # share of ground under trees, NaN without LiDAR
    ndvi: np.ndarray
    ndmi: np.ndarray
    moisture: np.ndarray  # see weather.moisture


def relief(ground: np.ndarray, latitude: float, cells: np.ndarray) -> dict[str, np.ndarray]:
    """Slope, aspect, sun and rise of the given flat cell indexes."""
    north_south, west_east = np.gradient(ground, CELL)
    fall_x, fall_y = -west_east.ravel()[cells], north_south.ravel()[cells]
    del north_south, west_east
    slope = np.arctan(np.hypot(fall_x, fall_y))
    aspect = np.arctan2(fall_x, fall_y)
    known = ~np.isnan(ground)
    mean = uniform_filter(np.where(known, ground, 0), _HOLLOW_CELLS, output="f4", mode="nearest")
    weight = uniform_filter(known.astype("f4"), _HOLLOW_CELLS, mode="nearest")
    rise = (ground - mean / np.maximum(weight, 1e-3)).ravel()[cells]
    return {
        "slope": np.nan_to_num(np.degrees(slope)).astype("f4"),
        "aspect": np.nan_to_num(np.degrees(aspect) % 360).astype("f4"),
        "sun": np.nan_to_num(_sunshine(slope, aspect, latitude), nan=1).astype("f4"),
        "rise": np.nan_to_num(rise).astype("f4"),
    }


def _sunshine(slope, aspect, latitude: float):
    """Direct sun received over a mid-November day, relative to flat ground."""
    lat = np.radians(latitude)
    total, flat = np.zeros_like(slope), 0.0
    for hour in np.radians(np.arange(-75, 76, 10)):
        height = np.sin(lat) * np.sin(_SUN_DECLINATION)
        height += np.cos(lat) * np.cos(_SUN_DECLINATION) * np.cos(hour)
        if height <= 0.03:
            continue
        azimuth = np.arctan2(
            -np.cos(_SUN_DECLINATION) * np.sin(hour),
            np.sin(_SUN_DECLINATION) * np.cos(lat)
            - np.cos(_SUN_DECLINATION) * np.sin(lat) * np.cos(hour),
        )
        facing = np.sin(slope) * np.sqrt(1 - height**2) * np.cos(azimuth - aspect)
        total += np.maximum(0, np.cos(slope) * height + facing)
        flat += height
    return total / flat


def ramp(values, low: float, high: float):
    """0 below `low`, 1 above `high`, straight line between."""
    return np.clip((values - low) / max(high - low, 1e-6), 0, 1).astype("f4")


def _rank(values, groups):
    """Rank 0-1 of each value among cells of the same group; 0.4 where the value is missing."""
    result = np.full(len(values), 0.4, "f4")
    for group in np.unique(groups):
        member = (groups == group) & ~np.isnan(values)
        if member.any():
            result[member] = rankdata(values[member]) / member.sum()
    return result


def freshness(land: Land) -> np.ndarray:
    """0-1: shade, hollows, moist summer leaves, tall trees and a wet climate.

    Leaf moisture and tree height are ranked within the same trees: what is left tells good soil.
    """
    wet_climate = ramp(land.moisture, *np.percentile(land.moisture, (5, 95)))
    return (
        0.25 * (1 - ramp(land.sun, 0.35, 1.5))
        + 0.15 * (1 - ramp(land.rise, -25, 25))
        + 0.2 * _rank(land.ndmi, land.trees)
        + 0.2 * _rank(land.canopy, land.trees)
        + 0.2 * wet_climate
    )


def tree_table(preferences: dict[int, float], area: np.ndarray) -> np.ndarray:
    """Value of each tree class. Vague classes take the average of the department's own trees.

    "Conifères" means Aleppo pine in Provence and spruce in the Vosges: `area` (cells per class)
    settles it. Unnamed broadleaf stands hold many ash and hazel groves, so they count for less.
    """
    table = np.zeros(len(trees.NAMES), "f4")
    table[list(preferences)] = list(preferences.values())

    def average(classes):
        weights = area[list(classes)] + 1
        return float((table[list(classes)] * weights).sum() / weights.sum())

    conifers, broadleaf = average(trees.PURE_CONIFERS), average(trees.PURE_BROADLEAF)
    vague = {
        trees.ANY_CONIFER: 0.9 * conifers,
        trees.ANY_BROADLEAF: 0.6 * broadleaf,
        trees.MIXED: min(1.0, 0.55 * (conifers + broadleaf)),
    }
    for tree, value in vague.items():
        if tree not in preferences:
            table[tree] = value
    return table


def potentials(land: Land, wanted: dict[str, Edible] = EDIBLE) -> dict[str, np.ndarray]:
    """Relative index per species: 100 is the best ground of the department."""
    fresh = freshness(land)
    canopy = np.nan_to_num(land.canopy, nan=9)  # a middling stand where LiDAR is not published
    cover = np.nan_to_num(land.cover, nan=0.7)
    wood = ramp(canopy, 1.2, 4)
    closed = ramp(cover, 0.3, 0.75)
    stands = {
        "tall": closed * (0.3 + 0.7 * ramp(canopy, 3, 10)),
        "closed": closed * wood,
        "wood": wood,
        "light": (0.35 + 0.65 * wood)
        * (1 - 0.45 * ramp(cover, 0.8, 1) - 0.5 * (1 - ramp(cover, 0.08, 0.35))),
        "edge": 1 - 0.6 * ramp(cover, 0.5, 0.95),
        "old": ramp(canopy, 4, 12),
        "open": (1 - ramp(canopy, 0.8, 2.5)) * (1 - 0.6 * ramp(land.slope, 10, 25)),
    }
    alive = ramp(np.nan_to_num(land.ndvi, nan=0.3), 0.22, 0.38)  # burnt or felled since the map
    walkable = 1 - 0.75 * ramp(land.slope, 22, 38)
    cool = 0.35 + 0.65 * ramp(land.moisture, 10, 15)
    area = np.bincount(land.trees, minlength=len(trees.NAMES))
    result = {}
    for key, kind in wanted.items():
        soil = np.zeros(_ROCK_CLASSES, "f4")
        soil[list(kind.soil)] = list(kind.soil.values())
        value = tree_table(kind.trees, area)[land.trees] * soil[land.rocks] * stands[kind.canopy]
        value *= walkable * fresh**kind.thirst
        if kind.canopy != "open":
            value *= alive
        if kind.cool:
            value *= cool
        result[key] = _to_index(value)
    return result


def _to_index(value: np.ndarray) -> np.ndarray:
    """0-100 against the best ground. The floor keeps a species without real habitat low."""
    suitable = value[value > 0.02]
    best = max(float(np.percentile(suitable, 99.7)), 0.2) if len(suitable) else 1
    return np.round(np.clip(100 * value / best, 0, 100)).astype("u1")


def habitat(land: Land) -> np.ndarray:
    """Habitat code of each cell, 0 where no spot should be proposed."""
    result = np.zeros(len(land.trees), "u1")
    result[np.isin(land.trees, [*trees.PURE_CONIFERS, trees.ANY_CONIFER])] = CONIFER
    result[np.isin(land.trees, [*trees.PURE_BROADLEAF, trees.ANY_BROADLEAF, trees.MIXED])] = (
        BROADLEAF
    )
    leafy = np.isin(land.trees, (trees.ANY_BROADLEAF, trees.POPLAR))
    result[leafy & (land.rocks == _ALLUVIUM)] = RIVER
    result[np.isin(land.trees, (trees.HEATH, trees.GRASS))] = MEADOW
    return result


def basket(scores: dict[str, np.ndarray], weights: dict[str, float], habitats) -> np.ndarray:
    """Overall index: the weighted sum of the species, against the best ground of each habitat."""
    total = np.zeros(len(habitats), "f4")
    for key, weight in weights.items():
        total += weight * scores[key]
    result = np.zeros(len(habitats), "u1")
    for code in HABITATS:
        member = habitats == code
        if member.any() and (best := np.percentile(total[member], 99.7)) > 0:
            result[member] = np.round(np.clip(100 * total[member] / best, 0, 100))
    return result
