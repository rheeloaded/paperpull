"""Republic Services' invoice list and each invoice's PDF, read the way
crazyhorse90210's recording showed them (#286).

The list is a table whose first cell holds one link reading the invoice
number, four digits, a dash and nine digits. Pressing it opens a tab at a
presigned S3 address whose file name carries the number's thirteen digits.
These tests hold the parsing, the guards and the run around them, with a
stand-in tab. test_the_invoices_in_a_browser.py drives a real one.

Every number, date, amount and address here is invented.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import republicservices_docs as app_mod
import republicservices_site as site
from paperpull_core import delivery, listing, run_reporting
from paperpull_core.testkit import StrictDelivery, text_pdf

ONE = "0412-001234567"
TWO = "0412-001234568"
THREE = "0412-001239999"
BUCKET = "abc-docs-billing-123456789012-us-east-1"
HOST = BUCKET + ".s3.us-east-1.amazonaws.com"


def pdf_url(number=ONE, host=HOST, month="March", tail="?X-Amz-Algorithm=AWS4-HMAC-SHA256"
            "&X-Amz-Signature=0a1b2c&x-id=GetObject"):
    digits = number.replace("-", "")
    return ("https://%s/pdfs/2026/%s/2026_x_x12345678901_pdf_images2026/"
            "301234567890_%s_20260315.pdf%s" % (host, month, digits, tail))


# -- the one control pressed -------------------------------------------------

def test_an_invoice_link_is_its_number_and_nothing_else():
    assert site.is_invoice_button(ONE)
    assert site.is_invoice_button(" %s \n" % ONE, ONE)
    assert site.PRESS_GUARDS == (site.is_invoice_button,)


@pytest.mark.parametrize("label", [
    TWO, "", "Pay", "Pay %s" % ONE, "%s Pay now" % ONE, "0412001234567", "412-001234567",
    "0412-00123456", "0412-0012345678", "Autopay", "Schedule a pickup", None, 412,
])
def test_anything_else_is_not_pressed(label):
    assert not site.is_invoice_button(label, ONE)


# -- the PDF address -----------------------------------------------------------

def test_the_recorded_address_names_its_invoice():
    assert site.invoice_of_pdf_url(pdf_url()) == "0412001234567"
    assert site.is_invoice_pdf_url(pdf_url(), ONE)
    assert site.is_invoice_pdf_url(pdf_url(month="December"), ONE)
    assert not site.is_invoice_pdf_url(pdf_url(TWO), ONE)


@pytest.mark.parametrize("url", [
    pdf_url().replace("https://", "http://"),
    pdf_url(host="abc-docs-billing-us-east-1.s3.us-east-1.amazonaws.com"),
    pdf_url(host="abc-docs-billing-123456789012-us-east-1.s3.us-west-2.amazonaws.com"),
    pdf_url(host=HOST + ".example.net"),
    pdf_url(host="s3.amazonaws.com"),
    pdf_url(host=HOST.replace(".s3.", ".s3-website.")),
    pdf_url().replace(HOST, HOST + ":8443"),
    pdf_url().replace(HOST, "user@" + HOST),
    pdf_url() + "#page=2",
    pdf_url(month="Marzo"),
    pdf_url().replace("/pdfs/", "/docs/"),
    pdf_url().replace("0412001234567", "041200123456"),
    pdf_url().replace(".pdf?", ".html?"),
    "https://www.republicservices.com/billing",
    "", None,
])
def test_any_other_address_is_not_an_invoice(url):
    assert site.invoice_of_pdf_url(url) == ""
    assert not site.is_invoice_pdf_url(url, ONE)


# -- a row's cells ---------------------------------------------------------------

@pytest.mark.parametrize("text,iso", [
    ("03/15/2026", "2026-03-15"), ("3/5/2026", "2026-03-05"), ("2026-03-15", "2026-03-15"),
    ("Mar 15, 2026", "2026-03-15"), ("March 15, 2026", "2026-03-15"),
    ("Sept 1, 2026", "2026-09-01"), ("Sep. 1 2026", "2026-09-01"),
    ("02/30/2026", ""), ("13/01/2026", ""), ("$123.45", ""), ("Due 03/15/2026", ""), ("", ""),
])
def test_a_cell_is_a_date_only_when_it_is_one(text, iso):
    assert site.cell_date(text) == iso


@pytest.mark.parametrize("text,amount", [
    ("$123.45", "$123.45"), ("$1,234.56", "$1,234.56"), ("123.45", "123.45"),
    ("-$12.00", "-$12.00"), ("Paid", ""), ("03/15/2026", ""), ("$12", ""),
])
def test_a_cell_is_an_amount_only_when_it_is_one(text, amount):
    assert site.cell_amount(text) == amount


def state(*rows, tables=1, odd=0, pagers=0, password=0):
    return {"rows": [{"number": n, "cells": list(c), "table": 0} for n, *c in rows],
            "tables": tables, "odd": odd, "pagers": pagers, "password": password}


GOOD = state((ONE, "03/15/2026", "$123.45"), (TWO, "$118.20", "02/15/2026"))


def test_a_list_of_invoice_rows_reads_whole():
    got = site.invoices_of(GOOD)
    assert got.invoices == [site.Invoice(ONE, "2026-03-15", "$123.45"),
                            site.Invoice(TWO, "2026-02-15", "$118.20")]
    assert got.pager is False


def test_a_row_without_an_amount_is_read():
    got = site.invoices_of(state((ONE, "03/15/2026", "Paid")))
    assert got.invoices == [site.Invoice(ONE, "2026-03-15", "")]


@pytest.mark.parametrize("bad", [
    state((ONE, "Paid", "$12.00")),                       # no date
    state((ONE, "03/15/2026", "04/01/2026")),              # two dates
    state((ONE, "03/15/2026", "$1.00"), (ONE, "02/15/2026", "$2.00")),   # one number twice
    state((ONE, "03/15/2026", "$1.00"), tables=2),         # two tables
    state((ONE, "03/15/2026", "$1.00"), odd=1),            # a row that is not an invoice
    state(("0412-00123456", "03/15/2026", "$1.00")),       # a number of another shape
    {"rows": None}, None, [],
])
def test_anything_unsure_stops_the_listing(bad):
    with pytest.raises(site.ListStopped):
        site.invoices_of(bad)


def test_a_control_for_more_is_noted_and_never_a_stop():
    assert site.invoices_of(dict(GOOD, pagers=1)).pager is True


def test_the_failure_file_gets_kinds_of_cells_never_words():
    shapes = site.cell_shapes(state((ONE, "03/15/2026", "Main St Hauling 42")))
    assert shapes == [["date", "digits"]]


# -- the list read off a tab -----------------------------------------------------------

class Tab:
    """A stand-in tab whose page script answers with `states` one after
    another, the last again and again."""

    def __init__(self, states, url="https://www.republicservices.com/billing", password=0):
        self.states = list(states)
        self.url = url
        self.password = password
        self.waited = 0

    def evaluate(self, js, *a):
        assert js == site._ROWS_JS
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    def wait_for_timeout(self, ms):
        self.waited += ms

    def locator(self, selector):
        tab = self

        class L:
            def count(self):
                return tab.password if "password" in selector else 1

            def inner_text(self, timeout=None):
                return "Billing"
        return L()

    def title(self):
        return "Billing"

    def is_closed(self):
        return False


def test_the_list_is_waited_for_and_read():
    tab = Tab([state(), state(), GOOD])
    rows = site.collect_documents(tab)
    assert [r["item_id"] for r in rows] == [ONE, TWO]
    assert rows[0] == {"title": "Invoice", "date": "2026-03-15", "account": "",
                       "category": "Statement", "item_id": ONE, "amount": "$123.45",
                       "href": ""}
    assert tab.waited == 2 * site.POLL_MS
    assert site.LAST["shown"] == 2 and site.LAST["pager"] is False


def test_a_list_that_never_shows_is_no_list_and_no_empty_history():
    tab = Tab([state()])
    with pytest.raises(site.NoList):
        site.collect_documents(tab)
    assert tab.waited >= site.LIST_WAIT_MS


def test_a_sign_in_page_is_signed_out_never_an_empty_list():
    with pytest.raises(site.SessionExpired):
        site.collect_documents(Tab([state(password=1)]))
    with pytest.raises(site.SessionExpired):
        site.collect_documents(Tab([GOOD], url="https://www.republicservices.com/login"))


def test_a_tab_of_another_site_is_never_read():
    with pytest.raises(site.NoList):
        site.collect_documents(Tab([GOOD], url="https://www.example.com/billing"))


def test_a_scoped_run_keeps_only_its_years():
    rows = site.collect_documents(Tab([state((ONE, "03/15/2026", ""), (TWO, "12/15/2025", ""))]),
                                  keep=lambda year: year == "2025")
    assert [r["item_id"] for r in rows] == [TWO]


def test_login_proof_is_the_list():
    assert site.shows_invoices(Tab([GOOD]))
    assert not site.shows_invoices(Tab([state()]))
    assert not site.shows_invoices(Tab([state((ONE, "", ""))]))


# -- the run ---------------------------------------------------------------------

def _config(tmp_path, **more):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement"], "default_start_date": "",
        "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5, **more,
    }), encoding="utf-8")
    return cfg


@pytest.fixture
def run(tmp_path, monkeypatch):
    """The app's own main() against a stand-in tab, nothing started."""
    monkeypatch.delenv(run_reporting.MARK_ENV, raising=False)
    holder = {"tab": Tab([GOOD])}
    monkeypatch.setattr(app_mod.App, "browser", lambda self: None)

    def page(self):
        self._work_page = holder["tab"]
        self._staged = True
        return holder["tab"]
    monkeypatch.setattr(app_mod.App, "page", page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.App, "check_session", lambda self, p: None)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: holder["tab"])
    monkeypatch.setattr(app_mod.App, "write_failure", lambda self, *a, **k: None)

    def go(*argv, **cfg):
        return app_mod.main(["--config", str(_config(tmp_path, **cfg)), *argv])
    go.holder = holder
    go.out = tmp_path / "out"
    return go


