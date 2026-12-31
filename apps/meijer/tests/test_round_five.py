"""Round five (#42), from his 0.40.0 Pilot.

Four of five receipts were saved. The one of 2026-09-19 came from the row's
own control, failed the check that it mentions Meijer or the purchase, and
was put aside in Manual Review. The log said it was retrying, and on that
path nothing was retried. His second Pilot then skipped it, because a copy
put aside counted as done whenever it passed the check without its words.
He opened that receipt by hand and it was a normal one.

A receipt put aside stays in Manual Review, and counts as done while it is
there. Deleting it is how a person asks for it again. Trying it again on its
own every run added a copy a run, and replacing an earlier run's copy could
replace another purchase's (reviews of 0.41.0). Every amount, store and word
below is invented."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage
import meijer_receipts as mr
import meijer_site as site
from paperpull_core import storage as core_storage
from paperpull_core.models import IN_STORE, Purchase, State


def _text_pdf(lines) -> bytes:
    """A one page PDF whose lines pypdf reads back."""
    stream = "".join("BT /F1 12 Tf 72 %d Td (%s) Tj ET\n" % (720 - 20 * i, line)
                     for i, line in enumerate(lines)).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out) + b" " * 4000


RECEIPT = _text_pdf(["MEIJER STORE 000", "09/19/26 14:02", "SUBTOTAL 21.10",
                     "TAX 1.27", "TOTAL 22.37", "THANK YOU"])
SOMETHING_ELSE = _text_pdf(["ZEBRAFISH QUARTERLY", "Page 1 of 1", "09/19/26",
                            "Terms and conditions apply"])


@pytest.fixture(autouse=True)
def default_names():
    storage.set_filename_owner("")
    core_storage.set_filename_patterns({})
    yield


def _purchase():
    return Purchase(purchase_type=IN_STORE, purchase_date="2026-09-19",
                    order_number="pexample0919", total="$22.37",
                    summary="Mixed Purchases", confidence="Low")


def _app(tmp_path, progress=None):
    app = object.__new__(mr.App)
    app.args = SimpleNamespace(redownload=False)
    app.config = {"min_pdf_bytes": 3000, "max_path_length": 240, "owner": ""}
    app.paths = storage.Paths(tmp_path)
    app.paths.ensure()
    app.progress = storage.JsonStore(app.paths.progress_json)
    app.progress.data, app.progress._loaded = dict(progress or {}), True
    app.discovery = storage.JsonStore(app.paths.discovery_json)
    app.discovery.data, app.discovery._loaded = {}, True
    app.order_csv = storage.CsvFile(app.paths.order_history_csv, storage.ORDER_HISTORY_COLUMNS)
    app.index_csv = storage.CsvFile(app.paths.receipt_index_csv, storage.RECEIPT_INDEX_COLUMNS)
    app.stats = {"validation_failures": 0, "manual_review": 0, "new_files": [],
                 "receipts_downloaded": 0, "no_receipt": 0, "failed": 0,
                 "duplicate_filenames": 0}
    app.write_failure = lambda *a, **k: None
    return app


def _pressing(monkeypatch, *bodies):
    """The row's control, answering with each of `bodies` in turn."""
    presses = []

    def press(page, purchase, trace=None, facts=None):
        presses.append(purchase.purchase_date)
        return bodies[min(len(presses), len(bodies)) - 1]
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "goto_orders", lambda page, page_no=1: None)
    monkeypatch.setattr(site, "show_tab_for", lambda page, t: True)
    # and the tab shows its list (round six)
    monkeypatch.setattr(site, "show_list_for", lambda page, t, wait_ms=None: {"opened": True, "rows": 1},
                        raising=False)
    monkeypatch.setattr(site, "press_row_receipt", press)
    return presses


PAGE = SimpleNamespace(url="https://www.meijer.com/shopping/order-history.html")


def _pdfs(folder: Path):
    return sorted(p.name for p in folder.glob("*.pdf"))


# -- the done check ---------------------------------------------------------------

def test_a_receipt_put_aside_is_fetched_again_once_its_copy_is_removed(tmp_path):
    aside = tmp_path / "Manual Review" / "2026-09-19 Meijer Mixed Purchases Receipt.pdf"
    aside.parent.mkdir(parents=True, exist_ok=True)
    aside.write_bytes(SOMETHING_ELSE)
    p = _purchase()
    app = _app(tmp_path, {p.key: {"state": State.NEEDS_MANUAL_REVIEW.value,
                                  "pdf_path": str(aside),
                                  "notes": "PDF validation failed: Extractable text does not mention Meijer/order details"}})
    assert app._already_done(p) is True, "while its copy is in Manual Review"
    aside.unlink()
    assert app._already_done(p) is False, "and asked for again once it is removed"


