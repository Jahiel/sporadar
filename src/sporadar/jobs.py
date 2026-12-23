"""Analyses run one at a time, each in its own process: they need gigabytes of memory."""

import logging
import multiprocessing
import queue
import sys
import threading

from sporadar import pipeline, store
from sporadar.departments import NAMES
from sporadar.net import SourceError

logger = logging.getLogger(__name__)

_UNEXPECTED = "Erreur inattendue. Le détail est dans le journal du serveur."


def _analyse(code: str) -> None:
    """Body of the child process: any failure ends up in status.json."""
    path = store.folder(code) / "status.json"
    try:
        pipeline.run(code, NAMES[code])
    except Exception as error:
        logger.exception("analysis of %s failed", code)
        message = str(error) if isinstance(error, SourceError) else _UNEXPECTED
        store.write_json(path, {**(store.read_json(path) or {"steps": []}), "error": message})
        sys.exit(1)


class Jobs:
    """The queue of departments to analyse."""

    def __init__(self, target=_analyse) -> None:
        self._target = target
        self._queue: queue.Queue[str] = queue.Queue()
        self._pending: list[str] = []  # the first one is running
        self._failed: dict[str, str] = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True).start()

    def start(self, code: str) -> None:
        with self._lock:
            if code in self._pending:
                return
            self._pending.append(code)
            self._failed.pop(code, None)
        self._queue.put(code)

    def _work(self) -> None:
        while True:
            code = self._queue.get()
            try:
                error = self._run(code)
            except Exception:  # whatever happens, the next department must get its turn
                logger.exception("could not run the analysis of %s", code)
                error = _UNEXPECTED
            with self._lock:
                self._pending.remove(code)
                if error:
                    self._failed[code] = error

    def _run(self, code: str) -> str | None:
        """Runs one analysis to its end; returns the error to show, if any."""
        status = store.folder(code) / "status.json"
        store.delete(status)  # steps of an earlier run
        # daemon: closing the server also stops the analysis
        process = multiprocessing.get_context("spawn").Process(
            target=self._target, args=(code,), daemon=True
        )
        process.start()
        process.join()
        if process.exitcode == 0:
            return None
        return (store.read_json(status) or {}).get("error", _UNEXPECTED)

    def progress(self, code: str) -> dict:
        """State shown while waiting: queued, running, failed or idle."""
        with self._lock:
            place = self._pending.index(code) if code in self._pending else None
            error = self._failed.get(code)
        steps = (store.read_json(store.folder(code) / "status.json") or {}).get("steps", [])
        if place == 0:
            return {"state": "running", "steps": steps}
        if place is not None:
            return {"state": "queued", "ahead": place}
        if error:
            return {"state": "failed", "error": error, "steps": steps}
        return {"state": "idle"}
