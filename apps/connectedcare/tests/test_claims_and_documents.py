"""Connected Care's claim list, the one press a run makes, and both documents
of a claim.

The list is read off the open, signed-in Claims page and fails closed: no
table, a table not all fetched, a count that does not match, a row it does not
recognise, a claim listed twice, one member picked rather than All, no claims,
or a page of another site stops it. Each claim gives two documents. A claim is
opened by pressing its own number, only after the guard passes its words, and
its details are drawn and kept only when they carry its number. Its original
EOB is asked of the document host's one address, never through a redirect,
and kept only when it is a PDF that carries its number. A claim the portal
keeps no EOB for is no failure. A sign-in that ended stops the run.

No browser is started. Every value here is invented.
"""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import connectedcare_docs as app_mod
import connectedcare_site as site
from paperpull_core import pressing, receipt_pdf
from paperpull_core.testkit import text_pdf

SITE = "https://www.connectedcarehealth.com/v3app/a/?00AB11CD"
EOB_URL = ("https://secure.healthx.com/v3app/Utils/SFile.ashx"
           "?sid=1&bdataid=2&dispositionOverride=view&bc=invented")
C1, C2, C3 = "10000001-01", "10000002-01", "10000003-02"
RECENT = (date.today() - timedelta(days=10))
OLD = date(2025, 3, 7)


