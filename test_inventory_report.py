import pytest

from inventory_report import (
    SALES_WINDOW_DAYS,
    Item,
    find_dead_stock,
    find_low_stock,
    format_report,
    format_table,
    load_items,
    main,
    write_csv_report,
)


def make_item(sku="A", on_hand=0, sold=0):
    return Item(sku=sku, name=f"Item {sku}", on_hand=on_hand, sold_last_30_days=sold)


def write_csv(tmp_path, text):
    path = tmp_path / "inventory.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_days_of_stock_divides_on_hand_by_daily_sales():
    # Selling one a day with 10 on hand lasts 10 days.
    item = make_item(on_hand=10, sold=SALES_WINDOW_DAYS)
    assert item.days_of_stock == pytest.approx(10)


def test_item_with_no_sales_has_no_run_out_date():
    assert make_item(on_hand=75, sold=0).days_of_stock is None


def test_out_of_stock_item_has_zero_days():
    assert make_item(on_hand=0, sold=20).days_of_stock == 0


def test_reorder_quantity_tops_stock_up_to_the_cover_days():
    # Selling one a day, 30 days of cover needs 30 units; 10 are on hand.
    item = make_item(on_hand=10, sold=SALES_WINDOW_DAYS)
    assert item.reorder_quantity(cover_days=30) == 20


def test_reorder_quantity_rounds_up_to_a_whole_unit():
    # 45 sold in 30 days is 1.5 a day, so 7 days needs 10.5 units.
    item = make_item(on_hand=0, sold=45)
    assert item.reorder_quantity(cover_days=7) == 11


def test_reorder_quantity_is_zero_when_stock_already_covers_the_days():
    exactly_covered = make_item(on_hand=30, sold=SALES_WINDOW_DAYS)
    overstocked = make_item(on_hand=500, sold=SALES_WINDOW_DAYS)
    assert exactly_covered.reorder_quantity(cover_days=30) == 0
    assert overstocked.reorder_quantity(cover_days=30) == 0


def test_reorder_quantity_is_zero_for_an_item_with_no_sales():
    assert make_item(on_hand=0, sold=0).reorder_quantity(cover_days=30) == 0


def test_main_cover_days_changes_the_reorder_quantity(tmp_path, capsys):
    path = write_csv(tmp_path, "sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\n")
    assert main([str(path), "--cover-days", "60"]) == 0
    row = next(line for line in capsys.readouterr().out.splitlines() if "A-1" in line)
    cells = [cell.strip() for cell in row.strip("|").split("|")]
    assert cells[-1] == "57"


def test_table_draws_a_border_around_every_cell():
    table = format_table(
        ["SKU", "On hand"], [["A-1", "3"], ["LONG-SKU", "1200"]], right_align=frozenset({1})
    )
    assert table.splitlines() == [
        "+----------+---------+",
        "| SKU      | On hand |",
        "+----------+---------+",
        "| A-1      |       3 |",
        "+----------+---------+",
        "| LONG-SKU |    1200 |",
        "+----------+---------+",
    ]


def test_table_columns_grow_to_fit_the_longest_cell():
    table = format_table(["A"], [["a much longer cell"]])
    assert len({len(line) for line in table.splitlines()}) == 1
    assert "| a much longer cell |" in table


def test_report_tables_line_up(tmp_path):
    low = Item("LOW-1", "A fairly long item name", on_hand=1, sold_last_30_days=30)
    dead = Item("D", "Short", on_hand=12345, sold_last_30_days=0)
    for section in format_report([low, dead], low_days=14).split("\n\n"):
        grid = [line for line in section.splitlines() if line.startswith(("+", "|"))]
        assert len({len(line) for line in grid}) <= 1


def test_low_stock_excludes_items_exactly_at_the_limit():
    at_limit = make_item("AT", on_hand=14, sold=SALES_WINDOW_DAYS)
    just_under = make_item("UNDER", on_hand=13, sold=SALES_WINDOW_DAYS)
    assert find_low_stock([at_limit, just_under], low_days=14) == [just_under]


def test_low_stock_is_sorted_soonest_first_and_skips_unsold_items():
    slow = make_item("SLOW", on_hand=5, sold=SALES_WINDOW_DAYS)
    urgent = make_item("URGENT", on_hand=1, sold=SALES_WINDOW_DAYS)
    unsold = make_item("UNSOLD", on_hand=0, sold=0)
    assert find_low_stock([slow, unsold, urgent], low_days=14) == [urgent, slow]


def test_load_items_reads_rows(tmp_path):
    path = write_csv(
        tmp_path, "sku,name,on_hand,sold_last_30_days\nA-1, Widget ,5,30\n"
    )
    assert load_items(path) == [Item("A-1", "Widget", 5, 30)]


def test_load_items_names_the_missing_column(tmp_path):
    path = write_csv(tmp_path, "sku,name,on_hand\nA-1,Widget,5\n")
    with pytest.raises(ValueError, match="sold_last_30_days"):
        load_items(path)


