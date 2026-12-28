"""Municipal Online Payments' bill list and one bill's PDF.

The list is read off the open, signed-in Transactions page of the configured
agency, and fails closed: no table, an empty table, a row that is neither a
bill nor a payment, a bill row whose date or page is not in the observed form,
a bill page of another agency, or a page of another site stops it. A bill is
fetched inside the page, found again by its bill and transaction numbers, and
saved only when the answer is a PDF on the agency's own site. Nothing is
pressed. Which addresses a browser asks is in test_the_fetch_in_a_browser.py.

No browser is started. Every value here is invented.
"""
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import municipalonlinepayments_docs as app_mod
import municipalonlinepayments_site as site

AGENCY = "exampleville"
HOST = f"https://{AGENCY}.municipalonlinepayments.com"
ACCT = "1234567-7654321"
SITE = f"{HOST}/{AGENCY}/utilities/accounts/transactionhistory/{ACCT}"


@pytest.fixture(autouse=True)
def configured():
    assert site.configure(HOST)
    yield
    site.configure("https://www.municipalonlinepayments.com")


def _real_pdf() -> bytes:
    import io
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    w.add_metadata({"/Subject": "invented " * 400})   # past min_pdf_bytes
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


PDF = _real_pdf()

PRESSES = {"click", "dblclick", "tap", "check", "uncheck", "fill", "type", "press",
           "select_option", "dispatch_event", "goto"}


def bill(date, billno, tran, agency=AGENCY, acct=ACCT):
    return {"date": date, "kind": "Bill",
            "url": f"/{agency}/utilities/accounts/viewbill/{acct}/{billno}?tranId={tran}"}


def payment(date):
    return {"date": date, "kind": "Payment",
            "url": f"/{AGENCY}/utilities/accounts/viewtpreceipt?accountNumber={ACCT}"
                   "&externalPaymentId=00000000-0000-4000-8000-000000000000"}


GOOD = [bill("12/15/2026", "300003", "90000003"), payment("12/2/2026"),
        bill("11/14/2026", "300002", "90000002"), payment("11/3/2026"),
        bill("10/15/2026", "300001", "90000001")]


def listing(rows=None, tables=1, data=True, urls=True):
    return {"tables": tables, "data": data, "urls": urls,
            "rows": GOOD if rows is None else rows}


class Page:
    """A tab whose Transactions table and fetch answers are set by the test.
    Everything pressing or navigating is written down."""

    def __init__(self, url=SITE, table=None, fetched=None, password=0):
        self.url, self.password = url, password
        self.table = table if table is not None else listing()
        self.fetched = fetched
        self.asked = []
        self.fetch_args = []

    def __getattr__(self, name):
        if name in PRESSES:
            def press(*a, **k):
                self.asked.append((name, a))
            return press
        raise AttributeError(name)

    def is_closed(self):
        return False

    def title(self):
        return "Transactions"

    def wait_for_selector(self, *a, **k):
        return None

    def wait_for_timeout(self, ms):
        pass

    def locator(self, selector):
        page = self

        class L:
            def count(self):
                return page.password if "password" in selector else 1

            def inner_text(self, timeout=None):
                return "Transactions"
        return L()

    def evaluate(self, js, arg=None):
        if "_urls" in js and "rows" in js:
            return self.table
        if "viewbill" in js and "ppRead" in js:
            self.fetch_args.append(arg)
            return self.fetched
        raise AssertionError("an unexpected page script")


def _ok_fetch(data=PDF):
    return {"b64": base64.b64encode(data).decode(), "ct": "application/pdf"}


# -- the agency's address ------------------------------------------------------

def test_the_agency_comes_from_the_host_and_its_pages_are_under_its_name():
    assert site.AGENCY == AGENCY
    assert site.URLS["login"] == f"{HOST}/{AGENCY}/utilities"
    assert site.is_configured()


