"""Run the read-only map as its own process: ``python -m mcp_scraper.web``."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the local listings and DVF map")
    parser.add_argument("--host", default=os.getenv("LBC_WEB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("LBC_WEB_PORT", "8002")))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    uvicorn.run("mcp_scraper.web.app:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