def mdy(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def row(claim, when=OLD, member="DANA EXAMPLE", links=1, link=None):
    return {"claim": claim, "link": claim if link is None else link, "links": links,
            "member": member, "dos": mdy(when)}


HEADERS = ["Claim Number", "Member", "Date of Service", "Provider", "Total Charge",
           "Plan Paid", "Your Responsibility"]


def listing(*rows, **over):
    out = {"tables": 1, "def": True, "all": True, "total": len(rows), "picker": "All",
           "headers": HEADERS, "rows": list(rows), "strays": 0}
    out.update(over)
    return out


def eob_pdf(claim):
    return text_pdf(["Explanation of Benefits", "Claim Number: " + claim])


class Resp:
    def __init__(self, status=200, body=b"", ctype="application/pdf", location=""):
        self.status, self._body, self.url = status, body, EOB_URL
        self.headers = {"content-type": ctype}
        if location:
            self.headers["location"] = location

    def body(self):
        return self._body

    def dispose(self):
        pass


class Request:
    def __init__(self, page):
        self.page = page

    def get(self, url, **kwargs):
        assert kwargs.get("max_redirects") == 0, "a redirect would be followed"
        self.page.asked_eob.append(url)
        return self.page.eob_answer(url)


class Context:
    def __init__(self, page):
        self.request = Request(page)


class Link:
    def __init__(self, page, claim):
        self.page, self.claim = page, claim

    def count(self):
        return sum(1 for r in self.page.listing["rows"] if r["claim"] == self.claim)

    def inner_text(self, timeout=None):
        return self.page.link_words.get(self.claim, self.claim)


class Asked:
    """The page's own answer to its EOB question."""

    def __init__(self, url, status, ctype):
        self.url, self.status, self.headers = url, status, {"content-type": ctype}


class Menu:
    """The top menu's links whose words are Claims."""

    def __init__(self, page):
        self.page = page

    def count(self):
        return len(self.page.menu)

    def inner_text(self, timeout=None):
        return self.page.menu[0][0]

    def get_attribute(self, name):
        return self.page.menu[0][1] if name == "href" else None


class Page:
    """A Claims tab whose list, claim details and EOB answers are set by the
    test. Every press and every address asked is written down."""

    def __init__(self, rows=None, url=SITE, password=0):
        self.url, self.password = url, password
        self.listing = listing(*(rows if rows is not None else [row(C1), row(C2)]))
        self.hash = "#claims"
        self.open = ""
        self.pressed, self.asked_eob, self.went = [], [], []
        self.no_eob = set()           # claims the portal keeps no EOB for
        self.silent = set()           # claims whose EOB question goes unanswered
        self.listeners = []
        self.ask_status = {}          # claim -> status of the page's EOB question
        self.stale = False            # signed out, the table still showing
        self.details_for = {}         # claim -> number its details carry instead
        self.eob_bodies = {}          # claim -> bytes the host answers
        self.eob_status = {}          # claim -> Resp to answer instead
        self.link_words = {}
        self.signs_out_on_press = False
        self.signs_out_on_eob = False # the sign-in ends as an EOB is asked
        self.reloads = 0
        self.reload_signs_out = False # loading the tab again shows a sign-in page
        self.reload_fails = False     # loading the tab again never answers
        self.left_box = {}            # claim -> reads that still show the last claim's Not Available
        self.on_claims = True
        self.menu = [("CLAIMS", "/v3app/a/?00CLAIMS")]
        self.batches = []             # rows still to load, a batch for each scroll
        self.scrolls = 0
        self.context = Context(self)

    def is_closed(self):
        return False

    def title(self):
        return "Member Portal"

    def wait_for_selector(self, *a, **k):
        return None

    def wait_for_timeout(self, ms):
        pass

    def goto(self, url, **k):
        self.went.append(url)

    def reload(self, **k):
        self.reloads += 1
        if self.reload_fails:
            raise TimeoutError("no answer")
        if self.reload_signs_out or self.signs_out_on_eob and self.password:
            self.password = 1
        self.open, self.hash = "", "#claims"

    def locator(self, selector):
        page = self
        if "password" in selector:
            class P:
                def count(self):
                    return page.password
            return P()
        if selector == "#claimSearch table.resultsTable":
            class T:
                def count(self):
                    return 1 if page.on_claims else 0
            return T()
        if selector == site._MENU_CSS:
            class M:
                def filter(self, has_text=None):
                    return Menu(page)
            return M()
        if "a.claimRow" in selector and "data-claim-number=" in selector:
            return Link(self, selector.split("data-claim-number='")[1].split("'")[0])
        if selector == "body":
            class B:
                def inner_text(self, timeout=None):
                    return "Claims"
            return B()

        class Other:
            def count(self):
                return 1
        return Other()

    def evaluate(self, js, arg=None):
        if "LoadingClaims" in js and "cloneNode" not in js:
            return {"all": self.listing["all"], "rows": len(self.listing["rows"]), "loading": False}
        if "scrollTo" in js:
            self.scrolls += 1
            if self.batches:
                self.listing["rows"].extend(self.batches.pop(0))
                self.listing["all"] = not self.batches
            return None
        if "claimSearchDef" in js:
            if not self.on_claims:
                return {"tables": 0, "def": False, "all": None, "total": None, "picker": None,
                        "headers": [], "rows": [], "strays": 0}
            return self.listing
        if js.strip() == "() => location.hash":
            return self.hash
        if "location.hash = 'claims'" in js:
            self.hash, self.open = "#claims", ""
            return None
        if "original_view_container" in js and "head:" in js:
            return self._state(arg)
        if "cloneNode" in js:
            shown = self.details_for.get(arg, arg)
            return f"<div id='claimDetail'><h3>Claim #{shown}</h3><table><tr><td>x</td></tr></table></div>"
        raise AssertionError("an unexpected page script")

    def _state(self, claim):
        if self.open != claim:
            return {"head": False, "others": 0, "eob": False, "none": False, "href": "", "password": False}
        quiet = claim in self.silent
        none = claim in self.no_eob and not quiet
        if self.left_box.get(claim):
            self.left_box[claim] -= 1
            return {"head": True, "others": 0, "eob": False, "none": True, "href": "",
                    "password": bool(self.password)}
        return {"head": True, "others": 0, "eob": not none and not quiet, "none": none,
                "href": "" if none or quiet else EOB_URL + "&c=" + claim,
                "password": bool(self.password)}

    def on(self, event, fn):
        assert event == "response"
        self.listeners.append(fn)

    def remove_listener(self, event, fn):
        self.listeners.remove(fn)

    def press(self, claim):
        self.pressed.append(claim)
        if self.signs_out_on_press:
            self.password = 1
        self.open, self.hash = claim, "#claim=" + claim
        if claim in self.silent:
            return
        # Signed in, a claim without an EOB is answered 200 with an empty
        # body and no content type (live).
        status = self.ask_status.get(claim, 200)
        if self.stale:
            status = 401
        answer = Asked("https://www.connectedcarehealth.com" + site.EOB_ASK_PATH + claim,
                       status, "")
        for fn in list(self.listeners):
            fn(answer)

    def eob_answer(self, url):
        claim = url.rsplit("&c=", 1)[1]
        if self.signs_out_on_eob:
            self.password = 1
        if claim in self.eob_status:
            return self.eob_status[claim]
        return Resp(body=self.eob_bodies.get(claim, eob_pdf(claim)))


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch):
    """The press goes to the stand-in page, after the real guard has been
    asked by the app. The details are drawn as a text PDF of what the page
    handed over."""
    def click(page, locator, *, css, what, words, step="press a control", timeout=None, frame=None):
        if isinstance(locator, Menu):
            assert css == site._MENU_CSS
            page.pressed.append("menu")
            page.on_claims = True
            return
        assert css == "#claimSearch table.resultsTable tr.claimRow.resultsRow a.claimRow"
        page.press(locator.claim)

    def drawn(page, html, base=""):
        heads = [p.split("</h3>")[0] for p in html.split("<h3>")[1:]]
        return text_pdf(["Claim Details"] + heads)
    monkeypatch.setattr(pressing, "click", click)
    monkeypatch.setattr(receipt_pdf, "inert_pdf_bytes", drawn)


