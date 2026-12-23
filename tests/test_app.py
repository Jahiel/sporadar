import io
import os
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sporadar import config, store
from sporadar.app import create_app
from sporadar.departments import NAMES
from sporadar.geo import Grid
from sporadar.jobs import Jobs

HEADER = {"X-Requested-With": "fetch"}
GRID = Grid(890_000, 6_250_000, 512, 512)


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))  # read by the processes started from the tests
    return tmp_path


@pytest.fixture
def analysed(data_dir: Path) -> str:
    """A department with a result: a layer full of 100s."""
    store.write_json(data_dir / "13" / "result.json", {"layers": "layers-1.tif", "spots": []})
    layers = dict.fromkeys(("index", "no_go"), lambda: np.full(GRID.shape, 100, "u1"))
    store.save_layers(data_dir / "13" / "layers-1.tif", GRID, layers)
    return "13"


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def succeed(code: str) -> None:
    store.write_json(store.folder(code) / "result.json", {"pid": os.getpid()})


def fail(code: str) -> None:
    store.write_json(store.folder(code) / "status.json", {"steps": [], "error": "Panne simulée."})
    raise SystemExit(1)


def wait_until_done(client: TestClient, code: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(f"/api/departments/{code}/progress").json()
        if state["state"] not in ("queued", "running"):
            return state
        time.sleep(0.05)
    raise TimeoutError


def test_all_mainland_departments_are_known() -> None:
    assert len(NAMES) == 96
    assert {"01", "2A", "2B", "95"} <= NAMES.keys()


@pytest.mark.parametrize("code", ["00", "20", "971", "13 "])
def test_unknown_departments_are_refused(client: TestClient, code: str) -> None:
    assert client.get(f"/api/departments/{code}").status_code == 404
    assert client.post(f"/api/departments/{code}/analysis", headers=HEADER).status_code == 404


def test_an_analysis_cannot_be_started_from_another_site(client: TestClient) -> None:
    assert client.post("/api/departments/13/analysis").status_code == 403
    assert client.get("/api/departments/13/progress").json() == {"state": "idle"}


def test_a_department_without_result(client: TestClient) -> None:
    assert client.get("/api/departments").json() == {"ready": []}
    for path in ("", "/outlook", "/tiles/index/9/263/187.png"):
        assert client.get(f"/api/departments/13{path}").status_code == 404


def test_result_and_page_are_served(client: TestClient, analysed: str) -> None:
    assert client.get("/api/departments").json() == {"ready": [analysed]}
    assert client.get(f"/api/departments/{analysed}").json()["layers"] == "layers-1.tif"
    for path in ("/", "/app.js", "/style.css", "/favicon.svg", "/departments.json"):
        assert client.get(path).status_code == 200


@pytest.mark.parametrize("z", [7, 9, 14])
def test_tiles_show_the_layer_where_it_is(client: TestClient, analysed: str, z: int) -> None:
    lat, lon = GRID.latlon(256, 256)
    column = (lon + 180) / 360 * 2**z
    line = (1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * 2**z
    answer = client.get(
        f"/api/departments/{analysed}/tiles/index/{z}/{int(column)}/{int(line)}.png"
    )
    assert answer.headers["content-type"] == "image/png"
    opacity = np.array(Image.open(io.BytesIO(answer.content)).convert("RGBA"))[..., 3]
    assert opacity.shape == (256, 256)
    assert opacity[int(line % 1 * 256), int(column % 1 * 256)] == 250
    assert opacity.min() == (0 if z < 14 else 250)  # up close, the layer fills the tile


@pytest.mark.parametrize("tile", ["other/9/263/187", "index/2/9/1", "index/2/-1/1", "index/25/0/0"])
def test_bad_tiles_are_refused(client: TestClient, analysed: str, tile: str) -> None:
    status = client.get(f"/api/departments/{analysed}/tiles/{tile}.png").status_code
    assert status in (404, 422)


def test_a_job_runs_in_its_own_process(data_dir: Path) -> None:
    client = TestClient(create_app(Jobs(succeed)))
    started = client.post("/api/departments/88/analysis", headers=HEADER)
    assert (started.status_code, started.json()["state"]) == (202, "running")
    assert wait_until_done(client, "88") == {"state": "idle"}
    assert store.read_json(data_dir / "88" / "result.json")["pid"] != os.getpid()


def test_a_failed_job_says_why_and_lets_the_next_one_run() -> None:
    client = TestClient(create_app(Jobs(fail)))
    for code in ("01", "02"):
        client.post(f"/api/departments/{code}/analysis", headers=HEADER)
    assert client.get("/api/departments/02/progress").json() == {"state": "queued", "ahead": 1}
    for code in ("01", "02"):
        assert wait_until_done(client, code)["error"] == "Panne simulée."
