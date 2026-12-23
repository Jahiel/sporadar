"""HTTP access to the public data services, with retries and readable errors."""

import re
import ssl
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import requests
import truststore
from rasterio.errors import RasterioIOError
from rasterio.io import MemoryFile

from sporadar import config

# The system's certificates: antivirus software that inspects HTTPS adds its own there.
truststore.inject_into_ssl()

NODATA = -50  # elevation services answer -9999 or similar where they have nothing
_PAGE = 5000
_TRIES = 6  # a minute of pauses in all: the IGN services do stall that long
_FINAL = (401, 403, 404, 410)  # not 400: the IGN sometimes gives it to a valid request

Progress = Callable[[int, int], None]  # called with (items done, items in total)

_session = requests.Session()
_session.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=32))

_turns: dict[str, float] = {}  # when each host in config.PACES can be asked again
_turns_lock = threading.Lock()


class SourceError(Exception):
    """A public data service failed. The message is in French: the page shows it as is."""


def in_parallel(work: Callable, jobs: Iterable, threads: int, progress: Progress) -> None:
    """Runs work(job) on every job and counts each one as it ends. A failure cancels the rest."""
    with ThreadPoolExecutor(threads) as pool:
        futures = [pool.submit(work, job) for job in jobs]
        try:
            for done, future in enumerate(as_completed(futures), 1):
                future.result()
                progress(done, len(futures))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def _wait_for_turn(host: str) -> None:
    if host not in config.PACES:
        return
    with _turns_lock:
        turn = max(_turns.get(host, 0.0), time.monotonic())
        _turns[host] = turn + config.PACES[host]
    time.sleep(max(0.0, turn - time.monotonic()))


def fetch(url: str, params=None, *, json=None, read=lambda answer: answer, timeout: int = 90):
    """GET, or POST when `json` is given; returns read(answer).

    Retries what can heal. That includes answers that `read` refuses with a ValueError: some
    services send an error page with a success code. Raises SourceError when it does not heal.
    """
    host = urlsplit(url).hostname
    for attempt in range(_TRIES):
        if attempt:
            time.sleep(min(2**attempt, 30))
        _wait_for_turn(host)
        try:
            if json is None:
                answer = _session.get(url, params=params, timeout=timeout)
            else:
                answer = _session.post(url, json=json, timeout=timeout)
            if answer.ok:
                return read(answer)
            reason = f"HTTP {answer.status_code}"
            if answer.status_code in _FINAL:
                break
        except ValueError:
            reason = "réponse illisible"
        except requests.RequestException as error:
            reason = type(error).__name__
    raise SourceError(f"Le service {host} ne répond pas correctement ({reason}).")


def fetch_json(url: str, params=None, **options):
    return fetch(url, params, read=requests.Response.json, **options)


def _wfs(layer: str, **query) -> dict:
    return {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": layer,
        "SRSNAME": "EPSG:2154",
        **query,
    }


def wfs_page(layer: str, start: int = 0, **query) -> dict:
    """One page of an IGN vector layer as GeoJSON, in Lambert-93."""
    page = {"OUTPUTFORMAT": "application/json", "COUNT": _PAGE, "STARTINDEX": start}
    return fetch_json(config.IGN_WFS, _wfs(layer, **page | query))


def wfs_count(layer: str, bounds) -> int:
    def matched(answer) -> int:
        found = re.search(r'numberMatched="(\d+)"', answer.text)
        if not found:
            raise ValueError("no count")
        return int(found[1])

    return fetch(config.IGN_WFS, _wfs(layer, RESULTTYPE="hits", BBOX=bbox(bounds)), read=matched)


def wfs_all(layer: str, bounds) -> list[dict]:
    """Every feature of a small layer inside the bounds."""
    features: list[dict] = []
    while True:
        page = wfs_page(layer, len(features), BBOX=bbox(bounds))["features"]
        features += page
        if len(page) < _PAGE:
            return features


def wfs_starts(count: int) -> range:
    return range(0, count, _PAGE)


def bbox(bounds) -> str:
    return ",".join(f"{v:.0f}" for v in bounds) + ",EPSG:2154"


def elevation(layer: str, bounds, pixels: int) -> np.ndarray:
    """Square elevation tile as float32, NaN where the service has no data."""
    query = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": layer,
        "STYLES": "",
        "CRS": "EPSG:2154",
        "BBOX": ",".join(map(str, bounds)),
        "WIDTH": pixels,
        "HEIGHT": pixels,
        "FORMAT": "image/geotiff",
    }
    # Normally 1 to 5 s: when the IGN lets a request hang, asking again is faster.
    return fetch(config.IGN_WMS, query, read=_heights, timeout=30)


def _heights(answer) -> np.ndarray:
    try:
        with MemoryFile(answer.content) as memory, memory.open() as tile:
            if tile.transform.is_identity:
                raise ValueError("no position: the IGN sometimes sends such an image by mistake")
            values = tile.read(1).astype("f4")
    except RasterioIOError as error:
        raise ValueError("not an image") from error
    values[values < NODATA] = np.nan
    return values


def gdal_options(folder: Path) -> dict[str, str]:
    """Settings for reading remote images with GDAL, to pass to rasterio.Env in each thread."""
    options = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
        "GDAL_HTTP_MULTIPLEX": "YES",
        "GDAL_HTTP_MAX_RETRY": "4",
        "GDAL_HTTP_RETRY_DELAY": "1",
    }
    if sys.platform == "win32":  # GDAL ignores the Windows certificate store: export it
        bundle = folder / "windows-roots.pem"
        certificates = {
            ssl.DER_cert_to_PEM_cert(data)
            for store in ("ROOT", "CA")
            for data, encoding, _ in ssl.enum_certificates(store)
            if encoding == "x509_asn"
        }
        bundle.write_text("".join(sorted(certificates)), encoding="ascii")
        options["GDAL_CURL_CA_BUNDLE"] = str(bundle)
    return options
