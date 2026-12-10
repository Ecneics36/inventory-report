"""Tests for lead time, unit cost and supplier.

The rules here have edges: an item sitting exactly on the limit, or running
out on the very day an order arrives. Those are checked by walking every
combination in a grid and comparing against whole-number arithmetic, which
cannot round.
"""

import json
from decimal import Decimal

import pytest

from generate_sample import SUPPLIERS, generate_items
from inventory_report import (
    DEFAULT_LOW_DAYS,
    LOW,
    OUT_OF_STOCK,
    SALES_WINDOW_DAYS,
    WILL_RUN_OUT,
    Item,
    find_dead_stock,
    find_low_stock,
    format_report,
    group_by_supplier,
    item_from_record,
    item_to_record,
    items_from_json,
    load_items,
    low_stock_status,
    main,
    parse_money,
    total_cost,
    write_csv_report,
)

LEAD_TIMES = [None, 0, 1, 3, 7, 14, 21, 30]
SOLD = range(1, 61)
ON_HAND = range(0, 121)


def make_item(sku="A", on_hand=0, sold=0, lead_time=None, cost=None, supplier=None):
    return Item(
        sku=sku,
        name=f"Item {sku}",
        on_hand=on_hand,
        sold_last_30_days=sold,
        lead_time_days=lead_time,
        unit_cost=None if cost is None else Decimal(cost),
        supplier=supplier,
    )


# --- Which items are flagged ---------------------------------------------


@pytest.mark.parametrize("lead_time", LEAD_TIMES)
def test_low_stock_limit_is_exact_for_every_item_in_the_grid(lead_time):
    # Flagged when days of stock < limit + lead time. Multiplying both sides
    # by the daily sales rate gives a whole-number test with no division:
    #   on_hand * 30 < (limit + lead time) * sold
    limit = DEFAULT_LOW_DAYS
    for sold in SOLD:
        for on_hand in ON_HAND:
            item = make_item(on_hand=on_hand, sold=sold, lead_time=lead_time)
            expected = on_hand * SALES_WINDOW_DAYS < (limit + (lead_time or 0)) * sold
            assert (item in find_low_stock([item], limit)) == expected, item


def test_item_exactly_on_the_limit_is_not_flagged_but_one_unit_less_is():
    # 1 sold a day with a 7 day lead time: 21 units is exactly 14 days to
    # spare when the order arrives.
    on_limit = make_item("ON", on_hand=21, sold=30, lead_time=7)
    under = make_item("UNDER", on_hand=20, sold=30, lead_time=7)
    assert find_low_stock([on_limit, under], 14) == [under]


def test_limit_that_floats_get_wrong_is_still_exact():
    # 1 unit selling 2 a month lasts exactly 15 days; with a 1 day lead time
    # that is exactly 14 to spare, so not flagged. In floats, 1 / (2 / 30)
    # is 15.000000000000002 or 14.999999999999998 depending on the order of
    # operations.
    item = make_item(on_hand=1, sold=2, lead_time=1)
    assert item.days_to_spare == 14
    assert find_low_stock([item], 14) == []


def test_lead_time_flags_an_item_that_days_of_stock_alone_would_not():
    # 15 days of stock clears a 14 day limit, but not if the order takes 14 days.
    quick = make_item("QUICK", on_hand=60, sold=120, lead_time=None)
    slow = make_item("SLOW", on_hand=60, sold=120, lead_time=14)
    assert find_low_stock([quick, slow], 14) == [slow]


def test_low_stock_is_ordered_by_days_to_spare_not_days_of_stock():
    more_stock_but_slower = make_item("SLOW", on_hand=10, sold=30, lead_time=21)
    less_stock_but_faster = make_item("FAST", on_hand=5, sold=30, lead_time=0)
    assert find_low_stock([less_stock_but_faster, more_stock_but_slower], 14) == [
        more_stock_but_slower,  # 10 - 21 = -11 days to spare
        less_stock_but_faster,  # 5 - 0 = 5 days to spare
    ]


def test_no_lead_time_and_zero_lead_time_behave_the_same():
    for sold in SOLD:
        for on_hand in ON_HAND:
            unknown = make_item(on_hand=on_hand, sold=sold, lead_time=None)
            zero = make_item(on_hand=on_hand, sold=sold, lead_time=0)
            assert unknown.days_to_spare == zero.days_to_spare
            assert unknown.reorder_quantity(30) == zero.reorder_quantity(30)


