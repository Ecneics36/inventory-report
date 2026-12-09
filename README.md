# inventory-report

Reads stock and recent sales from a CSV file or a web API and prints the items that are about to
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

## Read from an API

Instead of a CSV file, the tool can read items from a web address that returns
JSON. To try it without a real API, start the demo server, which serves
`sample_inventory.csv` from your own computer:

```bash
python3 serve_sample.py
```

Then, in a second terminal:

```bash
python3 inventory_report.py --url http://127.0.0.1:8000/items
```

The address must return a list of items, or an object with an `items` list.
Each item has the same four fields as a CSV row:

```json
[
  {"sku": "BAL-001", "name": "Red Balloon 12in", "on_hand": 40, "sold_last_30_days": 300}
]
```

If the API needs a token, put it in the `INVENTORY_API_TOKEN` environment
variable and it is sent as an `Authorization: Bearer` header. The token is
only sent over `https`, or to an address on your own computer.

The tool does not follow redirects, and it gives up on a response after 10
seconds.

### APIs that return items a page at a time

If a response says where the next page is, the tool fetches that too, and
keeps going until a response names no next page. It understands two common
ways of saying it:

- a `next` field beside the `items` list, holding the next page's address
  (`null` or missing on the last page):

  ```json
  {"items": [{"sku": "BAL-001", "name": "Red Balloon 12in", "on_hand": 40, "sold_last_30_days": 300}],
   "next": "/items?page=2"}
  ```

- a `Link` response header with `rel="next"`, as GitHub's API uses.

To try it, serve a bigger file a page at a time, then run the same report
command as before:

```bash
python3 generate_sample.py practice.csv --count 500
python3 serve_sample.py practice.csv --page-size 50
```

The next page must be on the same site as the address you gave. Because a
token is sent with every page, a link to anywhere else is an error. The tool
also stops with an error if the pages loop, or after 1,000 pages.

APIs that are paged by a page number or an offset, with no next link in the
response, are not supported.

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
| `--url ADDRESS` | Reads items from a web API instead of a CSV file | off |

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
| `serve_sample.py` | Demo API server to try `--url` against |
| `sample_inventory.csv` | Seven items to try first |
| `test_*.py` | Tests for all three scripts |

## Ideas for next steps

- Support APIs paged by page number or offset, with no next link.
- Let `--url` map an API's own field names onto the four the tool needs.
