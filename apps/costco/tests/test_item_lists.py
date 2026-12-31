"""The item list against the receipt it was read from (#483).

A member found short item numbers left out of warehouse receipts, and an
online item listed at its price before its own discount, with nothing said
about either. Every receipt here is made up, the first two by that member.
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import costco_site as site
from paperpull_core import delivery
from paperpull_core.models import IN_STORE, Purchase
from paperpull_core.testkit import StrictDelivery
from test_download_path import _app

WAREHOUSE = """E 512 BANANAS 1.99
E 1234567 OLIVE OIL 18.99
4021 ROTISSERIE CHKN 4.99
SUBTOTAL 25.97
TAX 0.00"""

ONLINE = """Example Desk Lamp
Item 12345678
$50.00
Discount $10.00
1
Delivered
$50.00
Order Summary
Subtotal (1 Item)
$50.00
Discount on Order
-$10.00"""

TWO_ONLINE = """Example Desk Lamp
Item 12345678
$50.00
Discount $10.00
1
Delivered
$50.00
Example Tea Towels
Item 23456789
$8.00
2
Delivered
$16.00
Order Summary
Subtotal (3 Items)
$66.00
Discount on Order
-$10.00"""


def _read(text):
    return [(i.name, i.line_total) for i in site.items_from_text(text)]


# -- warehouse receipts ---------------------------------------------------------

def test_short_item_numbers_are_read():
    assert _read(WAREHOUSE) == [("BANANAS", "$1.99"), ("OLIVE OIL", "$18.99"),
                                ("ROTISSERIE CHKN", "$4.99")]


@pytest.mark.parametrize("number", ["7", "87", "512", "4021", "51234", "12345678"])
def test_an_item_number_has_one_to_eight_digits(number):
    assert _read(f"E {number} BANANAS 1.99 3") == [("BANANAS", "$1.99")]


def test_nine_digits_are_not_an_item_number():
    assert _read("123456789 BANANAS 1.99") == []


@pytest.mark.parametrize("line", [
    "2 @ 12.34", "2 @ 12.34 24.68", "2 @12.34 24.68", "E 2 @ 12.34 24.68",
    "2 @ 2 FOR 5.00", "3 @ 1.99 EA 5.97", "12345 @ 1.99 EA 5.97",
    "2 @ $12.34", "2 @ $12.34 $24.68"])
def test_a_quantity_line_is_not_an_item(line):
    assert _read(line) == []


@pytest.mark.parametrize("line", [
    "SUBTOTAL 25.97", "TAX 1.47", "**** TOTAL 49.83", "TOTAL TAX 1.47",
    "4 SUBTOTAL 25.97", "3 TAX 1.47", "2 TOTAL 49.83", "1111 VISA 49.83",
    "0 CHANGE 0.00", "4 ITEMS SOLD 25.97", "784 06/12/26 14.02",
    "784 123 45.67", "A 7.25% 1.47", "1 7.25 1.47"])
def test_a_line_that_is_no_purchase_is_not_an_item(line):
    assert _read(line) == []


def test_a_long_number_still_needs_no_letter_in_its_name():
    """A coupon line names the item it is taken off by number alone."""
    assert _read("E 346014 /1234567 4.00-") == [("/1234567", "-$4.00")]


# -- an online item's own discount -----------------------------------------------

def test_an_online_items_discount_is_taken_off_its_line_total():
    item, = site.items_from_text(ONLINE)
    assert (item.unit_price, item.quantity, item.line_total) == ("$50.00", "1", "$40.00")


def test_only_the_discounted_item_changes():
    assert _read(TWO_ONLINE) == [("Example Desk Lamp", "$40.00"),
                                 ("Example Tea Towels", "$16.00")]


def test_a_discount_in_cells_of_its_own_is_read_alike():
    for cells in ("Discount\n$10.00", "Discount\n-$10.00", "Discount: -$10.00"):
        text = ONLINE.replace("Discount $10.00", cells)
        assert _read(text) == [("Example Desk Lamp", "$40.00")], cells


@pytest.mark.parametrize("old, new", [
    ("Subtotal (1 Item)\n$50.00", "Subtotal (1 Item)\n$70.00"),
    ("Subtotal (1 Item)\n$50.00", "Shipping\n$0.00"),
    ("-$10.00", "-$12.00"),
    ("Discount on Order\n-$10.00", "Shipping\n$0.00"),
], ids=["another subtotal", "no subtotal", "another order discount",
        "no order discount"])
def test_a_discount_that_does_not_reconcile_is_left_alone(old, new):
    assert old in ONLINE
    assert _read(ONLINE.replace(old, new)) == [("Example Desk Lamp", "$50.00")]


def test_a_total_printed_with_its_discount_off_is_not_taken_off_twice():
    """Both sums agree here too, and only the unit price says the ten
    dollars are already gone."""
    text = ONLINE.replace("Delivered\n$50.00", "Delivered\n$40.00").replace(
        "Subtotal (1 Item)\n$50.00", "Subtotal (1 Item)\n$40.00")
    assert _read(text) == [("Example Desk Lamp", "$40.00")]


# -- the note --------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    WAREHOUSE, ONLINE, TWO_ONLINE, "", "E 512 BANANAS 1.99",
    WAREHOUSE.replace("SUBTOTAL 25.97", "E 346014 /1234567 4.00-\nSUBTOTAL 21.97"),
    "E 512 BANANAS 1.99-\nSUBTOTAL 1.99-",
    "E 512 BANANAS 1.99-\nSUBTOTAL -1.99",
    "E 1234567 TELEVISION 1,234.56\nSUBTOTAL 1,234.56",
    ONLINE.replace("Delivered\n$50.00", "Delivered\n$40.00"),
], ids=["warehouse", "online", "two online", "nothing", "no subtotal", "coupon",
        "refund", "refund, sign in front", "thousands", "discount already off"])
def test_a_list_that_adds_up_says_nothing(text):
    assert site.items_note(text) == ""


def test_a_missing_item_is_noted():
    text = WAREHOUSE.replace("4021 ROTISSERIE", "ROTISSERIE")
    assert site.items_note(text) == "items add to $20.98, receipt subtotal $25.97"


def test_a_receipt_whose_items_were_not_read_at_all_is_noted():
    assert site.items_note("SUBTOTAL 25.97") == \
        "items add to $0.00, receipt subtotal $25.97"


def test_an_online_order_that_does_not_add_up_is_noted():
    text = ONLINE.replace("Subtotal (1 Item)\n$50.00", "Subtotal (2 Items)\n$70.00")
    assert site.items_note(text) == "items add to $50.00, receipt subtotal $70.00"


def test_two_different_subtotals_are_no_subtotal():
    assert site.items_note(WAREHOUSE + "\nSUBTOTAL 30.00") == ""


class _Rows:
    def __init__(self):
        self.rows, self.records = [], []

    def append_rows(self, rows):
        self.rows += rows

    def update(self, key, rec):
        self.records.append(rec)

    def get(self, key):
        return None


def _run(tmp_path, monkeypatch, text, outcome=None):
    spy = StrictDelivery(outcome=outcome) if outcome else StrictDelivery()
    spy.install(monkeypatch)
    app, _ = _app(tmp_path, monkeypatch)
    app.order_csv, app.index_csv, app.progress = _Rows(), _Rows(), _Rows()
    app.config["owner"] = ""
    monkeypatch.setattr(site, "receipt_text", lambda page: text)
    app.process_purchases([Purchase(
        purchase_date="2026-08-02", order_number="1100000000", total="25.97",
        purchase_type=IN_STORE, items=site.items_from_text(text))])
    return app


def test_the_note_reaches_the_spreadsheets_and_the_record(
        tmp_path, monkeypatch, capsys):
    text = WAREHOUSE.replace("4021 ROTISSERIE", "ROTISSERIE")
    app = _run(tmp_path, monkeypatch, text)
    note = site.items_note(text)
    assert note
    assert app.stats["receipts_downloaded"] == 1
    assert len(app.order_csv.rows) == 2 and len(app.index_csv.rows) == 1
    for row in app.order_csv.rows + app.index_csv.rows:
        assert row["Notes"].count(note) == 1
    assert app.progress.records[-1]["notes"].count(note) == 1
    assert note in capsys.readouterr().out


def test_a_list_that_adds_up_leaves_the_notes_alone(tmp_path, monkeypatch, capsys):
    app = _run(tmp_path, monkeypatch, WAREHOUSE)
    assert app.stats["receipts_downloaded"] == 1
    assert not any(re.search("items add to", r["Notes"])
                   for r in app.order_csv.rows + app.index_csv.rows)
    assert "items add to" not in capsys.readouterr().out


def test_a_refused_receipt_leaves_no_note_about_its_items(tmp_path, monkeypatch):
    """A dialog the check refuses is not this purchase's, so what its items
    add up to says nothing about this one."""
    app = _run(tmp_path, monkeypatch, "SUBTOTAL 25.97", outcome=delivery.WRONG)
    assert app.stats["wrong_document"] == 1
    assert not any("items add to" in r["notes"] for r in app.progress.records)
