"""Report low stock and dead stock from a CSV export of stock and sales.

Usage:
    python inventory_report.py sample_inventory.csv
    python inventory_report.py sample_inventory.csv --low-days 21 --cover-days 45
    python inventory_report.py sample_inventory.csv --csv report.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SALES_WINDOW_DAYS = 30
DEFAULT_LOW_DAYS = 14
DEFAULT_COVER_DAYS = 30
REQUIRED_COLUMNS = ("sku", "name", "on_hand", "sold_last_30_days")

GETTING_STARTED = f"""\
inventory_report: report low stock and dead stock from a CSV file.

No CSV file was given. To see it work, run it on the sample data:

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
                items.append(
                    Item(
                        sku=row["sku"].strip(),
                        name=row["name"].strip(),
                        on_hand=int(row["on_hand"]),
                        sold_last_30_days=int(row["sold_last_30_days"]),
                    )
                )
            except (TypeError, ValueError) as error:
                raise ValueError(f"{path} row {row_number}: {error}") from error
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
    args = parser.parse_args(argv)

    if args.csv_file is None:
        print(GETTING_STARTED, file=sys.stderr)
        return 2

    if args.csv_out is not None and args.csv_out.resolve() == args.csv_file.resolve():
        print("error: --csv would overwrite the input file", file=sys.stderr)
        return 1

    try:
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