def _known(out):
    return json.loads((out / "discovery.json").read_text(encoding="utf-8"))


def test_discover_records_each_invoice_by_its_number_and_calls_the_list_whole(run, capsys):
    assert run("--discover") == 0
    known = _known(run.out)
    assert sorted(r["document_id"] for r in known.values()) == [ONE, TWO]
    assert all(r["title"] == "Invoice" and r["category"] == "Statement" for r in known.values())
    assert json.loads((run.out / "last-listing.json").read_text())["complete"] is True
    assert "Read the 2 invoice(s)" in capsys.readouterr().out


def test_a_page_with_a_control_for_more_is_recorded_and_not_noted_whole(run, capsys):
    """The control is never pressed. The invoices shown are recorded, the
    listing is not noted whole, and a Resume after it stops and asks for a
    run that lists rather than calling the run finished."""
    run.holder["tab"] = Tab([dict(GOOD, pagers=1)])
    run("--discover")
    assert len(_known(run.out)) == 2
    assert json.loads((run.out / "last-listing.json").read_text())["complete"] is False
    assert "does not\n   press yet" in capsys.readouterr().out


def test_no_list_records_nothing_and_stops(run, capsys):
    run.holder["tab"] = Tab([state()])
    with pytest.raises(SystemExit):
        run("--discover")
    assert not (run.out / "discovery.json").exists() or _known(run.out) == {}
    assert "does not show your invoices" in capsys.readouterr().out


def test_a_list_it_cannot_read_records_nothing_and_stops(run, capsys):
    run.holder["tab"] = Tab([state((ONE, "Paid", "$1.00"))])
    with pytest.raises(SystemExit):
        run("--discover")
    assert not (run.out / "discovery.json").exists() or _known(run.out) == {}
    assert "could not be read whole" in capsys.readouterr().out


def test_login_says_success_only_when_the_invoices_show(run, capsys):
    run("--login")
    assert "Success" in capsys.readouterr().out
    run.holder["tab"] = Tab([state()])
    run("--login")
    said = capsys.readouterr().out
    assert "Success" not in said and "does not show your" in said


def _taking(monkeypatch, pdf_for):
    asked = []

    def take(page, number, date, *, staged, dl_dir=None):
        asked.append((number, date, staged))
        return pdf_for(number)
    monkeypatch.setattr(site, "take_invoice", take)
    return asked


def test_a_pilot_saves_each_invoice_its_pdf_names(run, monkeypatch):
    asked = _taking(monkeypatch, lambda n: text_pdf(["Republic Services", "Invoice " + n]))
    assert run("--pilot") == 0
    assert sorted(asked) == [(ONE, "2026-03-15", True), (TWO, "2026-02-15", True)]
    saved = sorted(p.name for p in (run.out / "Bills").glob("*.pdf"))
    assert len(saved) == 2
    progress = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    assert {r["state"] for r in progress.values()} == {"Completed"}


def test_a_pdf_of_another_listed_invoice_is_destroyed_and_goes_to_review(run, monkeypatch):
    _taking(monkeypatch, lambda n: text_pdf(["Invoice " + (TWO if n == ONE else n),
                                              "Invoice date 02/15/2026"]))
    assert run("--pilot") == 1
    progress = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    states = {r["document_id"]: r["state"] for r in progress.values()}
    assert states[ONE] == "Needs Manual Review"
    assert states[TWO] == "Completed"
    assert len(list((run.out / "Bills").glob("*.pdf"))) == 1


def test_an_invoice_whose_link_is_turned_off_waits_and_the_run_goes_on(run, monkeypatch,
                                                                      capsys):
    asked = _taking(monkeypatch, lambda n: None if n == ONE else text_pdf(["Invoice " + n]))
    assert run("--pilot") == 0
    assert [a[0] for a in asked] == [ONE, TWO]
    progress = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    states = {r["document_id"]: r["state"] for r in progress.values()}
    assert ONE not in states and states[TWO] == "Completed"
    assert "turned off on the page - left for the next run" in capsys.readouterr().out


def test_an_invoice_no_longer_listed_stops_the_run_with_the_list_unread(run, monkeypatch):
    """The real take_invoice, on a list that no longer shows the invoice as
    it was listed. Nothing is pressed for it or any later one."""
    run("--discover")
    run.holder["tab"] = Tab([state((TWO, "02/15/2026", "$118.20"))])
    with pytest.raises(run_reporting.ListNotRead):
        run("--resume")
    assert json.loads((run.out / "last-listing.json").read_text())["complete"] is False
    assert not (run.out / "progress.json").exists() or all(
        r.get("state") != "Failed"
        for r in json.loads((run.out / "progress.json").read_text()).values())


def test_a_list_that_will_not_read_again_stops_the_run_with_the_list_unread(run, monkeypatch):
    def take(page, number, date, *, staged, dl_dir=None):
        raise site.ListStopped("an invoice row shows no date this app reads")
    monkeypatch.setattr(site, "take_invoice", take)
    with pytest.raises(SystemExit):
        run("--pilot")
    assert json.loads((run.out / "last-listing.json").read_text())["complete"] is False


def test_delivery_is_strict_and_checks_against_every_listed_invoice(run, monkeypatch):
    seen = []
    real = delivery.place

    def place(data, out_path, **kw):
        seen.append(kw)
        return real(data, out_path, **kw)
    monkeypatch.setattr(delivery, "place", place)
    _taking(monkeypatch, lambda n: text_pdf(["Invoice " + n]))
    run("--pilot", "--max-docs", "1")
    assert seen and seen[0]["strict"] is True
    # The number alone, which no other invoice shares, so no pool mixes.
    assert seen[0]["expect"].number == ONE and not seen[0]["expect"].date
    assert [(r.number, r.date, r.total) for r in seen[0]["rivals"]] == [(TWO, "", "")]


def test_the_real_download_path_hands_place_what_it_takes(run, monkeypatch):
    spy = StrictDelivery().install(monkeypatch)
    _taking(monkeypatch, lambda n: text_pdf(["Invoice " + n]))
    assert run("--pilot", "--max-docs", "1") == 0
    assert [c.name for c in spy.calls] == ["place"]
    assert spy.calls[0].arguments["data"][:5] == b"%PDF-"
    assert spy.calls[0].arguments["strict"] is True


def test_nothing_is_pressed_when_the_browser_took_no_download_folder(run, monkeypatch, capsys):
    """The real take_invoice refuses before it reads or presses anything."""
    def page(self):
        self._work_page = run.holder["tab"]
        self._staged = False
        return run.holder["tab"]
    monkeypatch.setattr(app_mod.App, "page", page)
    run("--discover")
    pressed = []
    monkeypatch.setattr(site.pressing, "click", lambda *a, **k: pressed.append(a))
    with pytest.raises(run_reporting.ListNotRead):
        run("--resume")
    assert pressed == []
    assert "download folder could not be set" in capsys.readouterr().out


# -- the address asked once more, through the real redirects.get -------------------------