def test_a_receipt_saved_under_a_low_confidence_name_is_still_done(tmp_path):
    """The other four of his Pilot, saved and valid, then marked for review
    because the row names no items. They are never fetched twice."""
    p = _purchase()
    app = _app(tmp_path, {p.key: {"state": State.NEEDS_MANUAL_REVIEW.value,
                                  "downloaded_ok": True, "pdf_path": "gone.pdf",
                                  "notes": "Low classification confidence"}})
    assert app._already_done(p) is True


def test_a_copy_put_aside_that_passes_its_check_is_done(tmp_path):
    aside = tmp_path / "Manual Review" / "x.pdf"
    aside.parent.mkdir(parents=True, exist_ok=True)
    aside.write_bytes(RECEIPT)
    p = _purchase()
    app = _app(tmp_path, {p.key: {"state": State.NEEDS_MANUAL_REVIEW.value,
                                  "pdf_path": str(aside)}})
    assert app._already_done(p) is True


# -- the retry it announced --------------------------------------------------------

def test_the_row_receipt_is_pressed_once_more_before_it_is_put_aside(tmp_path, monkeypatch):
    presses = _pressing(monkeypatch, SOMETHING_ELSE, RECEIPT)
    app = _app(tmp_path)
    p = _purchase()
    assert app._save_receipt(PAGE, p) is True
    assert len(presses) == 2
    folder = app.paths.folder_for(IN_STORE, "Receipt")
    assert _pdfs(folder) == ["2026-09-19 Meijer Mixed Purchases Receipt.pdf"]
    assert (folder / _pdfs(folder)[0]).read_bytes() == RECEIPT
    assert _pdfs(app.paths.manual_review) == []
    assert app.progress.get(p.key)["downloaded_ok"] is True


def test_a_receipt_put_aside_is_not_pressed_again_by_the_next_run(tmp_path, monkeypatch):
    """So nothing piles up in Manual Review or in the ledgers, run after run."""
    presses = _pressing(monkeypatch, SOMETHING_ELSE)
    app = _app(tmp_path)
    p = _purchase()
    assert app._save_receipt(PAGE, p) is False
    assert len(presses) == 2, "pressed, then pressed once more"
    assert app._already_done(_purchase()) is True
    assert len(_pdfs(app.paths.manual_review)) == 1
    assert len(app.index_csv.read_all()) == 1


def test_the_first_capture_is_kept_when_the_second_also_fails(tmp_path, monkeypatch):
    """The second press overwrote the first capture, which could be the one
    a person could use, even when the second failed too (review)."""
    broken = b"%PDF-1.4 not really a pdf" + b"x" * 5000
    _pressing(monkeypatch, SOMETHING_ELSE, broken)
    app = _app(tmp_path)
    assert app._save_receipt(PAGE, _purchase()) is False
    [kept] = _pdfs(app.paths.manual_review)
    assert (app.paths.manual_review / kept).read_bytes() == SOMETHING_ELSE
    assert list(app.paths.folder_for(IN_STORE, "Receipt").iterdir()) == []


def test_a_file_already_in_manual_review_is_never_moved_or_deleted(tmp_path):
    app = _app(tmp_path)
    there = app.paths.manual_review / "x.pdf"
    there.write_bytes(SOMETHING_ELSE)
    assert app._put_aside(there) == there
    assert there.read_bytes() == SOMETHING_ELSE


def test_the_reason_in_the_file_to_attach_is_never_the_checks_own_text(tmp_path, monkeypatch):
    """A check that could not read the file quotes the error, and the error
    carries the file's path, and so the account's name (review)."""
    real = mr.receipt_pdf.validate_pdf

    def unreadable(path, min_bytes=3000, expect_tokens=None):
        r = real(path, min_bytes, expect_tokens)
        r.ok, r.reason = False, r"Cannot read file: [Errno 13] Permission denied: 'C:\Users\someone\x.pdf'"
        return r
    monkeypatch.setattr(mr.receipt_pdf, "validate_pdf", unreadable)
    _pressing(monkeypatch, RECEIPT)
    app = _app(tmp_path)
    app._save_receipt(PAGE, _purchase())
    text = (app.paths.diagnostics / "download-attempt.json").read_text(encoding="utf-8")
    assert "Users" not in text and "someone" not in text
    assert "it could not be read" in text


