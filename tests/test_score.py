import numpy as np
import pytest

from sporadar import check, trees
from sporadar.geo import CELL
from sporadar.score import (
    BROADLEAF,
    CONIFER,
    MEADOW,
    RIVER,
    Land,
    habitat,
    potentials,
    relief,
    tree_table,
)
from sporadar.spots import Board, candidates, wanted

OAK, ALEPPO, SPRUCE = 12, 1, 6
LIMESTONE, SANDSTONE, ALLUVIUM = 1, 4, 6


def land(**fields) -> Land:
    """Cells of fresh, tall, closed forest on flat ground, except for the given fields."""
    size = max(np.size(v) for v in fields.values())
    usual = {
        "trees": OAK,
        "rocks": SANDSTONE,
        "altitude": 300.0,
        "slope": 5.0,
        "aspect": 0.0,
        "sun": 0.6,
        "rise": -5.0,
        "canopy": 15.0,
        "cover": 0.8,
        "ndvi": 0.8,
        "ndmi": 0.3,
        "moisture": 16.0,
    }
    return Land(**{k: np.broadcast_to(fields.get(k, v), size).copy() for k, v in usual.items()})


def test_slope_facing_north_is_shady() -> None:
    row, col = np.mgrid[0:60, 0:60]
    facing_north, facing_south = 0.4 * CELL * row, -0.4 * CELL * row
    middle = np.array([30 * 60 + 30])
    north, south = (relief(g.astype("f4"), 45, middle) for g in (facing_north, facing_south))
    assert north["slope"][0] == pytest.approx(21.8, abs=0.1)
    assert north["aspect"][0] == pytest.approx(0, abs=0.1)
    assert south["aspect"][0] == pytest.approx(180, abs=0.1)
    assert north["sun"][0] < 0.3 < 1.5 < south["sun"][0]


def test_a_hollow_sits_below_its_surroundings() -> None:
    row, col = np.mgrid[0:80, 0:80]
    bowl = ((row - 40) ** 2 + (col - 40) ** 2).astype("f4")
    rise = relief(bowl, 45, np.array([40 * 80 + 40, 40 * 80 + 5]))["rise"]
    assert rise[0] < 0


def test_vague_conifers_follow_the_trees_of_the_department() -> None:
    preferences = {ALEPPO: 0.1, SPRUCE: 1.0}
    area = np.zeros(len(trees.NAMES))
    area[ALEPPO] = 1e6
    provence = tree_table(preferences, area)[trees.ANY_CONIFER]
    area[[ALEPPO, SPRUCE]] = 0, 1e6
    vosges = tree_table(preferences, area)[trees.ANY_CONIFER]
    assert provence < 0.15 < 0.8 < vosges


def test_each_species_prefers_its_own_ground() -> None:
    cells = land(
        trees=[OAK, OAK, ALEPPO, trees.GRASS],
        rocks=[SANDSTONE, LIMESTONE, LIMESTONE, LIMESTONE],
        canopy=[15.0, 15.0, 12.0, 0.1],
        cover=[0.8, 0.8, 0.7, 0.0],
    )
    scores = potentials(cells)
    assert scores["cepe"].argmax() == 0
    assert scores["tricholome"].argmax() == 2
    assert scores["pleurote"].argmax() == 3
    assert scores["pleurote"][:3].max() == 0
    assert scores["cepe"][3] == 0


def test_ground_without_lidar_or_satellite_still_gets_a_score() -> None:
    scores = potentials(land(canopy=[np.nan, 15.0], cover=[np.nan, 0.8], ndmi=[np.nan, 0.3]))
    assert 0 < scores["cepe"][0] <= 100


def test_a_burnt_forest_scores_nothing() -> None:
    assert potentials(land(ndvi=[0.1, 0.8]))["cepe"][0] == 0


def test_habitats() -> None:
    cells = land(
        trees=[ALEPPO, OAK, trees.POPLAR, trees.HEATH],
        rocks=[LIMESTONE, ALLUVIUM, ALLUVIUM, LIMESTONE],
    )
    assert habitat(cells).tolist() == [CONIFER, BROADLEAF, RIVER, MEADOW]


def test_wood_spots_are_shared_by_area() -> None:
    counts = wanted(np.repeat([CONIFER, BROADLEAF], [300, 100]))
    assert counts[CONIFER] == 3 * counts[BROADLEAF]


def test_candidates_keep_their_distances() -> None:
    shape = (400, 400)
    board = Board(
        index=np.random.default_rng(0).integers(60, 100, shape, "u1"),
        habitat=np.full(shape, CONIFER, "u1"),
        no_go=np.zeros(shape, "u1"),
        public=np.ones(shape, "u2"),
        cover=np.ones(shape, "f4"),
    )
    board.no_go[:, :100] = 1
    found = candidates(board, {CONIFER: 4})
    places = np.array([(f["row"], f["col"]) for f in found])
    assert len(found) == 12
    assert places[:, 1].min() >= 100 + 160 // CELL
    away = np.abs(places[:, None] - places[None]).max(-1) + 1000 * np.eye(len(places))
    assert away.min() * CELL >= 1600 - 2 * 4 * CELL  # both may shift by 4 cells in their patch


@pytest.fixture
def sightings() -> list[dict]:
    return [{"row": 10 + 4 * i, "col": 10, "precision": 20} for i in range(12)]


def test_check_tells_a_good_index_from_luck(sightings: list[dict]) -> None:
    natural = np.pad(np.ones((78, 78), bool), 1)
    index = np.zeros((80, 80), "u1")
    index[:, 5:15] = 90
    good = check.compare(index, natural, sightings)
    assert good["n"] == 12
    assert good["low"] > 0.8
    flat = check.compare(np.full_like(index, 50), natural, sightings)
    assert flat["wins"] == 0.5


def test_check_needs_enough_precise_sightings(sightings: list[dict]) -> None:
    natural, index = np.ones((80, 80), bool), np.zeros((80, 80), "u1")
    vague = [{**s, "precision": p} for s, p in zip(sightings, [None, 5000] * 6, strict=True)]
    assert check.compare(index, natural, vague) == {"n": 0}
    assert check.compare(index, natural, sightings[:5]) == {"n": 5}
