import random

import pytest

from generate_sample import KIND_WEIGHTS, generate_items, main, make_item
from inventory_report import (
    DEFAULT_LOW_DAYS,
    find_dead_stock,
    find_low_stock,
    load_items,
)


def test_generates_the_requested_number_of_items_with_unique_skus():
    items = generate_items(200)
    assert len(items) == 200
    assert len({item.sku for item in items}) == 200


def test_same_seed_gives_the_same_items():
    assert generate_items(50, seed=3) == generate_items(50, seed=3)


def test_different_seeds_give_different_items():
    assert generate_items(50, seed=3) != generate_items(50, seed=4)


def test_kind_weights_add_up_to_100():
    assert sum(KIND_WEIGHTS.values()) == 100


# Each kind is checked across many seeds, because one draw says nothing about
# the edges of the random ranges.
@pytest.mark.parametrize("seed", range(300))
def test_each_kind_lands_in_the_right_part_of_a_default_report(seed):
    rng = random.Random(seed)
    made = {kind: make_item(rng, number, kind) for number, kind in enumerate(KIND_WEIGHTS)}
    items = list(made.values())

    low = find_low_stock(items, DEFAULT_LOW_DAYS)
    dead = find_dead_stock(items)

    assert made["low"] in low and made["low"].on_hand > 0
    assert made["out"] in low and made["out"].on_hand == 0
    assert dead == [made["dead"]]
    assert made["healthy"] not in low and made["healthy"] not in dead


def test_a_large_file_contains_every_kind_of_item():
    items = generate_items(500)
    assert find_low_stock(items, DEFAULT_LOW_DAYS)
    assert find_dead_stock(items)
    assert any(item.on_hand == 0 for item in items)
    flagged = len(find_low_stock(items, DEFAULT_LOW_DAYS)) + len(find_dead_stock(items))
    assert flagged < len(items)


def test_unknown_kind_is_an_error():
    with pytest.raises(ValueError, match="unknown kind"):
        make_item(random.Random(0), 1, "mystery")


def test_main_writes_a_file_the_reporter_can_read(tmp_path, capsys):
    out = tmp_path / "practice.csv"
    assert main([str(out), "--count", "25", "--seed", "9"]) == 0
    assert load_items(out) == generate_items(25, seed=9)
    assert f"python3 inventory_report.py {out}" in capsys.readouterr().out


def test_main_will_not_replace_an_existing_file_without_force(tmp_path, capsys):
    out = tmp_path / "practice.csv"
    out.write_text("keep me", encoding="utf-8")

    assert main([str(out)]) == 1
    assert "--force" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "keep me"

    assert main([str(out), "--force"]) == 0
    assert len(load_items(out)) == 50


def test_main_rejects_a_count_below_one(tmp_path, capsys):
    out = tmp_path / "practice.csv"
    assert main([str(out), "--count", "0"]) == 1
    assert "at least 1" in capsys.readouterr().err
    assert not out.exists()