# -- the file to attach --------------------------------------------------------------

def test_the_file_to_attach_says_what_was_put_aside_and_never_its_words(tmp_path, monkeypatch, capsys):
    _pressing(monkeypatch, SOMETHING_ELSE)
    app = _app(tmp_path)
    app._save_receipt(PAGE, _purchase())
    out = capsys.readouterr().out
    attempt = app.paths.diagnostics / "download-attempt.json"
    assert str(attempt) in out
    text = attempt.read_text(encoding="utf-8")
    [info] = json.loads(text)["attempts"]
    assert info["outcome"] == "put aside in manual review"
    aside = [t for t in info["responses"] if t.get("note") == "the receipt was put aside"]
    assert len(aside) == 1
    assert aside[0]["reason"] == "its words are not this purchase's"
    facts = aside[0]["pdf"]
    assert facts["pages"] == 1 and facts["prints_a_date"] is True
    assert facts["prints_an_amount"] is False and facts["words"] == []
    assert "zebrafish" not in text.lower() and "terms" not in text.lower()


def test_pdf_facts_names_only_words_from_its_own_list(tmp_path):
    f = tmp_path / "r.pdf"
    f.write_bytes(RECEIPT)
    facts = site.pdf_facts(f)
    assert facts["words"] == ["meijer", "subtotal", "total", "tax", "store", "thank"]
    assert facts["prints_an_amount"] is True
    assert set(facts) == {"bytes", "pages", "text_characters", "prints_a_date",
                          "prints_an_amount", "words"}


# -- the receipt page's print, from the review of the simplified change ---------------

SESSION_ENDED = _text_pdf(["Your session has ended", "Please sign in again", "09/19/26"])


def _printing(monkeypatch, body):
    printed = []

    def print_page(page, path):
        printed.append(Path(path).name)
        Path(path).write_bytes(body)
    monkeypatch.setattr(mr.receipt_pdf, "print_page_to_pdf", print_page)
    return printed


def test_a_second_print_that_also_fails_never_replaces_the_first(tmp_path, monkeypatch):
    """The receipt page had moved on between the two prints, and Manual
    Review held "Your session has ended" while the receipt's print was gone."""
    _printing(monkeypatch, SESSION_ENDED)
    app = _app(tmp_path)
    out = app.paths.folder_for(IN_STORE, "Receipt") / "2026-09-19 Meijer Mixed Purchases Receipt.pdf"
    out.write_bytes(SOMETHING_ELSE)
    assert app._finish_pdf(PAGE, _purchase(), out, source_page=PAGE) is False
    [kept] = _pdfs(app.paths.manual_review)
    assert (app.paths.manual_review / kept).read_bytes() == SOMETHING_ELSE
    assert list(out.parent.iterdir()) == []


def test_a_retry_whose_press_stops_the_run_puts_the_first_copy_aside_first(tmp_path):
    """The first copy failed its check, and pressing the receipt link again
    stopped the run at a press it would not make. The first copy went to
    Manual Review before the stop went on, never left as a saved receipt
    the next run would save another beside (review of 0.46.0)."""
    from paperpull_core import pressing
    app = _app(tmp_path)
    out = app.paths.folder_for(IN_STORE, "Receipt") / "2026-09-19 Meijer Mixed Purchases Receipt.pdf"
    out.write_bytes(SOMETHING_ELSE)
    purchase = _purchase()

    def again():
        raise pressing.Covered("press a control", "something on the page covers the control",
                               ["Something covers the receipt link."], {})
    with pytest.raises(pressing.Covered):
        app._finish_pdf(PAGE, purchase, out, again=again)
    [kept] = _pdfs(app.paths.manual_review)
    assert (app.paths.manual_review / kept).read_bytes() == SOMETHING_ELSE
    assert not out.exists()
    assert (app.progress.get(purchase.key) or {}).get("state") == State.NEEDS_MANUAL_REVIEW.value


def test_a_second_print_that_passes_takes_the_first_ones_place(tmp_path, monkeypatch):
    printed = _printing(monkeypatch, RECEIPT)
    app = _app(tmp_path)
    out = app.paths.folder_for(IN_STORE, "Receipt") / "2026-09-19 Meijer Mixed Purchases Receipt.pdf"
    out.write_bytes(SOMETHING_ELSE)
    assert app._finish_pdf(PAGE, _purchase(), out, source_page=PAGE) is True
    assert out.read_bytes() == RECEIPT
    assert printed == [out.name + ".second"], "printed beside the first, never over it"
    assert sorted(f.name for f in out.parent.iterdir()) == [out.name]


