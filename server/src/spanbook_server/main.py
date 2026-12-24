from __future__ import annotations

import argparse
import logging

import uvicorn

from . import worker
from .api import create_app
from .db import migrate, pool


def main() -> int:
    parser = argparse.ArgumentParser(prog="spanbook-server")
    parser.add_argument("command", choices=["api", "worker"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8321)
    ns = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if ns.command == "api":
        uvicorn.run(create_app(), host=ns.host, port=ns.port, log_level="warning")
        return 0
    connections = pool()
    migrate(connections)
    worker.main(connections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