# -- the list -----------------------------------------------------------------

def test_the_list_gives_each_claim_its_details_and_its_eob():
    page = Page()
    docs = site.collect_documents(page)
    assert [d["title"] for d in docs] == [
        "Claim Details " + C1, "Original EOB " + C1, "Claim Details " + C2, "Original EOB " + C2]
    assert {d["date"] for d in docs} == {OLD.isoformat()}
    assert {d["account"] for d in docs} == {"DANA EXAMPLE"}
    assert [d["document_id"] for d in docs] == [C1, C1, C2, C2]
    assert not page.pressed and not page.asked_eob


@pytest.mark.parametrize("over", [
    {"tables": 0}, {"tables": 2}, {"def": False}, {"all": False}, {"total": 3}, {"total": None},
    {"strays": 1}, {"headers": ["Claim Number", "Provider"]},
], ids=["no table", "two tables", "no search state", "not all fetched", "count differs",
        "no count", "unknown row", "other columns"])
def test_a_list_it_cannot_read_whole_stops(over):
    page = Page()
    page.listing.update(over)
    with pytest.raises(site.ListNotRead):
        site.collect_documents(page)


@pytest.mark.parametrize("bad", [
    row("1234", OLD), row(C1, link="Show details"), row(C1, links=2), row(C1, member=""),
    dict(row(C1), dos="2025-03-07"), dict(row(C1), dos="2/30/2025"),
], ids=["not a claim number", "link of other words", "two links", "no member",
        "other date form", "no such day"])
def test_a_row_it_does_not_recognise_stops_the_list(bad):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page(rows=[row(C2), bad]))


def test_an_empty_claims_page_is_never_taken_for_no_claims():
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page(rows=[]))


def test_a_claim_listed_twice_stops_the_list():
    with pytest.raises(site.ListNotRead):
        site.collect_documents(Page(rows=[row(C1), row(C1)]))


def test_one_member_picked_stops_the_list_and_says_so():
    page = Page()
    page.listing["picker"] = "DANA EXAMPLE"
    with pytest.raises(site.OneMember):
        site.collect_documents(page)


def test_an_account_with_no_member_picker_is_read():
    page = Page()
    page.listing["picker"] = None
    assert len(site.collect_documents(page)) == 4


@pytest.mark.parametrize("page", [
    Page(url="https://www.connectedcarehealth.com.elsewhere.invalid/v3app/a/"),
    Page(url=EOB_URL),
    Page(password=1),
    None,
], ids=["lookalike host", "the document host", "sign-in form", "no page"])
def test_no_list_is_read_off_another_site_or_a_sign_in_page(page):
    with pytest.raises(site.ListNotRead):
        site.collect_documents(page)