@pytest.mark.parametrize("url", [
    "", "http://exampleville.municipalonlinepayments.com",
    "https://www.municipalonlinepayments.com",
    "https://municipalonlinepayments.com",
    "https://a.b.municipalonlinepayments.com",
    "https://exampleville.municipalonlinepayments.com.elsewhere.invalid",
    "https://exampleville.municipalonlinepayments.com:8443",
], ids=["empty", "http", "front page", "bare domain", "two labels", "lookalike", "port"])
def test_an_address_that_is_not_one_agency_is_refused_and_leaves_no_agency(url):
    assert not site.configure(url)
    assert not site.is_configured() and not site.on_agency(SITE)
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page())


@pytest.mark.parametrize("url,ok", [
    (SITE, True),
    (f"{HOST}/{AGENCY}/utilities", True),
    (f"{HOST}/otherville/utilities", False),
    (f"https://otherville.municipalonlinepayments.com/{AGENCY}/utilities", False),
    ("https://exampleville.tylerportico.com/payments/checkout/receipt/x", False),
], ids=["transactions", "home", "another agency's path", "another agency's host", "receipt"])
def test_only_the_agencys_own_pages_count_as_its_own(url, ok):
    assert site.on_agency(url) is ok


# -- the list -----------------------------------------------------------------

def test_the_list_reads_every_bill_and_leaves_payments_out():
    page = Page()
    docs = site.collect_documents(page)
    assert [d["date"] for d in docs] == ["2026-12-15", "2026-11-14", "2026-10-15"]
    assert [d["period"] for d in docs] == ["2026-12", "2026-11", "2026-10"]
    assert [d["document_id"] for d in docs] == ["300003-90000003", "300002-90000002",
                                                "300001-90000001"]
    assert {d["title"] for d in docs} == {"Bill"}
    assert not page.asked


def test_only_the_last_four_of_the_account_number_is_kept():
    docs = site.collect_documents(Page())
    assert {d["account"] for d in docs} == {"4321"}
    assert "1234567" not in json.dumps([{k: v for k, v in d.items() if k != "bill_page"}
                                        for d in docs])


@pytest.mark.parametrize("table", [
    listing(tables=0), listing(tables=2), listing(data=False), listing(urls=False),
    listing(rows=[]),
    listing(rows=[bill("15.10.2026", "300001", "90000001")]),
    listing(rows=[bill("13/15/2026", "300001", "90000001")]),
    listing(rows=[{"date": "10/15/2026", "kind": "Bill", "url": ""}]),
    listing(rows=[{"date": "10/15/2026", "kind": "Bill",
                   "url": "https://elsewhere.invalid/x/utilities/accounts/viewbill/1/2?tranId=3"}]),
    listing(rows=[bill("10/15/2026", "300001", "90000001", agency="otherville")]),
    listing(rows=GOOD + [dict(bill("9/15/2026", "300000", "90000000"), kind="Final Bill")]),
    listing(rows=GOOD + [dict(payment("9/15/2026"), kind="Adjustment")]),
    listing(rows=GOOD + [dict(payment("9/15/2026"), kind="")]),
], ids=["no table", "two tables", "no data", "no addresses", "empty", "not a US date",
        "not a month", "bill with no page", "bill page off site", "another agency",
        "another kind of bill", "an adjustment", "a row with no kind"])
def test_a_list_it_cannot_read_whole_stops(table):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page(table=table))


@pytest.mark.parametrize("page", [
    Page(url=f"https://exampleville.municipalonlinepayments.com.elsewhere.invalid/{AGENCY}/x"),
    Page(url="https://exampleville.tylerportico.com/payments/checkout/receipt/x"),
    Page(url=f"{HOST}/{AGENCY}/utilities"),
    Page(url=f"{HOST}/otherville/utilities/accounts/transactionhistory/{ACCT}"),
    Page(password=1),
    None,
], ids=["lookalike host", "receipt site", "not transactions", "another agency",
        "sign-in form", "no page"])
def test_no_list_is_read_off_another_page_or_a_sign_in_page(page):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(page)


