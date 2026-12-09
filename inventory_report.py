"""Report low stock and dead stock from a CSV export of stock and sales.

Usage:
    python inventory_report.py sample_inventory.csv
    python inventory_report.py sample_inventory.csv --low-days 21 --cover-days 45
    python inventory_report.py sample_inventory.csv --csv report.csv
    python inventory_report.py --url http://127.0.0.1:8000/items
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SALES_WINDOW_DAYS = 30
DEFAULT_LOW_DAYS = 14
DEFAULT_COVER_DAYS = 30
REQUIRED_COLUMNS = ("sku", "name", "on_hand", "sold_last_30_days")

# The token is read from the environment, never from a command-line option,
# so it does not end up in shell history.
API_TOKEN_ENV = "INVENTORY_API_TOKEN"
API_TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# A stop for an API whose pages never end.
MAX_PAGES = 1000
# One entry of a Link header: "<address>" followed by its ";name=value" parts.
LINK_HEADER_ENTRY = re.compile(r"<([^>]*)>([^,<]*)")

GETTING_STARTED = f"""\
inventory_report: report low stock and dead stock from a CSV file or a web API.

No CSV file or --url was given. To see it work, run it on the sample data:

    python3 inventory_report.py sample_inventory.csv

Your own file needs these columns: {", ".join(REQUIRED_COLUMNS)}
Make a bigger practice file:  python3 generate_sample.py practice.csv
See every option:             python3 inventory_report.py --help"""


@dataclass(frozen=True)
class Item:
    sku: str
    name: str
    on_hand: int
    sold_last_30_days: int

    @property
    def daily_sales(self) -> float:
        return self.sold_last_30_days / SALES_WINDOW_DAYS

    @property
    def days_of_stock(self) -> Optional[float]:
        """Days until this item runs out at its recent sales rate.

        None means the item has not sold recently, so it has no run-out date.
        """
        if self.sold_last_30_days == 0:
            return None
        return self.on_hand / self.daily_sales

    def reorder_quantity(self, cover_days: float) -> int:
        """Units to order so stock covers cover_days at the recent sales rate.

        Rounded up to a whole unit, and never negative.
        """
        needed = self.daily_sales * cover_days - self.on_hand
        return max(0, math.ceil(needed))


def parse_whole_number(value: object, field: str) -> int:
    """A whole number from a CSV cell ("12") or a JSON value (12 or 12.0).

    Rejects anything that would be silently bent into a number: true/false,
    and fractions such as 3.7.
    """
    problem = ValueError(f"{field} must be a whole number, not {value!r}")
    if isinstance(value, bool):
        raise problem
    if isinstance(value, float):
        if not value.is_integer():
            raise problem
        return int(value)
    if isinstance(value, (int, str)):
        try:
            return int(value)
        except ValueError:
            raise problem from None
    raise problem


def item_from_record(record: Mapping[str, object]) -> Item:
    """Build an item from one CSV row or one JSON object."""
    missing = [field for field in REQUIRED_COLUMNS if record.get(field) is None]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    return Item(
        sku=str(record["sku"]).strip(),
        name=str(record["name"]).strip(),
        on_hand=parse_whole_number(record["on_hand"], "on_hand"),
        sold_last_30_days=parse_whole_number(
            record["sold_last_30_days"], "sold_last_30_days"
        ),
    )


def load_items(path: Path) -> list[Item]:
    """Read items from a CSV file, failing loudly on a bad file or row."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path} is missing columns: {', '.join(missing)}")

        items = []
        # Row 1 is the header, so the first data row is row 2.
        for row_number, row in enumerate(reader, start=2):
            try:
                items.append(item_from_record(row))
            except ValueError as error:
                raise ValueError(f"{path} row {row_number}: {error}") from error
        return items


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Fail on a redirect instead of following it.

    Following one would send the API token on to whatever address the server
    names, so a redirect is reported as an error and the user fixes the URL.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_items(url: str, token: Optional[str] = None) -> list[Item]:
    """Read items from a web API that returns JSON, following every page.

    Each response is either a list of items or an object with an "items" list.
    Each item is an object with the same four fields as a CSV row. When a
    token is given it is sent as an "Authorization: Bearer" header.

    If a response names a next page (see next_page_url), that page is fetched
    too, until a response names none.
    """
    address = urllib.parse.urlsplit(url)
    if address.scheme not in ("http", "https") or not address.hostname:
        raise ValueError(f"{url} is not an http or https address")
    if token and address.scheme == "http" and address.hostname not in LOCAL_HOSTS:
        raise ValueError(
            f"refusing to send {API_TOKEN_ENV} over plain http; use an https address"
        )

    items: list[Item] = []
    fetched: set[str] = set()
    page_url: Optional[str] = url
    while page_url is not None:
        if page_url in fetched:
            raise ValueError(f"{url} pages loop back to {page_url}")
        if len(fetched) >= MAX_PAGES:
            raise ValueError(f"{url} has more than {MAX_PAGES} pages")
        fetched.add(page_url)

        data, link_header = _fetch_json(page_url, token)
        items += items_from_json(data, page_url)
        page_url = next_page_url(page_url, data, link_header, first_url=url)
    return items