class Client:
    """A stand-in for the browser's request context, answering each get
    with the next of `answers`, each (status, location or body)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def get(self, url, **kw):
        self.asked.append((url, kw))
        status, more = self.answers.pop(0)
        body = more if isinstance(more, bytes) else b""
        location = more if isinstance(more, str) else ""

        class Resp:
            def __init__(self):
                self.url, self.status = url, status
                self.headers = {"location": location} if location else {}

            def body(self):
                return body

            def dispose(self):
                pass
        return Resp()


def _page_with(client):
    class Page:
        class context:
            request = client
    return Page()


def test_the_address_asked_again_gives_its_pdf_and_follows_no_redirect():
    pdf = text_pdf(["Invoice " + ONE])
    client = Client((200, pdf))
    assert site._pdf_bytes(_page_with(client), pdf_url(), []) == pdf
    assert [kw.get("max_redirects") for _u, kw in client.asked] == [0]


@pytest.mark.parametrize("where", [pdf_url(), pdf_url(TWO), "https://example.com/x.pdf"])
def test_a_redirect_of_the_address_asked_again_gives_nothing(where):
    client = Client((302, where), (200, text_pdf(["Invoice " + ONE])))
    assert site._pdf_bytes(_page_with(client), pdf_url(), []) == b""
    assert len(client.asked) == 1


def test_an_answer_that_is_no_pdf_gives_nothing():
    client = Client((200, b"<html>no</html>"))
    assert site._pdf_bytes(_page_with(client), pdf_url(), []) == b""


# -- the browser's own copy ---------------------------------------------------------------

def test_what_a_press_wrote_is_deleted_and_nothing_else(tmp_path):
    old = tmp_path / "old.pdf"
    old.write_bytes(b"%PDF- old")
    before = site._entries(tmp_path)
    (tmp_path / "301234567890_x.pdf").write_bytes(b"%PDF- new")
    (tmp_path / "half.pdf.crdownload").write_bytes(b"%PDF")
    assert site._drop_browser_copies(tmp_path, before, wait_seconds=0.2) == 2
    assert list(tmp_path.iterdir()) == [old]


def test_an_exact_copy_of_the_bytes_taken_is_deleted_even_if_it_was_there(tmp_path):
    data = b"%PDF- the invoice"
    (tmp_path / "copy.pdf").write_bytes(data)
    before = site._entries(tmp_path)
    assert site._drop_browser_copies(tmp_path, before, data, wait_seconds=0.2) == 1
    assert list(tmp_path.iterdir()) == []


def test_no_folder_means_nothing_to_delete():
    assert site._drop_browser_copies(None, {}, b"x") == 0


def test_a_file_held_open_is_tried_again_and_then_deleted(tmp_path, monkeypatch):
    before = site._entries(tmp_path)
    held = tmp_path / "301234567890_x.pdf"
    held.write_bytes(b"%PDF- new")
    tries = []
    real = Path.unlink

    def unlink(self, *a, **k):
        tries.append(self.name)
        if len(tries) < 3:
            raise PermissionError("held by the browser")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(site, "sleep", lambda s: None)
    assert site._drop_browser_copies(tmp_path, before, wait_seconds=0.2) == 1
    assert len(tries) == 3 and not held.exists()


def test_a_file_that_stays_held_is_said_without_its_name(tmp_path, monkeypatch, caplog):
    before = site._entries(tmp_path)
    (tmp_path / "301234567890_0412001234567_20260315.pdf").write_bytes(b"%PDF- new")

    def unlink(self, *a, **k):
        raise PermissionError("held by the browser")
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(site, "RETRY_SECONDS", 0.3)
    caplog.set_level("INFO")
    assert site._drop_browser_copies(tmp_path, before, wait_seconds=0.2) == 0
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "1 file(s) the browser wrote for the press could not be deleted" in said
    assert "0412" not in said and "301234567890" not in said


def test_a_download_that_shows_late_is_waited_for(tmp_path, monkeypatch):
    before = site._entries(tmp_path)
    late = tmp_path / "late.pdf"
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) == 3:
            late.write_bytes(b"%PDF- late")
    monkeypatch.setattr(site, "sleep", sleep)
    assert site._drop_browser_copies(tmp_path, before, began=True) == 1
    assert not late.exists()


def test_two_invoices_of_one_date_and_kind_are_told_apart_in_the_pilot_report(
        run, monkeypatch, capsys):
    run.holder["tab"] = Tab([state((ONE, "03/15/2026", "$1.00"), (TWO, "03/15/2026", "$2.00"))])
    _taking(monkeypatch, lambda n: text_pdf(["Invoice " + (TWO if n == ONE else ONE),
                                              "Invoice date 03/15/2026"]))
    run("--pilot")
    said = capsys.readouterr().out
    assert "Needs attention:" in said, said[-3000:]
    attention = said[said.index("Needs attention:"):]
    assert "2026-03-15 Statement (1 of 2): " in attention
    assert "2026-03-15 Statement (2 of 2): " in attention
    assert ONE not in attention and TWO not in attention


# -- #286: what an address heard after the press is, for a failure file ----

def test_each_address_heard_is_named_by_its_kind_never_by_itself():
    from paperpull_core import words
    pdf = ("https://abc-docs-billing-123456789012-us-east-1.s3.us-east-1.amazonaws.com/pdfs/"
           "2026/March/f/301234567890_0412001234567_20260315.pdf?X-Amz-Signature=0a")
    kinds = {
        pdf: "invoice_pdf",
        "chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/index.html": "pdf_viewer",
        "https://www.republicservices.com/billing": "this_site",
        "https://example.com/x.pdf": "other_web",
        "chrome-extension://abcdefghijklmnopabcdefghijklmnop/x.html": "other",
        "data:application/pdf;base64,JVBERi0=": "other",
        "": "other",
        None: "other",
    }
    for url, kind in kinds.items():
        assert site.address_kind(url) == kind, url
    for name in set(kinds.values()) | {"tab_addresses", "inner_frames"}:
        for part in name.split("_"):
            assert words.shape(part) == part, name


UNFAMILIAR_PDF = (
    f"https://{HOST}/pdfs/2026/March/f/Example_Invoices_0320.pdf?signature=abc"
)
PAYMENT_API = "https://www.republicservices.com/aa/payment/api/v1/accounts/12/invoices/34/pdf"


@pytest.fixture
def payment_press(monkeypatch):
    """Hear synthetic responses through the listeners used by a real press."""
    pdf = text_pdf(["Invoice " + ONE])
    client = Client((200, pdf))
    listeners = {}

    class Events:
        def on(self, event, listener):
            listeners[self, event] = listener

        def remove_listener(self, event, listener):
            assert listeners.pop((self, event)) is listener

    class BillingTab(Tab, Events):
        def get_by_role(self, role, *, name, exact):
            assert (role, name, exact) == ("button", ONE, True)
            return SimpleNamespace(count=lambda: 1, is_visible=lambda: True,
                                   inner_text=lambda timeout: ONE)

    class Popup(Events):
        closed = False

        def opener(self):
            return page

        def is_closed(self):
            return self.closed

        def close(self):
            self.closed = True

    page = BillingTab([GOOD])
    page.context = Events()
    page.context.request = client
    monkeypatch.setattr(site, "_KEPT", {})

    def press(url, answer=None, *, api=PAYMENT_API, inner=False, own=None, extra=(),
              popup_inner=False, frameless=False, own_finishes=True, later=None, hooks=(), own_headers=None):
        popup = Popup()
        popup.url = url

        def make(data, *, status=200, frame_page=None, parent=None, raw=None, stall=False,
                 during=None):
            def body():
                if stall:
                    raise AssertionError("a body that never finishes was read")
                if during is not None:
                    during()
                if isinstance(data, Exception):
                    raise data
                return raw if raw is not None else json.dumps({"data": data}).encode()
            r = SimpleNamespace(
                url=api, status=status,
                request=SimpleNamespace(method="GET", is_navigation_request=lambda: False),
                headers={}, body=body)
            r.finish = stall is False
            if frameless:
                type(r).frame = property(lambda self: (_ for _ in ()).throw(RuntimeError("none")))
            else:
                r.frame = SimpleNamespace(page=frame_page or page, parent_frame=parent)
            return r

        pending = [(ms, fn) for ms, fn in hooks]
        original_wait = Tab.wait_for_timeout

        def wait_for_timeout(ms):
            original_wait(page, ms)
            for hook in list(pending):
                if page.waited >= hook[0]:
                    pending.remove(hook)
                    hook[1](popup)
        page.wait_for_timeout = wait_for_timeout
        page.waited = 0

        def deliver(a, **kw):
            r = make(a, **kw)
            listeners[page.context, "response"](r)
            listeners[page.context, "requestfinished"](r.request)
        if later is not None:
            pending.append((later, lambda _p, held=answer: deliver(
                held, parent=object() if inner else None)))
            answer = None

        def click(*args, **kwargs):
            for item in extra:
                r = make(**item)
                listeners[page.context, "response"](r)
                if r.finish:
                    listeners[page.context, "requestfinished"](r.request)
            if answer is not None:
                if frameless:
                    r = SimpleNamespace(
                        url=api, status=200, headers={},
                        request=SimpleNamespace(method="GET",
                                                is_navigation_request=lambda: False),
                        body=lambda: json.dumps({"data": answer}).encode())

                    class Frameless(SimpleNamespace):
                        @property
                        def frame(self):
                            raise RuntimeError("a service worker's answer has no frame")
                    r = Frameless(**r.__dict__)
                    listeners[page.context, "response"](r)
                else:
                    r = make(answer, parent=object() if inner else None,
                             frame_page=popup if popup_inner else None)
                    listeners[page.context, "response"](r)
                    listeners[page.context, "requestfinished"](r.request)
            if own is not None:
                request = SimpleNamespace(is_navigation_request=lambda: True)
                listeners[page.context, "response"](SimpleNamespace(
                    url=url, status=200, headers=own_headers or {}, request=request,
                    frame=SimpleNamespace(page=popup, parent_frame=None),
                    body=lambda: own))
                if own_finishes is True:
                    listeners[page.context, "requestfinished"](request)
                elif own_finishes is False:
                    press.on_own(lambda: listeners[page.context, "requestfinished"](request))
                else:
                    # Finishes once the run has waited this many milliseconds.
                    pending.append((own_finishes, lambda _p: listeners[
                        page.context, "requestfinished"](request)))
            listeners[page.context, "page"](popup)

        monkeypatch.setattr(site.pressing, "click", click)
        try:
            return site.take_invoice(page, ONE, "2026-03-15", staged=True)
        finally:
            assert popup.closed

    press.listeners = listeners
    press.page = page
    press.on_own = lambda done: None
    return press, client, pdf


def test_payment_service_can_name_a_pdf_without_the_invoice_in_its_name(payment_press):
    press, client, pdf = payment_press
    url = UNFAMILIAR_PDF
    assert not site.invoice_of_pdf_url(url)
    assert press(url, {"invoiceNumber": ONE.replace("-", ""), "url": url}, own=pdf) == pdf
    assert client.asked == []


def test_recorded_pdf_still_works_without_a_payment_answer(payment_press):
    press, _, pdf = payment_press
    assert press(pdf_url()) == pdf


@pytest.mark.parametrize("invoice,url,answer_url,api,matched", [
    (TWO, UNFAMILIAR_PDF, UNFAMILIAR_PDF, PAYMENT_API, False),
    (ONE, UNFAMILIAR_PDF, UNFAMILIAR_PDF + "x", PAYMENT_API, False),
    (ONE, UNFAMILIAR_PDF, UNFAMILIAR_PDF, PAYMENT_API.replace(
        "www.republicservices.com", "example.test"), False),
    (ONE, UNFAMILIAR_PDF.replace(HOST, "example.test"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace("https:", "http:"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace(HOST, "user:pass@" + HOST), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace(HOST, HOST + ":443"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF + "#page=2", None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace("/f/", "/f/deeper/"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace(".pdf", "%20.pdf"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace(HOST, HOST + "."), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace(".s3.us-east-1.", ".s3.us-west-2."), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace("/f/", "/f\\"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF.replace("/f/", "/f/\n"), None, PAYMENT_API, True),
    (ONE, UNFAMILIAR_PDF, UNFAMILIAR_PDF, PAYMENT_API.replace("/pdf", "/summary"), False),
    (int(ONE.replace("-", "")), UNFAMILIAR_PDF, UNFAMILIAR_PDF, PAYMENT_API, False),
])
def test_payment_answer_and_s3_pdf_address_must_both_match(
        payment_press, invoice, url, answer_url, api, matched):
    press, client, _ = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, {"invoiceNumber": invoice, "url": answer_url or url}, api=api)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["payment_response_matches"] is matched
    assert client.asked == []


def test_payment_answer_cannot_override_another_recorded_invoice(payment_press):
    press, client, _ = payment_press
    url = pdf_url(TWO)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, {"invoiceNumber": ONE, "url": url})
    assert stopped.value.reason == "the tab names another invoice"
    assert client.asked == []


def test_unfamiliar_pdf_without_an_answer_writes_only_safe_address_facts(payment_press, tmp_path):
    press, client, _ = payment_press
    url = UNFAMILIAR_PDF
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url)
    stop = stopped.value
    assert stop.reason == "the tab is not at a known pdf address"
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    contents = Path(out).read_text(encoding="utf-8")
    assert json.loads(contents)["extra"] == stop.facts == {
        "address_kind": {"other_web": True},
        "pdf_host_matches": True,
        "pdf_path_start_matches": True,
        "path_segments": 5,
        "file_name_ends_pdf": True,
        "file_name_has_invoice_number": False,
        "invoice_number_in_name": {"whole": False, "with_separator": False,
                                   "only_numbers": False,
                                   "inside_a_group": False, "only_together": False},
        "other_listed_invoice_in_address": False,
        "other_invoice_number_in_address": False,
        "download_name_refused": False,
        "payment_requests": {"seen": 0, "not_finished": 0, "failed": 0,
                             "names_another_invoice": 0, "unreadable": 0},
        "safe_address_shape": True,
        "folder_shapes": [
            {"kind": "recorded word", "length": 4, "numbers": 0, "letters": 4, "other": 0},
            {"kind": "year", "length": 4, "numbers": 4, "letters": 0, "other": 0},
            {"kind": "month name", "length": 5, "numbers": 0, "letters": 5, "other": 0},
            {"kind": "letters", "length": 1, "numbers": 0, "letters": 1, "other": 0}],
        "file_name_shape": [
            {"kind": "letters", "length": 7}, {"kind": "underline", "length": 1},
            {"kind": "letters", "length": 8}, {"kind": "underline", "length": 1},
            {"kind": "number", "length": 4}, {"kind": "point", "length": 1},
            {"kind": "letters", "length": 3}],
        "payment_response_matches": False,
        "payment_answer": {"seen": 0, "ok_status": 0, "unread": 0, "readable": 0, "data": 0,
                           "invoice_matches": 0, "invoice_same_number_other_form": 0,
                           "address_matches": 0,
                           "address_matches_without_query": 0,
                           "names_another_invoice": 0},
        "payment_requests_seen": {"tab": 0, "inner_frame": 0, "elsewhere": 0, "unknown": 0},
        "control": {},
    }
    for private in (url, HOST, BUCKET, "Example_Invoices_0320.pdf", ONE, ONE.replace("-", "")):
        assert private not in contents
    assert client.asked == []


def test_payment_answer_asked_by_a_frame_inside_the_page_still_vouches(payment_press):
    press, client, pdf = payment_press
    url = UNFAMILIAR_PDF
    assert press(url, {"invoiceNumber": ONE.replace("-", ""), "url": url}, inner=True,
                 own=pdf) == pdf
    assert client.asked == []


def test_a_frame_answer_for_another_invoice_or_address_vouches_for_nothing(payment_press):
    press, client, _ = payment_press
    url = UNFAMILIAR_PDF
    for answer in ({"invoiceNumber": TWO, "url": url},
                   {"invoiceNumber": ONE, "url": url + "&x=1"}):
        with pytest.raises(site.pressing.Stop) as stopped:
            press(url, answer, inner=True)
        assert stopped.value.facts["payment_response_matches"] is False
    assert client.asked == []


def test_failure_facts_say_how_far_the_payment_answer_got_and_hold_no_address(
        payment_press, tmp_path):
    press, _, _ = payment_press
    url = UNFAMILIAR_PDF
    # The right invoice, an address that differs only in its query.
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, {"invoiceNumber": ONE, "url": url.split("?")[0] + "?other=1"}, inner=True)
    facts = stopped.value.facts
    assert facts["payment_answer"] == {
        "seen": 1, "ok_status": 1, "unread": 0, "readable": 1, "data": 1, "invoice_matches": 1,
        "invoice_same_number_other_form": 0, "address_matches": 0, "address_matches_without_query": 1,
        "names_another_invoice": 0}
    assert facts["payment_requests_seen"] == {"tab": 0, "inner_frame": 1, "elsewhere": 0,
                                              "unknown": 0}
    out = app_mod.failure.write_failure(tmp_path, "run", "save the invoice",
                                        stopped.value.reason, extra=facts)
    contents = Path(out).read_text(encoding="utf-8")
    for private in (url, HOST, BUCKET, ONE, ONE.replace("-", ""), "other=1"):
        assert private not in contents


def test_no_payment_answer_is_counted_as_none_heard(payment_press):
    press, _, _ = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF)
    assert stopped.value.facts["payment_answer"]["seen"] == 0
    assert stopped.value.facts["payment_requests_seen"] == {
        "tab": 0, "inner_frame": 0, "elsewhere": 0, "unknown": 0}


GOOD_ANSWER = {"invoiceNumber": ONE.replace("-", ""), "url": UNFAMILIAR_PDF}


def test_a_vouched_address_the_browser_cannot_read_is_asked_once_and_saved(payment_press):
    press, client, pdf = payment_press
    got = press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True)
    assert got == pdf
    assert [(u, kw["max_redirects"]) for u, kw in client.asked] == [(UNFAMILIAR_PDF, 0)]


def test_an_address_the_payment_answer_did_not_vouch_for_is_never_asked(payment_press):
    press, client, _ = payment_press
    for answer in (None, {"invoiceNumber": TWO, "url": UNFAMILIAR_PDF},
                   {"invoiceNumber": ONE, "url": UNFAMILIAR_PDF + "&x=1"}):
        with pytest.raises(site.pressing.Stop):
            press(UNFAMILIAR_PDF, answer, inner=True)
    assert client.asked == []


def test_an_s3_shaped_address_alone_never_reaches_the_request():
    # The guard and the byte reader both need the vouching passed in.
    guard = site._exactly(UNFAMILIAR_PDF)
    assert not guard(UNFAMILIAR_PDF)
    assert site._exactly(UNFAMILIAR_PDF, True)(UNFAMILIAR_PDF)
    assert not site._exactly(UNFAMILIAR_PDF, True)(UNFAMILIAR_PDF + "x")
    assert site._pdf_bytes(_page_with(Client()), UNFAMILIAR_PDF, []) == b""


def test_a_redirect_or_a_non_pdf_answer_from_a_vouched_address_gives_nothing(payment_press):
    press, client, _ = payment_press
    for answer in ((302, "https://example.test/elsewhere"), (200, b"<html>not a pdf</html>"),
                   (403, b"")):
        client.answers[:] = [answer]
        with pytest.raises(site.pressing.Stop) as stopped:
            press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True)
        assert stopped.value.reason == "the answer the browser had could not be read"
    assert len(client.asked) == 3 and all(kw["max_redirects"] == 0 for _, kw in client.asked)


def test_a_recorded_address_is_still_asked_again_when_the_browsers_answer_is_unreadable(
        payment_press):
    press, client, pdf = payment_press
    url = pdf_url()
    assert press(url) == pdf
    assert [u for u, _ in client.asked] == [url]


def test_a_popup_frames_answer_counts(payment_press):
    press, client, pdf = payment_press
    assert press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True, popup_inner=True, own=pdf) == pdf
    assert client.asked == []


def test_a_service_workers_answer_is_counted_and_never_vouches(payment_press):
    press, _, _ = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, frameless=True)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    facts = stopped.value.facts
    assert facts["payment_requests_seen"] == {
        "tab": 0, "inner_frame": 0, "elsewhere": 0, "unknown": 1}
    assert facts["payment_response_matches"] is False


def test_a_non_200_answer_and_malformed_answers_vouch_for_nothing(payment_press):
    press, client, _ = payment_press
    for item in ({"data": GOOD_ANSWER, "status": 404},
                 {"data": None, "raw": b"not json"},
                 {"data": None, "raw": b"[1, 2]"},
                 {"data": None, "raw": b'{"data": "x"}'},
                 {"data": None, "raw": b'{"data": {"invoiceNumber": 5, "url": 7}}'}):
        with pytest.raises(site.pressing.Stop) as stopped:
            press(UNFAMILIAR_PDF, extra=[item])
        assert stopped.value.facts["payment_response_matches"] is False
    assert client.asked == []


def test_a_stalled_first_answer_is_skipped_and_a_matching_one_vouches(payment_press):
    press, client, pdf = payment_press
    got = press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True, own=pdf,
                extra=[{"data": GOOD_ANSWER, "stall": True}])
    assert got == pdf
    assert client.asked == []


def test_a_stalled_only_answer_is_unread_and_vouches_for_nothing(payment_press):
    press, client, _ = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, extra=[{"data": GOOD_ANSWER, "stall": True}])
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["payment_answer"]["unread"] == 1
    assert stopped.value.facts["payment_answer"]["readable"] == 0
    assert stopped.value.facts["payment_response_matches"] is False
    assert client.asked == []


def test_counts_come_from_one_snapshot_when_an_answer_arrives_during_a_read():
    answers = []

    def body_of(data, during=None):
        def body():
            if during:
                during()
            return json.dumps({"data": data}).encode()
        return body
    late = SimpleNamespace(status=200, body=body_of(GOOD_ANSWER))
    first = SimpleNamespace(status=200, body=body_of(
        {"invoiceNumber": TWO, "url": UNFAMILIAR_PDF}, lambda: answers.append(late)))
    answers.append(first)
    got = site._payment_check(answers, UNFAMILIAR_PDF, ONE.replace("-", ""))
    assert len(answers) == 2
    assert got["seen"] == 1 and got["ok_status"] == 1 and got["vouched"] is False


def test_unfinished_answers_are_never_read_by_the_check():
    def never():
        raise AssertionError("read")
    stalled = SimpleNamespace(status=200, body=never)
    got = site._payment_check([stalled], UNFAMILIAR_PDF, "1", lambda r: False)
    assert got["unread"] == 1 and got["vouched"] is False


def test_an_answer_from_an_unrelated_tab_is_counted_elsewhere_and_never_vouches(payment_press):
    press, client, _ = payment_press
    other = SimpleNamespace(opener=lambda: None)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, extra=[{"data": GOOD_ANSWER, "frame_page": other}])
    facts = stopped.value.facts
    assert facts["payment_requests_seen"]["elsewhere"] == 1
    assert facts["payment_answer"]["seen"] == 0
    assert facts["payment_response_matches"] is False


def test_every_reason_this_fix_adds_is_written_to_the_failure_file(payment_press, tmp_path):
    press, client, _ = payment_press
    client.answers[:] = [(404, b"")]
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True)
    stop = stopped.value
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    written = json.loads(Path(out).read_text(encoding="utf-8"))
    assert written["reason"] == "the answer the browser had could not be read"
    assert written["step"] != "unnamed step"


def test_a_payment_answer_arriving_after_the_tab_settled_is_waited_for(payment_press):
    press, client, pdf = payment_press
    # Later than the settle time and the old three second wait.
    assert press(UNFAMILIAR_PDF, GOOD_ANSWER, inner=True, own=pdf, later=7000) == pdf
    assert client.asked == []


def test_a_payment_answer_that_never_comes_stops_after_the_bound(payment_press):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=60000)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["payment_answer"]["seen"] == 0
    assert client.asked == []


def _second_address(popup):
    popup.url = UNFAMILIAR_PDF.replace("Example_Invoices_0320", "Elsewhere")


def _sign_in_address(popup):
    popup.url = "https://www.republicservices.com/login?next=1"


def test_a_second_address_during_the_wait_stops_the_run(payment_press):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=8000,
              hooks=[(7000, _second_address)])
    assert stopped.value.reason == "the tab did not go to one address"
    assert client.asked == []


def test_a_sign_in_page_during_the_wait_stops_the_run_and_takes_nothing(payment_press):
    press, client, pdf = payment_press
    with pytest.raises((site.SessionExpired, site.pressing.Stop)):
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=8000, hooks=[(7000, _sign_in_address)])
    assert client.asked == []


def test_a_second_tab_during_the_wait_stops_the_run(payment_press):
    press, client, pdf = payment_press

    def second_tab(popup):
        other = type(popup)()
        other.url = UNFAMILIAR_PDF
        press.listeners[press.page.context, "page"](other)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=8000, hooks=[(7000, second_tab)])
    assert stopped.value.reason == "the press did not open one tab"
    assert client.asked == []


def test_two_downloads_during_the_wait_stop_the_run(payment_press):
    press, client, pdf = payment_press

    def downloads(popup):
        for _ in range(2):
            press.listeners[press.page, "download"](SimpleNamespace(cancel=lambda: None))
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=8000, hooks=[(7000, downloads)])
    assert stopped.value.reason == "the press began more than one download"
    assert client.asked == []


def test_the_tabs_own_pdf_answer_that_never_finishes_is_not_read_but_asked_again(payment_press):
    press, client, pdf = payment_press
    assert press(UNFAMILIAR_PDF, GOOD_ANSWER, own=b"never read", own_finishes=False) == pdf
    assert [u for u, _ in client.asked] == [UNFAMILIAR_PDF]


def test_a_recorded_address_whose_answer_never_finishes_still_falls_back(payment_press):
    press, client, pdf = payment_press
    url = pdf_url()
    assert press(url, own=b"%PDF- stalled", own_finishes=False) == pdf
    assert [u for u, _ in client.asked] == [url]


def test_every_count_agrees_when_two_answers_match_an_address_the_guard_rejects(payment_press):
    press, _, _ = payment_press
    url = UNFAMILIAR_PDF + "#page=2"
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, {"invoiceNumber": ONE, "url": url}, extra=[{"data": {
            "invoiceNumber": ONE, "url": url}}])
    got = stopped.value.facts["payment_answer"]
    assert got["seen"] == got["ok_status"] == got["readable"] == got["data"] == 2
    assert got["invoice_matches"] == got["address_matches"] == 2


def _old_tab():
    """A tab the billing page opened some time ago, never this press's."""
    return SimpleNamespace(opener=lambda: _old_tab.page, url=UNFAMILIAR_PDF)