def test_a_second_print_left_by_a_killed_run_does_not_cost_the_retry(tmp_path):
    """The core refuses a name something has, and a leftover had it (#362).
    The core's own print here, with only the browser stood in for."""
    import base64
    session = SimpleNamespace(
        send=lambda *a, **kw: {"data": base64.b64encode(RECEIPT).decode()}, detach=lambda: None)
    page = SimpleNamespace(evaluate=lambda *a: "screen", emulate_media=lambda **kw: None,
                           context=SimpleNamespace(new_cdp_session=lambda page: session))
    app = _app(tmp_path)
    out = app.paths.folder_for(IN_STORE, "Receipt") / "2026-09-19 Meijer Mixed Purchases Receipt.pdf"
    out.write_bytes(SOMETHING_ELSE)
    out.with_name(out.name + ".second").write_bytes(b"half a print")
    assert app._finish_pdf(page, _purchase(), out, source_page=page) is True
    assert out.read_bytes() == RECEIPT
    assert [f.name for f in out.parent.iterdir()] == [out.name]


def test_verified_direct_pdf_replaces_list_placeholder_before_history_write(tmp_path):
    from paperpull_core.models import Item
    purchase = _purchase()
    purchase.items = [Item(name="In-Store:", quantity="1", line_total="$22.37")]
    app = _app(tmp_path)
    pdf = tmp_path / "receipt.pdf"
    pdf.write_bytes(_text_pdf([
        "09/19/26 Fastlane1", "GROCERY", "12345678901 MILK 22.37 F",
        "mPerks # -- ********00", "TOTAL TOTAL TAX .00", "TOTAL 22.37",
        "PAYMENTS", "Tx:1 Op:2 Tm:3 St:4 12:00:00",
    ]))
    assert app._finish_pdf(PAGE, purchase, pdf)
    app._write_csv_rows(purchase, receipt_status="Downloaded", processing_status="Completed")
    rows = app.order_csv.read_all()
    assert len(rows) == 1
    assert rows[0]["Item Name"] == "MILK"
    assert rows[0]["Line Item Total"] == "$22.37"
    # The purchase and its record keep the list's words, which its row is
    # pressed by and a record of the earlier page is matched by (#236).
    assert purchase.items[0].name == "In-Store:"
    assert app.progress.get(purchase.key)["items"][0]["name"] == "In-Store:"


def test_a_reader_that_fails_keeps_the_list_s_row_and_the_saved_receipt(tmp_path, monkeypatch):
    from paperpull_core import meijer_items
    from paperpull_core.models import Item

    def broken(*args):
        raise TypeError("invented")
    monkeypatch.setattr(meijer_items, "read_items", broken)
    purchase = _purchase()
    listed = [Item(name="4400 Invented Avenue", quantity="1", line_total="$22.37")]
    purchase.items = list(listed)
    app = _app(tmp_path)
    pdf = tmp_path / "receipt.pdf"
    pdf.write_bytes(_text_pdf([
        "09/19/26 Fastlane1", "GROCERY", "12345678901 MILK 22.37 F",
        "mPerks # -- ********00", "TOTAL TOTAL TAX .00", "TOTAL 22.37",
        "PAYMENTS", "Tx:1 Op:2 Tm:3 St:4 12:00:00",
    ]))
    assert app._finish_pdf(PAGE, purchase, pdf)
    assert purchase.items == listed
    assert app.progress.get(purchase.key)["downloaded_ok"] is True


def test_a_purchase_with_no_total_is_not_read_from_its_receipt(tmp_path, monkeypatch):
    """The reader checks the total only when it is given one (review NIT)."""
    from paperpull_core import meijer_items
    read = []
    monkeypatch.setattr(meijer_items, "read_items", lambda *a: read.append(a) or [])
    # The receipt passes its check, so only the missing total keeps it unread.
    monkeypatch.setattr(mr.receipt_pdf, "validate_pdf", lambda *a, **k: SimpleNamespace(
        ok=True, reason="", size_bytes=5000, page_count=1))
    purchase = _purchase()
    purchase.total = ""
    app = _app(tmp_path)
    pdf = tmp_path / "receipt.pdf"
    pdf.write_bytes(_text_pdf(["09/19/26 Fastlane1", "TOTAL 22.37"]))
    app._finish_pdf(PAGE, purchase, pdf)
    assert read == []
