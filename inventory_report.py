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
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Optional

SALES_WINDOW_DAYS = 30
DEFAULT_LOW_DAYS = 14
DEFAULT_COVER_DAYS = 30
REQUIRED_COLUMNS = ("sku", "name", "on_hand", "sold_last_30_days")
# A source may leave these out, or leave them blank for some items.
OPTIONAL_COLUMNS = ("lead_time_days", "unit_cost", "supplier")
INPUT_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

# Why a low stock item is on the list, most urgent first. The keys go in the
# --csv file; the values are what the printed report shows.
OUT_OF_STOCK = "out_of_stock"
WILL_RUN_OUT = "will_run_out"
LOW = "low"
DEAD = "dead"
STATUS_LABELS = {
    OUT_OF_STOCK: "Out of stock",
    WILL_RUN_OUT: "Will run out",
    LOW: "Low",
}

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
It can also have these:            {", ".join(OPTIONAL_COLUMNS)}
Make a bigger practice file:  python3 generate_sample.py practice.csv
See every option:             python3 inventory_report.py --help"""


@dataclass(frozen=True)
class Item:
    sku: str
    name: str
    on_hand: int
    sold_last_30_days: int
    # Optional details. None means the source did not say.
    lead_time_days: Optional[int] = None
    unit_cost: Optional[Decimal] = None
    supplier: Optional[str] = None

    @property
    def daily_sales(self) -> Fraction:
        """Average units sold a day.

        A Fraction, not a float, so that comparing days of stock against a
        limit is exact. With floats, an item sitting precisely on the limit
        can land on either side of it.
        """
        return Fraction(self.sold_last_30_days, SALES_WINDOW_DAYS)

    @property
    def days_of_stock(self) -> Optional[Fraction]:
        """Days until this item runs out at its recent sales rate.

        None means the item has not sold recently, so it has no run-out date.
        """
        if self.sold_last_30_days == 0:
            return None
        return self.on_hand / self.daily_sales

    @property
    def lead_time(self) -> int:
        """Days a new order takes to arrive; 0 when the source did not say."""
        return self.lead_time_days or 0

    @property
    def days_to_spare(self) -> Optional[Fraction]:
        """Days of stock that will be left on the day an order placed today
        arrives. Negative means the item runs out before then.

        None means the item has not sold recently.
        """
        if self.days_of_stock is None:
            return None
        return self.days_of_stock - self.lead_time

    @property
    def stock_value(self) -> Optional[Decimal]:
        """What the units on hand cost; None when the unit cost is unknown."""
        if self.unit_cost is None:
            return None
        return self.on_hand * self.unit_cost

    def reorder_quantity(self, cover_days: float) -> int:
        """Units to order so that stock covers cover_days on the day the
        order arrives, at the recent sales rate.

        Stock keeps selling while the order is on its way, so the order has
        to replace that too. An item cannot sell units it does not have, so
        once it runs out, nothing more is sold until the order arrives.

        Rounded up to a whole unit, and never negative.
        """
        sold_before_arrival = min(
            self.daily_sales * self.lead_time, max(self.on_hand, 0)
        )
        stock_on_arrival = self.on_hand - sold_before_arrival
        needed = self.daily_sales * Fraction(cover_days) - stock_on_arrival
        return max(0, math.ceil(needed))

    def reorder_cost(self, cover_days: float) -> Optional[Decimal]:
        """What the reorder costs; None when the unit cost is unknown."""
        if self.unit_cost is None:
            return None
        return self.reorder_quantity(cover_days) * self.unit_cost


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


def parse_money(value: object, field: str) -> Decimal:
    """An amount of money from a CSV cell ("4.50") or a JSON value (4.5).

    Returned as a Decimal so that totals add up to the cent. Rejects
    true/false, text such as "$4.50", negative amounts, and infinity.
    """
    problem = ValueError(f"{field} must be a number, not {value!r}")
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise problem
    try:
        # str() first, so that the float 4.35 becomes 4.35 and not
        # 4.3499999999999996447286321199499070644378662109375.
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise problem from None
    if not amount.is_finite():
        raise problem
    if amount < 0:
        raise ValueError(f"{field} must not be negative, got {value!r}")
    return amount


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def item_from_record(record: Mapping[str, object]) -> Item:
    """Build an item from one CSV row or one JSON object.

    The optional fields may be missing, null or blank.
    """
    missing = [field for field in REQUIRED_COLUMNS if record.get(field) is None]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")

    lead_time_days = None
    if not _is_blank(record.get("lead_time_days")):
        lead_time_days = parse_whole_number(record["lead_time_days"], "lead_time_days")
        if lead_time_days < 0:
            raise ValueError(
                f"lead_time_days must not be negative, got {lead_time_days}"
            )

    unit_cost = None
    if not _is_blank(record.get("unit_cost")):
        unit_cost = parse_money(record["unit_cost"], "unit_cost")

    supplier = None
    if not _is_blank(record.get("supplier")):
        supplier = str(record["supplier"]).strip()

    return Item(
        sku=str(record["sku"]).strip(),
        name=str(record["name"]).strip(),
        on_hand=parse_whole_number(record["on_hand"], "on_hand"),
        sold_last_30_days=parse_whole_number(
            record["sold_last_30_days"], "sold_last_30_days"
        ),
        lead_time_days=lead_time_days,
        unit_cost=unit_cost,
        supplier=supplier,
    )


def item_to_record(item: Item) -> dict[str, object]:
    """The opposite of item_from_record: a row for a CSV file or a JSON API.

    The unit cost is written as text ("4.50") so that it stays exact.
    """
    return {
        "sku": item.sku,
        "name": item.name,
        "on_hand": item.on_hand,
        "sold_last_30_days": item.sold_last_30_days,
        "lead_time_days": item.lead_time_days,
        "unit_cost": None if item.unit_cost is None else str(item.unit_cost),
        "supplier": item.supplier,
    }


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
    Each item is an object with the same fields as a CSV row. When a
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
    """Items to reorder now, most urgent first.

    An item is low when it would have under low_days of stock left on the day
    an order placed today arrives. For an item with no lead time that is
    simply under low_days of stock.
    """
    low = [
        item
        for item in items
        if item.days_to_spare is not None and item.days_to_spare < low_days
    ]
    return sorted(low, key=lambda item: item.days_to_spare)


def low_stock_status(item: Item) -> str:
    """Why an item from find_low_stock is on the list."""
    if item.on_hand <= 0:
        return OUT_OF_STOCK
    if item.days_to_spare < 0:
        return WILL_RUN_OUT
    return LOW


def find_dead_stock(items: list[Item]) -> list[Item]:
    """Items with stock on hand but no recent sales.

    Items with a known cost come first, most money tied up first. Items with
    no unit cost follow, most units first.
    """

    def order(item: Item) -> tuple:
        if item.stock_value is None:
            return (1, 0, -item.on_hand)
        return (0, -item.stock_value, 0)

    dead = [item for item in items if item.on_hand > 0 and item.sold_last_30_days == 0]
    return sorted(dead, key=order)


def total_cost(amounts: list[Optional[Decimal]]) -> Optional[tuple[Decimal, int]]:
    """Add up the known amounts: (total, how many were unknown).

    None when every amount is unknown, so there is no total to show.
    """
    known = [amount for amount in amounts if amount is not None]
    if not known:
        return None
    return sum(known, Decimal(0)), len(amounts) - len(known)


def group_by_supplier(items: list[Item]) -> list[tuple[Optional[str], list[Item]]]:
    """Items split by supplier, suppliers in A to Z order, no supplier last.

    Items keep their order within each supplier.
    """
    groups: dict[Optional[str], list[Item]] = {}
    for item in items:
        groups.setdefault(item.supplier, []).append(item)
    return sorted(
        groups.items(), key=lambda group: (group[0] is None, (group[0] or "").casefold())
    )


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


# One column of a report table: its heading, whether it holds numbers (and so
# is right-aligned), and how to get its text for an item.
Column = tuple[str, bool, Callable[[Item], str]]


def format_item_table(items: list[Item], columns: list[Column]) -> str:
    return format_table(
        [heading for heading, _, _ in columns],
        [[text(item) for _, _, text in columns] for item in items],
        right_align=frozenset(
            index for index, (_, is_number, _) in enumerate(columns) if is_number
        ),
    )


def format_money(amount: Optional[Decimal]) -> str:
    """1234.5 -> "1,234.50"; an unknown amount is left empty."""
    return "" if amount is None else f"{amount:,.2f}"


def format_total(label: str, total: tuple[Decimal, int]) -> str:
    amount, unknown = total
    line = f"{label}: {format_money(amount)}"
    if unknown:
        line += f" ({count_of(unknown, 'item')} with no unit cost not included)"
    return line


def count_of(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def format_low_stock(items: list[Item], low_days: float, cover_days: float) -> str:
    low = find_low_stock(items, low_days)
    # Without lead times an order is treated as arriving today, so the
    # simpler wording is still true.
    has_lead_times = any(item.lead_time_days is not None for item in items)
    what = (
        f"will have under {low_days:g} days of stock by the time a new order arrives"
        if has_lead_times
        else f"have under {low_days:g} days of stock"
    )
    if not low:
        return f"No items {what}."

    show_cost = any(item.unit_cost is not None for item in low)
    columns: list[Column] = [
        ("SKU", False, lambda item: item.sku),
        ("Name", False, lambda item: item.name),
        ("On hand", True, lambda item: str(item.on_hand)),
        ("Days left", True, lambda item: f"{float(item.days_of_stock):.1f}"),
    ]
    if has_lead_times:
        columns.append(
            (
                "Lead time",
                True,
                lambda item: "" if item.lead_time_days is None else str(item.lead_time_days),
            )
        )
    columns += [
        ("Status", False, lambda item: STATUS_LABELS[low_stock_status(item)]),
        ("Reorder", True, lambda item: str(item.reorder_quantity(cover_days))),
    ]
    if show_cost:
        columns.append(
            ("Cost", True, lambda item: format_money(item.reorder_cost(cover_days)))
        )

    def cost_of(group: list[Item]) -> Optional[tuple[Decimal, int]]:
        return total_cost([item.reorder_cost(cover_days) for item in group])

    lines = [f"{len(low)} of {len(items)} items {what}:"]
    if any(item.supplier is not None for item in low):
        # One table per supplier: each is the start of a purchase order.
        for supplier, group in group_by_supplier(low):
            heading = f"{supplier or 'No supplier'}: {count_of(len(group), 'item')}"
            group_cost = cost_of(group)
            if group_cost is not None:
                heading += f", reorder cost {format_money(group_cost[0])}"
            lines += ["", heading, "", format_item_table(group, columns)]
    else:
        lines += ["", format_item_table(low, columns)]

    lines.append("")
    overall_cost = cost_of(low)
    if overall_cost is not None:
        lines.append(format_total("Total reorder cost", overall_cost))
    lines.append(
        f"Reorder brings each item up to {cover_days:g} days of stock"
        + (" on the day the order arrives." if has_lead_times else ".")
    )
    if any(low_stock_status(item) == WILL_RUN_OUT for item in low):
        lines.append(
            f"{STATUS_LABELS[WILL_RUN_OUT]}: stock ends before a new order could arrive."
        )
    return "\n".join(lines)


def format_dead_stock(items: list[Item]) -> Optional[str]:
    """The dead stock section, or None when there is no dead stock."""
    dead = find_dead_stock(items)
    if not dead:
        return None

    columns: list[Column] = [
        ("SKU", False, lambda item: item.sku),
        ("Name", False, lambda item: item.name),
    ]
    if any(item.supplier is not None for item in dead):
        columns.append(("Supplier", False, lambda item: item.supplier or ""))
    columns.append(("On hand", True, lambda item: str(item.on_hand)))
    if any(item.unit_cost is not None for item in dead):
        columns.append(("Value", True, lambda item: format_money(item.stock_value)))

    lines = [
        f"{len(dead)} of {len(items)} items have stock "
        f"but no sales in the last {SALES_WINDOW_DAYS} days:",
        "",
        format_item_table(dead, columns),
    ]
    value = total_cost([item.stock_value for item in dead])
    if value is not None:
        lines += ["", format_total("Dead stock value", value)]
    return "\n".join(lines)


def format_report(
    items: list[Item], low_days: float, cover_days: float = DEFAULT_COVER_DAYS
) -> str:
    sections = [format_low_stock(items, low_days, cover_days), format_dead_stock(items)]
    return "\n\n".join(section for section in sections if section is not None)


def write_csv_report(
    items: list[Item], low_days: float, cover_days: float, path: Path
) -> int:
    """Write the low and dead stock rows to a CSV file; return the row count.

    Low stock rows come first, most urgent first and not grouped by supplier,
    then dead stock rows. The columns are the same whatever the input had;
    a value the input did not give is left empty. Dead stock rows leave
    days_left empty, because they have no run-out date.
    """

    def money(amount: Optional[Decimal]) -> str:
        return "" if amount is None else f"{amount:.2f}"

    rows = [
        (item, low_stock_status(item), f"{float(item.days_of_stock):.1f}")
        for item in find_low_stock(items, low_days)
    ] + [(item, DEAD, "") for item in find_dead_stock(items)]

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [*INPUT_COLUMNS, "status", "days_left", "reorder", "reorder_cost", "stock_value"]
        )
        for item, status, days_left in rows:
            record = item_to_record(item)
            writer.writerow(
                [
                    *(record[column] for column in INPUT_COLUMNS),
                    status,
                    days_left,
                    item.reorder_quantity(cover_days),
                    money(item.reorder_cost(cover_days)),
                    money(item.stock_value),
                ]
            )
    return len(rows)


def days_argument(text: str) -> float:
    """A command-line number of days: 0 or more, and not infinity."""
    try:
        days = float(text)
    except ValueError:
        days = math.nan
    if not math.isfinite(days) or days < 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of days, 0 or more")
    return days


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # The file is optional to argparse so that leaving it out prints the
    # getting-started message below instead of a one-line usage error.
    parser.add_argument("csv_file", type=Path, nargs="?", help="CSV export to read")
    parser.add_argument(
        "--low-days",
        type=days_argument,
        default=DEFAULT_LOW_DAYS,
        help="flag items that would have fewer days of stock than this when a "
        f"new order arrives (default {DEFAULT_LOW_DAYS})",
    )
    parser.add_argument(
        "--cover-days",
        type=days_argument,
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