def test_a_scoped_run_keeps_only_its_years():
    table = listing(rows=[bill("1/15/2027", "300004", "90000004"),
                          bill("12/15/2026", "300003", "90000003")])
    docs = site.collect_documents(Page(table=table), keep=lambda year: year == "2026")
    assert [d["document_id"] for d in docs] == ["300003-90000003"]


def test_the_same_bill_twice_is_listed_once():
    table = listing(rows=[bill("10/15/2026", "300001", "90000001")] * 2)
    assert len(site.collect_documents(Page(table=table))) == 1


# -- one bill -----------------------------------------------------------------

def test_a_bill_is_fetched_by_its_page_and_saved(tmp_path):
    page = Page(fetched=_ok_fetch())
    out = tmp_path / "b.pdf"
    assert site.download_document(page, "Bill", "2026-10-15", out, account="4321",
                                  document_id="300001-90000001")
    assert out.read_bytes() == PDF
    assert page.fetch_args == [[
        HOST + GOOD[4]["url"], AGENCY,
        f"{HOST}/{AGENCY}/utilities/accounts/bill/{ACCT}-300001.pdf?tranId=90000001"]]
    assert not page.asked


@pytest.mark.parametrize("date,doc_id,account", [
    ("2026-11-14", "300001-90000001", "4321"),     # id of another month
    ("2026-10-15", "300009-90000009", "4321"),     # gone from the list
    ("2026-10-15", "300001-90000001", "1111"),     # another account
], ids=["id and date disagree", "id gone from the list", "another account"])
def test_a_bill_not_found_again_is_not_fetched(date, doc_id, account, tmp_path):
    page = Page(fetched=_ok_fetch())
    out = tmp_path / "b.pdf"
    assert not site.download_document(page, "Bill", date, out, account=account,
                                      document_id=doc_id)
    assert page.fetch_args == [] and not out.exists()


@pytest.mark.parametrize("fetched", [
    None, {"err": "off-path"}, {"err": "no-pdf"},
    {"err": "status", "status": 500}, _ok_fetch(b"<html>not a bill</html>" * 100),
], ids=["nothing", "off path", "no pdf", "status", "not a pdf"])
def test_an_answer_that_is_not_the_bill_pdf_saves_nothing(fetched, tmp_path):
    out = tmp_path / "b.pdf"
    assert not site.download_document(Page(fetched=fetched), "Bill", "2026-10-15", out,
                                      account="4321", document_id="300001-90000001")
    assert not out.exists()


@pytest.mark.parametrize("err,kind", [("redirect", "Redirected"), ("other-bill", "OtherBill")])
def test_a_refusal_a_person_can_act_on_says_which_it_is(err, kind, tmp_path):
    out = tmp_path / "b.pdf"
    with pytest.raises(getattr(site, kind)):
        site.download_document(Page(fetched={"err": err}), "Bill", "2026-10-15", out,
                               account="4321", document_id="300001-90000001")
    assert not out.exists()


def test_a_signed_out_answer_stops_the_run_though_the_open_page_looks_signed_in(tmp_path):
    with pytest.raises(site.SessionExpired):
        site.download_document(Page(fetched={"err": "signed-out"}), "Bill", "2026-10-15",
                               tmp_path / "b.pdf", document_id="300001-90000001")


def test_a_signed_out_page_stops_the_run(tmp_path):
    with pytest.raises(site.SessionExpired):
        site.download_document(Page(password=1), "Bill", "2026-10-15", tmp_path / "b.pdf",
                               document_id="300001-90000001")


def test_a_page_of_another_site_or_agency_is_never_fetched_from(tmp_path):
    for url in ("https://exampleville.tylerportico.com/payments/checkout/receipt/x",
                f"{HOST}/otherville/utilities/accounts/transactionhistory/{ACCT}"):
        page = Page(url=url, fetched=_ok_fetch())
        assert not site.download_document(page, "Bill", "2026-10-15", tmp_path / "b.pdf",
                                          document_id="300001-90000001")
        assert page.fetch_args == []


