"""Express Scripts' claims list and one claim's details.

The list is heard as the page asks for it, page by page, and read whole or
not at all. A claim's details are taken only when the page asked for that
claim and the answer carries the row's Rx number and date of service. The
presses are a page number and a claim's "View claim details", each only
after its words pass the guard.

No browser is started. The page is a stand-in that answers as the site was
seen to (shapes only), and every id, number, name and date is invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import expressscripts_site as site

APP = "https://www.express-scripts.com/frontend/consumer/"
DATA = "https://" + site.DATA_HOST


def claim(n, day="03/07/2026", rx=None):
    return {"claimId": "9%017d" % n, "rxNumber": rx or "1%011d" % n, "dateOfService": day,
            "medication": {"name": "Examplin"}, "personNumber": "01"}


class Request:
    def __init__(self, method, body):
        self.method, self.post_data = method, (json.dumps(body) if body is not None else None)


class Response:
    def __init__(self, path, status, body, sent=None, method="POST", host=DATA):
        self.url, self.status, self._body = host + path, status, body
        self.request = Request(method, sent)

    def json(self):
        return self._body


class Locator:
    def __init__(self, page, css, n, text=""):
        self.page, self.css, self.n, self.text = page, css, n, text

    def filter(self, has_text=None):
        if "paginator" in self.css:
            shown = [str(i) for i in self.page.shown_pages() if has_text.search(str(i))]
            return Locator(self.page, self.css, len(shown), shown[0] if shown else "")
        return self

    def count(self):
        return self.n

    def inner_text(self, timeout=None):
        return self.text


class Site:
    """A stand-in member page. `claims` is every claim the account has."""

    def __init__(self, claims, people=1, checked=("18-months",), label="View claim details, Examplin",
                 status=200, details=None, medication=()):
        self.claims, self.people, self.checked, self.label = claims, people, list(checked), label
        self.status, self.details_override, self.medication = status, details, list(medication)
        self.url = APP + "#/"
        self.listeners, self.current, self.pressed, self.marked = [], 1, [], None
        # Knobs for the ways a real page has been seen, or could be, to differ.
        self.radios, self.member_cached, self.stale_screen, self.dashboard = 5, False, False, None
        self.shown = 1

    # -- the page ------------------------------------------------------------
    def on(self, event, fn):
        self.listeners.append(fn)

    def remove_listener(self, event, fn):
        self.listeners.remove(fn)

    def _answer(self, *responses):
        for r in responses:
            for fn in list(self.listeners):
                fn(r)

    def wait_for_timeout(self, ms):
        pass

    def is_closed(self):
        return False

    def title(self):
        return "Claim History"

    def locator(self, css):
        if "password" in css:
            return Locator(self, css, 0)
        if "paginator" in css:
            return Locator(self, css, 0)
        if "data-paperpull-row" in css:
            return Locator(self, css, 1 if self.marked is not None else 0)
        return Locator(self, css, 0)

    def shown_pages(self):
        last = max(1, (len(self.claims) + 9) // 10)
        return [p for p in range(max(1, self.current - 2), min(last, self.current + 2) + 1)]

    def _summary(self, page_no):
        offset = (page_no - 1) * 10
        sent = {"claimsOffset": str(offset), "limit": True, "medication": self.medication}
        body = {"totalClaims": str(len(self.claims)), "pageNo": str(page_no),
                "claims": self.claims[offset:offset + 10]}
        return Response(site.SUMMARY_PATH, self.status, body if self.status == 200 else None, sent)

    def evaluate(self, js, arg=None):
        if "location.hash" in js and arg is None:
            self.url = APP + "#/"
            if self.dashboard:
                self._answer(self.dashboard)
            return None
        if "location.hash" in js:
            self.url = APP + arg
            self.current = self.shown = 1
            if not self.member_cached:
                self._answer(Response(site.MEMBER_PATH, 200, {"patients": [{}] * self.people}, None, "GET"))
            self._answer(self._summary(1))
            return None
        if "data-paperpull-row" in js:
            rows = self.claims[(self.current - 1) * 10:(self.current - 1) * 10 + 10]
            if 0 <= arg < len(rows):
                self.marked = rows[arg]
                return {"count": len(rows), "label": self.label}
            return {"count": len(rows), "label": ""}
        if "paginator" in js:
            rows = self.claims[(self.shown - 1) * 10:(self.shown - 1) * 10 + 10]
            return {"pagers": 1, "current": str(self.shown), "total": str(len(self.claims)),
                    "radios": self.radios, "checked": self.checked, "links": len(rows)}
        raise AssertionError("an unexpected script: " + js[:60])

    # -- what a press does -----------------------------------------------------
    def press(self, locator, what):
        self.pressed.append(what)
        if "page number" in what:
            self.current = int(locator.text)
            self._answer(self._summary(self.current))
            if not self.stale_screen:
                self.shown = self.current
        elif "View claim details" in what:
            c = self.marked
            self.url = APP + "#/prescription-claims-history/claims-details"
            body = dict(c, status="PAID", type="RETAIL", totalCost="12.34", planPay="10.00",
                        memberCost="2.34", pharmacy={"pharmacyName": "Corner <Pharmacy>"})
            if self.details_override:
                body.update(self.details_override)
            self._answer(Response(site.DETAILS_PATH, 200, body,
                                  {"id": c["claimId"], "dos": c["dateOfService"], "rxNumber": c["rxNumber"]}))


@pytest.fixture(autouse=True)
def presses(monkeypatch):
    def click(page, locator, *, css, what, words, step="press a control", **k):
        page.press(locator, what)
    monkeypatch.setattr(site.pressing, "click", click)
    monkeypatch.setattr(site, "ANSWER_WAIT_MS", 500)


def test_every_claim_is_read_page_by_page_with_only_page_numbers_pressed():
    page = Site([claim(i) for i in range(23)])
    got = site.read_claims(page)
    assert [c["claim"] for c in got] == ["9%017d" % i for i in range(23)]
    assert [(c["page"], c["row"]) for c in got][9:12] == [(1, 9), (2, 0), (2, 1)]
    assert got[0]["date"] == "2026-03-07"
    assert page.pressed == ["a page number under the claims list"] * 2


def test_the_documents_carry_the_claim_id():
    docs = site.collect_documents(Site([claim(i) for i in range(12)]))
    assert docs[11] == {"title": "Claim Details 9%017d" % 11, "date": "2026-03-07", "period": "2026-03",
                        "account": "", "document_id": "9%017d" % 11}
    years = site.collect_documents(Site([claim(1), claim(2, "12/30/2025")]), keep=lambda y: y == "2025")
    assert [d["document_id"] for d in years] == ["9%017d" % 2]


@pytest.mark.parametrize("broken", [
    lambda cs: cs[:5] + cs[6:],                                  # a page short of its count
    lambda cs: cs[:12] + [cs[3]] + cs[13:],                      # a claim listed twice
    lambda cs: cs[:2] + [dict(cs[2], dateOfService="2026-03-07")] + cs[3:],   # another date form
    lambda cs: cs[:2] + [dict(cs[2], claimId="")] + cs[3:],      # a row with no id
    lambda cs: cs[:2] + [dict(cs[2], rxNumber="RX1")] + cs[3:],  # an Rx number not digits
    lambda cs: [],                                               # nothing at all
])
def test_a_list_that_does_not_add_up_or_read_is_refused(broken):
    cs = [claim(i) for i in range(15)]
    page = Site(cs)
    bad = broken(cs)
    if len(bad) == len(cs) - 1:
        # The site counts all fifteen but answers one fewer.
        page._summary_real = page._summary

        def short(page_no, real=page._summary):
            r = real(page_no)
            r._body["claims"] = bad[(page_no - 1) * 10:(page_no - 1) * 10 + 10]
            return r
        page._summary = short
    else:
        page.claims = bad
    with pytest.raises(site.ListNotRead):
        site.read_claims(page)


def test_a_filtered_list_is_refused():
    with pytest.raises(site.NotDefaultFilter):
        site.read_claims(Site([claim(1)], checked=["6-months"]))
    with pytest.raises(site.NotDefaultFilter):
        site.read_claims(Site([claim(1)], medication=["Examplin"]))


def test_an_account_with_several_people_is_refused_until_seen():
    with pytest.raises(site.SeveralPeople):
        site.read_claims(Site([claim(1)], people=2))


@pytest.mark.parametrize("status", [401, 403])
def test_a_signed_out_answer_stops_as_signed_out(status):
    with pytest.raises(site.SessionExpired):
        site.read_claims(Site([claim(1)], status=status))


def test_no_answer_is_a_list_not_read_and_a_sign_in_tab_is_signed_out():
    page = Site([claim(1)])
    page._answer = lambda *r: None
    with pytest.raises(site.ListNotRead):
        site.read_claims(page)
    page = Site([claim(1)])
    page.url = "https://" + site.LOGIN_HOST + "/oauth2/default/v1/authorize"
    with pytest.raises(site.ListNotRead):
        # Not on the site at all: nothing is asked of the tab.
        site.read_claims(page)


def test_an_answer_from_another_host_is_never_heard():
    page = Site([claim(1)])
    real = page._summary
    page._summary = lambda n: Response(site.SUMMARY_PATH, 200, real(n)._body,
                                       {"claimsOffset": "0", "medication": []},
                                       host="https://p-esrx.digitaledge.express-scripts.com.elsewhere.invalid")
    with pytest.raises(site.ListNotRead):
        site.read_claims(page)


def test_a_claim_is_opened_on_its_own_page_and_proven_before_it_is_kept():
    cs = [claim(i) for i in range(25)]
    page = Site(cs)
    got = site.open_claim(page, cs[21]["claimId"])
    assert got["claimId"] == cs[21]["claimId"]
    assert page.pressed == ["a page number under the claims list"] * 2 + ["a claim's View claim details link"]


def test_a_claim_on_the_first_page_presses_no_page_number():
    cs = [claim(i) for i in range(25)]
    page = Site(cs)
    assert site.open_claim(page, cs[4]["claimId"])["claimId"] == cs[4]["claimId"]
    assert page.pressed == ["a claim's View claim details link"]


def test_a_claim_no_longer_listed_is_not_shown():
    page = Site([claim(i) for i in range(5)])
    with pytest.raises(site.ClaimNotShown):
        site.open_claim(page, "9%017d" % 77)
    assert "a claim's View claim details link" not in page.pressed


@pytest.mark.parametrize("override", [{"rxNumber": "1%011d" % 999}, {"dateOfService": "03/08/2026"}])
def test_details_that_are_not_the_rows_are_refused(override):
    page = Site([claim(i) for i in range(3)], details=override)
    with pytest.raises(site.WrongDocument):
        site.open_claim(page, "9%017d" % 1)


@pytest.mark.parametrize("label", ["Refill, Examplin", "View claim details and refill, Examplin", ""])
def test_a_link_with_other_words_is_never_pressed(label):
    page = Site([claim(i) for i in range(3)], label=label)
    with pytest.raises(SystemExit):
        site.open_claim(page, "9%017d" % 1)
    assert "a claim's View claim details link" not in page.pressed


def test_a_claim_id_not_in_the_seen_form_is_never_sought():
    page = Site([claim(1)])
    for bad in ("", "abc", "12-34"):
        with pytest.raises(site.ClaimNotShown):
            site.download_document(page, f"Claim Details {bad}", "", "x.pdf", document_id=bad)
    with pytest.raises(site.ClaimNotShown):
        site.download_document(page, "Something else", "", "x.pdf", document_id="9%017d" % 1)
    assert page.pressed == []


def test_the_details_are_drawn_with_every_value_escaped():
    out = site.details_html("912345678901234567", {
        "status": "PAID", "dateOfService": "03/07/2026", "rxNumber": "100000000001",
        "medication": {"name": "<script>x</script>", "strength": "10 MG"},
        "pharmacy": {"pharmacyName": "A & B", "address": {"city": "Town", "state": "CA"}},
        "totalCost": "12.5", "memberCost": "", "prescriber": {}})
    assert "<script>" not in out and "&lt;script&gt;" in out and "A &amp; B" in out
    assert "Claim 912345678901234567" in out and "$12.5" in out
    assert "Prescriber details" not in out, "a section with nothing in it is left out"
    assert "You paid" not in out


def test_the_cost_summary_reads_as_the_claim_page_does():
    out = site.details_html("912345678901234567", {
        "totalCost": "1234.5", "planPay": "1100.00", "memberCost": "25.00",
        "product": {"discount": "109.50", "name": "Savings Program"},
        "notes": ["*Example note text"]})
    assert "$1,234.50" in out
    assert "($1,100.00)" in out
    assert "<th>Discounts</th><td>($109.50)</td>" in out
    assert "<th>You paid</th><td>$25.00</td>" in out
    assert "Savings Program" in out and "Example note text" in out
    assert out.index("Plan paid") < out.index("Discounts") < out.index("You paid")


def test_no_discount_draws_no_discount_line():
    out = site.details_html("912345678901234567", {
        "totalCost": "10.00", "planPay": "5.00", "memberCost": "5.00",
        "product": {"discount": "0.00", "name": "Savings Program"}})
    assert "Discounts" not in out and "Savings Program" not in out


def test_the_details_are_handed_to_delivery_as_its_signature_asks(tmp_path, monkeypatch):
    """The real download path, run with delivery held to its signatures
    (testkit.StrictDelivery): the drawing is placed expecting its own claim's
    id, and drawn from the answer the page was given."""
    from paperpull_core import receipt_pdf
    from paperpull_core.testkit import StrictDelivery
    drawn = []
    monkeypatch.setattr(receipt_pdf, "inert_pdf_bytes",
                        lambda page, html, base="": drawn.append(html) or b"%PDF-1.4 drawn")
    strict = StrictDelivery().install(monkeypatch)
    cs = [claim(i) for i in range(14)]
    page = Site(cs)
    wanted = cs[12]["claimId"]
    assert site.download_document(page, "Claim Details " + wanted, "", tmp_path / "d.pdf",
                                  document_id=wanted) == wanted
    assert [c.name for c in strict.calls] == ["place"]
    assert strict.calls[0].arguments["expect"].number == wanted
    assert strict.calls[0].arguments["data"] == b"%PDF-1.4 drawn"
    assert "Claim " + wanted in drawn[0] and "Corner &lt;Pharmacy&gt;" in drawn[0]


def test_a_drawing_delivery_finds_wrong_is_never_kept(tmp_path, monkeypatch):
    from paperpull_core import delivery, receipt_pdf
    from paperpull_core.testkit import StrictDelivery
    monkeypatch.setattr(receipt_pdf, "inert_pdf_bytes", lambda page, html, base="": b"%PDF-1.4 x")
    StrictDelivery(outcome=delivery.WRONG).install(monkeypatch)
    page = Site([claim(1)])
    with pytest.raises(site.WrongDocument):
        site.download_document(page, "Claim Details " + "9%017d" % 1, "", tmp_path / "d.pdf",
                               document_id="9%017d" % 1)
    assert not (tmp_path / "d.pdf").exists()


def test_a_drawing_that_fails_saves_nothing(tmp_path, monkeypatch):
    from paperpull_core import receipt_pdf

    def broken(page, html, base=""):
        raise RuntimeError("no drawing")
    monkeypatch.setattr(receipt_pdf, "inert_pdf_bytes", broken)
    page = Site([claim(1)])
    assert site.download_document(page, "Claim Details " + "9%017d" % 1, "", tmp_path / "d.pdf",
                                  document_id="9%017d" % 1) == ""
    assert not (tmp_path / "d.pdf").exists()


# -- edge cases a review turned up --------------------------------------------------


def test_rows_for_two_people_are_refused_when_the_member_answer_is_not_asked_again():
    cs = [claim(i) for i in range(12)]
    cs[11] = dict(cs[11], personNumber="02")
    page = Site(cs)
    page.member_cached = True
    with pytest.raises(site.SeveralPeople):
        site.read_claims(page)
    one = Site([claim(i) for i in range(12)])
    one.member_cached = True
    assert len(site.read_claims(one)) == 12, "one person's rows, member answer cached, read as before"


def test_a_date_filter_that_is_not_shown_is_not_taken_to_be_on_18_months():
    page = Site([claim(1)])
    page.radios = 0
    with pytest.raises(site.ListNotRead):
        site.read_claims(page)


def test_what_the_dashboard_asks_for_on_the_way_is_never_taken_for_the_list():
    cs = [claim(i) for i in range(15)]
    page = Site(cs)
    page.url = APP + site.CLAIMS_ROUTE
    page.dashboard = Response(site.SUMMARY_PATH, 200, {"totalClaims": "3", "claims": cs[:3]},
                              {"claimsOffset": "0", "limit": False, "medication": []})
    assert len(site.read_claims(page)) == 15


def test_a_row_is_never_picked_from_a_page_still_showing_after_a_turn():
    cs = [claim(i) for i in range(25)]
    page = Site(cs)
    page.stale_screen = True
    with pytest.raises(SystemExit):
        site.open_claim(page, cs[21]["claimId"])
    assert "a claim's View claim details link" not in page.pressed
    listing = Site(cs)
    listing.stale_screen = True
    with pytest.raises(site.ListNotRead):
        site.read_claims(listing)


def test_a_mail_order_claim_listed_by_its_mail_rx_number_is_kept():
    page = Site([claim(i) for i in range(3)], details={"mailRxNumber": "1%011d" % 1,
                                                      "rxNumber": "2%011d" % 1})
    assert site.open_claim(page, "9%017d" % 1)["mailRxNumber"] == "1%011d" % 1


def test_answers_in_other_shapes_draw_without_breaking():
    out = site.details_html("912345678901234567", {
        "notes": "Refill too soon", "prescriber": "DR EXAMPLE", "pharmacy": ["x"],
        "medication": "Examplin", "product": 5, "totalCost": "1"})
    assert out.count(">Note<") == 1 and "Refill too soon" in out
    assert "DR EXAMPLE" not in out, "a part that is not a record is left out, not guessed at"


class _Shown:
    def __init__(self, url, text):
        self.url, self._text = url, text

    def title(self):
        return "Express Scripts"

    def locator(self, css):
        page = self

        class L:
            def inner_text(self, timeout=None):
                return page._text
        return L()


def test_a_claims_own_words_are_never_read_as_a_challenge():
    words = "Status details: Refill too soon, try again later"
    assert site.detect_security_challenge(_Shown(APP + site.DETAILS_ROUTE, words)) is None
    assert site.detect_security_challenge(_Shown(APP + site.CLAIMS_ROUTE, words))
