"""Rain and temperature: climate of each cell, the fruiting rule, its calendar and the outlook."""

import gzip
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
from scipy.ndimage import map_coordinates

from sporadar import config
from sporadar.geo import TO_LAMBERT, Grid
from sporadar.net import SourceError, fetch, fetch_json
from sporadar.season import half_month

# The fruiting rule. Tuned on dated sightings of Bouches-du-Rhône; every analysis tests it again
# on the sightings of its own department and shows the result.
RAIN_MM = 50
RAIN_DAYS = (10, 34)  # days before the outing during which that rain fell
MEAN_TEMP = (8.0, 19.5)  # over the last TEMP_DAYS days
TEMP_DAYS = 20

FIRST_DAY = date(1991, 1, 1)
_NORMAL_YEARS = (1991, 2020)
_CALENDAR_FROM = 2001
_WARM_SEASON = (6, 11)  # June to November feeds the autumn flush
_LAPSE = 0.006  # °C lost per metre climbed
_OUTLOOK_DAYS = 16
_ENOUGH = 20  # dated sightings needed to judge the rule
_SURE = 1.645  # standard errors: 5 % risk of calling a useless rule useful


@dataclass
class Stations:
    """Daily rain (mm) and mean temperature (°C), one row per station, one column per day."""

    lat: np.ndarray
    lon: np.ndarray
    alt: np.ndarray
    rain: np.ndarray
    temp: np.ndarray
    first: date

    def days(self) -> np.ndarray:
        start = np.datetime64(self.first)
        return np.arange(start, start + np.timedelta64(self.rain.shape[1], "D"))

    def nearest(self, lat: float, lon: float) -> np.ndarray:
        """Station indexes, closest first."""
        return np.argsort(np.hypot((self.lat - lat) * 111, (self.lon - lon) * 80))


def stations(code: str, first: date, today: date) -> Stations:
    """Météo-France records of a department since `first` (Corsica is a single department there)."""
    area = "20" if code in ("2A", "2B") else code
    title = re.compile(rf"QUOT_departement_{area}_periode_(\d{{4}})-(\d{{4}})_RR-T-Vent")
    listed = fetch_json(
        config.WEATHER_FILES, {"q": f"QUOT_departement_{area}_periode", "page_size": 50}
    )["data"]
    urls = [
        item["url"]
        for item in listed
        if (found := title.fullmatch(item["title"])) and int(found[2]) >= first.year
    ]
    if not urls:
        raise SourceError(f"Météo-France ne propose pas de fichier pour le département {code}.")
    with ThreadPoolExecutor(len(urls)) as pool:
        files = list(pool.map(lambda url: gzip.decompress(fetch(url).content), urls))
    return _parse(files, first, (today - first).days)


def _parse(files: list[bytes], first: date, days: int) -> Stations:
    oldest = first.strftime("%Y%m%d").encode()
    places: dict[bytes, tuple] = {}
    values: dict[bytes, np.ndarray] = {}
    column: dict[bytes, int] = {}
    for content in files:
        lines = content.splitlines()
        head = lines[0].split(b";")
        at = {name: head.index(name.encode()) for name in ("NUM_POSTE", "LAT", "LON", "ALTI")}
        day_at = head.index(b"AAAAMMJJ")
        measures = [head.index(name) for name in (b"RR", b"TN", b"TX")]
        for line in lines[1:]:
            cells = line.split(b";")
            stamp = cells[day_at]
            if stamp < oldest:
                continue
            if stamp not in column:
                when = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
                column[stamp] = (when - first).days
            index = column[stamp]
            if index >= days:
                continue
            station = cells[at["NUM_POSTE"]]
            if station not in values:
                values[station] = np.full((3, days), np.nan, "f4")
                places[station] = tuple(float(cells[at[k]]) for k in ("LAT", "LON", "ALTI"))
            for row, position in enumerate(measures):
                if cells[position]:
                    values[station][row, index] = float(cells[position])
    if not values:
        raise SourceError("Les fichiers de Météo-France ne contiennent aucune mesure récente.")
    lat, lon, alt = (np.array(v) for v in zip(*places.values(), strict=True))
    rain, low, high = np.stack(list(values.values()), 1)
    return Stations(lat, lon, alt, rain, (low + high) / 2, first)


