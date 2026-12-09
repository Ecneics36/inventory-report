"""Serve a CSV of inventory as a small JSON API, to try --url against.

Usage:
    python3 serve_sample.py
    python3 serve_sample.py practice.csv --port 9000
    python3 serve_sample.py practice.csv --page-size 50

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
from urllib.parse import parse_qs, urlsplit

from inventory_report import Item, load_items

DEFAULT_PORT = 8000
ITEMS_PATH = "/items"


def page_of(records: list[dict], page: int, page_size: int) -> dict:
    """One page of records, with a link to the next page or None on the last.

    Pages are numbered from 1. A page past the end is empty.
    """
    start = (page - 1) * page_size
    has_more = start + page_size < len(records)
    return {
        "items": records[start : start + page_size],
        "next": f"{ITEMS_PATH}?page={page + 1}" if has_more else None,
    }


def make_server(
    items: list[Item], port: int = DEFAULT_PORT, page_size: Optional[int] = None
) -> ThreadingHTTPServer:
    """A server that answers GET /items with the items as JSON.

    Without page_size the answer is one JSON list of every item. With it, the
    answer is one page (see page_of); ask for others with /items?page=2.

    Pass port 0 to let the operating system pick a free port; read the one it
    chose from server.server_address[1].
    """
    records = [asdict(item) for item in items]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            address = urlsplit(self.path)
            if address.path != ITEMS_PATH:
                self.send_error(404, f"Try {ITEMS_PATH}")
                return

            if page_size is None:
                answer = records
            else:
                # keep_blank_values makes "?page=" an error, not page 1.
                query = parse_qs(address.query, keep_blank_values=True)
                page_text = query.get("page", ["1"])[-1]
                if not page_text.isdecimal() or int(page_text) < 1:
                    self.send_error(400, "page must be a whole number from 1")
                    return
                answer = page_of(records, int(page_text), page_size)

            body = json.dumps(answer).encode("utf-8")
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
    parser.add_argument(
        "--page-size",
        type=int,
        metavar="N",
        help="serve N items per page instead of every item at once",
    )
    args = parser.parse_args(argv)

    if args.page_size is not None and args.page_size < 1:
        print("error: --page-size must be at least 1", file=sys.stderr)
        return 1

    try:
        server = make_server(load_items(args.csv_file), args.port, args.page_size)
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