def test_the_fetch_stays_on_the_agencys_own_bill_pages():
    js = site._FETCH_JS
    assert "location.origin" in js and "'/' + agency + '/'" in js
    assert "/utilities\\/accounts\\/viewbill\\/" in js or "viewbill" in js
    assert "bill\\/[0-9-]+\\.pdf" in js
    assert "redirect: 'manual'" in js and "mode: 'same-origin'" in js and "'follow'" not in js
    assert "ppText" in js and "ppRead" in js     # size-limited reads (paperpull_core.intake)


# -- the read-only guard ---------------------------------------------------------

@pytest.mark.parametrize("label", ["Download", "Download Bill", "View bill", "Utility Bill"])
def test_a_bill_download_is_a_bill_control(label):
    assert site.is_safe_control(label)


@pytest.mark.parametrize("label", ["Pay now", "Quick pay", "Payment methods", "Pay bill",
                                   "AutoPay", "Paperless billing", "Service requests",
                                   "Add or remove accounts", "Change password", "Profile",
                                   "Sign out", "Download | Pay now"])
def test_paying_and_account_changes_are_refused(label):
    assert not site.is_safe_control(label)


def test_the_bill_pages_own_recaptcha_frame_is_not_a_check():
    assert "captcha" not in site.SECURITY_CHALLENGE_MARKERS


# -- the engine ------------------------------------------------------------------

def _config(tmp_path, base_url=HOST):
    tmp_path.mkdir(exist_ok=True)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "base_url": base_url,
        "document_types": ["Statement"], "default_start_date": "",
        "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")
    return cfg


def _app(tmp_path, monkeypatch, page, *argv, base_url=HOST):
    args = app_mod.build_parser().parse_args([*argv, "--config",
                                              str(_config(tmp_path, base_url))])
    app = app_mod.App(args)
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(app, "browser", lambda: None)
    return app


def test_discover_lists_every_bill_and_notes_the_list_whole(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, Page(), "--discover")
    assert app.cmd_discover() == 3
    found = list(app.discovery.data.values())
    assert sorted(d["document_id"] for d in found) == ["300001-90000001", "300002-90000002",
                                                       "300003-90000003"]
    assert {d["category"] for d in found} == {"Statement"}
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is True


def test_discover_without_an_agency_address_says_how_to_set_it(tmp_path, monkeypatch):
    page = Page()
    app = _app(tmp_path, monkeypatch, page, "--discover", base_url="")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert "base_url" in str(stop.value.code)
    assert not page.asked


def test_discover_on_a_list_it_cannot_read_stops_and_is_not_noted_whole(tmp_path, monkeypatch,
                                                                       capsys):
    app = _app(tmp_path, monkeypatch, Page(table=listing(tables=0)), "--discover")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert stop.value.code == 0
    assert "could not be read whole" in capsys.readouterr().out
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def test_a_kind_of_row_it_does_not_know_stops_the_list_and_says_so(tmp_path, monkeypatch, capsys):
    rows = GOOD + [dict(bill("9/15/2026", "300000", "90000000"), kind="Final Bill")]
    page = Page(table=listing(rows=rows), fetched=_ok_fetch())
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    with pytest.raises(SystemExit):
        app.cmd_run("all")
    said = capsys.readouterr().out
    assert "neither a bill nor a payment" in said and "Final" not in said
    assert page.fetch_args == [] and not app.discovery.data
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def test_a_listed_bill_is_saved_once_named_as_a_utility_bill_and_skipped_after(tmp_path,
                                                                             monkeypatch):
    page = Page(fetched=_ok_fetch())
    app = _app(tmp_path, monkeypatch, page, "--pilot")
    app.cmd_discover()
    docs = app._select()
    app.process(docs[:1])
    saved = list((tmp_path / "out").rglob("*.pdf"))
    assert len(saved) == 1 and saved[0].read_bytes() == PDF
    assert "Utility Bill" in saved[0].name and saved[0].name.startswith("2026-12-15")
    app.process(docs[:1])
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert len(page.fetch_args) == 1


