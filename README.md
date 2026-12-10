# inventory-report

[![tests](https://github.com/Ecneics36/inventory-report/actions/workflows/tests.yml/badge.svg)](https://github.com/Ecneics36/inventory-report/actions/workflows/tests.yml)

Reads stock and recent sales from a CSV file or a web API and prints what to
reorder now, how much and from whom, followed by the items that are not
selling at all.

## Quick start

You need Python 3.9 or newer. There is nothing to install.

```bash
python3 inventory_report.py sample_inventory.csv
```

That prints:

```
4 of 7 items will have under 14 days of stock by the time a new order arrives:

Balloon Barn: 1 item, reorder cost 34.80

+---------+------------------+---------+-----------+-----------+--------+---------+-------+
| SKU     | Name             | On hand | Days left | Lead time | Status | Reorder |  Cost |
+---------+------------------+---------+-----------+-----------+--------+---------+-------+
| BAL-001 | Red Balloon 12in |      40 |       4.0 |         3 | Low    |     290 | 34.80 |
+---------+------------------+---------+-----------+-----------+--------+---------+-------+

Paper Goods Direct: 1 item, reorder cost 243.60

+---------+---------------------+---------+-----------+-----------+--------+---------+--------+
| SKU     | Name                | On hand | Days left | Lead time | Status | Reorder |   Cost |
+---------+---------------------+---------+-----------+-----------+--------+---------+--------+
| NAP-050 | Napkins White 100ct |      60 |      15.0 |        14 | Low    |     116 | 243.60 |
+---------+---------------------+---------+-----------+-----------+--------+---------+--------+

Party Wholesale Co: 2 items, reorder cost 102.25

+---------+-----------------------+---------+-----------+-----------+--------------+---------+-------+
| SKU     | Name                  | On hand | Days left | Lead time | Status       | Reorder |  Cost |
+---------+-----------------------+---------+-----------+-----------+--------------+---------+-------+
| STR-030 | Crepe Streamer Gold   |       0 |       0.0 |         7 | Out of stock |      20 | 19.00 |
+---------+-----------------------+---------+-----------+-----------+--------------+---------+-------+
| CND-010 | Birthday Candles 24ct |       6 |       4.0 |         7 | Will run out |      45 | 83.25 |
+---------+-----------------------+---------+-----------+-----------+--------------+---------+-------+

Total reorder cost: 380.65
Reorder brings each item up to 30 days of stock on the day the order arrives.
Will run out: stock ends before a new order could arrive.

1 of 7 items have stock but no sales in the last 30 days:

+---------+--------------------+--------------------+---------+-------+
| SKU     | Name               | Supplier           | On hand | Value |
+---------+--------------------+--------------------+---------+-------+
| HAT-040 | Party Hat Assorted | Party Wholesale Co |      75 | 45.00 |
+---------+--------------------+--------------------+---------+-------+

Dead stock value: 45.00
```

## Try it on more data

`sample_inventory.csv` has seven items. To see a longer report, make up a
bigger file and run the report on it:

```bash
python3 generate_sample.py practice.csv --count 500
python3 inventory_report.py practice.csv
```

The made-up items are a mix: about 65% healthy, 20% running low, 5% out of
stock and 10% dead stock. They come from four made-up suppliers with lead
times from 3 to 30 days, and each has a unit cost. The same `--count` and `--seed` always produce the
same file, so pass a different `--seed` to get different items. An existing
file is only replaced if you add `--force`.

## Use your own data

Your CSV needs a header row with these four columns:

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

It can also have any of these three. Each one adds something to the report,
and a cell can be left empty for an item you don't have the detail for:

| Column | Meaning | What it adds |
|---|---|---|
| `lead_time_days` | Whole days a new order takes to arrive | Items are flagged early enough to reorder in time, and the reorder covers what sells while you wait |
| `unit_cost` | What one unit costs you, as a plain number such as `4.50` | The cost of each reorder, and the money tied up in dead stock |
| `supplier` | Who you buy the item from | One reorder table per supplier |

```
sku,name,on_hand,sold_last_30_days,lead_time_days,unit_cost,supplier
BAL-001,Red Balloon 12in,40,300,3,0.12,Balloon Barn
```

Any other columns are ignored.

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
Each item has the same fields as a CSV row, and the same three are optional:

```json
[
  {"sku": "BAL-001", "name": "Red Balloon 12in", "on_hand": 40, "sold_last_30_days": 300,
   "lead_time_days": 3, "unit_cost": "0.12", "supplier": "Balloon Barn"}
]
```

`unit_cost` can be a number or text; text such as `"0.12"` is exact.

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
| `--low-days N` | Flags items that would have fewer than N days of stock when a new order arrives | 14 |
| `--cover-days N` | Days of stock a reorder should bring an item up to | 30 |
| `--csv FILE` | Also saves the flagged rows to a CSV file | off |
| `--url ADDRESS` | Reads items from a web API instead of a CSV file | off |

## How the numbers are worked out

- **Days left** is `on_hand` divided by average daily sales over the last 30
  days. Items with no recent sales are never flagged as low, because they have
  no run-out date.
- **An item is flagged** when it would have fewer than `--low-days` of stock
  left on the day an order placed today arrives: days left, minus the lead
  time, is under the limit. An item with no lead time is treated as if an
  order arrived today, so it is flagged on days left alone. In the sample,
  the napkins have 15 days of stock, which clears a 14-day limit, but their
  supplier takes 14 days, so they are flagged.
- **Status** says why an item is on the list, and the list is ordered by it,
  most urgent first:

  | Status | Meaning |
  |---|---|
  | Out of stock | Nothing on hand |
  | Will run out | Stock ends before a new order could arrive |
  | Low | A new order would arrive in time, with less than the limit to spare |

- **Reorder** is the number of units that gives the item `--cover-days` of
  stock on the day the order arrives, rounded up to a whole unit. It replaces
  what sells while the order is on its way. If the item runs out first, sales
  stop until the order arrives, and those lost sales are not added to the
  order. It ignores stock already on order and case-pack sizes.
- **Cost** is the reorder quantity times `unit_cost`. Totals leave out items
  with no unit cost and say how many.
- **Suppliers** are listed A to Z, with items that have no supplier last.
- **Dead stock** is any item with units on hand and no sales in the last 30
  days. With unit costs, the item with the most money tied up comes first;
  items with no unit cost follow, most units first. The section is left out
  when there is none.
- **The `--csv` file** has one row per flagged item: the low stock rows, most
  urgent first, then the dead stock rows. It always has the same columns: the
  seven input columns, then `status` (`out_of_stock`, `will_run_out`, `low`
  or `dead`), `days_left`, `reorder`, `reorder_cost` and `stock_value`. A
  value the input didn't give is left empty, and dead rows leave `days_left`
  empty. The file is replaced if it exists, and the report is still printed.

## Design decisions

- **Standard library only.** The tool runs on a stock Python 3.9 with nothing
  to install, so trying it is one command. `pytest` is needed only for the
  tests.
- **Exact arithmetic at the limits.** Sales rates and days of stock are
  `Fraction`s, not floats. An item with exactly 14 days to spare is not
  flagged at a 14-day limit, and no rounding error can tip it either way.
- **Decimal money.** Unit costs are parsed straight into `Decimal`, so totals
  add up to the cent. Values such as `$4.50`, `NaN` or a negative cost are
  rejected with the row they came from.
- **One path for both inputs.** CSV rows and JSON records go through the same
  validation, so a file and an API holding the same items give the same
  report.
- **A careful API client.** The token comes from the environment, never a
  command-line option, where it would show in shell history and process
  lists. It is not sent over plain http except to localhost. Redirects are
  refused, and a next-page link must stay on the site the first address
  named. Paging stops at a loop or after 1,000 pages, responses are capped in
  size and every request times out.
- **Tests that check the edges.** The flagging and reorder rules are tested
  over a grid of stock, sales and lead-time values against a whole-number
  check that shares no arithmetic with the code. The API tests run against
  real HTTP servers on localhost, not mocks.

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
| `.github/workflows/tests.yml` | Runs the tests on GitHub for every push |

## Ideas for next steps

- Support APIs paged by page number or offset, with no next link.
- Let `--url` map an API's own field names onto the four the tool needs.

## License

[MIT](LICENSE)