def test_an_older_tab_of_the_page_cannot_supply_the_proof(payment_press):
    press, client, pdf = payment_press
    _old_tab.page = press.page
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, None, own=pdf,
              extra=[{"data": GOOD_ANSWER, "frame_page": _old_tab()}])
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["payment_answer"]["seen"] == 0
    assert client.asked == []


def test_a_second_tab_while_the_address_is_asked_again_discards_the_pdf(payment_press):
    press, client, pdf = payment_press
    real_get = client.get

    def get(url, **kw):
        press.listeners[press.page.context, "page"](SimpleNamespace(
            opener=lambda: press.page, is_closed=lambda: False, close=lambda: None,
            on=lambda *a: None, url=url))
        return real_get(url, **kw)
    client.get = get
    with pytest.raises(site.pressing.Stop) as stopped:
        press(pdf_url())
    assert stopped.value.reason == "the press did not open one tab"


@pytest.mark.parametrize("spelled,matches", [
    (ONE, True), (ONE.replace("-", ""), True), (ONE + "-R", False),
    (ONE.replace("-", "") + "R", False), (" " + ONE + " ", True)])
def test_the_payment_answers_invoice_is_the_number_or_its_digits_and_nothing_else(
        payment_press, spelled, matches):
    press, client, pdf = payment_press
    answer = {"invoiceNumber": spelled, "url": UNFAMILIAR_PDF}
    if matches:
        assert press(UNFAMILIAR_PDF, answer, inner=True) == pdf
    else:
        with pytest.raises(site.pressing.Stop) as stopped:
            press(UNFAMILIAR_PDF, answer, inner=True)
        assert stopped.value.facts["payment_response_matches"] is False
        got = stopped.value.facts["payment_answer"]
        assert got["invoice_matches"] == 0
        assert got["invoice_same_number_other_form"] == 1
        assert client.asked == []