def test_a_list_that_stops_while_a_bill_is_sought_stops_the_whole_run(tmp_path, monkeypatch):
    from paperpull_core import pressing
    page = Page(fetched=_ok_fetch())
    app = _app(tmp_path, monkeypatch, page, "--pilot")
    app.cmd_discover()
    docs = app._select()
    page.table = listing(tables=0)
    with pytest.raises(pressing.Stop) as stop:
        app.process(docs)
    assert stop.value.list_unread
    assert page.fetch_args == [] and not list((tmp_path / "out").rglob("*.pdf"))


def test_a_date_is_read_as_the_table_shows_it_and_nothing_else():
    assert site.parse_date("10/2/2026") == "2026-10-02"
    assert site.parse_date("12/31/99") == ""
    assert site.parse_date("2026-10-02T00:00:00Z") == "2026-10-02"
    assert site.parse_date("10/2/26") == ""


# -- two bills of one date, two accounts, and numbers that changed -----------------

B1, B2, B3 = "300001-90000001", "300004-90000004", "300005-90000005"
KEY = "Statement:2026-10-15:Bill:4321"
OTHER_ACCT = "9999999-8884321"          # ends in the same four digits


def listing_of(*ids, acct=ACCT):
    return listing(rows=[bill("10/15/2026", *i.split("-"), acct=acct) for i in ids])


class EachItsOwn(Page):
    """A page whose PDF for each bill carries that bill's numbers."""

    def evaluate(self, js, arg=None):
        got = super().evaluate(js, arg)
        if "ppRead" not in js:
            return got
        billno, tran = arg[0].rsplit("/", 1)[1].split("?tranId=")
        return _ok_fetch(PDF + b"\n%" + f"{billno}-{tran}".encode())


def saved_ids(tmp_path):
    return sorted(p.read_bytes().rsplit(b"%", 1)[1].decode()
                  for p in (tmp_path / "out").rglob("*.pdf"))


def run_all(app):
    app.cmd_run("all")
    app.progress.save()
    app.discovery.save()