def favourable(rain: np.ndarray, temp: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each day of the last axis: is the rule met, and is there enough data to say so."""
    wet, wet_known = _window(rain, *RAIN_DAYS)
    warm, warm_known = _window(temp, 0, TEMP_DAYS - 1)
    known = wet_known & warm_known
    mean = warm / TEMP_DAYS
    return known & (wet >= RAIN_MM) & (mean >= MEAN_TEMP[0]) & (mean <= MEAN_TEMP[1]), known


def _window(values, nearest: int, farthest: int):
    """Sum over the days d-farthest..d-nearest, and whether none of them is missing."""
    missing = np.isnan(values)
    known = np.zeros(values.shape, bool)
    result = np.zeros(values.shape, "f8")
    for source, target in ((np.where(missing, 0, values), result), (missing, known)):
        running = np.cumsum(source, -1, dtype="f8")
        running = np.concatenate([np.zeros((*values.shape[:-1], 1)), running], -1)
        end = running[..., farthest + 1 - nearest : values.shape[-1] + 1 - nearest]
        begin = running[..., : values.shape[-1] - farthest]
        target[..., farthest:] = (end - begin) if target is result else (end - begin == 0)
    return result, known


def moisture(records: Stations, grid: Grid, ground, row, col) -> np.ndarray:
    """June-November rain (mm) divided by mean temperature + 10: higher is cooler and wetter."""
    days = records.days()
    month = days.astype("M8[M]").astype(int) % 12 + 1
    year = days.astype("M8[Y]").astype(int) + 1970
    season = (month >= _WARM_SEASON[0]) & (month <= _WARM_SEASON[1])
    season &= (year >= _NORMAL_YEARS[0]) & (year <= _NORMAL_YEARS[1])
    x, y = TO_LAMBERT.transform(records.lon, records.lat)
    length = 183  # days from June to November

    def surface(values, scale, climb):
        usable = (~np.isnan(values[:, season])).sum(1) >= 10 * length
        if usable.sum() < 3:
            raise SourceError("Trop peu de stations Météo-France avec un historique complet.")
        px, py, pz = x[usable], y[usable], records.alt[usable]
        normal = np.nanmean(values[usable][:, season], 1) * scale
        if climb is None:  # rain gained with height, measured on this department's stations
            design = np.c_[np.ones(len(px)), pz, (px - px.mean()) / 1e5, (py - py.mean()) / 1e5]
            fitted = np.linalg.lstsq(design, normal, rcond=None)[0][1]
            climb = float(np.clip(fitted, 0, 0.6)) if len(px) >= 8 and np.ptp(pz) > 150 else 0.1
        sea_level = normal - climb * pz
        # Spread by inverse distance on a coarse mesh, then read at each cell.
        step = 50
        mesh_row = np.arange(0, grid.h + step, step)
        mesh_col = np.arange(0, grid.w + step, step)
        mx, my = grid.centre(mesh_row[:, None], mesh_col[None, :])
        away = (mx[None] - px[:, None, None]) ** 2 + (my[None] - py[:, None, None]) ** 2
        weights = 1 / (away / 1e6 + 9)  # km², and never closer than 3 km
        mesh = np.tensordot(sea_level, weights, 1) / weights.sum(0)
        at_cells = map_coordinates(mesh, [row / step, col / step], order=1, output="f4")
        return at_cells + climb * ground

    rain = surface(records.rain, length, None)
    temp = surface(records.temp, 1, -_LAPSE)
    return (rain / (np.maximum(temp, 0) + 10)).astype("f4")


def altitude_bands(altitudes: np.ndarray, records: Stations) -> list[tuple[int, int]]:
    """Up to three bands holding a third of the natural land each, all with measured weather."""
    low, high = (int(round(v / 50) * 50) for v in np.percentile(altitudes, (33, 67)))
    edges = [0, *([low] if low >= 100 else []), *([high] if high - low >= 150 else []), 9999]
    known = favourable(records.rain, records.temp)[1].sum(1) >= 5 * 365
    bands = [edges[0]]
    for edge in edges[1:]:
        inside = known & (records.alt >= bands[-1]) & (records.alt < edge)
        if inside.sum() >= 2:
            bands.append(edge)
    bands = [*bands[:-1], 9999] if len(bands) > 1 else [0, 9999]
    return list(zip(bands[:-1], bands[1:], strict=True))


def calendar(records: Stations, bands: list[tuple[int, int]]) -> list[list[float]]:
    """Share of years when the rule is met, for each altitude band and half-month."""
    met, known = favourable(records.rain, records.temp)
    days = records.days().astype(object)
    halves = np.array([half_month(d) if d.year >= _CALENDAR_FROM else -1 for d in days])
    shares = []
    for low, high in bands:
        rows = (records.alt >= low) & (records.alt < high)
        good, measured = (
            [int(table[rows][:, halves == i].sum()) for i in range(24)] for table in (met, known)
        )
        shares.append([round(a / max(b, 1), 2) for a, b in zip(good, measured, strict=True)])
    return shares


def check_rule(records: Stations, seen: list[tuple[date, float, float]]) -> dict | None:
    """How often the rule was met when mushrooms were seen, and on the same dates of other years."""
    met, known = favourable(records.rain, records.temp)
    last_year = records.days()[-1].astype(object).year
    hits, usual = [], []
    for day, lat, lon in seen:
        column = (day - records.first).days
        if not 0 <= column < met.shape[1]:
            continue
        near = next((s for s in records.nearest(lat, lon)[:6] if known[s, column]), None)
        if near is None:
            continue
        same_date = [
            (date(year, day.month, min(day.day, 28)) - records.first).days
            for year in range(_CALENDAR_FROM, last_year + 1)
            if year != day.year
        ]
        others = [i for i in same_date if 0 <= i < met.shape[1] and known[near, i]]
        if others:
            hits.append(met[near, column])
            usual.append(met[near, others].mean())
    if len(hits) < _ENOUGH:
        return None
    share, luck = float(np.mean(hits)), float(np.mean(usual))
    return {
        "n": len(hits),
        "met": round(share, 2),
        "usual": round(luck, 2),
        "useful": share > luck + _SURE * (luck * (1 - luck) / len(hits)) ** 0.5,
    }


def outlook(code: str, spots: list[dict], today: date) -> list[dict]:
    """Days of the next two weeks when the rule is met at each spot."""
    if not spots:
        return []
    first = today - timedelta(70)
    records = stations(code, first, today)
    forecast = fetch_json(
        config.FORECAST,
        {
            "latitude": ",".join(str(s["lat"]) for s in spots),
            "longitude": ",".join(str(s["lon"]) for s in spots),
            "daily": "precipitation_sum,temperature_2m_min,temperature_2m_max",
            "past_days": 7,
            "forecast_days": _OUTLOOK_DAYS,
            "timezone": "Europe/Paris",
        },
    )
    forecast = forecast if isinstance(forecast, list) else [forecast]
    measured = records.rain.shape[1]
    result = []
    for spot, ahead in zip(spots, forecast, strict=True):
        rain, temp = (np.full(measured + _OUTLOOK_DAYS, np.nan) for _ in range(2))
        daily = ahead["daily"]
        for i, stamp in enumerate(daily["time"]):
            index = (date.fromisoformat(stamp) - first).days
            low, high = daily["temperature_2m_min"][i], daily["temperature_2m_max"][i]
            if 0 <= index < len(rain) and None not in (daily["precipitation_sum"][i], low, high):
                rain[index], temp[index] = daily["precipitation_sum"][i], (low + high) / 2
        near = records.nearest(spot["lat"], spot["lon"])
        lift = ((records.alt[near] - spot["z"]) * _LAPSE)[:, None]
        for target, values in ((rain, records.rain[near]), (temp, records.temp[near] + lift)):
            full = values[np.isnan(values).mean(1) < 0.15][:3]
            count = (~np.isnan(full)).sum(0)
            gauges = np.nansum(full, 0) / np.maximum(count, 1)
            target[:measured] = np.where(count > 0, gauges, target[:measured])
        met, known = favourable(rain, temp)
        window = range(measured, measured + _OUTLOOK_DAYS)
        wet, warm = _window(rain, *RAIN_DAYS)[0], _window(temp, 0, TEMP_DAYS - 1)[0] / TEMP_DAYS
        usable = [i for i in window if known[i]]
        if not usable:
            result.append({"days": [], "best": None})
            continue
        best = max(usable, key=lambda i: min(wet[i] / RAIN_MM, warm[i] / MEAN_TEMP[0]))
        result.append(
            {
                "days": [str(first + timedelta(i)) for i in usable if met[i]],
                "best": {
                    "date": str(first + timedelta(best)),
                    "mm": round(float(wet[best])),
                    "temp": round(float(warm[best]), 1),
                },
            }
        )
    return result
