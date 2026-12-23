"""Retries and paging, with canned answers instead of the public services."""

import numpy as np
import pytest
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from sporadar import net

URL = "https://example.org/data"


def _answer(status: int, content: bytes = b"") -> requests.Response:
    answer = requests.Response()
    answer.status_code, answer._content = status, content
    return answer


def _tiff(**profile) -> bytes:
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff", width=2, height=2, count=1, dtype="float32", **profile
        ) as tile:
            tile.write(np.array([[[12, 34], [56, -9999]]], "f4"))
        return memory.read()


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list:
    """The answers to give, in order. Those left at the end were not asked for."""
    queue: list = []
    monkeypatch.setattr(net._session, "get", lambda url, **_: queue.pop(0))
    monkeypatch.setattr(net.time, "sleep", lambda _: None)
    return queue


def test_fetch_retries_refusals_and_unreadable_answers(answers: list) -> None:
    answers += [_answer(503), _answer(400), _answer(200, b"<html>"), _answer(200, b'{"a": 1}')]
    assert net.fetch_json(URL) == {"a": 1}
    assert not answers


def test_fetch_does_not_insist_on_a_missing_page(answers: list) -> None:
    answers += [_answer(404), _answer(200)]
    with pytest.raises(net.SourceError, match="HTTP 404"):
        net.fetch(URL)
    assert len(answers) == 1


def test_fetch_gives_up_with_a_readable_error(answers: list) -> None:
    answers += [_answer(200, b"<html>")] * net._TRIES
    with pytest.raises(net.SourceError, match=r"example\.org .* \(réponse illisible\)"):
        net.fetch_json(URL)


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
def test_elevation_refuses_an_image_without_position(answers: list) -> None:
    placed = _tiff(crs="EPSG:2154", transform=from_origin(0, 40, 20, 20))
    answers += [_answer(200, b"<xml>"), _answer(200, _tiff()), _answer(200, placed)]
    np.testing.assert_equal(net.elevation("layer", (0, 0, 40, 40), 2), [[12, 34], [56, np.nan]])
    assert not answers


def test_wfs_all_reads_every_page(answers: list, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(net, "_PAGE", 2)
    answers += [_answer(200, b'{"features": [1, 2]}'), _answer(200, b'{"features": [3]}')]
    assert net.wfs_all("layer", (0, 0, 1, 1)) == [1, 2, 3]