def test_a_scoped_run_keeps_only_its_years():
    page = Page(rows=[row(C1, date(2026, 1, 5)), row(C2, date(2025, 12, 30))])
    docs = site.collect_documents(page, keep=lambda year: year == "2025")
    assert {d["document_id"] for d in docs} == {C2}


# -- one claim's documents --------------------------------------------------------

def test_a_claims_details_are_drawn_after_its_number_is_pressed(tmp_path):
    page = Page()
    out = tmp_path / "d.pdf"
    assert site.download_document(page, "Claim Details " + C2, OLD.isoformat(), out,
                                  document_id=C2) == C2
    assert page.pressed == [C2] and not page.asked_eob
    assert C2.encode() in out.read_bytes() or out.stat().st_size > 1000
    assert page.hash == "#claims", "the table is shown again after"


def test_details_that_carry_another_claims_number_are_never_kept(tmp_path):
    page = Page()
    page.details_for[C2] = C1
    out = tmp_path / "d.pdf"
    with pytest.raises(site.ClaimNotShown):
        site.download_document(page, "Claim Details " + C2, "", out, document_id=C2)
    assert not out.exists()


def test_a_claims_eob_is_asked_of_the_document_host_and_kept(tmp_path):
    page = Page()
    out = tmp_path / "e.pdf"
    assert site.download_document(page, "Original EOB " + C1, "", out, document_id=C1) == C1
    assert out.read_bytes() == eob_pdf(C1)
    assert page.asked_eob == [EOB_URL + "&c=" + C1]
    assert not page.went, "no tab is sent anywhere"


def test_both_documents_are_handed_to_delivery_as_its_signature_asks(tmp_path, monkeypatch):
    """The real download path, run with delivery held to its signatures
    (testkit.StrictDelivery): each document is placed, expecting its own
    claim's number."""
    from paperpull_core.testkit import StrictDelivery
    strict = StrictDelivery().install(monkeypatch)
    page = Page()
    assert site.download_document(page, "Claim Details " + C2, "", tmp_path / "d.pdf",
                                  document_id=C2) == C2
    assert site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf",
                                  document_id=C1) == C1
    assert [c.name for c in strict.calls] == ["place", "place"]
    assert [c.arguments["expect"].number for c in strict.calls] == [C2, C1]
    assert strict.calls[1].arguments["data"] == eob_pdf(C1)


def test_an_eob_of_another_claim_is_never_kept(tmp_path):
    page = Page()
    page.eob_bodies[C1] = eob_pdf(C2)
    out = tmp_path / "e.pdf"
    with pytest.raises(site.WrongDocument):
        site.download_document(page, "Original EOB " + C1, "", out, document_id=C1)
    assert not out.exists()


def test_a_claim_with_no_eob_says_so_and_asks_nothing(tmp_path):
    page = Page()
    page.no_eob.add(C1)
    with pytest.raises(site.NoEOB):
        site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf", document_id=C1)
    assert not page.asked_eob


@pytest.mark.parametrize("answer,raised", [
    (Resp(302, location="https://www.connectedcarehealth.com/v3app/a/"), site.EOBRefused),
    (Resp(302, location=EOB_URL + "&again=1"), site.EOBRefused),
    (Resp(401), site.EOBRefused),
    (Resp(200, b"<html><input type='password' name='p'></html>", "text/html"), site.EOBRefused),
    (Resp(200, b"<html>Sorry</html>", "text/html"), site.NotAPDF),
    (Resp(200, b"<html>Sorry</html>" + b" " * 5000, "application/pdf"), site.NotAPDF),
], ids=["redirect off the host", "redirect on the host", "401", "sign-in page", "error page",
        "pdf that is not"])
def test_an_eob_answer_that_is_not_the_pdf_is_never_kept(answer, raised, tmp_path):
    page = Page()
    page.eob_status[C1] = answer
    out = tmp_path / "e.pdf"
    with pytest.raises(raised):
        site.download_document(page, "Original EOB " + C1, "", out, document_id=C1)
    assert not out.exists()
    assert len(page.asked_eob) == 1, "nothing was followed"