# --- Why an item is flagged ----------------------------------------------


@pytest.mark.parametrize("lead_time", LEAD_TIMES)
def test_status_is_exact_for_every_item_in_the_grid(lead_time):
    for sold in SOLD:
        for on_hand in ON_HAND:
            item = make_item(on_hand=on_hand, sold=sold, lead_time=lead_time)
            if on_hand == 0:
                expected = OUT_OF_STOCK
            elif on_hand * SALES_WINDOW_DAYS < (lead_time or 0) * sold:
                expected = WILL_RUN_OUT
            else:
                expected = LOW
            assert low_stock_status(item) == expected, item


def test_running_out_on_the_day_the_order_arrives_is_not_will_run_out():
    # 7 units at 1 a day last exactly the 7 day lead time.
    assert low_stock_status(make_item(on_hand=7, sold=30, lead_time=7)) == LOW
    assert low_stock_status(make_item(on_hand=6, sold=30, lead_time=7)) == WILL_RUN_OUT


def test_negative_stock_counts_as_out_of_stock():
    assert low_stock_status(make_item(on_hand=-4, sold=30)) == OUT_OF_STOCK


# --- How much to reorder -------------------------------------------------


def whole_number_reorder(on_hand, sold, lead_time, cover_days):
    """The reorder quantity worked out in thirtieths of a unit, so that
    nothing is ever divided until the final rounding up."""
    sold_before_arrival = min(sold * lead_time, on_hand * SALES_WINDOW_DAYS)
    stock_on_arrival = on_hand * SALES_WINDOW_DAYS - sold_before_arrival
    needed = sold * cover_days - stock_on_arrival
    return max(0, -(-needed // SALES_WINDOW_DAYS))


@pytest.mark.parametrize("lead_time", LEAD_TIMES)
@pytest.mark.parametrize("cover_days", [0, 1, 7, 30, 45])
def test_reorder_quantity_is_exact_for_every_item_in_the_grid(lead_time, cover_days):
    for sold in SOLD:
        for on_hand in ON_HAND:
            item = make_item(on_hand=on_hand, sold=sold, lead_time=lead_time)
            expected = whole_number_reorder(on_hand, sold, lead_time or 0, cover_days)
            assert item.reorder_quantity(cover_days) == expected, item


def test_reorder_replaces_what_sells_while_the_order_is_on_its_way():
    # 10 a day, 3 day lead time: 30 of the 40 on hand sell before the order
    # arrives, leaving 10. Reaching 30 days of cover (300) takes 290.
    assert make_item(on_hand=40, sold=300, lead_time=3).reorder_quantity(30) == 290
    # With no lead time all 40 still count: 300 - 40.
    assert make_item(on_hand=40, sold=300).reorder_quantity(30) == 260


def test_reorder_does_not_count_sales_that_cannot_happen_once_stock_is_gone():
    # 1.5 a day, 7 day lead time: the 6 on hand are gone in 4 days. Nothing
    # sells for the last 3, so the order only has to supply the 30 days of
    # cover (45), not 30 days plus the 4.5 units that were never sold.
    assert make_item(on_hand=6, sold=45, lead_time=7).reorder_quantity(30) == 45


def test_reorder_is_the_same_at_and_past_the_point_of_running_out():
    # Once the lead time is long enough to empty the shelf, a longer one
    # changes nothing.
    quantities = {
        make_item(on_hand=7, sold=30, lead_time=lead_time).reorder_quantity(30)
        for lead_time in (7, 8, 30, 365)
    }
    assert quantities == {30}


def test_reorder_covers_negative_stock():
    # 4 units are already owed to customers, on top of 30 days of cover.
    assert make_item(on_hand=-4, sold=30, lead_time=7).reorder_quantity(30) == 34


def test_fractional_cover_days_are_exact():
    # 1 a day for 0.1 days is a tenth of a unit, which rounds up to 1.
    assert make_item(on_hand=0, sold=30).reorder_quantity(0.1) == 1


# --- Cost ----------------------------------------------------------------


def test_reorder_cost_is_quantity_times_unit_cost():
    item = make_item(on_hand=40, sold=300, lead_time=3, cost="0.12")
    assert item.reorder_cost(30) == Decimal("34.80")


def test_costs_are_unknown_without_a_unit_cost():
    item = make_item(on_hand=40, sold=300)
    assert item.reorder_cost(30) is None
    assert item.stock_value is None


def test_money_adds_up_to_the_cent():
    # Three items at 0.10 each total 0.30 exactly; in floats that is
    # 0.30000000000000004.
    items = [make_item(str(n), on_hand=1, cost="0.10") for n in range(3)]
    assert total_cost([item.stock_value for item in items]) == (Decimal("0.30"), 0)


def test_total_counts_the_amounts_it_could_not_include():
    assert total_cost([Decimal("1.50"), None, Decimal("2"), None]) == (Decimal("3.50"), 2)


def test_total_of_nothing_known_is_no_total():
    assert total_cost([None, None]) is None
    assert total_cost([]) is None


def test_free_items_still_give_a_total():
    assert total_cost([Decimal(0)]) == (Decimal(0), 0)


@pytest.mark.parametrize(
    "value, expected",
    [("4.50", "4.50"), (" 4.5 ", "4.5"), (4.35, "4.35"), (4, "4"), ("0", "0"), (0.1, "0.1")],
)
def test_money_is_read_exactly(value, expected):
    assert parse_money(value, "unit_cost") == Decimal(expected)
    assert str(parse_money(value, "unit_cost")) == expected


@pytest.mark.parametrize(
    "value", ["$4.50", "4,50", "four", "", True, None, [4], "NaN", "Infinity", float("inf"), float("nan")]
)
def test_things_that_are_not_money_are_rejected(value):
    with pytest.raises(ValueError, match="unit_cost must be a number"):
        parse_money(value, "unit_cost")


@pytest.mark.parametrize("value", ["-0.01", -1, -0.5])
def test_negative_money_is_rejected(value):
    with pytest.raises(ValueError, match="unit_cost must not be negative"):
        parse_money(value, "unit_cost")


# --- Dead stock ----------------------------------------------------------


def test_dead_stock_puts_the_most_money_first():
    many_cheap = make_item("CHEAP", on_hand=500, cost="0.10")  # 50.00
    few_dear = make_item("DEAR", on_hand=3, cost="40")  # 120.00
    assert find_dead_stock([many_cheap, few_dear]) == [few_dear, many_cheap]


def test_dead_stock_with_no_cost_follows_by_units():
    costed = make_item("COSTED", on_hand=1, cost="0.01")
    big = make_item("BIG", on_hand=900)
    small = make_item("SMALL", on_hand=2)
    assert find_dead_stock([small, big, costed]) == [costed, big, small]


# --- Suppliers -----------------------------------------------------------


def test_suppliers_are_in_a_to_z_order_whatever_their_capitals():
    items = [make_item(name, supplier=name) for name in ["zebra", "Apple", "mango"]]
    assert [supplier for supplier, _ in group_by_supplier(items)] == ["Apple", "mango", "zebra"]


def test_items_with_no_supplier_form_the_last_group():
    named = make_item("NAMED", supplier="Zed Ltd")
    unnamed = make_item("UNNAMED")
    assert group_by_supplier([unnamed, named]) == [("Zed Ltd", [named]), (None, [unnamed])]


def test_items_keep_their_urgency_order_within_a_supplier():
    urgent = make_item("URGENT", on_hand=1, sold=30, supplier="Acme")
    other = make_item("OTHER", on_hand=2, sold=30, supplier="Beta")
    later = make_item("LATER", on_hand=5, sold=30, supplier="Acme")
    low = find_low_stock([later, other, urgent], 14)
    assert group_by_supplier(low) == [("Acme", [urgent, later]), ("Beta", [other])]


# --- Reading the optional columns ----------------------------------------

BASE = {"sku": "A-1", "name": "Widget", "on_hand": 3, "sold_last_30_days": 30}


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_blank_optional_fields_are_unknown(blank):
    item = item_from_record({**BASE, "lead_time_days": blank, "unit_cost": blank, "supplier": blank})
    assert (item.lead_time_days, item.unit_cost, item.supplier) == (None, None, None)


def test_missing_optional_fields_are_unknown():
    item = item_from_record(BASE)
    assert (item.lead_time_days, item.unit_cost, item.supplier) == (None, None, None)


def test_optional_fields_are_read_from_text_or_numbers():
    from_csv = item_from_record({**BASE, "lead_time_days": "7", "unit_cost": "1.85", "supplier": " Acme "})
    from_json = item_from_record({**BASE, "lead_time_days": 7, "unit_cost": 1.85, "supplier": "Acme"})
    assert from_csv == from_json
    assert (from_csv.lead_time_days, from_csv.unit_cost, from_csv.supplier) == (7, Decimal("1.85"), "Acme")


def test_zero_lead_time_and_zero_cost_are_known_values_not_blanks():
    item = item_from_record({**BASE, "lead_time_days": 0, "unit_cost": 0})
    assert item.lead_time_days == 0
    assert item.unit_cost == 0


@pytest.mark.parametrize("value", [-1, "-7", 2.5, "soon", True])
def test_bad_lead_times_are_rejected(value):
    with pytest.raises(ValueError, match="lead_time_days must"):
        item_from_record({**BASE, "lead_time_days": value})


def test_csv_without_the_optional_columns_still_loads(tmp_path):
    path = tmp_path / "inventory.csv"
    path.write_text("sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\n", encoding="utf-8")
    assert load_items(path) == [Item("A-1", "Widget", 3, 30)]


def test_csv_with_some_optional_cells_blank(tmp_path):
    path = tmp_path / "inventory.csv"
    path.write_text(
        "sku,name,on_hand,sold_last_30_days,lead_time_days,unit_cost,supplier\n"
        "A-1,Widget,3,30,7,,Acme\n"
        "A-2,Gadget,3,30,,2.50,\n",
        encoding="utf-8",
    )
    assert load_items(path) == [
        Item("A-1", "Widget", 3, 30, lead_time_days=7, supplier="Acme"),
        Item("A-2", "Gadget", 3, 30, unit_cost=Decimal("2.50")),
    ]


def test_csv_error_names_the_row_and_the_optional_column(tmp_path):
    path = tmp_path / "inventory.csv"
    path.write_text(
        "sku,name,on_hand,sold_last_30_days,unit_cost\nA-1,Widget,3,30,$4\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="row 2: unit_cost must be a number"):
        load_items(path)


def test_an_item_survives_a_round_trip_through_json():
    item = make_item("A-1", on_hand=3, sold=30, lead_time=7, cost="1.85", supplier="Acme")
    sent = json.loads(json.dumps([item_to_record(item)]))
    assert items_from_json(sent, "the API") == [item]


def test_generated_items_have_all_three_details():
    known = dict(SUPPLIERS)
    for item in generate_items(200):
        assert known[item.supplier] == item.lead_time_days
        assert Decimal("0.25") <= item.unit_cost <= Decimal("25.00")
        assert item.unit_cost == item.unit_cost.quantize(Decimal("0.01"))


# --- The printed report --------------------------------------------------


def test_report_without_optional_details_keeps_the_simple_layout():
    report = format_report([make_item("A-1", on_hand=3, sold=30)], low_days=14)
    assert "1 of 1 items have under 14 days of stock:" in report
    assert "| SKU | Name     | On hand | Days left | Status | Reorder |" in report
    for absent in ["Lead time", "Cost", "Supplier", "arrives", "Total"]:
        assert absent not in report


def test_report_shows_a_table_and_cost_for_each_supplier():
    items = [
        make_item("B-1", on_hand=0, sold=30, lead_time=7, cost="2", supplier="Beta"),
        make_item("A-1", on_hand=0, sold=30, lead_time=7, cost="1", supplier="Acme"),
        make_item("A-2", on_hand=0, sold=60, lead_time=7, cost="1", supplier="Acme"),
    ]
    report = format_report(items, low_days=14)

    assert "3 of 3 items will have under 14 days of stock by the time a new order arrives:" in report
    assert "Acme: 2 items, reorder cost 90.00" in report
    assert "Beta: 1 item, reorder cost 60.00" in report
    assert "Total reorder cost: 150.00" in report
    assert report.index("Acme:") < report.index("Beta:")
    assert report.count("| SKU ") == 2


def test_report_says_how_many_items_a_total_leaves_out():
    items = [
        make_item("A-1", on_hand=0, sold=30, cost="1"),
        make_item("A-2", on_hand=0, sold=30),
    ]
    report = format_report(items, low_days=14)
    assert "Total reorder cost: 30.00 (1 item with no unit cost not included)" in report


def test_report_groups_items_with_no_supplier_last():
    items = [
        make_item("A-1", on_hand=0, sold=30),
        make_item("A-2", on_hand=0, sold=30, supplier="Acme"),
    ]
    report = format_report(items, low_days=14)
    assert report.index("Acme: 1 item") < report.index("No supplier: 1 item")


def test_report_explains_will_run_out_only_when_it_appears():
    running_out = make_item("A-1", on_hand=6, sold=30, lead_time=7)
    just_low = make_item("A-2", on_hand=10, sold=30, lead_time=7)
    explanation = "Will run out: stock ends before a new order could arrive."
    assert explanation in format_report([running_out], low_days=14)
    assert explanation not in format_report([just_low], low_days=14)


def test_report_uses_thousands_separators_for_money():
    item = make_item("A-1", on_hand=0, sold=3000, cost="12.50")
    assert "Total reorder cost: 37,500.00" in format_report([item], low_days=14)


def test_dead_stock_section_shows_supplier_value_and_total():
    items = [
        make_item("D-1", on_hand=75, cost="0.60", supplier="Acme"),
        make_item("D-2", on_hand=10),
    ]
    report = format_report(items, low_days=14)
    assert "| D-1 | Item D-1 | Acme     |      75 | 45.00 |" in report
    assert "| D-2 | Item D-2 |          |      10 |       |" in report
    assert "Dead stock value: 45.00 (1 item with no unit cost not included)" in report


def test_nothing_low_message_mentions_arrival_only_with_lead_times():
    healthy = make_item(on_hand=900, sold=30)
    healthy_with_lead_time = make_item(on_hand=900, sold=30, lead_time=7)
    assert format_report([healthy], 14) == "No items have under 14 days of stock."
    assert format_report([healthy_with_lead_time], 14) == (
        "No items will have under 14 days of stock by the time a new order arrives."
    )


# --- The CSV export ------------------------------------------------------


def test_csv_export_has_every_detail_and_each_status(tmp_path):
    items = [
        make_item("OUT", on_hand=0, sold=30, lead_time=7, cost="2", supplier="Acme"),
        make_item("RUNS-OUT", on_hand=6, sold=30, lead_time=7, cost="2", supplier="Acme"),
        make_item("LOW", on_hand=10, sold=30, lead_time=7, cost="2", supplier="Beta"),
        make_item("DEAD", on_hand=75, cost="0.60", supplier="Beta"),
    ]
    out = tmp_path / "report.csv"
    assert write_csv_report(items, 14, 30, out) == 4
    assert out.read_text(encoding="utf-8").splitlines()[1:] == [
        "OUT,Item OUT,0,30,7,2,Acme,out_of_stock,0.0,30,60.00,0.00",
        "RUNS-OUT,Item RUNS-OUT,6,30,7,2,Acme,will_run_out,6.0,30,60.00,12.00",
        "LOW,Item LOW,10,30,7,2,Beta,low,10.0,27,54.00,20.00",
        "DEAD,Item DEAD,75,0,,0.60,Beta,dead,,0,0.00,45.00",
    ]


def test_csv_export_can_be_read_back_with_its_details(tmp_path):
    item = make_item("A-1", on_hand=3, sold=30, lead_time=7, cost="1.85", supplier="Acme, Inc.")
    out = tmp_path / "report.csv"
    write_csv_report([item], 14, 30, out)
    assert load_items(out) == [item]


# --- The command line ----------------------------------------------------


@pytest.mark.parametrize("flag", ["--low-days", "--cover-days"])
@pytest.mark.parametrize("value", ["-1", "nan", "inf", "soon"])
def test_days_options_must_be_zero_or_more(tmp_path, capsys, flag, value):
    with pytest.raises(SystemExit) as stopped:
        main([str(tmp_path / "inventory.csv"), flag, value])
    assert stopped.value.code == 2
    assert "is not a number of days" in capsys.readouterr().err


def test_sample_file_report_matches_the_worked_figures(capsys):
    assert main(["sample_inventory.csv"]) == 0
    report = capsys.readouterr().out
    assert "4 of 7 items will have under 14 days of stock" in report
    assert "| BAL-001 | Red Balloon 12in |      40 |       4.0 |         3 | Low    |     290 | 34.80 |" in report
    assert "Party Wholesale Co: 2 items, reorder cost 102.25" in report
    assert "Total reorder cost: 380.65" in report
    assert "Dead stock value: 45.00" in report