def test_load_items_names_the_bad_row(tmp_path):
    path = write_csv(
        tmp_path,
        "sku,name,on_hand,sold_last_30_days\nA-1,Widget,5,30\nA-2,Gadget,lots,3\n",
    )
    with pytest.raises(ValueError, match="row 3"):
        load_items(path)


def test_report_says_so_when_nothing_is_low():
    items = [make_item(on_hand=1000, sold=SALES_WINDOW_DAYS)]
    assert format_report(items, low_days=14) == "No items have under 14 days of stock."


def test_dead_stock_is_stock_on_hand_with_no_sales():
    dead = make_item("DEAD", on_hand=75, sold=0)
    selling = make_item("SELLING", on_hand=75, sold=1)
    nothing_to_sell = make_item("EMPTY", on_hand=0, sold=0)
    assert find_dead_stock([dead, selling, nothing_to_sell]) == [dead]


def test_dead_stock_lists_the_most_units_first():
    small = make_item("SMALL", on_hand=1, sold=0)
    large = make_item("LARGE", on_hand=900, sold=0)
    assert find_dead_stock([small, large]) == [large, small]


def test_report_lists_dead_stock_after_low_stock():
    low = make_item("LOW", on_hand=1, sold=SALES_WINDOW_DAYS)
    dead = make_item("DEAD", on_hand=75, sold=0)
    report = format_report([low, dead], low_days=14)
    assert "1 of 2 items have stock but no sales in the last 30 days:" in report
    assert report.index("LOW") < report.index("DEAD")


def test_report_leaves_out_the_dead_stock_section_when_there_is_none():
    items = [make_item(on_hand=1, sold=SALES_WINDOW_DAYS)]
    assert "no sales" not in format_report(items, low_days=14)


def test_main_prints_low_items_and_returns_zero(tmp_path, capsys):
    path = write_csv(
        tmp_path,
        "sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\nA-2,Gadget,900,30\n",
    )
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "A-1" in output
    assert "A-2" not in output


def test_csv_report_has_low_rows_then_dead_rows(tmp_path):
    low = make_item("LOW", on_hand=3, sold=SALES_WINDOW_DAYS)
    healthy = make_item("HEALTHY", on_hand=900, sold=SALES_WINDOW_DAYS)
    dead = make_item("DEAD", on_hand=75, sold=0)
    out = tmp_path / "report.csv"

    row_count = write_csv_report([dead, healthy, low], 14, 30, out)

    assert row_count == 2
    assert out.read_text(encoding="utf-8").splitlines() == [
        "sku,name,on_hand,sold_last_30_days,lead_time_days,unit_cost,supplier,"
        "status,days_left,reorder,reorder_cost,stock_value",
        "LOW,Item LOW,3,30,,,,low,3.0,27,,",
        "DEAD,Item DEAD,75,0,,,,dead,,0,,",
    ]


def test_csv_report_is_just_the_header_when_nothing_is_flagged(tmp_path):
    out = tmp_path / "report.csv"
    healthy = make_item(on_hand=900, sold=SALES_WINDOW_DAYS)
    assert write_csv_report([healthy], 14, 30, out) == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1


def test_csv_report_can_be_read_back_when_a_name_has_a_comma(tmp_path):
    item = Item("A-1", "Plates, 50ct", on_hand=3, sold_last_30_days=30)
    out = tmp_path / "report.csv"
    write_csv_report([item], 14, 30, out)
    assert load_items(out) == [item]


def test_main_csv_flag_writes_the_file_and_still_prints(tmp_path, capsys):
    path = write_csv(tmp_path, "sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\n")
    out = tmp_path / "report.csv"
    assert main([str(path), "--csv", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "A-1" in printed
    assert f"Wrote 1 rows to {out}" in printed
    assert "A-1,Widget,3,30,,,,low,3.0,27,," in out.read_text(encoding="utf-8")


def test_main_refuses_to_overwrite_the_input_file(tmp_path, capsys):
    text = "sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\n"
    path = write_csv(tmp_path, text)
    assert main([str(path), "--csv", str(path)]) == 1
    assert "overwrite" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == text


def test_main_reports_a_csv_file_it_cannot_write(tmp_path, capsys):
    path = write_csv(tmp_path, "sku,name,on_hand,sold_last_30_days\nA-1,Widget,3,30\n")
    assert main([str(path), "--csv", str(tmp_path / "missing" / "report.csv")]) == 1
    assert "error:" in capsys.readouterr().err


def test_main_with_no_file_explains_how_to_get_started(capsys):
    assert main([]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "python3 inventory_report.py sample_inventory.csv" in captured.err
    assert "sku, name, on_hand, sold_last_30_days" in captured.err


def test_main_reports_a_missing_file(tmp_path, capsys):
    assert main([str(tmp_path / "nope.csv")]) == 1
    assert "error:" in capsys.readouterr().err