def test_an_unfinished_answer_declaring_too_much_ends_the_attempt_with_no_request(
        payment_press):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop):
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, own_finishes=False,
              own_headers={"content-length": str(10 ** 10)})
    assert client.asked == []


def test_a_slow_pdf_at_a_recorded_address_is_waited_for_before_asking_again(payment_press):
    press, client, pdf = payment_press
    url = pdf_url()
    assert press(url, own=pdf, own_finishes=2000) == pdf
    assert client.asked == []


def test_the_billing_tab_on_the_sign_in_page_during_the_wait_is_signed_out(payment_press):
    press, client, pdf = payment_press

    def sign_out(popup):
        press.page.url = "https://www.republicservices.com/login?x=1"
    with pytest.raises(site.SessionExpired):
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, later=8000, hooks=[(7000, sign_out)])
    assert client.asked == []


def test_a_slow_pdf_is_still_taken_when_asking_again_is_refused(payment_press):
    press, client, pdf = payment_press
    client.answers = [(403, b"expired")]
    assert press(pdf_url(), own=pdf, own_finishes=9000) == pdf
    assert len(client.asked) == 1


def test_a_pdf_that_finishes_while_the_address_is_asked_again_is_taken(payment_press):
    press, client, pdf = payment_press
    client.answers = [(403, b"expired")]
    asked = client.get

    def get(url, **kw):
        finish[0]()
        return asked(url, **kw)
    finish = [lambda: None]
    client.get = get
    press.on_own = lambda done: finish.__setitem__(0, done)
    assert press(pdf_url(), own=pdf, own_finishes=False) == pdf
    assert len(client.asked) == 1


def test_a_download_is_not_waited_for_before_asking_again(payment_press):
    press, client, pdf = payment_press
    began = lambda popup: press.listeners[popup, "download"](SimpleNamespace(cancel=lambda: None))
    assert press(pdf_url(), own=pdf, own_finishes=False, hooks=[(0, began)]) == pdf
    assert len(client.asked) == 1
    assert press.page.waited < site.PDF_FINISH_WAIT_MS


def test_a_tab_pdf_beside_a_download_is_taken_when_asking_again_is_refused(payment_press):
    press, client, pdf = payment_press
    client.answers = [(403, b"expired")]
    began = lambda popup: press.listeners[press.page, "download"](SimpleNamespace(cancel=lambda: None))
    assert press(pdf_url(), own=pdf, own_finishes=3000, hooks=[(0, began)]) == pdf


