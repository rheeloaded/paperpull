"""WelcomeLink's statement list and one statement's PDF.

The list is read off the open, signed-in page's statement panel, and fails
closed: no panel, a second property, an empty panel, a row or link it does not
recognise, or a page of another site stops it. A statement is fetched inside
the page the way the page's own downloadStatement asks for it, found again by
its statement id, and saved only when the answer is a PDF on the statement
path of the same site. Nothing is pressed.

No browser is started. Every value here is invented.
"""
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import welcomelink_docs as app_mod
import welcomelink_site as site

SITE = "https://estatements.welcomelink.com/account.cfm?token=invented"
G1 = "0a1b2c3d-1111-4a2b-8c3d-000000000001"
G2 = "0a1b2c3d-2222-4a2b-8c3d-000000000002"
G3 = "0a1b2c3d-3333-4a2b-8c3d-000000000003"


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


def rows(*pairs):
    return [{"label": label, "guid": guid} for label, guid in pairs]


GOOD = rows(("2026 December - Monthly Statement", G1),
            ("2026 November - Monthly Statement", G2),
            ("2026 October - Monthly Statement", G3))


class Page:
    """A tab whose statement panel and fetch answers are set by the test.
    Everything pressing or navigating is written down."""

    def __init__(self, url=SITE, listing=None, fetched=None, password=0):
        self.url, self.password = url, password
        self.listing = listing if listing is not None else {
            "panels": 1, "accounts": 1, "heading": "e-Statements - 98765432",
            "rows": GOOD, "strays": 0}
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
        return "Account"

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
                return "Account"
        return L()

    def evaluate(self, js, arg=None):
        if "statement-list" in js and "rows" in js:
            return self.listing
        if "statement.cfm" in js:
            self.fetch_args.append(arg)
            return self.fetched
        raise AssertionError("an unexpected page script")


def _ok_fetch(data=PDF, name="123456789012345678901_09-20-26.pdf"):
    return {"b64": base64.b64encode(data).decode(), "ct": "application/pdf", "name": name}


# -- the list -----------------------------------------------------------------

def test_the_list_reads_every_statement_with_its_month_and_id():
    page = Page()
    docs = site.collect_documents(page)
    assert [d["date"] for d in docs] == ["2026-12-01", "2026-11-01", "2026-10-01"]
    assert [d["period"] for d in docs] == ["2026-12", "2026-11", "2026-10"]
    assert [d["document_id"] for d in docs] == [G1, G2, G3]
    assert {d["title"] for d in docs} == {r["label"] for r in GOOD}
    assert not page.asked


def test_only_the_last_four_of_the_account_number_is_kept():
    docs = site.collect_documents(Page())
    assert {d["account"] for d in docs} == {"5432"}
    assert "98765432" not in json.dumps(docs)


def test_a_second_property_stops_the_list():
    page = Page(listing={"panels": 1, "accounts": 2, "heading": "", "rows": GOOD, "strays": 0})
    with pytest.raises(site.SeveralAccounts):
        site.collect_documents(page)


@pytest.mark.parametrize("listing", [
    {"panels": 0, "accounts": 1, "heading": "", "rows": [], "strays": 0},
    {"panels": 2, "accounts": 1, "heading": "", "rows": GOOD, "strays": 0},
    {"panels": 1, "accounts": 1, "heading": "", "rows": [], "strays": 0},
    {"panels": 1, "accounts": 1, "heading": "", "rows": GOOD, "strays": 1},
    {"panels": 1, "accounts": 1, "heading": "",
     "rows": rows(("Pay your assessment", G1)), "strays": 0},
    {"panels": 1, "accounts": 1, "heading": "",
     "rows": rows(("2026 Smarch - Monthly Statement", G1)), "strays": 0},
    {"panels": 1, "accounts": 1, "heading": "",
     "rows": rows(("2026 October - Monthly Statement", "not-a-guid")), "strays": 0},
], ids=["no panel", "two panels", "empty panel", "unknown link", "not a statement",
        "not a month", "bad id"])
