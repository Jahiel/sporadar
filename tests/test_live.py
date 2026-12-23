"""Runs a whole analysis against the real services: python -m pytest -m live (about 2 minutes)."""

from pathlib import Path

import pytest

from sporadar import config, pipeline, store


@pytest.mark.live
def test_analysis_of_a_small_department(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    pipeline.run("90", "Territoire de Belfort")

    result = store.read_json(tmp_path / "90" / "result.json")
    assert not (tmp_path / "90" / "work").exists()
    assert result["towns"][0]["name"] == "Belfort"
    assert len(result["spots"]) >= 10
    assert {"cepe", "girolle"} <= result["species"].keys()
    spot = result["spots"][0]
    assert spot["commune"]
    assert spot["scores"]
    tile = store.tile(tmp_path / "90" / result["layers"], "index", 9, 265, 178)
    assert len(tile) > 2000  # an empty tile weighs less