def test_a_pdf_that_never_finishes_is_given_up_when_asking_again_is_refused(payment_press):
    press, client, pdf = payment_press
    client.answers = [(403, b"expired")]
    with pytest.raises(site.pressing.Stop) as stopped:
        press(pdf_url(), own=pdf, own_finishes=False)
    assert stopped.value.reason == "the address held no pdf"
    assert len(client.asked) == 1


def test_a_payment_answer_after_its_one_deadline_does_not_count(payment_press):
    press, client, pdf = payment_press
    # The payment wait ends ten seconds after the settle, and a PDF answer
    # that never finishes keeps the run waiting longer. An answer in that
    # extra time came too late.
    with pytest.raises(site.pressing.Stop) as stopped:
        press(UNFAMILIAR_PDF, GOOD_ANSWER, own=pdf, own_finishes=False, later=13000)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert client.asked == []


@pytest.mark.parametrize("read,want", [
    (["A", "", False], {"link": True, "button": False, "in_form": False, "submit_type": False}),
    (["BUTTON", "", True], {"link": False, "button": True, "in_form": True, "submit_type": True}),
    (["BUTTON", "button", True], {"link": False, "button": True, "in_form": True,
                                  "submit_type": False}),
    (["INPUT", "submit", False], {"link": False, "button": False, "in_form": False,
                                  "submit_type": True}),
])
def test_the_kind_of_control_pressed_is_counted_for_a_failure_file(read, want):
    link = SimpleNamespace(evaluate=lambda js: read)
    assert site._control_facts(link) == want
    assert site._control_facts(SimpleNamespace()) == {}


# -- an address whose file name holds the number whole (#286, 0.79.0) ----------------

DIGITS = ONE.replace("-", "")
TWO_ROWS = state([ONE, "03/15/2026", "$123.45"], [TWO, "02/15/2026", "$118.20"])


def named_pdf(name="301234567890_%s_0320.pdf" % DIGITS, folder="docs/2026/03/f", host=HOST,
              tail="?X-Amz-Signature=0a1b2c"):
    """An address in a folder the recording never showed, as many path
    segments as the tester's."""
    return "https://%s/%s/%s%s" % (host, folder, name, tail)


@pytest.mark.parametrize("url", [
    named_pdf(),
    named_pdf("%s.pdf" % DIGITS),
    named_pdf("301234567890_%s.pdf" % ONE),
    named_pdf("301234567890-%s-20260315.pdf" % ONE),
    named_pdf("301234567890_%s_20260315.pdf" % DIGITS, folder="pdfs/2026/03/f"),
    named_pdf(folder="pdfs/2026/Mar/f"),
    named_pdf(folder="docs/%s-R" % ONE),
])
def test_a_number_whole_in_the_file_name_is_enough_in_any_folder(payment_press, url):
    press, client, pdf = payment_press
    assert not site.invoice_of_pdf_url(url)
    press.page.states = [TWO_ROWS]
    assert press(url) == pdf
    # Asked once, that exact address, and no redirect followed.
    assert [(u, kw["max_redirects"]) for u, kw in client.asked] == [(url, 0)]
    # None of the ten seconds for a payment answer is spent.
    assert press.page.waited < site.PAYMENT_FINISH_WAIT_MS


def test_a_named_address_is_read_from_the_tabs_own_answer_first(payment_press):
    press, client, pdf = payment_press
    assert press(named_pdf(), own=pdf) == pdf
    assert client.asked == []


@pytest.mark.parametrize("name,how", [
    ("301234567890_9%s.pdf" % DIGITS, "inside_a_group"),
    ("301234567890_%s0.pdf" % DIGITS, "inside_a_group"),
    ("301234567890_9%s.pdf" % ONE, "only_together"),
    ("301234567890_%s0.pdf" % ONE, "only_together"),
    ("301234567890_%s.pdf" % ONE.replace("-", "_"), "only_together"),
    ("301234567890_%s_%s.pdf" % (DIGITS[:6], DIGITS[6:]), "only_together"),
    ("301234567890_0320.pdf", None),
    ("%s_%s.pdf" % (DIGITS, DIGITS), "whole"),
])
def test_a_number_not_whole_in_the_file_name_is_refused_and_told_apart(
        payment_press, name, how):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(name), own=pdf)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    held = stopped.value.facts["invoice_number_in_name"]
    assert sorted(k for k, v in held.items() if v) == sorted(
        ([how] if how else []) + ["only_numbers"])
    assert client.asked == []


def test_a_number_whole_only_in_a_folder_is_refused(payment_press):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf("301234567890_0320.pdf", folder="docs/%s" % DIGITS), own=pdf)
    assert stopped.value.facts["folder_shapes"][1]["kind"] == "invoice number"
    assert client.asked == []


@pytest.mark.parametrize("url", [
    named_pdf("301234567890_%s_%s.pdf" % (DIGITS, TWO.replace("-", ""))),
    named_pdf("301234567890_%s_%s.pdf" % (DIGITS, TWO)),
    named_pdf(folder="docs/%s" % TWO),
    named_pdf(folder="docs/%s/%s" % tuple(TWO.split("-"))),
    named_pdf(tail="?name=%s&X-Amz-Signature=0a" % TWO),
    named_pdf(tail="?name=0412%2D001234568&X-Amz-Signature=0a"),
])
def test_an_address_that_holds_another_listed_invoices_number_is_refused(payment_press, url):
    press, client, pdf = payment_press
    press.page.states = [TWO_ROWS]
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, own=pdf)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["other_listed_invoice_in_address"] is True
    assert client.asked == []


@pytest.mark.parametrize("url", [
    named_pdf(host="example.test"),
    named_pdf(host=HOST + ".example.net"),
    named_pdf(host=HOST.replace(".s3.us-east-1.", ".s3.us-west-2.")),
    named_pdf(host=HOST + ":443"),
    named_pdf(host="user:pass@" + HOST),
    named_pdf().replace("https:", "http:"),
    named_pdf() + "#page=2",
    named_pdf("301234567890_%s.html" % DIGITS),
    named_pdf("301234567890 %s.pdf" % DIGITS),
    named_pdf("301234567890%%20%s.pdf" % DIGITS),
    named_pdf(folder="docs/../f"),
    named_pdf(folder="a/b/c/d/e"),
])
def test_the_number_whole_is_not_enough_off_a_safe_address(payment_press, url):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, own=pdf)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["safe_address_shape"] is False
    assert client.asked == []


def test_a_second_address_after_a_named_one_stops_the_run(payment_press):
    press, client, pdf = payment_press

    def elsewhere(popup):
        popup.url = named_pdf("301234567890_%s_0321.pdf" % DIGITS)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, own_finishes=4000, hooks=[(3000, elsewhere)])
    assert stopped.value.reason == "the tab did not go to one address"
    assert client.asked == []


def test_a_second_address_while_a_named_one_is_asked_again_discards_the_pdf(payment_press):
    press, client, pdf = payment_press
    real_get = client.get

    def get(url, **kw):
        press.listeners[press.page.context, "request"](SimpleNamespace(
            url=named_pdf("301234567890_%s_0321.pdf" % DIGITS), is_navigation_request=lambda: True,
            frame=None))
        return real_get(url, **kw)
    client.get = get
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf())
    assert stopped.value.reason == "the tab did not go to one address"


@pytest.mark.parametrize("answer", [
    (302, named_pdf("301234567890_%s_0321.pdf" % DIGITS)), (302, "https://example.test/elsewhere"),
    (200, b"<html>not a pdf</html>"), (403, b"")])
def test_a_redirect_or_no_pdf_from_a_named_address_gives_nothing(payment_press, caplog, answer):
    press, client, _ = payment_press
    client.answers[:] = [answer]
    with caplog.at_level("DEBUG"), pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf())
    assert stopped.value.reason == "the answer the browser had could not be read"
    assert [(u, kw["max_redirects"]) for u, kw in client.asked] == [(named_pdf(), 0)]
    told = caplog.text + str(stopped.value) + repr(stopped.value.facts)
    for private in (HOST, "X-Amz", "0a1b2c", DIGITS):
        assert private not in told


def test_an_error_of_the_one_re_ask_never_says_the_address(payment_press, caplog):
    press, client, _ = payment_press

    def get(url, **kw):
        raise RuntimeError("could not get " + url)
    client.get = get
    with caplog.at_level("DEBUG"), pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf())
    assert "asking the invoice's address again failed" in caplog.text
    for private in (HOST, "X-Amz", "0a1b2c", DIGITS):
        assert private not in caplog.text + str(stopped.value)


@pytest.mark.parametrize("spelled", [TWO, ONE + "-R"])
def test_a_payment_answer_that_gives_a_named_address_to_another_invoice_wins(
        payment_press, tmp_path, spelled):
    press, client, pdf = payment_press
    for said in (named_pdf(), named_pdf(tail="?X-Amz-Signature=ff")):
        with pytest.raises(site.pressing.Stop) as stopped:
            press(named_pdf(), {"invoiceNumber": spelled, "url": said}, own=pdf)
        stop = stopped.value
        assert stop.reason == "the payment answer names another invoice"
        assert stop.facts["payment_answer"]["names_another_invoice"] == 1
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    assert json.loads(Path(out).read_text(encoding="utf-8"))["reason"] == stop.reason
    assert client.asked == []


def test_a_payment_answer_for_another_invoice_is_weighed_after_the_wait_too(payment_press):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), {"invoiceNumber": TWO, "url": named_pdf()}, own=pdf,
              own_finishes=4000, later=3000)
    assert stopped.value.reason == "the payment answer names another invoice"
    assert client.asked == []