def test_a_list_it_cannot_read_whole_stops(listing):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page(listing=listing))


@pytest.mark.parametrize("page", [
    Page(url="https://estatements.welcomelink.com.elsewhere.invalid/account.cfm"),
    Page(url="https://www.clickpay.com/"),
    Page(password=1),
    None,
], ids=["lookalike host", "payment site", "sign-in form", "no page"])
def test_no_list_is_read_off_another_site_or_a_sign_in_page(page):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(page)


def test_a_scoped_run_keeps_only_its_years():
    listing = {"panels": 1, "accounts": 1, "heading": "", "strays": 0,
               "rows": rows(("2026 January - Monthly Statement", G1),
                            ("2025 December - Monthly Statement", G2))}
    docs = site.collect_documents(Page(listing=listing), keep=lambda year: year == "2025")
    assert [d["document_id"] for d in docs] == [G2]


def test_the_same_statement_twice_is_listed_once():
    listing = {"panels": 1, "accounts": 1, "heading": "", "strays": 0,
               "rows": rows(("2026 October - Monthly Statement", G1),
                            ("2026 October - Monthly Statement", G1))}
    assert len(site.collect_documents(Page(listing=listing))) == 1


# -- one statement --------------------------------------------------------------

def test_a_statement_is_fetched_by_its_id_and_saved(tmp_path):
    page = Page(fetched=_ok_fetch())
    out = tmp_path / "s.pdf"
    assert site.download_document(page, "2026 October - Monthly Statement", "2026-10-01",
                                  out, account="5432", document_id=G3)
    assert out.read_bytes() == PDF
    assert page.fetch_args == [G3]
    assert not page.asked


@pytest.mark.parametrize("title,guid,account", [
    ("2026 October - Monthly Statement", G1, "5432"),       # id of another month
    ("2026 October - Monthly Statement", "0a1b2c3d-9999-4a2b-8c3d-000000000009", "5432"),
    ("2026 October - Monthly Statement", G3, "1111"),       # another account
], ids=["id and label disagree", "id gone from the list", "another account"])
def test_a_statement_not_found_again_is_not_fetched(title, guid, account, tmp_path):
    page = Page(fetched=_ok_fetch())
    out = tmp_path / "s.pdf"
    assert not site.download_document(page, title, "2026-10-01", out,
                                      account=account, document_id=guid)
    assert page.fetch_args == [] and not out.exists()


@pytest.mark.parametrize("fetched", [
    None, {"err": "off-site"}, {"err": "off-path"}, {"err": "no-route"},
    {"err": "status", "status": 500}, _ok_fetch(b"<html>not a statement</html>" * 100),
], ids=["nothing", "off site", "off path", "no route", "status", "not a pdf"])
def test_an_answer_that_is_not_the_statement_pdf_saves_nothing(fetched, tmp_path):
    out = tmp_path / "s.pdf"
    assert not site.download_document(Page(fetched=fetched), "2026 October - Monthly Statement",
                                      "2026-10-01", out, account="5432", document_id=G3)
    assert not out.exists()


def test_a_signed_out_page_stops_the_run(tmp_path):
    with pytest.raises(site.SessionExpired):
        site.download_document(Page(password=1), "2026 October - Monthly Statement",
                               "2026-10-01", tmp_path / "s.pdf", document_id=G3)


def test_a_page_of_another_site_is_never_fetched_from(tmp_path):
    page = Page(url="https://www.clickpay.com/", fetched=_ok_fetch())
    assert not site.download_document(page, "2026 October - Monthly Statement", "2026-10-01",
                                      tmp_path / "s.pdf", document_id=G3)
    assert page.fetch_args == []


