"""Service addresses, layer names and folders. Nothing here changes while the app runs."""

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parents[2] / "data")

IGN_WMS = "https://data.geopf.fr/wms-r/wms"
IGN_WFS = "https://data.geopf.fr/wfs/ows"
LIDAR_GROUND = "IGNF_LIDAR-HD_MNT_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
LIDAR_CANOPY = "IGNF_LIDAR-HD_MNH_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
GROUND_BACKUP = "ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES"
DEPARTMENT = "ADMINEXPRESS-COG-CARTO.LATEST:departement"
COMMUNE = "ADMINEXPRESS-COG-CARTO.LATEST:commune"
TOWN_CENTRE = "ADMINEXPRESS-COG-CARTO-PE.LATEST:chef_lieu_de_commune"
FOREST = "LANDCOVER.FORESTINVENTORY.V2:formation_vegetale"

GEOLOGY_ZIP = "https://infoterre.brgm.fr/telechargements/BDCharm50/GEO050K_HARM_{area}.zip"
SENTINEL_SEARCH = "https://earth-search.aws.element84.com/v1/search"
WEATHER_FILES = "https://www.data.gouv.fr/api/2/datasets/6569b51ae64326786e4e8e1a/resources/"
FORECAST = "https://api.open-meteo.com/v1/forecast"
SIGHTINGS = "https://api.gbif.org/v1"

# Seconds between two requests: the IGN answers HTTP 429 above 30 a second, GBIF well before.
PACES = {"data.geopf.fr": 1 / 20, "api.gbif.org": 1 / 5}
