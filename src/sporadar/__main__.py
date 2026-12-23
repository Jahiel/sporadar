"""Starts the web app: `sporadar` or `python -m sporadar`."""

import argparse

import uvicorn

from sporadar.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="sporadar", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    options = parser.parse_args()
    uvicorn.run(create_app(), host=options.host, port=options.port)


if __name__ == "__main__":
    main()
