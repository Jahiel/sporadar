import numpy as np
import pytest
from shapely.geometry import box

from sporadar import rocks, trees
from sporadar.geo import CELL, Grid
from sporadar.satellite import choose_scenes, last_summer


@pytest.fixture
def grid() -> Grid:
    return Grid.around(box(890_000, 6_240_000, 900_000, 6_250_000))


def test_grid_goes_to_degrees_and_back(grid: Grid) -> None:
    lat, lon = grid.latlon(200, 300)
    row, col, inside = grid.cells([lat, 10], [lon, lon])
    assert (row[0], col[0]) == (200, 300)
    assert inside.tolist() == [True, False]


def test_burnt_shape_lands_on_its_cells(grid: Grid) -> None:
    x, y = grid.centre(10, 20)
    burnt = grid.burn([(box(x - 1, y - 1, x + CELL + 1, y + 1), 7)])
    assert np.argwhere(burnt == 7).tolist() == [[10, 20], [10, 21]]
    assert not grid.burn([]).any()


@pytest.mark.parametrize(
    ("stand", "species", "expected"),
    [
        ("Forêt fermée d'un autre pin pur", "Pin d’Alep", 1),
        ("Forêt fermée à mélange de conifères", "Conifères", trees.ANY_CONIFER),
        ("Forêt fermée à mélange de pins purs", "Pins mélangés", trees.ANY_CONIFER),
        ("Forêt fermée sans couvert arboré", "NR", trees.CLEARED),
        ("Lande", "NC", trees.HEATH),
        ("Formation herbacée", "NC", trees.GRASS),
        ("Forêt fermée de hêtre pur", "Hêtre", 13),
        ("Forêt ouverte de feuillus purs", "Feuillus", trees.ANY_BROADLEAF),
    ],
)
def test_forest_classes(stand: str, species: str, expected: int) -> None:
    assert trees.classify({"tfv": stand, "essence": species}) == expected


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Calcaires à silex du Jurassique", 1),
        ("Granites porphyroïdes à biotite", 11),
        ("Alluvions récentes des lits majeurs", 6),
        ("Grès vosgien", 4),
        ("", 0),
    ],
)
def test_rock_classes(description: str, expected: int) -> None:
    assert rocks.classify(description) == expected


def test_summer_waits_for_its_last_images() -> None:
    from datetime import date

    assert last_summer(date(2026, 9, 19)) == 2025
    assert last_summer(date(2026, 9, 20)) == 2026


def _scene(cloud: float, *bounds: float) -> dict:
    return {
        "properties": {"eo:cloud_cover": cloud},
        "geometry": box(*bounds).__geo_interface__,
    }


def test_scenes_cover_the_area_twice_with_the_clearest() -> None:
    whole, left, right, cloudy = (
        _scene(1, 0, 0, 2, 1),
        _scene(5, 0, 0, 1, 1),
        _scene(9, 1, 0, 2, 1),
        _scene(30, 0, 0, 2, 1),
    )
    assert choose_scenes([cloudy, right, left, whole], box(0, 0, 2, 1)) == [whole, left, right]