def test_two_bills_of_one_date_are_both_saved_and_then_skipped(tmp_path, monkeypatch):
    """A corrected bill of the same date was dropped without a word, and the
    list was still noted whole."""
    page = EachItsOwn(table=listing_of(B1, B2))
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert saved_ids(tmp_path) == [B1, B2]
    assert sorted(app.progress.data) == [KEY, KEY + "#1"]

    # The next run, a fresh start, lists them the other way around.
    page.table = listing_of(B2, B1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [B1, B2] and len(page.fetch_args) == 2


def test_a_bill_corrected_later_is_saved_beside_the_one_saved(tmp_path, monkeypatch):
    page = EachItsOwn(table=listing_of(B1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.table = listing_of(B2, B1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [B1, B2] and len(page.fetch_args) == 2


def test_two_accounts_ending_in_the_same_four_digits_are_both_saved(tmp_path, monkeypatch):
    """The second account's bill of the same date was taken for the first's."""
    page = EachItsOwn(table=listing_of(B1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.table = listing_of(B2, acct=OTHER_ACCT)
    for _ in range(2):
        app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
        run_all(app)
    page.table = listing_of(B1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [B1, B2] and len(page.fetch_args) == 2
    # And no more of either account number is kept than before.
    kept = json.dumps([app.progress.data, app.discovery.data])
    assert "1234567" not in kept and "9999999" not in kept and "888" not in kept


def test_a_saved_bill_is_skipped_when_the_portal_gives_it_new_numbers(tmp_path, monkeypatch):
    """Nobody has seen whether the numbers last from one sign-in to the
    next. A new one alone never downloads a saved bill again."""
    page = EachItsOwn(table=listing_of(B1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.table = listing_of(B2)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [B1] and len(page.fetch_args) == 1


@pytest.mark.parametrize("command", ["--all", "--resume"])
def test_a_bill_listed_under_new_numbers_before_it_was_saved_is_saved(command, tmp_path,
                                                                      monkeypatch):
    """Discover kept the first numbers it saw, so a bill reissued under new
    ones failed on every later run. Resume reads no list of its own, so it
    takes them off the page."""
    page = EachItsOwn(table=listing_of(B1))
    _app(tmp_path, monkeypatch, page, "--discover").cmd_discover()
    page.table = listing_of(B2)
    app = _app(tmp_path, monkeypatch, page, command, "--yes")
    app.cmd_resume() if command == "--resume" else run_all(app)
    assert saved_ids(tmp_path) == [B2]
    assert app.progress.data[KEY]["document_id"] == B2


def test_old_numbers_among_two_bills_of_one_date_are_never_guessed(tmp_path, monkeypatch, capsys):
    page = EachItsOwn(table=listing_of(B1))
    _app(tmp_path, monkeypatch, page, "--discover").cmd_discover()
    page.table = listing_of(B2, B3)
    app = _app(tmp_path, monkeypatch, page, "--resume")
    app.cmd_resume()
    assert page.fetch_args == [] and saved_ids(tmp_path) == []
    assert "does not say which one this is" in capsys.readouterr().out
    assert app.progress.data[KEY]["state"] == "Failed"


def test_two_of_one_date_whose_numbers_both_changed_are_not_taken_again(tmp_path, monkeypatch):
    """With one saved and every number new, nothing says which row is the
    saved one, so neither is downloaded in the other's place."""
    page = EachItsOwn(table=listing_of(B1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.table = listing_of(B2, B3)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [B1] and len(page.fetch_args) == 1


def test_an_archive_saved_before_accounts_were_told_apart_is_skipped(tmp_path, monkeypatch):
    """The first runs of this app kept no digest of the account."""
    page = EachItsOwn(table=listing_of(B1))
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    for store in (app.progress, app.discovery):
        for record in store.data.values():
            del record["account_mark"]
        store.save()
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert len(page.fetch_args) == 1 and list(app.discovery.data) == [KEY]


# -- what it asks and says ---------------------------------------------------------

@pytest.mark.parametrize("answer", ["", "no", "y"])
def test_all_from_a_terminal_downloads_nothing_without_yes(answer, tmp_path, monkeypatch, capsys):
    page = EachItsOwn(table=listing_of(B1))
    app = _app(tmp_path, monkeypatch, page, "--all")
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    app.cmd_run("all")
    assert "Type YES" in capsys.readouterr().out
    assert page.fetch_args == [] and not app.discovery.data


def test_all_goes_on_after_yes_or_with_the_flag(tmp_path, monkeypatch):
    page = EachItsOwn(table=listing_of(B1))
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "yes")
    _app(tmp_path / "typed", monkeypatch, page, "--all").cmd_run("all")
    assert len(page.fetch_args) == 1 and len(asked) == 1
    _app(tmp_path / "flag", monkeypatch, page, "--all", "--yes").cmd_run("all")
    assert len(page.fetch_args) == 2 and len(asked) == 1


def test_every_reason_a_bill_is_refused_reaches_the_failure_file(tmp_path):
    from paperpull_core import failure
    kinds = {kind.__name__ for kind in site.NotSaved.__subclasses__()}
    assert set(site.WHY_NOT_SAVED) == set(site.FAILURE_REASONS) == kinds
    for why in site.FAILURE_REASONS.values():
        path = failure.write_failure(tmp_path, "all", step="capture the document", reason=why,
                                     provider="Municipal Online Payments",
                                     say=lambda *a, **k: None)
        assert json.loads(Path(path).read_text(encoding="utf-8"))["reason"] == why


def test_what_a_person_reads_sends_them_to_transactions_and_never_to_record():
    here = Path(app_mod.__file__).parent
    said = {"help": app_mod.build_parser().format_help(), "engine": app_mod.__doc__,
            "site": site.__doc__}
    for name in ("login.bat", "login.command", "setup.bat", "setup.command", "README.md"):
        said[name] = (here / name).read_text(encoding="utf-8")
    for where, text in said.items():
        folded = " ".join(text.split()).lower()
        for stale in ("not built", "first build", "press record steps", "can be built"):
            assert stale not in folded, (where, stale)
    for name in ("login.bat", "login.command"):
        assert "Open Transactions" in said[name], name