@pytest.mark.parametrize("spelled", [TWO, TWO.replace("-", ""), int(TWO.replace("-", ""))])
def test_a_payment_answer_for_another_invoice_at_any_address_stops_a_named_one(
        payment_press, spelled):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), {"invoiceNumber": spelled, "url": UNFAMILIAR_PDF}, own=pdf)
    assert stopped.value.reason == "the payment answer names another invoice"
    assert client.asked == []


def test_a_payment_answer_for_this_invoice_at_another_address_leaves_a_named_one(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), {"invoiceNumber": int(DIGITS), "url": UNFAMILIAR_PDF},
                 own=pdf) == pdf


def test_the_same_pdf_at_a_named_address_is_never_kept_for_two_invoices(payment_press):
    import hashlib
    press, _, pdf = payment_press
    site._KEPT[hashlib.sha256(pdf).hexdigest()] = TWO
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf)
    assert stopped.value.reason == "the pdf is another invoice's"


def test_the_failure_file_keeps_every_shape_word_and_no_value(tmp_path):
    from paperpull_core.words import shape_tree, words_for
    folders = ["", "pdfs", "2026", "March", "march", "Mar", "03", "77123", "secretword",
               "Acme-77", ONE, DIGITS]
    names = ["Customer_%s-20260315.a%%b.pdf" % DIGITS, "Customer.%s.pdf" % ONE,
             "%s-R.pdf" % ONE, "301234567890_%s_%s.pdf" % (TWO, ONE),
             "9%s.pdf" % DIGITS, "%s_%s.pdf" % (DIGITS[:4], DIGITS[4:])]
    kinds = set()
    for name in names:
        facts = site._pdf_address_facts(
            "https://%s/%s/%s?X-Amz-Signature=0a1b2c" % (HOST, "/".join(folders), name),
            ONE, False, site._payment_check([], "", DIGITS), {"tab": 0}, {"link": True}, (TWO,),
            {"seen": 1, "not_finished": 1, "failed": 1, "names_another_invoice": 0,
             "unreadable": 0})
        assert shape_tree(facts, words_for("Republic Services"), full_list=True) == facts
        out = app_mod.failure.write_failure(tmp_path, "run", "save the invoice",
                                            "the tab is not at a known pdf address",
                                            provider="Republic Services", extra=facts)
        contents = Path(out).read_text(encoding="utf-8")
        assert json.loads(contents)["extra"] == facts
        for private in ("77123", "secretword", "Acme", "Customer", ONE, DIGITS, "20260315",
                        HOST, "X-Amz", "0a1b2c"):
            assert private not in contents
        kinds |= {p["kind"] for p in facts["folder_shapes"] + facts["file_name_shape"]}
    assert kinds == {
        "empty", "recorded word", "year", "month name", "month name other letters",
        "month in three letters", "month number", "number", "letters", "other",
        "invoice number", "underline", "minus", "point", "percent"}


# -- a number that is another document's, or not the only one ------------------------

@pytest.mark.parametrize("name,runs", [
    ("Bill_%s_20260315.pdf" % DIGITS, ["letters", "underline", "invoice number", "underline",
                                       "number"]),
    ("Bill_%s_20261216-R.pdf" % DIGITS, ["letters", "underline", "invoice number", "underline",
                                         "number", "minus", "letters"]),
    ("301234567890_REV_%s_20260315.pdf" % DIGITS, [
        "number", "underline", "letters", "underline", "invoice number", "underline", "number"]),
    ("301234567890_%s_R_20260315.pdf" % DIGITS, [
        "number", "underline", "invoice number", "underline", "letters", "underline", "number"]),
    ("301234567890_%s_20260315_reversal.pdf" % DIGITS, [
        "number", "underline", "invoice number", "underline", "number", "underline", "letters"]),
    ("%s-R.pdf" % ONE, ["number", "minus", "number", "minus", "letters"]),
    ("%sR.pdf" % DIGITS, ["invoice number", "letters"]),
    ("R%s.pdf" % DIGITS, ["letters", "invoice number"]),
    ("%s.1.pdf" % DIGITS, ["invoice number", "point", "number"]),
])
def test_a_letter_anywhere_in_the_name_is_refused_and_the_file_shows_its_shape(
        payment_press, tmp_path, name, runs):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(name), own=pdf)
    stop = stopped.value
    assert stop.reason == "the tab is not at a known pdf address"
    assert stop.facts["invoice_number_in_name"]["only_numbers"] is False
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason,
                                        provider="Republic Services", extra=stop.facts)
    contents = Path(out).read_text(encoding="utf-8")
    shape = json.loads(contents)["extra"]["file_name_shape"]
    assert [p["kind"] for p in shape] == runs + ["point", "letters"]
    assert sum(p["length"] for p in shape) == len(name)
    for private in (DIGITS, ONE, "Bill", "reversal", "20260315"):
        assert private not in contents
    assert client.asked == []


UNLISTED = "0412-001230000"


@pytest.mark.parametrize("url", [
    named_pdf("301234567890_%s_%s.pdf" % (UNLISTED, ONE)),
    named_pdf("301234567890_%s_%s.pdf" % (UNLISTED.replace("-", ""), ONE)),
    named_pdf("301234567890_%s_%s.pdf" % (UNLISTED, DIGITS)),
    named_pdf("301234567890_%s_%s.pdf" % (DIGITS, UNLISTED.replace("-", ""))),
    named_pdf("%s_%s.pdf" % (UNLISTED.replace("-", "_"), DIGITS)),
    named_pdf(folder="docs/%s" % UNLISTED),
    named_pdf(folder="docs/x%s/f" % UNLISTED.replace("-", "")),
])
def test_another_number_of_an_invoices_shape_is_refused_listed_or_not(payment_press, url):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(url, own=pdf)
    assert stopped.value.reason == "the tab is not at a known pdf address"
    assert stopped.value.facts["other_invoice_number_in_address"] is True
    assert stopped.value.facts["other_listed_invoice_in_address"] is False
    assert client.asked == []


# -- a payment request that was heard (#286) -----------------------------------------

def _asks(press, when, *, answer=None, answers_at=None, fails_at=None, frameless=False,
          broken=False, status=200):
    """Hooks for a payment request the page makes at `when`, answered with
    `answer` at `answers_at`, failing at `fails_at`, or else never over."""
    listeners, context = press.listeners, press.page.context

    class Event(SimpleNamespace):
        @property
        def frame(self):
            if frameless:
                raise RuntimeError("a service worker's has no frame")
            return SimpleNamespace(page=press.page, parent_frame=None)

    def body():
        if broken:
            raise RuntimeError("gone")
        return json.dumps({"data": answer}).encode()
    request = Event(method="GET", url=PAYMENT_API, is_navigation_request=lambda: False)
    response = Event(url=PAYMENT_API, status=status, request=request, headers={}, body=body)
    hooks = [(when, lambda _p: listeners[context, "request"](request))]
    if answers_at is not None:
        hooks += [(answers_at, lambda _p: listeners[context, "response"](response)),
                  (answers_at, lambda _p: listeners[context, "requestfinished"](request))]
    if fails_at is not None:
        hooks.append((fails_at, lambda _p: listeners[context, "requestfailed"](request)))
    return hooks


MINE = {"invoiceNumber": ONE, "url": "https://example.test/elsewhere"}
OTHERS = {"invoiceNumber": TWO, "url": "https://example.test/elsewhere"}


def test_a_payment_request_heard_is_waited_for_and_then_the_name_decides(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), own=pdf, hooks=_asks(press, 500, answer=MINE, answers_at=7000)) == pdf
    assert 7000 <= press.page.waited < 8000


@pytest.mark.parametrize("frameless", [False, True])
def test_a_slow_payment_answer_for_another_invoice_stops_a_named_one(payment_press, frameless):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, hooks=_asks(press, 500, answer=OTHERS, answers_at=7000,
                                                frameless=frameless))
    assert stopped.value.reason == "the payment answer names another invoice"
    assert stopped.value.facts["payment_requests"] == {
        "seen": 1, "not_finished": 0, "failed": 0, "names_another_invoice": 1, "unreadable": 0}
    assert client.asked == []


@pytest.mark.parametrize("fails_at,failed", [(None, 0), (3000, 1)])
def test_a_payment_request_that_never_finishes_stops_a_named_one(
        payment_press, tmp_path, fails_at, failed):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, hooks=_asks(press, 500, fails_at=fails_at))
    stop = stopped.value
    assert stop.reason == "the payment answer did not finish"
    assert stop.facts["payment_requests"] == {
        "seen": 1, "not_finished": 1, "failed": failed, "names_another_invoice": 0,
        "unreadable": 0}
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    written = json.loads(Path(out).read_text(encoding="utf-8"))
    assert (written["reason"], written["extra"]) == (stop.reason, stop.facts)
    # One deadline for the press, and the settling before it.
    assert press.page.waited <= site.PAYMENT_FINISH_WAIT_MS + 2500
    assert client.asked == []


def test_a_payment_answer_that_cannot_be_read_stops_a_named_one(payment_press, tmp_path):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, hooks=_asks(press, 500, answers_at=3000, broken=True))
    stop = stopped.value
    assert stop.reason == "the payment answer could not be read"
    assert stop.facts["payment_requests"]["unreadable"] == 1
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    assert json.loads(Path(out).read_text(encoding="utf-8"))["reason"] == stop.reason
    assert client.asked == []


def test_a_payment_service_that_answers_with_an_error_leaves_the_name_to_decide(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), own=pdf,
                 hooks=_asks(press, 500, answers_at=3000, status=500)) == pdf


