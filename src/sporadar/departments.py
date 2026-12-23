"""The 96 departments of mainland France and Corsica: LiDAR and forest maps stop there."""

import json
from pathlib import Path

_OUTLINES = Path(__file__).parent / "web" / "departments.json"

NAMES: dict[str, str] = {
    feature["properties"]["code"]: feature["properties"]["name"]
    for feature in json.loads(_OUTLINES.read_text(encoding="utf-8"))["features"]
}
