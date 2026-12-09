# inventory-report

Reads a CSV of stock and recent sales and prints the items that are about to
run out, followed by the items that are not selling at all.

## Quick start

You need Python 3.9 or newer. There is nothing to install.

```bash
python3 inventory_report.py sample_inventory.csv
```

That prints:

```
3 of 7 items have under 14 days of stock:

+---------+-----------------------+---------+-----------+---------+
| SKU     | Name                  | On hand | Days left | Reorder |
+---------+-----------------------+---------+-----------+---------+
| STR-030 | Crepe Streamer Gold   |       0 |       0.0 |      20 |
+---------+-----------------------+---------+-----------+---------+
| BAL-001 | Red Balloon 12in      |      40 |       4.0 |     260 |
+---------+-----------------------+---------+-----------+---------+
| CND-010 | Birthday Candles 24ct |      12 |       8.0 |      33 |
+---------+-----------------------+---------+-----------+---------+

Reorder brings each item up to 30 days of stock.

1 of 7 items have stock but no sales in the last 30 days:

+---------+--------------------+---------+
| SKU     | Name               | On hand |
+---------+--------------------+---------+
| HAT-040 | Party Hat Assorted |      75 |
+---------+--------------------+---------+
```

## Try it on more data

`sample_inventory.csv` has seven items. To see a longer report, make up a
bigger file and run the report on it:

```bash
python3 generate_sample.py practice.csv --count 500
python3 inventory_report.py practice.csv
```

The made-up items are a mix: about 65% healthy, 20% running low, 5% out of
stock and 10% dead stock. The same `--count` and `--seed` always produce the
same file, so pass a different `--seed` to get different items. An existing
file is only replaced if you add `--force`.

## Use your own data

Your CSV needs a header row with these four columns. Extra columns are ignored.

| Column | Meaning |
|---|---|
| `sku` | Your code for the item |
| `name` | The item's name |
| `on_hand` | Whole units in stock now |
| `sold_last_30_days` | Whole units sold in the last 30 days |

```
sku,name,on_hand,sold_last_30_days
BAL-001,Red Balloon 12in,40,300
```

## Options

```bash
python3 inventory_report.py sample_inventory.csv --low-days 21
python3 inventory_report.py sample_inventory.csv --cover-days 45
python3 inventory_report.py sample_inventory.csv --csv report.csv
```

| Option | What it does | Default |
|---|---|---|
| `--low-days N` | Flags items with fewer than N days of stock | 14 |
| `--cover-days N` | Days of stock a reorder should bring an item up to | 30 |
| `--csv FILE` | Also saves the flagged rows to a CSV file | off |

## How the numbers are worked out

- **Days left** is `on_hand` divided by average daily sales over the last 30
  days. Items with no recent sales are never flagged as low, because they have
  no run-out date.
- **Reorder** is the number of units that brings an item up to `--cover-days`
  of stock at the same sales rate, rounded up to a whole unit. It ignores
  supplier lead time, stock already on order and case-pack sizes.
- **Dead stock** is any item with units on hand and no sales in the last 30
  days, listed with the most units first. The section is left out when there
  is none.
- **The `--csv` file** has one row per flagged item, with a `status` of `low`
  or `dead`. Dead rows leave `days_left` empty. The file is replaced if it
  exists, and the report is still printed.

## Running the tests

The tests need `pytest`, which is the only thing to install:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

## Files

| File | What it is |
|---|---|
| `inventory_report.py` | The report tool |
| `generate_sample.py` | Makes up practice data |
| `sample_inventory.csv` | Seven items to try first |
| `test_*.py` | Tests for both scripts |

## Ideas for next steps

- Read the data from an API instead of a file.