def test_a_payment_request_made_while_the_pdf_is_read_is_waited_for(payment_press):
    press, client, pdf = payment_press
    real_get = client.get

    def get(url, **kw):
        for _, fire in _asks(press, 0):
            fire(None)
        return real_get(url, **kw)
    client.get = get
    # The request heard during the ask never finishes, so nothing is kept.
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf())
    assert stopped.value.reason == "the payment answer did not finish"
    assert stopped.value.facts["payment_requests"]["not_finished"] == 1


def test_a_payment_answer_heard_while_the_tab_closes_is_weighed(payment_press, monkeypatch):
    press, _, pdf = payment_press
    real = site._close_all

    def close(pages):
        done = real(pages)
        if (press.page.context, "request") in press.listeners and not fired:
            fired.append(1)
            for _, fire in _asks(press, 0, answer=OTHERS, answers_at=0):
                fire(None)
        return done
    fired = []
    monkeypatch.setattr(site, "_close_all", close)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf)
    assert fired and stopped.value.reason == "the payment answer names another invoice"


def test_a_second_tab_while_the_tab_closes_stops_the_run(payment_press, monkeypatch):
    press, _, pdf = payment_press
    real = site._close_all

    def close(pages):
        done = real(pages)
        if len(pages) == 1 and (press.page.context, "page") in press.listeners:
            press.listeners[press.page.context, "page"](SimpleNamespace(
                opener=lambda: press.page, is_closed=lambda: True, on=lambda *a: None,
                url=named_pdf()))
        return done
    monkeypatch.setattr(site, "_close_all", close)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf)
    assert stopped.value.reason == "the press did not open one tab"


def test_a_payment_request_of_an_unrelated_tab_is_not_waited_for(payment_press):
    press, _, pdf = payment_press
    other = SimpleNamespace(opener=lambda: None)
    request = SimpleNamespace(method="GET", url=PAYMENT_API, is_navigation_request=lambda: False,
                              frame=SimpleNamespace(page=other, parent_frame=None))
    assert press(named_pdf(), own=pdf, hooks=[
        (500, lambda _p: press.listeners[press.page.context, "request"](request))]) == pdf
    assert press.page.waited < 5000


def test_a_vouched_address_whose_name_holds_the_number_needs_no_other_answer(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), {"invoiceNumber": ONE, "url": named_pdf()}, own=pdf,
                 hooks=_asks(press, 500)) == pdf


# -- the file name a signed address gives the download -------------------------------

def _disposed(value):
    from urllib.parse import quote
    return named_pdf(tail="?response-content-disposition=%s&X-Amz-Signature=0a" % quote(value))


OTHER_NAMES = [
    'attachment; filename="%s-R.pdf"' % ONE, "inline; filename=%s_CR.PDF" % DIGITS,
    "attachment; filename*=UTF-8''%s%%2DR.pdf" % ONE,
    'attachment; filename="%s.pdf"; filename*=UTF-8%s-R.pdf' % (ONE, "''" + ONE),
    'attachment; filename="ACME \\"North\\" %s-R.pdf"' % ONE,
    'attachment; filename="Bill_%s_20261216-R.pdf"' % DIGITS,
    'attachment; filename*0="%s"; filename*1="-R.pdf"' % ONE,
    'attachment; filename="%s.pdf"' % UNLISTED, "attachment; filename=%s" % UNLISTED,
    'attachment; filename="%s.pdf"' % UNLISTED.replace("-", " "),
    "attachment; filename=%s_%s.pdf" % (UNLISTED.replace("-", ""), DIGITS),
]
FINE_NAMES = [
    'attachment; filename="Example_Invoices_0320.pdf"', "inline", "attachment",
    'attachment; filename="%s.pdf"' % ONE, "attachment; filename=%s.PDF" % DIGITS,
    'attachment; filename="301234567890_%s_20260315.pdf"' % DIGITS,
    'attachment; filename="%s.pdf"; filename*=UTF-8%s.pdf' % (ONE, "''" + ONE),
]


def _refused_for_its_download_name(stop, reason, tmp_path):
    assert stop.reason == reason
    assert stop.facts["download_name_refused"] is True
    out = app_mod.failure.write_failure(tmp_path, "run", stop.step, stop.reason, extra=stop.facts)
    contents = Path(out).read_text(encoding="utf-8")
    assert json.loads(contents)["extra"] == stop.facts
    assert json.loads(contents)["reason"] == reason
    for private in (ONE, DIGITS, UNLISTED, UNLISTED.replace("-", ""), "filename", "ACME"):
        assert private not in contents + str(stop)


@pytest.mark.parametrize("value", OTHER_NAMES)
def test_a_signed_download_name_of_another_document_is_refused(payment_press, tmp_path, value):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(_disposed(value), own=pdf)
    _refused_for_its_download_name(
        stopped.value, "the tab is not at a known pdf address", tmp_path)
    assert client.asked == []


@pytest.mark.parametrize("value", OTHER_NAMES)
def test_the_tabs_own_answer_named_for_another_document_is_not_used(
        payment_press, tmp_path, value):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, own_headers={"content-disposition": value})
    _refused_for_its_download_name(
        stopped.value, "the download name is another document", tmp_path)
    assert client.asked == []


def _client_says(client, value):
    real = client.get

    def get(url, **kw):
        resp = real(url, **kw)
        resp.headers = {"content-disposition": value}
        return resp
    client.get = get


@pytest.mark.parametrize("value", OTHER_NAMES)
def test_the_re_asked_answer_named_for_another_document_is_not_used(
        payment_press, tmp_path, value):
    press, client, _ = payment_press
    _client_says(client, value)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf())
    _refused_for_its_download_name(
        stopped.value, "the download name is another document", tmp_path)


@pytest.mark.parametrize("value", FINE_NAMES)
def test_a_download_name_of_this_invoice_or_of_none_is_fine(payment_press, value):
    press, client, pdf = payment_press
    assert press(_disposed(value), own=pdf, own_headers={"content-disposition": value}) == pdf
    _client_says(client, value)
    assert press(named_pdf()) == pdf


def test_a_recorded_or_vouched_address_is_not_weighed_by_its_download_name(payment_press):
    press, _, pdf = payment_press
    said = {"content-disposition": OTHER_NAMES[0]}
    assert press(pdf_url(), own=pdf, own_headers=said) == pdf
    for url in (UNFAMILIAR_PDF, named_pdf()):
        assert press(url, {"invoiceNumber": ONE, "url": url}, own=pdf, own_headers=said) == pdf


def test_a_payment_answer_heard_while_the_tabs_body_is_read_counts_before_the_ask(payment_press):
    press, client, _ = payment_press

    def own_answer(popup):
        def body():
            for _, fire in _asks(press, 0, answer=OTHERS, answers_at=0):
                fire(None)
            raise RuntimeError("the body is gone")
        request = SimpleNamespace(is_navigation_request=lambda: True)
        press.listeners[press.page.context, "response"](SimpleNamespace(
            url=named_pdf(), status=200, headers={}, request=request, body=body,
            frame=SimpleNamespace(page=popup, parent_frame=None)))
        press.listeners[press.page.context, "requestfinished"](request)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), hooks=[(500, own_answer)])
    assert stopped.value.reason == "the payment answer names another invoice"
    assert client.asked == []


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirected_payment_request_does_not_leave_the_name_to_decide(payment_press, status):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, hooks=_asks(press, 500, answers_at=3000, status=status))
    assert stopped.value.reason == "the payment answer could not be read"
    assert stopped.value.facts["payment_requests"]["unreadable"] == 1
    assert client.asked == []


VOUCHING = {"invoiceNumber": ONE, "url": named_pdf()}


def test_an_answer_against_a_named_address_waits_for_one_that_vouches(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), own=pdf, hooks=(
        _asks(press, 250, answer=OTHERS, answers_at=500)
        + _asks(press, 250, answer=VOUCHING, answers_at=7000))) == pdf


def test_a_vouching_request_made_after_an_early_conflict_is_waited_for(payment_press):
    press, _, pdf = payment_press
    assert press(named_pdf(), {"invoiceNumber": TWO, "url": UNFAMILIAR_PDF}, own=pdf,
                 hooks=_asks(press, 2500, answer=VOUCHING, answers_at=3000)) == pdf


def test_an_answer_read_before_the_tab_closes_still_counts_when_its_body_is_gone(
        payment_press, monkeypatch):
    press, _, pdf = payment_press
    real, closed = site._close_all, []
    monkeypatch.setattr(site, "_close_all", lambda pages: closed.append(1) or real(pages))

    class Data(dict):
        def items(self):
            if closed:
                raise RuntimeError("the body went with the tab")
            return super().items()
    for answer in (MINE, VOUCHING):
        closed.clear()
        assert press(named_pdf(), Data(answer), own=pdf) == pdf


@pytest.mark.parametrize("second", [{"answer": MINE, "answers_at": 7000}, {}])
def test_an_answer_against_a_named_address_stops_it_when_none_vouches(payment_press, second):
    press, client, pdf = payment_press
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf, hooks=(
            _asks(press, 250, answer=OTHERS, answers_at=500) + _asks(press, 250, **second)))
    assert stopped.value.reason == "the payment answer names another invoice"
    assert press.page.waited >= 7000
    assert client.asked == []


def test_an_answer_against_it_while_the_tab_closes_stops_it_beside_a_pending_request(
        payment_press, monkeypatch):
    press, _, pdf = payment_press
    real = site._close_all

    def close(pages):
        done = real(pages)
        if (press.page.context, "request") in press.listeners:
            for _, fire in _asks(press, 0, answer=OTHERS, answers_at=0) + _asks(press, 0):
                fire(None)
        return done
    monkeypatch.setattr(site, "_close_all", close)
    with pytest.raises(site.pressing.Stop) as stopped:
        press(named_pdf(), own=pdf)
    assert stopped.value.reason == "the payment answer names another invoice"