def test_a_refused_eob_while_the_list_still_reads_fails_alone(tmp_path, monkeypatch):
    page = Page(rows=[row(C1, OLD), row(C2, OLD)])
    page.eob_status[C1] = Resp(401)
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    app.cmd_run("all")
    assert app.stats["failed"] == 1, "only the refused EOB failed"
    assert len(page.asked_eob) == 2, "the run went on to the next claim's EOB"
    assert page.reloads == 1, "the list was asked of the portal again, not read off the page"


def test_a_refused_eob_and_a_refused_list_is_a_sign_out(tmp_path):
    page = Page()
    page.eob_status[C1] = Resp(401)
    page.signs_out_on_eob = True
    with pytest.raises(site.SessionExpired):
        site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf", document_id=C1)


def test_a_refused_eob_on_a_tab_still_showing_its_table_after_the_sign_in_ended_stops(tmp_path):
    # The table the page holds still reads; only asking the portal again
    # shows that the sign-in ended.
    page = Page()
    page.eob_status[C1] = Resp(401)
    page.reload_signs_out = True
    with pytest.raises(site.SessionExpired):
        site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf", document_id=C1)
    assert page.reloads == 1


def test_a_refused_eob_and_a_tab_that_does_not_load_again_stops_with_the_list_unread(tmp_path):
    page = Page()
    page.eob_status[C1] = Resp(401)
    page.reload_fails = True
    with pytest.raises(site.ListStopped):
        site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf", document_id=C1)


def test_a_refused_eob_and_a_list_that_does_not_answer_stops_with_the_list_unread(
        tmp_path, monkeypatch, capsys):
    from paperpull_core.listing import ListNotRead
    page = Page(rows=[row(C1, OLD), row(C2, OLD)])
    page.eob_status[C1] = Resp(401)
    real = site.read_claims
    reads = []

    def read_claims(p):
        reads.append(1)
        if page.asked_eob:
            raise site.ListNotRead("the list did not answer")
        return real(p)
    monkeypatch.setattr(site, "read_claims", read_claims)
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    assert app.stats["failed"] == 0, "nothing recorded against the EOB"
    assert len(page.asked_eob) == 1


def test_an_eob_link_off_the_document_host_is_not_asked(tmp_path, monkeypatch):
    page = Page()
    real = page._state
    monkeypatch.setattr(page, "_state", lambda c: dict(real(c), href="https://elsewhere.invalid/x.pdf"))
    with pytest.raises(site.OffSite):
        site.download_document(page, "Original EOB " + C1, "", tmp_path / "e.pdf", document_id=C1)
    assert not page.asked_eob


@pytest.mark.parametrize("reads", [1, 2])
def test_not_available_left_from_the_claim_before_is_never_taken_for_this_one(reads):
    page = Page()
    page.left_box[C1] = reads
    got = site.open_claim(page, C1)
    assert got["eob"] and not got["none"], "the EOB the page went on to show was taken"


def test_an_eob_question_never_answered_stops_the_run(tmp_path):
    page = Page()
    page.silent.add(C1)
    with pytest.raises(site.NoEOBAnswer):
        site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)
    assert issubclass(site.NoEOBAnswer, site.SessionExpired)


def test_a_sign_in_form_after_the_press_stops_the_run(tmp_path):
    page = Page()
    page.signs_out_on_press = True
    with pytest.raises(site.SessionExpired):
        site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)


def test_a_claim_gone_from_the_table_is_not_pressed(tmp_path):
    page = Page(rows=[row(C2)])
    with pytest.raises(site.ClaimNotShown):
        site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)
    assert not page.pressed


def test_a_claim_link_of_other_words_is_never_pressed(tmp_path):
    page = Page()
    page.link_words[C1] = "Pay now"
    with pytest.raises(pressing.Stop):
        site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)
    assert not page.pressed


def test_a_list_that_stops_while_a_claim_is_sought_stops_the_run(tmp_path):
    page = Page()
    page.listing["all"] = False
    with pytest.raises(pressing.Stop) as stop:
        site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)
    assert stop.value.list_unread and not page.pressed


@pytest.mark.parametrize("title,claim", [
    ("Claim Details " + C2, C1), ("Something " + C1, C1), ("Claim Details x", "x")])
