"""HTTP API under /api, and the page. No authentication: meant for 127.0.0.1."""

import threading
import time
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from sporadar import store, weather
from sporadar.departments import NAMES
from sporadar.jobs import Jobs
from sporadar.net import SourceError

_WEB = Path(__file__).parent / "web"
_API_HEADER = ("X-Requested-With", "fetch")
_OUTLOOK_AGE = 6 * 3600  # seconds: gauges are published once a day, the forecast more often
_FOREVER = "public, max-age=31536000, immutable"  # the page adds the layer file name to the URL


def _csrf_guard(request: Request) -> None:
    """A cross-site form cannot set a custom header, and no CORS is allowed."""
    if request.headers.get(_API_HEADER[0]) != _API_HEADER[1]:
        raise HTTPException(403, "Requête refusée.")


def _known(code: str) -> str:
    if code not in NAMES:
        raise HTTPException(404, "Département inconnu.")
    return code


Code = Annotated[str, Depends(_known)]


def create_app(jobs: Jobs | None = None) -> FastAPI:
    app = FastAPI(title="Sporadar")
    jobs = jobs or Jobs()
    outlook_lock = threading.Lock()

    def result(code: str) -> dict:
        found = store.read_json(store.folder(code) / "result.json")
        if found is None:
            raise HTTPException(404, "Ce département n'est pas encore analysé.")
        return found

    @app.exception_handler(SourceError)
    def source_failed(_: Request, error: SourceError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 502)

    @app.get("/api/departments")
    def departments() -> dict:
        """Codes already analysed."""
        ready = [code for code in NAMES if (store.folder(code) / "result.json").exists()]
        return {"ready": ready}

    @app.get("/api/departments/{code}")
    def department(code: Code) -> dict:
        return result(code)

    @app.get("/api/departments/{code}/progress")
    def progress(code: Code) -> dict:
        return jobs.progress(code)

    @app.post("/api/departments/{code}/analysis", status_code=202)
    def analyse(code: Code, _: Annotated[None, Depends(_csrf_guard)]) -> dict:
        jobs.start(code)
        return jobs.progress(code)

    @app.get("/api/departments/{code}/outlook")
    def outlook(code: Code) -> dict:
        """Weather of the next two weeks at each spot, in the order of the result."""
        spots = result(code)["spots"]
        path = store.folder(code) / "outlook.json"
        with outlook_lock:
            cached = store.read_json(path)
            if cached and time.time() - path.stat().st_mtime < _OUTLOOK_AGE:
                return cached
            today = date.today()
            fresh = {"date": today.isoformat(), "spots": weather.outlook(code, spots, today)}
            store.write_json(path, fresh)
            return fresh

    @app.get("/api/departments/{code}/tiles/{layer}/{z}/{x}/{y}.png")
    def tile(
        code: Code, layer: str, z: Annotated[int, PathParam(ge=0, le=20)], x: int, y: int
    ) -> Response:
        if not (0 <= x < 2**z and 0 <= y < 2**z):
            raise HTTPException(404, "Carré hors de la carte.")
        try:
            image = store.tile(store.folder(code) / result(code)["layers"], layer, z, x, y)
        except KeyError:
            raise HTTPException(404, "Couche inconnue.") from None
        return Response(image, media_type="image/png", headers={"Cache-Control": _FOREVER})

    app.mount("/", StaticFiles(directory=_WEB, html=True))
    return app
