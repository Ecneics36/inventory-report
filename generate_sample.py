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
from pathlib import Path
from typing import Optional

from inventory_report import (
    DEFAULT_LOW_DAYS,
    REQUIRED_COLUMNS,
    SALES_WINDOW_DAYS,
    Item,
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


def make_item(rng: random.Random, number: int, kind: str) -> Item:
    """One made-up item of the given kind.

    The kinds are defined against the reporter's default of
    DEFAULT_LOW_DAYS days, so a default run flags "low" and "out" items as
    low stock, lists "dead" items as dead stock, and leaves "healthy" alone.
    """
    prefix, product = rng.choice(PRODUCTS)
    sku = f"{prefix}-{number:04d}"
    name = f"{rng.choice(COLOURS)} {product}"

    if kind == "dead":
        return Item(sku, name, on_hand=rng.randint(1, 400), sold_last_30_days=0)

    sold = rng.randint(10, 300)
    daily_sales = sold / SALES_WINDOW_DAYS
    if kind == "out":
        on_hand = 0
    elif kind == "low":
        # Rounding down keeps the item under the limit; at least one unit
        # keeps it distinct from an "out" item.
        days = rng.uniform(1, DEFAULT_LOW_DAYS - 1)
        on_hand = max(1, math.floor(daily_sales * days))
    elif kind == "healthy":
        # Rounding up keeps the item over the limit.
        days = rng.uniform(DEFAULT_LOW_DAYS + 1, 120)
        on_hand = math.ceil(daily_sales * days)
    else:
        raise ValueError(f"unknown kind of item: {kind}")
    return Item(sku, name, on_hand=on_hand, sold_last_30_days=sold)


def generate_items(count: int, seed: int = DEFAULT_SEED) -> list[Item]:
    """count made-up items with unique SKUs, the same every time for a seed."""
    rng = random.Random(seed)
    kinds = rng.choices(
        list(KIND_WEIGHTS), weights=list(KIND_WEIGHTS.values()), k=count
    )
    return [make_item(rng, number, kind) for number, kind in enumerate(kinds, start=1)]


def write_items(items: list[Item], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(REQUIRED_COLUMNS)
        for item in items:
            writer.writerow([item.sku, item.name, item.on_hand, item.sold_last_30_days])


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