def _fetch_json(url: str, token: Optional[str]) -> tuple[object, str]:
    """One response: its decoded JSON and its Link header ("" if none)."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_RefuseRedirects)

    try:
        with opener.open(request, timeout=API_TIMEOUT_SECONDS) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            link_header = ", ".join(response.headers.get_all("Link") or [])
    except OSError as error:  # connection failures, timeouts and HTTP errors
        raise ValueError(f"could not read {url}: {error}") from error
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"{url} returned more than {MAX_RESPONSE_BYTES} bytes")

    try:
        return json.loads(body), link_header
    except ValueError as error:
        raise ValueError(f"{url} did not return JSON: {error}") from error


def _origin(url: str) -> tuple[str, Optional[str], Optional[int]]:
    """The scheme, host and port a URL points at."""
    address = urllib.parse.urlsplit(url)
    default_port = {"http": 80, "https": 443}.get(address.scheme)
    return address.scheme, address.hostname, address.port or default_port


def _next_link_from_header(link_header: str) -> Optional[str]:
    """The rel="next" target of a Link header, e.g. <...?page=2>; rel="next"."""
    for target, parameters in LINK_HEADER_ENTRY.findall(link_header):
        for parameter in parameters.split(";"):
            name, _, value = parameter.partition("=")
            if name.strip().lower() == "rel":
                if "next" in value.strip().strip('"').lower().split():
                    return target
    return None


def next_page_url(
    page_url: str, data: object, link_header: str, first_url: str
) -> Optional[str]:
    """The address of the page after this one, or None on the last page.

    Two common conventions are understood. A "next" field in a JSON object is
    used if present; otherwise a Link header with rel="next". The link may be
    relative to the current page.

    The next page must be on the same site as first_url. An API token is sent
    with every page, so a link elsewhere is refused instead of followed.
    """
    link = data.get("next") if isinstance(data, dict) else None
    if link is None or link == "":
        link = _next_link_from_header(link_header)
    if link is None:
        return None
    if not isinstance(link, str):
        raise ValueError(f"{page_url} has a next page link that is not text: {link!r}")

    next_url = urllib.parse.urljoin(page_url, link)
    if _origin(next_url) != _origin(first_url):
        raise ValueError(
            f"{page_url} links to a next page on a different site: {next_url}"
        )
    return next_url


def items_from_json(data: object, source: str) -> list[Item]:
    """Turn decoded JSON into items; source names where it came from in errors."""
    records = data.get("items") if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise ValueError(
            f'{source} must return a list of items, or an object with an "items" list'
        )

    items = []
    for number, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValueError(f"{source} item {number}: expected an object")
        try:
            items.append(item_from_record(record))
        except ValueError as error:
            raise ValueError(f"{source} item {number}: {error}") from error
    return items


def find_low_stock(items: list[Item], low_days: float) -> list[Item]:
    """Items that will run out within low_days, soonest first."""
    low = [
        item
        for item in items
        if item.days_of_stock is not None and item.days_of_stock < low_days
    ]
    return sorted(low, key=lambda item: item.days_of_stock)


def find_dead_stock(items: list[Item]) -> list[Item]:
    """Items with stock on hand but no recent sales, most units first."""
    dead = [item for item in items if item.on_hand > 0 and item.sold_last_30_days == 0]
    return sorted(dead, key=lambda item: item.on_hand, reverse=True)


def format_table(
    headers: list[str], rows: list[list[str]], right_align: frozenset[int] = frozenset()
) -> str:
    """Draw a bordered grid, with a line between every row.

    Each column is as wide as its longest cell. Columns whose index is in
    right_align (the numeric ones) are right-aligned; the rest are left-aligned.

        +-----+---------+
        | SKU | On hand |
        +-----+---------+
        | A-1 |       3 |
        +-----+---------+
    """
    widths = [
        max(len(row[column]) for row in [headers, *rows])
        for column in range(len(headers))
    ]
    border = "+" + "+".join("-" * (width + 2) for width in widths) + "+"

    def draw(cells: list[str]) -> str:
        padded = [
            cell.rjust(width) if column in right_align else cell.ljust(width)
            for column, (cell, width) in enumerate(zip(cells, widths))
        ]
        return "| " + " | ".join(padded) + " |"

    lines = [border]
    for cells in [headers, *rows]:
        lines += [draw(cells), border]
    return "\n".join(lines)


def format_low_stock(items: list[Item], low_days: float, cover_days: float) -> str:
    low = find_low_stock(items, low_days)
    if not low:
        return f"No items have under {low_days:g} days of stock."

    table = format_table(
        ["SKU", "Name", "On hand", "Days left", "Reorder"],
        [
            [
                item.sku,
                item.name,
                str(item.on_hand),
                f"{item.days_of_stock:.1f}",
                str(item.reorder_quantity(cover_days)),
            ]
            for item in low
        ],
        right_align=frozenset({2, 3, 4}),
    )
    return "\n".join(
        [
            f"{len(low)} of {len(items)} items have under {low_days:g} days of stock:",
            "",
            table,
            "",
            f"Reorder brings each item up to {cover_days:g} days of stock.",
        ]
    )


def format_dead_stock(items: list[Item]) -> Optional[str]:
    """The dead stock section, or None when there is no dead stock."""
    dead = find_dead_stock(items)
    if not dead:
        return None

    table = format_table(
        ["SKU", "Name", "On hand"],
        [[item.sku, item.name, str(item.on_hand)] for item in dead],
        right_align=frozenset({2}),
    )
    return "\n".join(
        [
            f"{len(dead)} of {len(items)} items have stock "
            f"but no sales in the last {SALES_WINDOW_DAYS} days:",
            "",
            table,
        ]
    )


def format_report(
    items: list[Item], low_days: float, cover_days: float = DEFAULT_COVER_DAYS
) -> str:
    sections = [format_low_stock(items, low_days, cover_days), format_dead_stock(items)]
    return "\n\n".join(section for section in sections if section is not None)


def write_csv_report(
    items: list[Item], low_days: float, cover_days: float, path: Path
) -> int:
    """Write the low and dead stock rows to a CSV file; return the row count.

    Low stock rows come first, in the same order as the printed report. Dead
    stock rows leave days_left empty, because they have no run-out date.
    """
    rows = [
        (item, "low", f"{item.days_of_stock:.1f}")
        for item in find_low_stock(items, low_days)
    ] + [(item, "dead", "") for item in find_dead_stock(items)]

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([*REQUIRED_COLUMNS, "status", "days_left", "reorder"])
        for item, status, days_left in rows:
            writer.writerow(
                [
                    item.sku,
                    item.name,
                    item.on_hand,
                    item.sold_last_30_days,
                    status,
                    days_left,
                    item.reorder_quantity(cover_days),
                ]
            )
    return len(rows)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # The file is optional to argparse so that leaving it out prints the
    # getting-started message below instead of a one-line usage error.
    parser.add_argument("csv_file", type=Path, nargs="?", help="CSV export to read")
    parser.add_argument(
        "--low-days",
        type=float,
        default=DEFAULT_LOW_DAYS,
        help=f"flag items with fewer days of stock than this (default {DEFAULT_LOW_DAYS})",
    )
    parser.add_argument(
        "--cover-days",
        type=float,
        default=DEFAULT_COVER_DAYS,
        help=f"days of stock a reorder should bring an item up to (default {DEFAULT_COVER_DAYS})",
    )
    parser.add_argument(
        "--csv",
        dest="csv_out",
        type=Path,
        metavar="FILE",
        help="also save the low and dead stock rows to this CSV file",
    )
    parser.add_argument(
        "--url",
        metavar="ADDRESS",
        help="read items as JSON from this web address instead of a CSV file; "
        f"set {API_TOKEN_ENV} in the environment if the API needs a token",
    )
    args = parser.parse_args(argv)

    if args.csv_file is None and args.url is None:
        print(GETTING_STARTED, file=sys.stderr)
        return 2
    if args.csv_file is not None and args.url is not None:
        print("error: give a CSV file or --url, not both", file=sys.stderr)
        return 2

    if (
        args.csv_out is not None
        and args.csv_file is not None
        and args.csv_out.resolve() == args.csv_file.resolve()
    ):
        print("error: --csv would overwrite the input file", file=sys.stderr)
        return 1

    try:
        if args.url is not None:
            items = fetch_items(args.url, token=os.environ.get(API_TOKEN_ENV))
        else:
            items = load_items(args.csv_file)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(format_report(items, args.low_days, args.cover_days))

    if args.csv_out is not None:
        try:
            row_count = write_csv_report(
                items, args.low_days, args.cover_days, args.csv_out
            )
        except OSError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(f"\nWrote {row_count} rows to {args.csv_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
