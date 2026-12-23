# Sporadar

Type a French department, get its likely mushroom spots: a map, coordinates, species, best periods and the weather of the next two weeks. Nothing is precomputed: the app downloads and analyses the data of a department when you ask for it. The interface is in French.

![Result for the Vosges](docs/vosges.jpg)

- Scores every 20 m cell of the department for 18 edible species, from open data only: relief and tree height (LiDAR), tree species, geology, summer leaf moisture (Sentinel-2) and climate.
- Picks about 30 spots within walking distance of a road and a path, away from houses, railways and protected areas, public forests first.
- Tells when to go: a calendar per species, a rain and temperature rule, and a two-week outlook per spot.
- Tests itself against real sightings of the department, and shows the score even when it is no better than chance.

> [!WARNING]
> The spots are predictions, not places where someone found mushrooms. The app does not identify mushrooms: have a pharmacist or a mycological society check everything you pick before eating it.

## Installation

Python 3.12+. No account or API key is needed.

```bash
git clone https://github.com/Jahiel/sporadar.git
cd sporadar
python -m venv .venv
.venv/Scripts/python -m pip install -e .   # .venv/bin/python on Linux and macOS
.venv/Scripts/sporadar                     # .venv/bin/sporadar
```

Then open <http://127.0.0.1:8000>, type a department (`88`, `2A`, `Vosges`) and wait for the map. `sporadar --port 8080` changes the port.

## How it works

1. **Grid.** The department is cut into 20 m cells (Lambert-93).
2. **Potential.** For each species: tree class × rock class × freshness (shade, hollows, leaf moisture, tree height, climate) × shape of the stand × slope. The index is relative: 100 is the best ground of the department, not a chance of finding anything.
3. **Preferences.** The tree and rock tables in [`species.py`](src/sporadar/species.py) combine mycological knowledge with 3,000 sightings across France. The sightings of a species are compared with those of all fungi, so that popular walks do not pass for habitat.
4. **Weather rule.** 50 mm of rain 10 to 34 days earlier, and 8 to 19.5 °C on average over 20 days. It was tuned on the Bouches-du-Rhône; each analysis tests it again on its own department. It holds in the Vosges, Gironde and Finistère, but not in Corsica or Pas-de-Calais, and the page says so.
5. **Check.** Each index is compared at the places where the species was seen and at random natural places. Below 8 precise sightings, no score is given.

| Data | Source | Licence |
|---|---|---|
| Relief, tree height, forest map, roads, buildings, boundaries, base maps | [IGN](https://geoservices.ign.fr/) (LiDAR HD, BD Forêt V2, BD TOPO, Admin Express) | [Licence Ouverte](https://cartes.gouv.fr/cgu) |
| Geology 1:50 000 | [BRGM](https://infoterre.brgm.fr/) | [Licence Ouverte 2.0](https://infoterre.brgm.fr/page/conditions-dutilisation-donnees) |
| Protected areas | [INPN](https://inpn.mnhn.fr/), served by the IGN | open data, terms of the INPN |
| Summer images | [Copernicus Sentinel-2](https://dataspace.copernicus.eu/), read from [Earth Search](https://earth-search.aws.element84.com/v1) | [free, with attribution](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice) |
| Daily rain and temperature since 1991 | [Météo-France](https://www.data.gouv.fr/datasets/donnees-climatologiques-de-base-quotidiennes) | Licence Ouverte 2.0 |
| 16-day forecast | [Open-Meteo](https://open-meteo.com/) | [CC BY 4.0, free API for non-commercial use only](https://open-meteo.com/en/terms) |
| Sightings | [GBIF](https://www.gbif.org/) | CC0, CC BY or CC BY-NC, depending on the record |

## Good to know

- An analysis takes 1 to 7 minutes and downloads 0.1 to 1.1 GB, depending on the size of the department and the mood of the IGN servers. Downloads are kept if it fails, so a new try resumes, and deleted once it succeeds.
- It needs up to 3.5 GB of free memory, and leaves up to 190 MB per department in `data/`, or in the folder given by the `DATA_DIR` environment variable.
- Analyses run one at a time. The IGN refuses more than 30 requests per second from the same address, so the app stays at 20.
- LiDAR HD is not published everywhere yet. Where it is missing, the app uses the older elevation model and an average tree height, and the page shows the share covered.
- The forest map lists only natural grassland, so meadow species are found on heaths and hill pastures, not on farm meadows.
- Mainland France and Corsica only.
- There is no authentication: the server listens on 127.0.0.1. Put it behind a proxy with a password before exposing it.

## Development

```bash
.venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m pytest           # offline tests
.venv/Scripts/python -m pytest -m live   # a whole analysis with the real services
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
```

`pipeline.py` runs the steps, `jobs.py` queues them in a separate process, `app.py` is the HTTP API. The page in [`web/`](src/sporadar/web) is plain HTML, CSS and JavaScript, with no build step.

## License

[AGPL-3.0-or-later](LICENSE). A modified version offered over a network must publish its source code.