def test_the_fetch_stays_on_the_statement_path_and_keeps_the_session_in_the_page():
    js = site._FETCH_JS
    assert "location.origin" in js and "/minLib/couponPrototype/" in js
    # The generating page's next step is followed only to statement.cfm on
    # this origin, a bounded number of times, waiting at most 8 seconds.
    assert "u.pathname === '/view/statement.cfm'" in js
    assert "hop < %d" % site.MAX_HOPS in js and "8000" in js
    assert "ppRead" in js                       # size-limited read (paperpull_core.intake)
    # ftk, the page's session part, is used in the request and never returned.
    returned = [line for line in js.splitlines() if "return" in line]
    assert not [line for line in returned if "ftk" in line.split("return", 1)[1]]


def test_the_statement_date_comes_from_the_pdf_name_only():
    assert site.statement_date_from_name("123456789012345678901_10-01-26.pdf") == "2026-10-01"
    assert site.statement_date_from_name("statement.pdf") == ""


# The list labels a statement by the month it is due, and its PDF is named
# for its "As of" date, in the month before (#457, as a live run showed).
def test_a_statement_is_dated_in_the_month_before_the_one_it_is_listed_under():
    assert site.month_before("2026-10") == "2026-09"
    assert site.month_before("2027-01") == "2026-12"


@pytest.mark.parametrize("name", ["123456789012345678901_10-01-26.pdf",
                                  "123456789012345678901_08-20-26.pdf",
                                  "123456789012345678901_09-20-25.pdf"],
                         ids=["the listed month", "two months before", "another year"])
def test_a_pdf_named_for_another_month_is_not_saved_under_this_one(name, tmp_path):
    out = tmp_path / "s.pdf"
    with pytest.raises(site.OtherMonth):
        site.download_document(Page(fetched=_ok_fetch(name=name)), "2026 October - Monthly Statement",
                               "2026-10-01", out, account="5432", document_id=G3)
    assert not out.exists()


@pytest.mark.parametrize("name", ["123456789012345678901_09-20-26.pdf",
                                  "123456789012345678901_09-01-26.pdf", "statement.pdf", ""],
                         ids=["its own date", "another day of that month", "no date in the name",
                              "no name"])
def test_a_pdf_dated_in_the_month_before_or_with_no_date_in_its_name_is_saved(name, tmp_path):
    out = tmp_path / "s.pdf"
    assert site.download_document(Page(fetched=_ok_fetch(name=name)),
                                  "2026 October - Monthly Statement", "2026-10-01", out,
                                  account="5432", document_id=G3)
    assert out.read_bytes() == PDF


# -- the read-only guard ---------------------------------------------------------

@pytest.mark.parametrize("label", ["2026 October - Monthly Statement",
                                   "2025 January - Monthly Statement"])
def test_a_statement_row_is_a_statement_control(label):
    assert site.is_safe_control(label)


@pytest.mark.parametrize("label", ["Pay Now", "ClickPay", "Convert to Paper", "Add Account",
                                   "Change Password", "Security", "Profile", "Sign Out",
                                   "2026 October - Monthly Statement | Pay now"])
def test_paying_delivery_changes_and_account_settings_are_refused(label):
    assert not site.is_safe_control(label)


def test_credit_is_not_mistaken_for_edit():
    assert not site.FORBIDDEN_CONTROL_RE.search("2026 October - Credit Statement")


# -- the engine ------------------------------------------------------------------

def _config(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement"], "default_start_date": "",
        "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")
    return cfg


