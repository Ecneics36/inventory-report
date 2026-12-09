"""Serve a CSV of inventory as a small JSON API, to try --url against.

Usage:
    python3 serve_sample.py
    python3 serve_sample.py practice.csv --port 9000

Then, in another terminal:
    python3 inventory_report.py --url http://127.0.0.1:8000/items

The server only accepts connections from this computer. Stop it with Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from inventory_report import Item, load_items

DEFAULT_PORT = 8000
ITEMS_PATH = "/items"


def make_server(items: list[Item], port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server that answers GET /items with the items as a JSON list.

    Pass port 0 to let the operating system pick a free port; read the one it
    chose from server.server_address[1].
    """
    body = json.dumps([asdict(item) for item in items]).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != ITEMS_PATH:
                self.send_error(404, f"Try {ITEMS_PATH}")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    # 127.0.0.1 keeps the server private to this computer.
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "csv_file",
        type=Path,
        nargs="?",
        default=Path("sample_inventory.csv"),
        help="CSV file to serve (default sample_inventory.csv)",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}"
    )
    args = parser.parse_args(argv)

    try:
        server = make_server(load_items(args.csv_file), args.port)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    address = f"http://127.0.0.1:{server.server_address[1]}{ITEMS_PATH}"
    print(f"Serving {args.csv_file} at {address}")
    print(f"In another terminal run: python3 inventory_report.py --url {address}")
    print("Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