def test_a_title_that_does_not_name_its_claim_is_refused(title, claim, tmp_path):
    page = Page()
    with pytest.raises(site.ClaimNotShown):
        site.download_document(page, title, "", tmp_path / "d.pdf", document_id=claim)
    assert not page.pressed


# -- the run ------------------------------------------------------------------

def _config(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Insurance Document", "Statement"], "default_start_date": "",
        "min_pdf_bytes": 500, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")
    return cfg


def _app(tmp_path, monkeypatch, page, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    app = app_mod.App(args)
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(app, "browser", lambda: None)
    return app


def run_all(app):
    app.cmd_run("all")
    app.progress.save()
    app.discovery.save()


def saved(tmp_path, folder):
    return sorted(p.name for p in (tmp_path / "out" / folder).glob("*.pdf"))


def test_discover_lists_both_documents_of_every_claim_and_notes_the_list_whole(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, Page(), "--discover")
    assert app.cmd_discover() == 4
    kinds = sorted(d["category"] for d in app.discovery.data.values())
    assert kinds == ["Insurance Document"] * 2 + ["Statement"] * 2
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is True


def test_discover_with_one_member_picked_stops_and_is_not_noted_whole(tmp_path, monkeypatch, capsys):
    page = Page()
    page.listing["picker"] = "DANA EXAMPLE"
    app = _app(tmp_path, monkeypatch, page, "--discover")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert stop.value.code == 0
    assert "Choose All" in capsys.readouterr().out
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def test_a_run_saves_each_claims_two_documents_once_and_skips_them_after(tmp_path, monkeypatch):
    page = Page()
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    eobs, details = saved(tmp_path, "EOBs"), saved(tmp_path, "Claim Details")
    assert len(eobs) == 2 and len(details) == 2
    assert all(C1 in n or C2 in n for n in eobs + details), "each name carries its claim"
    assert len(page.asked_eob) == 2

    # A fresh run, the list read the other way around: nothing again.
    page.listing["rows"].reverse()
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(page.asked_eob) == 2 and len(page.pressed) == 4
    assert saved(tmp_path, "EOBs") == eobs and saved(tmp_path, "Claim Details") == details


def test_two_claims_of_one_day_and_member_are_each_their_own(tmp_path, monkeypatch):
    page = Page(rows=[row(C1), row(C3)])
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(saved(tmp_path, "EOBs")) == 2 and len(saved(tmp_path, "Claim Details")) == 2


def _first_listed_days_ago(tmp_path, monkeypatch, page, days):
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    when = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    for key in list(app.discovery.data):
        app.discovery.update(key, {"discovered_at": when})
    app.discovery.save()


def test_an_old_claim_with_no_eob_is_noted_once_and_not_a_failure(tmp_path, monkeypatch):
    page = Page(rows=[row(C1, OLD)])
    page.no_eob.add(C1)
    monkeypatch.setattr(app_mod.App, "EOB_SEEN_DAYS", 0)
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert app.stats["failed"] == 0 and app.stats["no_eob"] == 1
    assert saved(tmp_path, "Claim Details") and not saved(tmp_path, "EOBs")
    assert not list((tmp_path / "out" / "Diagnostics").glob("failure*"))
    pressed = len(page.pressed)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(page.pressed) == pressed, "a settled claim is not asked again"


def test_an_old_claim_first_listed_lately_is_asked_again_until_a_month_has_passed(tmp_path, monkeypatch):
    # A claim a provider billed late shows long after its date of service,
    # and its EOB comes some days after that.
    page = Page(rows=[row(C1, OLD)])
    page.no_eob.add(C1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    pressed = len(page.pressed)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(page.pressed) > pressed, "first listed today, so it is asked again"
    _first_listed_days_ago(tmp_path, monkeypatch, page, 29)
    pressed = len(page.pressed)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(page.pressed) > pressed, "29 days since first listed is not yet a month"
    _first_listed_days_ago(tmp_path, monkeypatch, page, 30)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    pressed = len(page.pressed)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert len(page.pressed) == pressed, "settled once 30 days have passed"


def test_a_claim_exactly_120_days_past_is_settled_and_119_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod.App, "EOB_SEEN_DAYS", 0)
    today = date.today()
    for days, settled in ((120, True), (119, False)):
        page = Page(rows=[row(C1, today - timedelta(days=days))])
        page.no_eob.add(C1)
        out = tmp_path / str(days)
        out.mkdir()
        run_all(_app(out, monkeypatch, page, "--all", "--yes"))
        pressed = len(page.pressed)
        run_all(_app(out, monkeypatch, page, "--all", "--yes"))
        assert (len(page.pressed) == pressed) is settled, days


def test_a_recent_claim_with_no_eob_yet_is_asked_again(tmp_path, monkeypatch):
    page = Page(rows=[row(C1, RECENT)])
    page.no_eob.add(C1)
    run_all(_app(tmp_path, monkeypatch, page, "--all", "--yes"))
    assert not saved(tmp_path, "EOBs")
    page.no_eob.clear()
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    run_all(app)
    assert len(saved(tmp_path, "EOBs")) == 1 and app.stats["failed"] == 0


def test_a_pilot_with_no_eob_reports_no_problem(tmp_path, monkeypatch, capsys):
    page = Page(rows=[row(C1, OLD)])
    page.no_eob.add(C1)
    _app(tmp_path, monkeypatch, page, "--pilot").cmd_pilot()
    said = capsys.readouterr().out
    assert "No original EOB for this claim (not a failure)" in said
    assert "No problems detected in the pilot." in said


@pytest.mark.parametrize("how", ["silent", "redirect", "sign-in form"])
def test_a_sign_in_that_ended_stops_the_whole_run(how, tmp_path, monkeypatch, capsys):
    page = Page(rows=[row(C1), row(C2)])
    if how == "silent":
        page.silent.update({C1, C2})
    elif how == "redirect":
        for c in (C1, C2):
            page.eob_status[c] = Resp(302, location="https://www.connectedcarehealth.com/")
        page.signs_out_on_eob = True
    else:
        page.signs_out_on_press = True
    app = _app(tmp_path, monkeypatch, page, "--all", "--yes")
    with pytest.raises(SystemExit):
        app.cmd_run("all")
    assert app.stats["failed"] == 0, "not one failure for each document"
    assert "Sign in again" in capsys.readouterr().out
    assert len(page.asked_eob) <= 1


@pytest.mark.parametrize("answer", ["", "no", "y"])
def test_all_from_a_terminal_downloads_nothing_without_yes(answer, tmp_path, monkeypatch, capsys):
    page = Page()
    app = _app(tmp_path, monkeypatch, page, "--all")
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    app.cmd_run("all")
    assert "Type YES" in capsys.readouterr().out
    assert not page.pressed and not app.discovery.data


def test_every_reason_a_document_is_refused_reaches_the_failure_file(tmp_path):
    from paperpull_core import failure
    kinds = {kind.__name__ for kind in site.NotSaved.__subclasses__()}
    assert set(site.WHY_NOT_SAVED) == set(site.FAILURE_REASONS) == kinds
    for why in site.FAILURE_REASONS.values():
        path = failure.write_failure(tmp_path, "all", step="capture the document", reason=why,
                                     provider="Connected Care", say=lambda *a, **k: None)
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
                      "says so and stops", "e-statement"):
            assert stale not in folded, (where, stale)


# -- getting to Claims -----------------------------------------------------------

def test_claims_is_opened_from_the_menu_when_another_page_shows(tmp_path, monkeypatch):
    page = Page()
    page.on_claims = False
    app = _app(tmp_path, monkeypatch, page, "--discover")
    assert app.cmd_discover() == 4
    assert page.pressed == ["menu"] and not page.went


def test_claims_already_open_is_not_opened_again():
    page = Page()
    site.go_to_claims(page)
    assert page.pressed == []


def test_the_table_is_scrolled_until_every_claim_is_fetched():
    page = Page(rows=[row(C1)])
    page.listing["all"] = False
    page.batches = [[row(C2)], [row(C3)]]
    page.listing["total"] = 3
    site.go_to_claims(page)
    assert page.scrolls == 2
    assert [c["claim"] for c in site.read_claims(page)] == [C1, C2, C3]


def test_a_table_that_stops_growing_is_never_read_as_whole():
    page = Page(rows=[row(C1)])
    page.listing["all"] = False
    site.go_to_claims(page)
    assert page.scrolls == 3
    with pytest.raises(site.ListNotRead):
        site.read_claims(page)


@pytest.mark.parametrize("menu", [
    [("CLAIMS", "/a"), ("CLAIMS", "/b")], [("CLAIMS", "https://elsewhere.invalid/claims")],
    [("Claims | Pay now", "/a")],
], ids=["two claims links", "off the site", "other words"])
def test_a_claims_link_it_cannot_trust_is_not_pressed(menu):
    page = Page()
    page.on_claims = False
    page.menu = menu
    with pytest.raises(site.ListNotRead):
        site.go_to_claims(page)
    assert page.pressed == []


def test_a_sign_in_page_is_not_taken_for_another_page_of_the_portal():
    page = Page(password=1)
    page.on_claims = False
    with pytest.raises(site.SessionExpired):
        site.go_to_claims(page)
    assert page.pressed == []


def test_a_claim_is_found_again_after_the_tab_left_claims(tmp_path):
    page = Page()
    page.on_claims = False
    assert site.download_document(page, "Claim Details " + C1, "", tmp_path / "d.pdf", document_id=C1)
    assert page.pressed == ["menu", C1]


def test_the_guard_takes_the_claims_link_and_a_claim_number_only():
    assert site.is_safe_control("CLAIMS") and site.is_safe_control("Claims")
    assert site.is_safe_control(C1)
    for other in ("Claim", "Claims Search", "My Claims", "Pharmacy Claims", "Claims | Pay"):
        assert not site.is_safe_control(other), other


def test_headers_the_page_sets_in_capitals_are_still_known():
    page = Page()
    page.listing["headers"] = [h.upper() for h in page.listing["headers"]]
    assert len(site.read_claims(page)) == 2


def test_a_page_with_no_claims_menu_says_to_sign_in_again(tmp_path, monkeypatch, capsys):
    page = Page()
    page.on_claims = False
    page.menu = []
    with pytest.raises(site.NoMenu):
        site.go_to_claims(page)
    app = _app(tmp_path, monkeypatch, page, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "Sign in again" in said and page.pressed == []


# -- a sign-in that ended while the table still showed -----------------------

def test_not_available_after_the_sign_in_ended_is_never_taken_for_no_eob(tmp_path):
    """Live, 2026-12-27: a tab still showing Claims after its sign-in ended
    drew Not Available for a claim that has an EOB, and turned into the
    sign-in page a moment later."""
    page = Page()
    page.no_eob.add(C1)
    page.stale = True
    with pytest.raises(site.SessionExpired):
        site.open_claim(page, C1)
    assert page.listeners == []


def test_not_available_that_turns_into_the_sign_in_page_stops(monkeypatch):
    page = Page()
    page.no_eob.add(C1)
    waits = []

    def wait(ms):
        waits.append(ms)
        if ms == site.SETTLE_MS:
            page.password = 1
    monkeypatch.setattr(page, "wait_for_timeout", wait)
    with pytest.raises(site.SessionExpired):
        site.open_claim(page, C1)


@pytest.mark.parametrize("answer", [302, 401, 500], ids=["redirect", "refused", "error"])
def test_an_eob_question_answered_badly_is_never_believed(answer):
    page = Page()
    page.ask_status[C1] = answer
    with pytest.raises(site.SessionExpired):
        site.open_claim(page, C1)


def test_a_signed_in_no_eob_is_still_believed():
    page = Page()
    page.no_eob.add(C1)
    got = site.open_claim(page, C1)
    assert got["none"] and not got["eob"]


def test_another_claims_answer_does_not_count():
    assert site._eob_answer(Asked("https://www.connectedcarehealth.com" + site.EOB_ASK_PATH + C2,
                                  200, "application/json"), C1) is None
    assert site._eob_answer(Asked("https://elsewhere.invalid" + site.EOB_ASK_PATH + C1,
                                  200, "application/json"), C1) is None