def _app(tmp_path, monkeypatch, page, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    app = app_mod.App(args)
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(app, "browser", lambda: None)
    return app


def test_discover_lists_every_statement_and_notes_the_list_whole(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, Page(), "--discover")
    assert app.cmd_discover() == 3
    found = list(app.discovery.data.values())
    assert sorted(d["document_id"] for d in found) == sorted([G1, G2, G3])
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is True


def test_discover_on_a_list_it_cannot_read_stops_and_is_not_noted_whole(tmp_path, monkeypatch,
                                                                       capsys):
    page = Page(listing={"panels": 0, "accounts": 1, "heading": "", "rows": [], "strays": 0})
    app = _app(tmp_path, monkeypatch, page, "--discover")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert stop.value.code == 0
    assert "could not be read whole" in capsys.readouterr().out
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def test_a_listed_statement_is_saved_once_and_skipped_after(tmp_path, monkeypatch):
    page = Page(fetched=_ok_fetch(name="123456789012345678901_11-19-26.pdf"))
    app = _app(tmp_path, monkeypatch, page, "--pilot")
    app.cmd_discover()
    docs = app._select()
    app.process(docs[:1])
    saved = list((tmp_path / "out").rglob("*.pdf"))
    assert len(saved) == 1 and saved[0].read_bytes() == PDF
    app.process(docs[:1])
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert page.fetch_args == [G1]


def test_a_list_that_stops_while_a_statement_is_sought_stops_the_whole_run(tmp_path, monkeypatch):
    from paperpull_core import pressing
    page = Page(fetched=_ok_fetch())
    app = _app(tmp_path, monkeypatch, page, "--pilot")
    app.cmd_discover()
    docs = app._select()
    page.listing = {"panels": 0, "accounts": 1, "heading": "", "rows": [], "strays": 0}
    with pytest.raises(pressing.Stop) as stop:
        app.process(docs)
    assert stop.value.list_unread
    assert page.fetch_args == [] and not list((tmp_path / "out").rglob("*.pdf"))


# -- two statements of one label, and an id that changed ---------------------------

OCTOBER = "2026 October - Monthly Statement"
KEY = "Statement:2026-10-01:2026 October - Monthly Statement:5432"


def listing_of(*guids):
    return {"panels": 1, "accounts": 1, "heading": "e-Statements - 98765432",
            "rows": rows(*((OCTOBER, guid) for guid in guids)), "strays": 0}


class EachItsOwn(Page):
    """A page whose PDF for each statement id carries that id."""

    def evaluate(self, js, arg=None):
        got = super().evaluate(js, arg)
        return _ok_fetch(PDF + b"\n%" + arg.encode()) if "statement.cfm" in js else got


def saved_ids(tmp_path):
    return sorted(p.read_bytes().rsplit(b"%", 1)[1].decode()
                  for p in (tmp_path / "out").rglob("*.pdf"))


def run_all(app):
    app.cmd_run("all")
    app.progress.save()
    app.discovery.save()


def test_two_statements_of_one_label_are_both_saved_and_then_skipped(tmp_path, monkeypatch):
    """A corrected statement listed beside the first has its label and month.
    It was dropped without a word and the list was still noted whole."""
    page = EachItsOwn(listing=listing_of(G1, G2))
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert saved_ids(tmp_path) == [G1, G2]
    assert sorted(app.progress.data) == [KEY, KEY + "#1"]

    # The next run, a fresh start, lists them the other way around.
    page.listing = listing_of(G2, G1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [G1, G2] and sorted(page.fetch_args) == [G1, G2]


def test_a_statement_corrected_later_is_saved_beside_the_one_saved(tmp_path, monkeypatch):
    page = EachItsOwn(listing=listing_of(G1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.listing = listing_of(G2, G1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [G1, G2] and page.fetch_args == [G1, G2]


def test_a_saved_statement_is_skipped_when_the_portal_gives_it_a_new_id(tmp_path, monkeypatch):
    """Nobody has seen whether the ids last from one sign-in to the next.
    A new id alone never downloads a saved statement again."""
    page = EachItsOwn(listing=listing_of(G1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.listing = listing_of(G2)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert saved_ids(tmp_path) == [G1] and page.fetch_args == [G1]


def test_discover_takes_the_new_id_of_a_statement_not_saved_yet(tmp_path, monkeypatch):
    """Discover kept the first id it saw, so a statement listed under a new
    one before it was saved failed on every later run."""
    page = EachItsOwn(listing=listing_of(G1))
    app = _app(tmp_path, monkeypatch, page, "--discover")
    app.cmd_discover()
    page.listing = listing_of(G2)
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert saved_ids(tmp_path) == [G2]
    assert app.progress.data[KEY]["document_id"] == G2


def test_resume_reads_the_new_id_off_the_page(tmp_path, monkeypatch):
    """Resume reads no list of its own, so the id it has can be an old one."""
    page = EachItsOwn(listing=listing_of(G1))
    app = _app(tmp_path, monkeypatch, page, "--discover")
    app.cmd_discover()
    page.listing = listing_of(G2)
    app = _app(tmp_path, monkeypatch, page, "--resume")
    app.cmd_resume()
    assert saved_ids(tmp_path) == [G2]
    assert app.progress.data[KEY]["document_id"] == G2


def test_an_old_id_among_two_of_one_label_is_never_guessed(tmp_path, monkeypatch, capsys):
    page = EachItsOwn(listing=listing_of(G1))
    app = _app(tmp_path, monkeypatch, page, "--discover")
    app.cmd_discover()
    page.listing = listing_of(G2, G3)
    app = _app(tmp_path, monkeypatch, page, "--resume")
    app.cmd_resume()
    assert page.fetch_args == [] and saved_ids(tmp_path) == []
    assert "does not say which one this is" in capsys.readouterr().out
    assert app.progress.data[KEY]["state"] == "Failed"


def test_two_of_one_label_whose_ids_both_changed_are_not_taken_again(tmp_path, monkeypatch):
    """With one saved and every id new, nothing says which row is the saved
    one, so neither is downloaded in the other's place."""
    page = EachItsOwn(listing=listing_of(G1))
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    page.listing = listing_of(G2, G3)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert page.fetch_args == [G1] and saved_ids(tmp_path) == [G1]


# -- what it asks and says ---------------------------------------------------------

@pytest.mark.parametrize("answer", ["", "no", "y"])
def test_all_from_a_terminal_downloads_nothing_without_yes(answer, tmp_path, monkeypatch, capsys):
    page = EachItsOwn(listing=listing_of(G1))
    app = _app(tmp_path, monkeypatch, page, "--all")
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    app.cmd_run("all")
    assert "Type YES" in capsys.readouterr().out
    assert page.fetch_args == [] and not app.discovery.data


def test_all_goes_on_after_yes_or_with_the_flag(tmp_path, monkeypatch):
    page = EachItsOwn(listing=listing_of(G1))
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "yes")
    _app(tmp_path / "typed", monkeypatch, page, "--all").cmd_run("all")
    assert page.fetch_args == [G1] and len(asked) == 1
    _app(tmp_path / "flag", monkeypatch, page, "--all", "--yes").cmd_run("all")
    assert page.fetch_args == [G1, G1] and len(asked) == 1


def test_every_reason_a_statement_is_refused_reaches_the_failure_file(tmp_path):
    from paperpull_core import failure
    kinds = {kind.__name__ for kind in site.NotSaved.__subclasses__()}
    assert set(site.WHY_NOT_SAVED) == set(site.FAILURE_REASONS) == kinds
    for why in site.FAILURE_REASONS.values():
        path = failure.write_failure(tmp_path, "all", step="capture the document", reason=why,
                                     provider="WelcomeLink", say=lambda *a, **k: None)
        assert json.loads(Path(path).read_text(encoding="utf-8"))["reason"] == why


def test_nothing_a_person_reads_says_the_app_is_not_built():
    here = Path(app_mod.__file__).parent
    said = {"help": app_mod.build_parser().format_help(), "engine": app_mod.__doc__,
            "site": site.__doc__}
    for name in ("login.bat", "login.command", "setup.bat", "setup.command", "README.md"):
        said[name] = (here / name).read_text(encoding="utf-8")
    for where, text in said.items():
        folded = " ".join(text.split()).lower()
        for stale in ("not built", "first build", "downloads nothing.", "press record steps",
                      "says so and stops"):
            assert stale not in folded, (where, stale)
