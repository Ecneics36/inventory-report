"""Write a CSV of made-up inventory to practise on.

Usage:
    python3 generate_sample.py practice.csv
    python3 generate_sample.py practice.csv --count 500 --seed 7

The same count and seed always produce the same file.
"""

from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from decimal import Decimal
from pathlib import Path
from typing import Optional

from inventory_report import (
    DEFAULT_LOW_DAYS,
    INPUT_COLUMNS,
    SALES_WINDOW_DAYS,
    Item,
    item_to_record,
)

DEFAULT_COUNT = 50
DEFAULT_SEED = 0

# How often each kind of item turns up. The weights add up to 100.
KIND_WEIGHTS = {"healthy": 65, "low": 20, "out": 5, "dead": 10}

COLOURS = ["Red", "Blue", "Gold", "Silver", "Green", "Pink", "White", "Black"]
PRODUCTS = [
    ("BAL", "Balloon 12in"),
    ("CND", "Birthday Candles 24ct"),
    ("PLT", "Paper Plates 50ct"),
    ("STR", "Crepe Streamer"),
    ("HAT", "Party Hat"),
    ("NAP", "Napkins 100ct"),
    ("CUP", "Paper Cups 25ct"),
    ("BAN", "Party Banner"),
    ("CON", "Confetti Bag"),
    ("TBL", "Table Cover"),
]
# Each supplier and the days its orders take to arrive.
SUPPLIERS = [
    ("Balloon Barn", 3),
    ("Party Wholesale Co", 7),
    ("Paper Goods Direct", 14),
    ("Celebration Imports", 30),
]


def make_item(rng: random.Random, number: int, kind: str) -> Item:
    """One made-up item of the given kind.

    The kinds are defined against the reporter's default of
    DEFAULT_LOW_DAYS days, so a default run flags "low" and "out" items as
    low stock, lists "dead" items as dead stock, and leaves "healthy" alone.
    """
    prefix, product = rng.choice(PRODUCTS)
    supplier, lead_time = rng.choice(SUPPLIERS)
    details = {
        "sku": f"{prefix}-{number:04d}",
        "name": f"{rng.choice(COLOURS)} {product}",
        "lead_time_days": lead_time,
        # Between 0.25 and 25.00, built from whole cents so it is exact.
        "unit_cost": Decimal(rng.randint(25, 2500)) / 100,
        "supplier": supplier,
    }

    if kind == "dead":
        return Item(on_hand=rng.randint(1, 400), sold_last_30_days=0, **details)

    sold = rng.randint(10, 300)
    daily_sales = sold / SALES_WINDOW_DAYS
    # An item is low when it would have under DEFAULT_LOW_DAYS of stock left
    # on the day a new order arrives, so the kinds are set by that number:
    # days of stock minus the lead time.
    if kind == "out":
        on_hand = 0
    elif kind == "low":
        # Anywhere from running out as the order arrives to just under the
        # limit. Rounding down keeps the item under the limit; at least one
        # unit keeps it distinct from an "out" item.
        days_to_spare = rng.uniform(-lead_time, DEFAULT_LOW_DAYS - 1)
        on_hand = max(1, math.floor(daily_sales * (lead_time + days_to_spare)))
    elif kind == "healthy":
        # Rounding up keeps the item over the limit.
        days_to_spare = rng.uniform(DEFAULT_LOW_DAYS + 1, 120)
        on_hand = math.ceil(daily_sales * (lead_time + days_to_spare))
    else:
        raise ValueError(f"unknown kind of item: {kind}")
    return Item(on_hand=on_hand, sold_last_30_days=sold, **details)


def generate_items(count: int, seed: int = DEFAULT_SEED) -> list[Item]:
    """count made-up items with unique SKUs, the same every time for a seed."""
    rng = random.Random(seed)
    kinds = rng.choices(
        list(KIND_WEIGHTS), weights=list(KIND_WEIGHTS.values()), k=count
    )
    return [make_item(rng, number, kind) for number, kind in enumerate(kinds, start=1)]


def write_items(items: list[Item], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=INPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(item_to_record(item) for item in items)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv_file", type=Path, help="CSV file to write")
    parser.add_argument(
        "--count",
        type=int,
        default=DEFAULT_COUNT,
        help=f"number of items to make up (default {DEFAULT_COUNT})",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"change this to get different items (default {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--force", action="store_true", help="replace the file if it already exists"
    )
    args = parser.parse_args(argv)

    if args.count < 1:
        print("error: --count must be at least 1", file=sys.stderr)
        return 1
    if args.csv_file.exists() and not args.force:
        print(
            f"error: {args.csv_file} already exists; add --force to replace it",
            file=sys.stderr,
        )
        return 1

    try:
        write_items(generate_items(args.count, args.seed), args.csv_file)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(f"Wrote {args.count} items to {args.csv_file}")
    print(f"Now run: python3 inventory_report.py {args.csv_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
