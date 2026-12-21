"""The checks that have to pass before this app touches a real account.
No browser, no network, invented values only."""
import ast
import base64
import io
import json
import logging
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ziply_site as site  # noqa: E402
import ziply_docs as docs  # noqa: E402
from paperpull_core import testkit  # noqa: E402
from paperpull_core.run_reporting import ListNotRead  # noqa: E402

FAKE_ACCOUNT = "98765432100001234"
OTHER_ACCOUNT = "98765432100005678"
FAKE_TOKEN = "Bearer fake-token-not-real-0000"
PDF = b"%PDF-1.4 " + b"x" * 3000


def stmt(day, inv, status="CLOSED"):
    return {"status": status, "date": day, "amount_due": "10", "id": inv,
            "url": f"https://ziplyfiber.com/api/myacc/billinginvoice?invoiceId={inv}", "__typename": "BillStatement"}


ROWS = [stmt("2026-10-13", "50000003", "OPEN"), stmt("2026-09-13", "50000002"), stmt("2026-08-13", "50000001")]


def answer(rows, error=False, status=200, message=None):
    return {"data": {"billStatements": {"error": error, "APIStatus": status, "message": message,
                                        "billStatements": rows, "__typename": "BillStatementsResponse"}}}


class Req:
    def __init__(self, op="billingDetails", headers=None, account=FAKE_ACCOUNT, variables=None, post_data=None,
                 method="POST", url=None, query="query x { y }"):
        self.method = method
        self.url = site.API_URL if url is None else url
        if variables is None:
            variables = {"accountNumber": account}
        self.post_data = post_data if post_data is not None else json.dumps(
            {"operationName": op, "variables": variables, "query": query})
        self._headers = {"authorization": FAKE_TOKEN, "requestid": "r-0", "cookie": "never-taken",
                         "content-type": "application/json"} if headers is None else headers

    def all_headers(self):
        return dict(self._headers)


class Locator:
    def __init__(self, n=0):
        self.n = n

    def count(self):
        return self.n


class Page:
    def __init__(self, rows=ROWS, settled=None, asks=True, headers=None, listing=None, pdf=PDF, pdf_status=200,
                 accounts=(FAKE_ACCOUNT,), pdf_answer=None):
        self.rows, self.asks, self.headers, self.listing = rows, asks, headers, listing
        self.settled = settled or site.DOCUMENTS_URL
        self.url = "about:blank"
        self.pdf, self.pdf_status, self.pdf_answer = pdf, pdf_status, pdf_answer
        self.accounts = accounts
        self.handlers, self.asked = [], []
        self.loads = 0

    def on(self, event, h):
        self.handlers.append(h)

    def remove_listener(self, event, h):
        self.handlers.remove(h)

    def wait_for_timeout(self, ms):
        pass

    def goto(self, url, **k):
        self.loads += 1
        self.url = self.settled
        if self.asks:
            for h in list(self.handlers):
                for account in self.accounts:
                    h(Req(headers=self.headers, account=account))

    def locator(self, sel):
        return Locator(1 if "password" in sel and "login" in self.settled.lower() else 0)

    def evaluate(self, js, arg=None):
        self.asked.append(arg)
        if arg[0] == site.API_URL:
            return self.listing or {"status": 200, "data": answer(self.rows)}
        if self.pdf_answer is not None:
            return dict(self.pdf_answer)
        if self.pdf_status != 200:
            return {"status": self.pdf_status, "type": "text/html"}
        return {"status": 200, "type": "application/pdf", "b64": base64.b64encode(self.pdf).decode()}

    def lists_asked(self):
        return sum(1 for a in self.asked if a[0] == site.API_URL)

    def bills_asked(self):
        return [a[0] for a in self.asked if a[0] != site.API_URL]


# What one bill's PDF can be answered with that read as a sign-out, a 401, a
# 403, a redirect, and a page where the PDF should be.
REFUSALS = {
    "401": {"pdf_status": 401},
    "403": {"pdf_status": 403},
    "redirect": {"pdf_answer": {"status": 0, "redirected": True}},
    "page": {"pdf": b"<!doctype html><title>Sign in</title><p>made-up page words 4417</p>"},
}


class SignsOutAtTheBill(Page):
    """A session that ends as the bill is asked for. The bill is refused
    and so is the list read after it, by the sign-in page or by the API."""

    def __init__(self, how="sign-in page", **kw):
        super().__init__(**kw)
        self.how = how

    def evaluate(self, js, arg=None):
        got = super().evaluate(js, arg)
        if arg[0] != site.API_URL:
            if self.how == "sign-in page":
                self.settled, self.asks = "https://ziplyfiber.com/login", False
            else:
                self.listing = {"status": 401}
        return got


class ListFailsAfterTheBill(Page):
    """The bill is refused, and the list read again after it answers 500,
    holds no bill, or the page stops answering while it is waited for, so
    the browser raises its own error. None of them says the session ended,
    and none says it still holds."""

    def __init__(self, how, **kw):
        kw.setdefault("pdf_status", 403)
        super().__init__(**kw)
        self.how, self.gone = how, False

    def evaluate(self, js, arg=None):
        if self.gone and arg[0] == site.API_URL and self.how == "500":
            self.asked.append(arg)
            return {"status": 500}
        got = super().evaluate(js, arg)
        if arg[0] != site.API_URL:
            self.gone = True
            if self.how == "empty":
                self.rows = []
        return got

    def wait_for_timeout(self, ms):
        if self.gone and self.how == "timeout":
            raise TimeoutError("Timeout 30000ms exceeded")


UNREAD = ("500", "timeout", "empty")

SIGN_IN = "https://ziplyfiber.com/login"


def statements_req(account=FAKE_ACCOUNT, headers=None):
    """The page's own Past bills request, as Billing asks it on load."""
    return Req(op="billStatements", headers=headers,
               variables={"accountNumber": account, "isCurrentBill": False, "billsRequired": 5})


class StallsFor(Page):
    """Billing whose first n loads ask about no account (#251), the loads
    in `silent` when it is given. Every load, by goto or by reload, is
    counted in `loads` and kept in `gone_to`. `extra` is fired on every
    load, `answer` (the page's own billingDetails by default) on a load
    that is not silent, `lands` puts a load on another address and a load
    in `raises` raises the way a timed out goto does, firing nothing."""

    def __init__(self, n=0, silent=None, extra=(), answer=None, lands=None, raises=(), password=False, **kw):
        super().__init__(**kw)
        self.silent = set(silent) if silent is not None else set(range(1, n + 1))
        self.extra, self.answer = list(extra), answer
        self.lands, self.raises, self.password = dict(lands or {}), set(raises), password
        # Every load, as (what it was asked to load, the address it was on).
        self.gone_to = []

    def _load(self, target):
        self.gone_to.append((target, self.url))
        self.loads += 1
        at = self.loads
        if at in self.raises:
            raise TimeoutError("Timeout 60000ms exceeded")
        self.url = self.lands.get(at, self.settled)
        if any(m in self.url for m in site.LOGIN_URL_MARKERS):
            return
        fired = list(self.extra)
        if at not in self.silent:
            fired += self.answer if self.answer is not None else [
                Req(headers=self.headers, account=a) for a in self.accounts]
        for h in list(self.handlers):
            for r in fired:
                h(r)

    def goto(self, url, **k):
        self._load(url)

    def reload(self, **k):
        self._load("reload")

    def is_closed(self):
        return False

    def locator(self, sel):
        signed_out = self.password or "login" in (self.url or "").lower()
        return Locator(1 if "password" in sel and signed_out else 0)


class Hosts(unittest.TestCase):
    def test_only_ziplyfiber_com_over_https(self):
        self.assertTrue(site.is_safe_url("https://ziplyfiber.com/myaccount/billing"))
        for u in ("http://ziplyfiber.com/", "https://www.ziplyfiber.com/", "https://smetrics.ziplyfiber.com/",
                  "https://ziplyfiber.com.evil.test/", "", None):
            self.assertFalse(site.is_safe_url(u), u)

    def test_a_bill_is_its_invoice_address_only(self):
        self.assertTrue(site.is_download_url(site.invoice_url("50000003")))
        for u in (site.invoice_url("50000003") + "&token=x", site.BASE + "/api/myacc/other?invoiceId=1",
                  site.BASE + site.DOWNLOAD_PATH + "?invoiceId=abc", site.BASE + site.DOWNLOAD_PATH):
            self.assertFalse(site.is_download_url(u), u)
        self.assertEqual(site.invoice_url("12"), "")


class Controls(unittest.TestCase):
    def test_the_bill_link_is_a_document(self):
        for name in ("VIEW PDF", "View Bill", "View Internet Bill"):
            self.assertTrue(site.is_safe_control(name), name)

    def test_everything_else_is_refused(self):
        for name in ("MAKE A PAYMENT", "MANAGE AUTOPAY", "TURN OFF", "Upgrade", "Return equipment",
                     "Edit profile", "Update payment method", "Log out", "View Utility Bill", "", "   "):
            self.assertFalse(site.is_safe_control(name), name)

    def test_credit_is_not_edit(self):
        self.assertIsNone(site.FORBIDDEN_CONTROL_RE.search("Credit Statement"))
        self.assertIsNotNone(site.FORBIDDEN_CONTROL_RE.search("Edit profile"))


class Rows(unittest.TestCase):
    def test_statements_are_known_by_account_and_invoice_and_dated(self):
        got = site.bills_of(answer(ROWS), FAKE_ACCOUNT)
        self.assertEqual([d.date_text for d in got], ["2026-10-13", "2026-09-13", "2026-08-13"])
        self.assertEqual([d.document_id for d in got],
                         ["bill-1234-50000003", "bill-1234-50000002", "bill-1234-50000001"])
        self.assertEqual({d.account for d in got}, {"XXXX-1234"})

    def test_unreadable_statements_stop_the_list_with_what_was_read(self):
        for broken in (stmt("2026-07-13", "x1"), dict(stmt("2026-07-13", "50000009"), url="https://evil.test/x.pdf"),
                       stmt("2026-02-30", "50000009"), stmt("2026-07-13", "50000003")):
            with self.assertRaises(site.ListStopped) as stop:
                site.bills_of(answer(ROWS + [broken]), FAKE_ACCOUNT)
            self.assertEqual(len(stop.exception.docs), 3, broken)

    def test_a_list_as_long_as_asked_for_or_an_error_stops(self):
        many = [stmt("2020-01-01", str(60000000 + i)) for i in range(site.BILLS_ASKED)]
        many = [dict(r, date=f"{2000 + i // 12:04d}-{i % 12 + 1:02d}-13") for i, r in enumerate(many)]
        for a in (answer(many), answer(ROWS, error=True), {"data": {}}, []):
            with self.assertRaises(site.ListStopped):
                site.bills_of(a, FAKE_ACCOUNT)
        with self.assertRaises(site.SessionExpired):
            site.bills_of({"errors": [{"message": "Unauthorized"}]}, FAKE_ACCOUNT)

    def test_an_empty_or_failed_list_is_never_whole(self):
        """A list with no bills, or one the API marks as failed in its own
        block, was read as a whole history with nothing in it."""
        for a in (answer([]), answer([], status=500), answer(ROWS, status=500), answer(ROWS, status="ERR"),
                  answer(ROWS, message="Account is being migrated"), answer([], error=True, status=200)):
            with self.assertRaises(site.ListStopped, msg=a):
                site.bills_of(a, FAKE_ACCOUNT)
        for said in (None, "", "Success", "OK"):
            self.assertEqual(len(site.bills_of(answer(ROWS, message=said), FAKE_ACCOUNT)), 3, said)

    def test_a_block_that_says_the_session_ended_is_signed_out(self):
        for a in (answer([], error=True, status=401, message="Token expired"),
                  answer([], status=403),
                  answer([], error=True, status=500, message="Invalid token"),
                  {"errors": [{"message": "Invalid token"}]}):
            with self.assertRaises(site.SessionExpired, msg=a):
                site.bills_of(a, FAKE_ACCOUNT)

    def test_rules_classify(self):
        self.assertIsInstance(json.loads((HERE / "document_rules.json").read_text()), dict)


class ListWhole(unittest.TestCase):
    def setUp(self):
        site._RUN.clear()

    def test_the_pages_own_query_is_asked_with_more_bills_and_its_headers(self):
        page = Page()
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        url, headers, body = page.asked[0]
        self.assertEqual(url, site.API_URL)
        self.assertEqual(set(headers), {"authorization", "requestid"})
        self.assertEqual(body["operationName"], "billStatements")
        self.assertEqual(body["variables"], {"billsRequired": site.BILLS_ASKED, "isCurrentBill": False,
                                             "accountNumber": FAKE_ACCOUNT})
        self.assertTrue(body["query"].startswith("query billStatements"))

    def test_a_page_that_never_asks_or_carries_no_authorization_stops(self):
        for page in (Page(asks=False), Page(headers={"content-type": "application/json"}),
                     Page(settled="https://ziplyfiber.com/myaccount")):
            with self.assertRaises(site.ListStopped):
                site.collect_download_docs(page)

    def test_a_page_that_asks_about_two_accounts_stops_and_lists_nothing(self):
        """Only the first account the page asked about was read, and the
        list was called whole."""
        page = Page(accounts=(FAKE_ACCOUNT, OTHER_ACCOUNT))
        with self.assertRaises(site.SeveralAccounts) as stop:
            site.collect_download_docs(page)
        self.assertEqual((stop.exception.count, stop.exception.docs), (2, []))
        self.assertEqual(page.lists_asked(), 0)
        self.assertIn(OTHER_ACCOUNT, site.private_words())
        # The same account asked about twice is one account.
        self.assertEqual(len(site.collect_download_docs(Page(accounts=(FAKE_ACCOUNT, FAKE_ACCOUNT)))), 3)

    def test_a_signed_out_site_or_a_refused_list_is_session_expired(self):
        for page in (Page(asks=False, settled="https://ziplyfiber.com/login"), Page(listing={"status": 401})):
            with self.assertRaises(site.SessionExpired):
                site.collect_download_docs(page)

    def test_a_list_the_page_could_not_ask_stops_rather_than_raise_its_own_error(self):
        class Gone(Page):
            def evaluate(self, js, arg=None):
                raise RuntimeError("Execution context was destroyed")
        with self.assertRaises(site.ListStopped):
            site.collect_download_docs(Gone())
        with self.assertRaises(site.SessionExpired):
            site.collect_download_docs(Gone(settled="https://ziplyfiber.com/login", asks=False))


def test_billing_that_does_not_open_logs_only_the_error_kind(caplog, monkeypatch):
    stop = site.ListStopped("could not open /home/alex/Bills/statement.pdf")

    def cannot_open(page):
        raise stop

    monkeypatch.setattr(site, "_open", cannot_open)
    monkeypatch.setattr(site, "_last_open_stop", None)
    with caplog.at_level(logging.INFO):
        assert site.goto_documents(Page()) is False
    assert site.open_stop() is stop
    assert caplog.messages == ["Billing did not open: ListStopped"]


class Download(unittest.TestCase):
    def setUp(self):
        site._RUN.clear()
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def test_the_bill_with_that_id_and_date_is_fetched(self):
        page = Page()
        self.assertTrue(site.download_bill(page, None, "2026-09-13", self.out,
                                           href=site.DOWNLOAD_PATH, document_id="bill-1234-50000002"))
        self.assertEqual(self.out.read_bytes(), PDF)
        self.assertEqual(page.asked[-1][0], site.invoice_url("50000002"))

    def test_the_list_this_run_read_is_used_for_each_bill(self):
        """Each bill opened Billing and asked the whole list again."""
        page = Page()
        site.collect_download_docs(page)
        for inv, day in (("50000003", "2026-10-13"), ("50000002", "2026-09-13")):
            self.assertTrue(site.download_bill(page, None, day, self.out, href=site.DOWNLOAD_PATH,
                                               document_id=f"bill-1234-{inv}"))
        self.assertEqual((page.loads, page.lists_asked()), (1, 1))
        # A bill the kept list does not hold reads it once more.
        self.assertFalse(site.download_bill(page, None, "2026-07-13", self.out, href=site.DOWNLOAD_PATH,
                                            document_id="bill-1234-50000000"))
        self.assertEqual((page.loads, page.lists_asked()), (2, 2))

    def test_a_record_that_does_not_match_is_not_fetched(self):
        for doc_id, day, href in (("bill-1234-50000002", "2026-08-13", site.DOWNLOAD_PATH),
                                  ("bill-1234-50000099", "2026-09-13", site.DOWNLOAD_PATH),
                                  ("bill-1234-50000002", "2026-09-13", "/other"),
                                  ("50000002", "2026-09-13", site.DOWNLOAD_PATH)):
            page = Page()
            site._RUN.clear()
            self.assertFalse(site.download_bill(page, None, day, self.out, href=href, document_id=doc_id))
            self.assertFalse(any("billinginvoice" in str(a[0]) for a in page.asked))
            self.assertFalse(self.out.exists())

    def test_a_bill_of_another_account_stops_the_run_once(self):
        """With the page on another account every recorded bill went to
        Manual Review, one after another."""
        page = Page(accounts=(OTHER_ACCOUNT,))
        with self.assertRaises(site.OtherAccountShown) as shown:
            site.download_bill(page, None, "2026-09-13", self.out, href=site.DOWNLOAD_PATH,
                               document_id="bill-1234-50000002")
        self.assertEqual((shown.exception.wanted, shown.exception.shown), ("1234", "5678"))
        self.assertFalse(any("billinginvoice" in str(a[0]) for a in page.asked))

    def test_a_list_that_stops_while_bills_download_reaches_the_run(self):
        for page in (Page(rows=[]), Page(listing={"status": 200, "data": answer(ROWS, status=500)}),
                     Page(accounts=(FAKE_ACCOUNT, OTHER_ACCOUNT))):
            site._RUN.clear()
            with self.assertRaises(site.ListStopped):
                site.download_bill(page, None, "2026-09-13", self.out, href=site.DOWNLOAD_PATH,
                                   document_id="bill-1234-50000002")
            self.assertFalse(self.out.exists())

    def _take(self, page, inv="50000002", day="2026-09-13", trace=None):
        return site.download_bill(page, None, day, self.out, href=site.DOWNLOAD_PATH,
                                  document_id=f"bill-1234-{inv}", trace=trace)

    def test_a_bill_refused_while_the_list_still_reads_fails_alone(self):
        """A 401, a 403, a redirect or a page for one bill was read as a
        sign-out, so every run stopped at that bill and Continue stopped
        there again (#124). The list is read again with the call that proves
        a session, and a list that still reads leaves the refusal that
        bill's own."""
        for how, kw in REFUSALS.items():
            for kept in (False, True):
                site._RUN.clear()
                page = Page(**kw)
                if kept:
                    site.collect_download_docs(page)
                trace = []
                self.assertFalse(self._take(page, trace=trace), (how, kept))
                self.assertFalse(self.out.exists(), (how, kept))
                # The list is read once more after the refusal, and the bill
                # is asked for once, never a second time.
                self.assertEqual((page.loads, page.lists_asked()), (2, 2), (how, kept))
                self.assertEqual(page.bills_asked(), [site.invoice_url("50000002")], (how, kept))
                self.assertIn({"note": "refused, the list still reads"}, trace, (how, kept))
                self.assertNotIn("made-up page words", json.dumps(trace))

    def test_the_list_read_after_a_refusal_serves_the_next_bill(self):
        page = Page(pdf_status=403)
        site.collect_download_docs(page)
        self.assertFalse(self._take(page))
        page.pdf_status = 200
        self.assertTrue(self._take(page, inv="50000001", day="2026-08-13"))
        self.assertEqual(self.out.read_bytes(), PDF)
        self.assertEqual((page.loads, page.lists_asked()), (2, 2))

    def test_a_bill_refused_and_a_list_refused_after_it_is_a_sign_out(self):
        """A session that ended refuses the list too, and only that stops
        the run as signed out."""
        for how in ("sign-in page", "401"):
            for kept in (False, True):
                site._RUN.clear()
                page = SignsOutAtTheBill(how, pdf_status=401)
                if kept:
                    site.collect_download_docs(page)
                with self.assertRaises(site.SessionExpired, msg=(how, kept)):
                    self._take(page)
                self.assertFalse(self.out.exists())
                self.assertEqual(len(page.bills_asked()), 1, (how, kept))

    def test_a_list_read_after_a_refusal_that_stops_or_shows_another_account_reaches_the_run(self):
        page = Page(pdf_status=403)
        site.collect_download_docs(page)
        page.rows = []
        with self.assertRaises(site.ListStopped):
            self._take(page)
        site._RUN.clear()
        page = Page(pdf_status=403)
        site.collect_download_docs(page)
        page.accounts = (OTHER_ACCOUNT,)
        with self.assertRaises(site.OtherAccountShown) as shown:
            self._take(page)
        self.assertEqual((shown.exception.wanted, shown.exception.shown), ("1234", "5678"))
        self.assertFalse(self.out.exists())
        self.assertEqual(len(page.bills_asked()), 1)

    def test_a_list_read_again_after_a_refusal_that_does_not_answer_stops_unread(self):
        """A list that answers 500, holds nothing, or a page that stops
        answering while it is read again, is neither a sign-out nor this
        bill's own failure. A page that stopped answering reached the run as
        the bill's failure, so the run went on with no session shown."""
        for how in UNREAD:
            for kept in (False, True):
                site._RUN.clear()
                page = ListFailsAfterTheBill(how)
                if kept:
                    site.collect_download_docs(page)
                with self.assertRaises(site.ListStopped, msg=(how, kept)) as stopped:
                    self._take(page)
                self.assertNotIsInstance(stopped.exception, site.SessionExpired)
                self.assertFalse(self.out.exists(), (how, kept))
                self.assertEqual(len(page.bills_asked()), 1, (how, kept))

    def test_a_json_answer_fails_that_bill_alone(self):
        """A JSON error for one bill was read as a sign-out, which stopped
        every run at that bill."""
        for body in (b'{"error": true, "message": "Invoice not available"}', b"[]"):
            site._RUN.clear()
            self.assertFalse(site.download_bill(Page(pdf=body), None, "2026-09-13", self.out,
                                                href=site.DOWNLOAD_PATH, document_id="bill-1234-50000002"))
            self.assertFalse(self.out.exists())


class WhyStopped(unittest.TestCase):
    """A list that stops names its check, with yes or no facts and counts
    only, so the failure file says which statement and which part of it
    (#251, where the file said only "the list stopped partway")."""

    def stop(self, a):
        with self.assertRaises(site.ListStopped) as stop:
            site.bills_of(a, FAKE_ACCOUNT)
        return stop.exception

    def test_each_statement_check_is_named_with_its_place(self):
        url = "https://ziplyfiber.com/api/myacc/billinginvoice?invoiceId="
        cases = [
            ("not an object", "a string", site.NOT_AN_OBJECT, 2),
            ("bad id", stmt("2026-07-13", "x1"), site.UNREADABLE_ID, 2),
            ("no address", dict(stmt("2026-07-13", "50000009"), url=None), site.NOT_ITS_PDF, 2),
            ("relative", dict(stmt("2026-07-13", "50000009"),
                              url="/api/myacc/billinginvoice?invoiceId=50000009"), site.NOT_ITS_PDF, 2),
            ("token", dict(stmt("2026-07-13", "50000009"), url=url + "50000009&token=abc"), site.NOT_ITS_PDF, 2),
            ("time", stmt("2026-07-13T00:00:00Z", "50000009"), site.NOT_A_DAY, 2),
            # The second statement of id 50000002 is the list's third.
            ("twice", stmt("2026-07-13", "50000002"), site.ONE_ID_TWICE, 3),
        ]
        for name, row, check, at in cases:
            rows = ROWS[:1] + [row] + ROWS[1:]
            stop = self.stop(answer(rows))
            self.assertEqual((stop.facts["check"], stop.facts["statement"], stop.facts["statements"]),
                             (check, at, 4), name)
            self.assertEqual(len(stop.docs), at - 1, name)

    def test_the_address_and_date_are_told_as_yes_or_no(self):
        row = dict(stmt("2026-07-13", "50000009"), url="/api/myacc/billinginvoice?invoiceId=50000009")
        f = self.stop(answer(ROWS + [row])).facts
        self.assertEqual((f["has address"], f["address is relative"], f["address on this host"],
                          f["address is the invoice path"], f["address query is only the invoice"],
                          f["address names this id"], f["id is a number"], f["id length"]),
                         (True, True, False, True, True, True, True, 8))
        f = self.stop(answer([stmt("2026-07-13T08:00:00Z", "50000009")])).facts
        self.assertEqual((f["has date"], f["date is year first"], f["date has a time"],
                          f["date is month first"]), (True, True, True, False))
        f = self.stop(answer([stmt("7/13/2026", "50000009")])).facts
        self.assertEqual((f["date is year first"], f["date is month first"]), (False, True))
        f = self.stop(answer([dict(stmt("2026-07-13", "50000009"), url="")])).facts
        self.assertEqual((f["has address"], f["address is https"]), (False, False))

    def test_list_level_stops_name_their_check(self):
        for a, check in ((answer([]), "a list with no bills"),
                         (answer(ROWS, status=500), "the account api answered another status"),
                         (answer(ROWS, error=True), "the account api answered the bill list with an error"),
                         ({"data": {}}, "the account api answered with no bill list")):
            self.assertEqual(self.stop(a).facts["check"], check)

    def test_facts_that_cannot_be_taken_leave_the_stop(self):
        original = site.statement_facts
        site.statement_facts = lambda *a, **k: 1 / 0
        try:
            stop = self.stop(answer(ROWS + [stmt("2026-07-13", "x1")]))
        finally:
            site.statement_facts = original
        self.assertEqual(stop.facts, {"check": site.UNREADABLE_ID, "statement": 4, "statements": 4})
        self.assertEqual(len(stop.docs), 3)
        self.assertEqual(site.ListStopped("Odd: 4417").facts, {})

    def test_every_fact_and_check_comes_back_whole(self):
        """A failure file writes any word not on its list as its shape, so
        every key and check a stop can carry is sent through a real one."""
        import re
        from paperpull_core import failure
        source = (HERE / "ziply_site.py").read_text(encoding="utf-8")
        checks = set(re.findall(r'"check": "([a-z ]+)"', source))
        checks |= {site.NOT_AN_OBJECT, site.UNREADABLE_ID, site.NOT_ITS_PDF, site.NOT_A_DAY, site.ONE_ID_TWICE}
        checks |= {"the account api answered the bill list with errors", "the bill list holds no statements",
                   "billing settled off its own address", "the bill list names no account number"}
        keys = set(site.statement_facts({"id": "1", "url": "u", "date": "d"}, "c", 1, 1))
        keys.add("listed before it stopped")
        others = {"accounts", "status", "error"}
        # What a Billing that did not finish loading says (#251).
        stall = {"times loaded", "api requests seen", "customer contact seen", "bill statements seen"}
        tmp = Path(tempfile.mkdtemp())
        # The id's shape and the address's other keys, one group (#251).
        shape = set(site.statement_facts({"id": "1", "url": "u", "date": "d"}, "c", 1, 1)["shape"])
        asked = docs.App._stop_facts(site.ListStopped("x", None, {"check": site.UNREADABLE_ID}))
        ask = {k: v for k, v in asked.items() if k != "list stop"}
        extra = {"list stop": {k: True for k in sorted(keys)}, "other": {k: True for k in sorted(others)},
                 "loading": {k: True for k in sorted(stall)}, "shape": {k: True for k in sorted(shape)},
                 "checks": {f"c{i}": c for i, c in enumerate(sorted(checks))}, **ask}
        # The failure file keeps 20 keys of a dict and drops the rest.
        self.assertLessEqual(len(keys), 20)
        self.assertLessEqual(len(shape), 20)
        with redirect_stdout(io.StringIO()):
            path = failure.write_failure(tmp, command="discover", step="read the documents list",
                                         reason="the list stopped partway", provider="Ziply Fiber",
                                         extra=extra)
        got = json.loads(Path(path).read_text(encoding="utf-8"))["extra"]
        self.assertEqual(set(got["list_stop"]), {k.replace(" ", "_") for k in keys})
        self.assertEqual(set(got["other"]), others)
        self.assertEqual(set(got["loading"]), {k.replace(" ", "_") for k in stall})
        self.assertEqual(set(got["checks"].values()), checks)
        self.assertIn(STALLED, checks)
        self.assertEqual(set(got["shape"]), {k.replace(" ", "_") for k in shape})
        self.assertTrue(ask)
        self.assertEqual({k: got[k.replace(" ", "_")] for k in ask}, ask)

    def test_several_accounts_and_an_address_written_otherwise_say_so(self):
        stop = site.SeveralAccounts(2)
        self.assertEqual((stop.facts["check"], stop.facts["accounts"], stop.count), ("more than one account", 2, 2))
        url = "https://ziplyfiber.com/api/myacc/billinginvoice?invoiceId=50000009"
        for written, otherwise in ((url + "#top", True), (url + "&", True),
                                   ("https://ziplyfiber.com/other?invoiceId=50000009", False)):
            f = self.stop(answer(ROWS + [dict(stmt("2026-07-13", "50000009"), url=written)])).facts
            self.assertEqual((f["check"], f["address written otherwise"]), (site.NOT_ITS_PDF, otherwise), written)

    def test_every_check_is_words_a_failure_file_keeps(self):
        from paperpull_core import failure
        for check in (site.NOT_AN_OBJECT, site.UNREADABLE_ID, site.NOT_ITS_PDF, site.NOT_A_DAY,
                      site.ONE_ID_TWICE):
            self.assertRegex(check, failure._STEP_RE)

    def test_a_list_read_again_that_stops_names_its_check_too(self):
        app = make_app(tempfile.mkdtemp(), "--resume")
        stop = self.stop(answer(ROWS + [stmt("2026-07-13", "50000003")]))
        with redirect_stdout(io.StringIO()):
            try:
                app.list_changed(stop)
            except SystemExit:
                pass
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], "the list changed or stopped")
        self.assertEqual((report["extra"]["list_stop"]["check"], report["extra"]["list_stop"]["statement"]),
                         (site.ONE_ID_TWICE, 4))

    def test_the_failure_file_and_diagnose_name_the_check_and_nothing_of_the_list(self):
        canary_id, canary_url = "44174417", "https://ziplyfiber.com/zebulon/canary.pdf"
        row = dict(stmt("2026-07-13", canary_id), url=canary_url, amount_due="4417.17")
        page = Page(rows=ROWS + [row])
        app = make_app(tempfile.mkdtemp(), "--discover")
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        with redirect_stdout(io.StringIO()) as said:
            try:
                app.cmd_discover()
            except SystemExit:
                pass
        self.assertIn("is not its own PDF", said.getvalue())
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], "the list stopped partway")
        got = report["extra"]["list_stop"]
        self.assertEqual((got["check"], got["statement"], got["statements"], got["listed_before_it_stopped"],
                          got["address_on_this_host"], got["address_is_the_invoice_path"]),
                         (site.NOT_ITS_PDF, 4, 4, 3, True, False))
        app.page = lambda: page
        with redirect_stdout(io.StringIO()):
            app.cmd_diagnose()
        diagnose = (app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8")
        self.assertIn('"list_stop"', diagnose)
        self.assertIn("address is the invoice path", diagnose.replace("_", " "))
        written = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*") if p.is_file())
        for word in (canary_id, "zebulon", "canary", "4417", FAKE_ACCOUNT, FAKE_TOKEN):
            self.assertNotIn(word, written, word)


def make_app(tmp, *args):
    config = json.loads((HERE / "config.example.json").read_text())
    config.update({"owner": "Tester Example", "output_dir": str(Path(tmp) / "out"),
                   "delay_min_seconds": 0, "delay_max_seconds": 0})
    cfg = Path(tmp) / "config.json"
    cfg.write_text(json.dumps(config))
    return docs.App(docs.build_parser().parse_args([*args, "--config", str(cfg)]))


class Orchestrator(unittest.TestCase):
    def setUp(self):
        site._RUN.clear()

    def test_persisted_record_is_keyed_by_the_account_and_invoice_and_named_for_the_account(self):
        app = make_app(tempfile.mkdtemp(), "--discover")
        for r in site.bills_of(answer(ROWS), FAKE_ACCOUNT):
            app._record_rawdoc(r, site.BILLING_URL)
        app.discovery.save()
        rec = app.discovery.get("id:XXXX-1234:bill-1234-50000003")
        self.assertEqual((rec["href"], rec["document_id"], rec["summary"], rec["account"]),
                         (site.DOWNLOAD_PATH, "bill-1234-50000003", "Internet Bill XXXX-1234", "XXXX-1234"))
        self.assertEqual(docs.told_apart_by(rec), "50000003")

    def _listed_then(self, page):
        tmp = tempfile.mkdtemp()
        app = make_app(tmp, "--resume")
        for r in site.bills_of(answer(ROWS), FAKE_ACCOUNT):
            app._record_rawdoc(r, site.BILLING_URL)
        app.discovery.save()
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        return app

    def test_a_list_that_stops_while_bills_download_stops_the_run_once_unread(self):
        page = Page(rows=[])
        app = self._listed_then(page)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(ListNotRead):
            app.process(app._select())
        self.assertEqual(page.loads, 1)
        self.assertNotIn("Nothing was saved", out.getvalue())
        self.assertEqual(app.progress.data, {})

    def _run_with(self, page):
        """A Run All's downloads over the three listed bills, with what it
        printed and logged."""
        app = self._listed_then(page)
        app._delay = lambda *a, **k: None
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        ended = None
        try:
            with redirect_stdout(seen):
                app.process(app._select())
        except SystemExit as e:
            ended = e
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        return app, ended, seen.getvalue()

    def test_one_bill_refused_while_the_list_reads_fails_alone_and_the_rest_are_saved(self):
        """The refused bill stopped the run before, so the bills after it
        were never asked for, and every later run stopped at it again."""
        class RefusesOne(Page):
            def evaluate(self, js, arg=None):
                if arg[0] == site.invoice_url("50000002"):
                    self.asked.append(arg)
                    return {"status": 200, "type": "text/html",
                            "b64": base64.b64encode(REFUSALS["page"]["pdf"]).decode()}
                return super().evaluate(js, arg)
        page = RefusesOne(pdf=testkit.text_pdf(["Ziply Fiber made-up bill"]))
        app, ended, said = self._run_with(page)
        self.assertIsNone(ended, said)
        states = {k: v["state"] for k, v in app.progress.data.items()}
        self.assertEqual(states, {"id:XXXX-1234:bill-1234-50000003": "Completed",
                                  "id:XXXX-1234:bill-1234-50000002": "Failed",
                                  "id:XXXX-1234:bill-1234-50000001": "Completed"})
        self.assertEqual((app.stats["failed"], len(app.stats["new_files"])), (1, 2))
        self.assertEqual(said.count("Nothing was saved, and the next run tries it again"), 1)
        self.assertNotIn("signed out", said)
        self.assertEqual(page.bills_asked().count(site.invoice_url("50000002")), 1)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*")
                          if p.is_file() and p.suffix in (".json", ".csv", ".txt", ".log"))
        self.assertIn("refused, the list still reads", written)
        for word in ("made-up page words", "4417", FAKE_ACCOUNT, FAKE_TOKEN):
            self.assertNotIn(word, said + written)

    def test_one_bill_refused_and_the_list_after_it_stop_the_run_as_signed_out(self):
        page = SignsOutAtTheBill(pdf_status=403)
        app, ended, said = self._run_with(page)
        self.assertIsInstance(ended, SystemExit)
        self.assertNotIsInstance(ended, ListNotRead)
        self.assertIn("answered as signed out", " ".join(said.split()))
        self.assertNotIn("Nothing was saved", said)
        self.assertEqual(app.progress.data, {})
        self.assertEqual(len(page.bills_asked()), 1)

    def test_one_bill_refused_and_a_list_that_does_not_answer_stop_the_run_unread(self):
        """Nothing is recorded against the bill, so the next run that lists
        takes it again, and the run is not called signed out."""
        for how in UNREAD:
            site._RUN.clear()
            page = ListFailsAfterTheBill(how)
            app, ended, said = self._run_with(page)
            self.assertIsInstance(ended, ListNotRead, (how, said))
            self.assertEqual(app.progress.data, {}, how)
            self.assertEqual(app.stats["failed"], 0, how)
            self.assertNotIn("signed out", " ".join(said.split()), how)
            self.assertEqual(len(page.bills_asked()), 1, how)
            self.assertNotIn("Timeout 30000ms", said, how)

    def test_a_page_on_another_account_stops_the_run_once_and_names_it(self):
        page = Page(accounts=(OTHER_ACCOUNT,))
        app = self._listed_then(page)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as ended:
            app.process(app._select())
        self.assertNotIsInstance(ended.exception, ListNotRead)
        said = " ".join(out.getvalue().split())
        self.assertIn("the account ending 5678", said)
        self.assertIn("Choose the account ending 1234", said)
        self.assertEqual(page.loads, 1)
        self.assertEqual(app.progress.data, {})


class Privacy(unittest.TestCase):
    def test_the_account_and_authorization_stay_out_of_logs_stdout_and_files(self):
        site._RUN.clear()
        tmp = tempfile.mkdtemp()
        app = make_app(tmp, "--all")
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            with redirect_stdout(seen):
                for r in site.collect_download_docs(Page()):
                    app._record_rawdoc(r, site.BILLING_URL)
                app.discovery.save()
                app.check_session = lambda p: None
                app._delay = lambda *a, **k: None
                app._on_its_site = lambda: Page()
                app.process(app._select(limit=1))
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*")
                          if p.is_file() and p.suffix in (".json", ".csv", ".txt", ".log"))
        for word in (FAKE_ACCOUNT, FAKE_TOKEN, "fake-token"):
            self.assertNotIn(word, seen.getvalue() + written)
        self.assertIn(FAKE_ACCOUNT, site.private_words())


class NothingPressed(unittest.TestCase):
    def test_the_site_layer_never_clicks_fills_selects_or_presses(self):
        tree = ast.parse((HERE / "ziply_site.py").read_text(encoding="utf-8"))
        called = {n.func.attr for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        for verb in ("click", "dblclick", "tap", "fill", "type", "press", "select_option", "check",
                     "uncheck", "set_input_files", "dispatch_event", "press_sequentially"):
            self.assertNotIn(verb, called, verb)


STALLED = "billing did not finish loading"


def plain(facts):
    """A stop's facts with its keys as plain strings, spaces for _."""
    return {str(k).replace("_", " "): v for k, v in (facts or {}).items()}


class BillingStalls(unittest.TestCase):
    """The Billing page loaded part of the way and never asked about its
    account, so the run stopped at "billing named no account" with the
    reason "the list stopped partway" (#251). Billing is loaded once more,
    the page's own billStatements also names the account, and a second
    stall stops with words and facts of its own."""

    def setUp(self):
        site._RUN.clear()
        site.set_private_words([])

    def stalled(self, page):
        with self.assertRaises(site.ListStopped) as stop:
            site.collect_download_docs(page)
        self.assertNotIsInstance(stop.exception, site.SeveralAccounts)
        return stop.exception

    # The bug

    def test_a_page_silent_once_is_loaded_again_and_read(self):
        page = StallsFor(1)
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        self.assertEqual(page.loads, 2)
        url, headers, body = page.asked[0]
        self.assertEqual(url, site.API_URL)
        self.assertEqual(headers, {"authorization": FAKE_TOKEN, "requestid": "r-0"})
        self.assertEqual(body["variables"]["accountNumber"], FAKE_ACCOUNT)

    def test_a_page_silent_twice_stops_with_its_own_check_and_counts(self):
        page = StallsFor(2)
        stop = self.stalled(page)
        self.assertEqual((page.loads, page.lists_asked()), (2, 0))
        facts = plain(stop.facts)
        self.assertNotEqual(facts["check"], "billing named no account")
        self.assertEqual(facts["check"], STALLED)
        self.assertIs(type(facts["api requests seen"]), int)
        self.assertIs(type(facts["customer contact seen"]), bool)
        self.assertIs(type(facts["bill statements seen"]), bool)

    def test_billing_is_loaded_again_once_and_only_once(self):
        page = StallsFor(5)
        self.stalled(page)
        self.assertEqual(page.loads, 2)

    # The page's own billStatements as the account source

    def test_the_pages_own_bill_statements_names_the_account(self):
        page = StallsFor(0, answer=[statements_req()])
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        url, headers, body = page.asked[0]
        self.assertEqual(body["variables"]["accountNumber"], FAKE_ACCOUNT)
        self.assertEqual(headers, {"authorization": FAKE_TOKEN, "requestid": "r-0"})
        self.assertIn(FAKE_ACCOUNT, site.private_words())

    def test_both_requests_of_one_account_are_one_account(self):
        page = StallsFor(0, answer=[Req(), statements_req()])
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        self.assertEqual((page.loads, page.lists_asked()), (1, 1))

    def test_two_accounts_from_either_request_are_several(self):
        for answer in ([Req(), statements_req(OTHER_ACCOUNT)],
                       [statements_req(), statements_req(OTHER_ACCOUNT)]):
            site.set_private_words([])
            page = StallsFor(0, answer=answer)
            with self.assertRaises(site.SeveralAccounts) as stop:
                site.collect_download_docs(page)
            self.assertEqual((stop.exception.count, stop.exception.docs, page.lists_asked()), (2, [], 0))
            self.assertIn(FAKE_ACCOUNT, site.private_words())
            self.assertIn(OTHER_ACCOUNT, site.private_words())

    def test_bill_statements_with_no_authorization_stops(self):
        page = StallsFor(0, answer=[statements_req(headers={"content-type": "application/json"})])
        stop = self.stalled(page)
        self.assertEqual(stop.facts["check"], "the page account request carried no authorization")
        self.assertEqual(page.lists_asked(), 0)

    def test_a_malformed_bill_statements_is_never_an_account(self):
        def raw(**k):
            return Req(op="billStatements", **k)
        broken = {
            "letters": statements_req("ABC123"), "short": statements_req("12345"),
            "25 digits": statements_req("1" * 25), "missing": raw(variables={"isCurrentBill": False}),
            "a number": raw(variables={"accountNumber": int(FAKE_ACCOUNT)}),
            "variables a list": raw(variables=[FAKE_ACCOUNT]),
            "not json": raw(post_data="not json"), "a json list": raw(post_data="[]"),
            "a GET": raw(method="GET"), "another path": raw(url="https://ziplyfiber.com/myapi/other"),
            "another host": raw(url="https://evil.example/myapi"),
            "another operation": Req(op="billStatementsX"),
        }
        for name, req in broken.items():
            page = StallsFor(99, extra=[req])
            stop = self.stalled(page)
            self.assertEqual((page.loads, page.lists_asked()), (2, 0), name)
            self.assertEqual(stop.facts["check"], STALLED, name)

    # Signed out, empty and stalled kept apart

    def test_the_sign_in_page_on_the_first_load_is_signed_out_at_once(self):
        page = StallsFor(99, lands={1: SIGN_IN})
        with self.assertRaises(site.SessionExpired):
            site.collect_download_docs(page)
        self.assertEqual(page.loads, 1)

    def test_the_sign_in_page_on_the_second_load_is_signed_out(self):
        page = StallsFor(1, lands={2: SIGN_IN})
        with self.assertRaises(site.SessionExpired):
            site.collect_download_docs(page)
        self.assertEqual(page.loads, 2)

    def test_a_password_field_on_a_silent_billing_is_signed_out_at_once(self):
        page = StallsFor(99, password=True)
        with self.assertRaises(site.SessionExpired):
            site.collect_download_docs(page)
        self.assertEqual(page.loads, 1)

    def test_silence_is_never_signed_in(self):
        self.assertFalse(site.bill_list_opens(StallsFor(2)))
        site._RUN.clear()
        self.assertFalse(site.goto_documents(StallsFor(2)))
        page = StallsFor(2)
        app = make_app(tempfile.mkdtemp(), "--login")
        app.page = lambda: page
        app.close = lambda: None
        with redirect_stdout(io.StringIO()) as said:
            app.cmd_login()
        self.assertNotIn("Success", said.getvalue())

    def test_customer_contact_alone_is_heard_and_never_an_account(self):
        page = StallsFor(99, extra=[Req(op="customerContact")])
        stop = self.stalled(page)
        facts = plain(stop.facts)
        self.assertEqual((facts["customer contact seen"], facts["bill statements seen"], facts["api requests seen"]),
                         (True, False, 2))
        self.assertEqual((page.loads, page.lists_asked()), (2, 0))

    # Interrupted and retried loads

    def test_a_first_load_that_times_out_is_loaded_again(self):
        page = StallsFor(0, raises={1})
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        self.assertEqual(page.loads, 2)

    def test_two_loads_that_time_out_stop(self):
        page = StallsFor(0, raises={1, 2})
        self.stalled(page)
        self.assertEqual(page.loads, 2)

    def test_a_page_closed_while_waited_for_is_never_a_session(self):
        class Closes(StallsFor):
            def wait_for_timeout(self, ms):
                if self.loads >= 1:
                    raise RuntimeError("Target page, context or browser has been closed")
        with self.assertRaises(site.ListStopped) as stop:
            site.collect_download_docs(Closes(99))
        self.assertNotIsInstance(stop.exception, site.SessionExpired)
        site._RUN.clear()
        self.assertFalse(site.goto_documents(Closes(99)))

    def test_a_read_again_that_stalls_once_still_fetches_the_bill(self):
        out = Path(tempfile.mkdtemp()) / "bill.pdf"
        page = StallsFor(silent={2})
        site.collect_download_docs(page)
        site._RUN.clear()
        self.assertTrue(site.download_bill(page, None, "2026-09-13", out, href=site.DOWNLOAD_PATH,
                                           document_id="bill-1234-50000002"))
        self.assertEqual((page.loads, out.read_bytes()), (3, PDF))

    def test_a_read_again_that_stalls_twice_stops_the_run_once(self):
        page = StallsFor(2)
        tmp = tempfile.mkdtemp()
        app = make_app(tmp, "--resume")
        for r in site.bills_of(answer(ROWS), FAKE_ACCOUNT):
            app._record_rawdoc(r, site.BILLING_URL)
        app.discovery.save()
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        with redirect_stdout(io.StringIO()), self.assertRaises(ListNotRead):
            app.process(app._select())
        self.assertEqual((page.loads, app.progress.data, app.stats["failed"]), (2, {}, 0))
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(report["extra"]["list_stop"]["check"], STALLED)

    # Read only

    def test_a_load_off_billing_is_followed_by_billing_by_its_address(self):
        page = StallsFor(99, lands={1: "https://example.com/elsewhere"})
        self.stalled(page)
        self.assertEqual([t for t, _ in page.gone_to], [site.DOCUMENTS_URL, site.DOCUMENTS_URL])
        self.assertEqual(page.lists_asked(), 0)

    def test_every_load_is_of_billing(self):
        for page in (StallsFor(1), StallsFor(2), StallsFor(0, raises={1}),
                     StallsFor(99, lands={1: "https://ziplyfiber.com/myaccount/billing?x=1"})):
            site._RUN.clear()
            try:
                site.collect_download_docs(page)
            except site.ListStopped:
                pass
            self.assertEqual(page.loads, 2)
            for target, was_on in page.gone_to:
                self.assertTrue(target == site.DOCUMENTS_URL
                                or (target == "reload" and site._settled_here(type("P", (), {"url": was_on}))),
                                (target, was_on))

    # Failure file, Diagnose and privacy

    def _discover(self, page):
        app = make_app(tempfile.mkdtemp(), "--discover")
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        with redirect_stdout(io.StringIO()) as said:
            with self.assertRaises(SystemExit) as ended:
                app.cmd_discover()
        self.assertEqual(ended.exception.code, 1)
        return app, said.getvalue()

    def test_discover_writes_the_stall_with_its_own_reason(self):
        from paperpull_core import failure
        app, said = self._discover(StallsFor(2, extra=[Req(op="customerContact")]))
        self.assertNotIn("stopped partway", said)
        self.assertIn("did not finish loading", said)
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], STALLED)
        self.assertRegex(report["reason"], failure._STEP_RE)
        self.assertNotIn(report["reason"], ("the list stopped partway", "unnamed step"))
        got = plain(report["extra"]["list_stop"])
        self.assertEqual((got["check"], got["api requests seen"], got["customer contact seen"],
                          got["bill statements seen"], got["listed before it stopped"], got["times loaded"]),
                         (STALLED, 2, True, False, 0, 2))

    def test_diagnose_writes_the_stall(self):
        page = StallsFor(2, extra=[Req(op="customerContact")])
        app = make_app(tempfile.mkdtemp(), "--diagnose")
        app.page = lambda: page
        with redirect_stdout(io.StringIO()):
            app.cmd_diagnose()
        found = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
        got = plain(found["list_stop"])
        self.assertEqual((got["check"], got["api requests seen"], got["customer contact seen"],
                          got["bill statements seen"]), (STALLED, 2, True, False))

    def test_nothing_the_page_asked_is_written(self):
        canary = "44174417441744"
        zebulon = Req(op="zebulonQuery", account=canary, headers={"authorization": "Bearer zebulon-4417"},
                      query="query canary { zebulon }")
        page = StallsFor(2, extra=[zebulon, Req(op="customerContact", account=canary)])
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            app, said = self._discover(page)
            app.page = lambda: page
            with redirect_stdout(io.StringIO()) as more:
                app.cmd_diagnose()
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*") if p.is_file())
        everything = said + more.getvalue() + seen.getvalue() + written
        self.assertIn(STALLED, written)
        for word in (canary, "zebulon", "zebulonQuery", "canary", "4417", "customerContact", "billStatements"):
            self.assertNotIn(word, everything, word)

    # The review of 2a478a56

    def test_the_headers_are_the_first_heard_with_the_authorization(self):
        """billStatements heard first without the authorization stopped the
        list, where billingDetails after it carried it."""
        page = StallsFor(0, answer=[statements_req(headers={"content-type": "application/json"}), Req()])
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        self.assertEqual(page.asked[0][1], {"authorization": FAKE_TOKEN, "requestid": "r-0"})

    def _opening(self, page):
        app = make_app(tempfile.mkdtemp(), "--discover")
        app.page = lambda: page
        app.asked = 0

        def check(p):
            app.asked += 1
        app.check_session = check
        return app

    def test_a_billing_that_never_loads_is_opened_once_in_the_tab_opened_for_it(self):
        """A Billing that never loads, opened in the tab opened for the run,
        takes its two loads and stops the run there, with no session check
        and no further opening by the tab or by Discover."""
        page = StallsFor(99)
        app = self._opening(page)
        with self.assertRaises(site.BillingStalled):
            app._on_its_site()
        self.assertEqual((page.loads, app.asked), (2, 0))
        page = StallsFor(99)
        app = self._opening(page)
        with redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit) as ended:
            app.cmd_discover()
        self.assertEqual((ended.exception.code, page.loads), (1, 2))
        self.assertIn("did not finish loading", said.getvalue())
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8"))["reason"], STALLED)

    def test_the_sign_in_page_is_opened_again_once_the_session_was_checked(self):
        page = StallsFor(0, lands={1: SIGN_IN})
        app = self._opening(page)

        def signed_in(p):
            app.asked += 1
            p.lands = {}
        app.check_session = signed_in
        self.assertIs(app._on_its_site(), page)
        self.assertEqual((page.loads, app.asked), (2, 1))

    def test_a_security_check_is_not_loaded_again(self):
        class Throttled(StallsFor):
            def title(self):
                return "Too many requests"
        page = Throttled(99)
        self.stalled(page)
        self.assertEqual(page.loads, 1)

    # Adjacent

    def test_a_page_that_asks_at_once_is_loaded_once(self):
        page = StallsFor(0)
        self.assertEqual(len(site.collect_download_docs(page)), 3)
        self.assertEqual(page.loads, 1)

        class SecondLater(StallsFor):
            def wait_for_timeout(self, ms):
                if self.loads == 1 and self.handlers and not getattr(self, "said", False):
                    self.said = True
                    for h in list(self.handlers):
                        h(Req(account=OTHER_ACCOUNT))
        site._RUN.clear()
        page = SecondLater(0)
        with self.assertRaises(site.SeveralAccounts):
            site.collect_download_docs(page)
        self.assertEqual(page.loads, 1)


PDF_AT = "https://ziplyfiber.com/api/myacc/billinginvoice?invoiceId="
# The id shape facts and the address key facts a stop carries, grouped
# under one key so the failure file's 20 keys of a dict keep them all.
SHAPE_KEYS = {"id has letters", "id has letters not small", "id has small letters", "id has a minus",
              "id has an under line", "other address keys", "other address key names",
              "source value length", "source value has letters", "source value has letters not small",
              "source value has small letters", "source value is a number", "source value has other",
              "address has a source", "source name has letters not small"}
ODD_ID = "AB12cd34"


def odd_row(inv=ODD_ID, more="&zqvxkw=7&page=2", day="2026-07-13"):
    return dict(stmt(day, inv), url=PDF_AT + str(inv) + more)


def nulls(value, path=""):
    """Every place in a read back file that holds null."""
    if value is None:
        return [path]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in nulls(v, f"{path}/{k}")]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in nulls(v, f"{path}/{i}")]
    return []


def widest(value):
    """The most keys any dict in a read back file holds."""
    if isinstance(value, dict):
        return max([len(value)] + [widest(v) for v in value.values()])
    if isinstance(value, list):
        return max([0] + [widest(v) for v in value])
    return 0


class IdShape(unittest.TestCase):
    """The 0.72.0 failure file stopped at a statement whose id is 8
    characters and not all digits, with a PDF address carrying query keys
    besides invoiceId (#251). Which characters and which keys was not said,
    so the file now says the id's shape and the other keys' names, masked,
    and the message asks for the file. Nothing refused before is taken."""

    def setUp(self):
        site._RUN.clear()
        site.set_private_words([])

    def stop(self, rows):
        with self.assertRaises(site.ListStopped) as stop:
            site.bills_of(answer(rows), FAKE_ACCOUNT)
        return stop.exception

    def shape(self, rows):
        return plain(self.stop(rows).facts["shape"])

    def _discover(self, page, app=None):
        app = app or make_app(tempfile.mkdtemp(), "--discover")
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        with redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit) as ended:
            app.cmd_discover()
        self.assertEqual(ended.exception.code, 1)
        return app, said.getvalue()

    def failure_file(self, app):
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def _everything(self, page):
        """One Discover and one Diagnose over `page`, with what they wrote
        under the output folder, printed and logged from every logger."""
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            app, said = self._discover(page)
            app.page = lambda: page
            with redirect_stdout(io.StringIO()) as more:
                app.cmd_diagnose()
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*") if p.is_file())
        return app, said + more.getvalue() + seen.getvalue(), written

    # The bug and the new facts

    def test_the_tester_statement_says_its_id_shape(self):
        stop = self.stop([odd_row()])
        f = plain(stop.facts)
        self.assertEqual((f["check"], f["statement"], f["statements"]), (site.UNREADABLE_ID, 1, 1))
        self.assertEqual((f["id length"], f["id is a number"]), (8, False))
        s = plain(f["shape"])
        self.assertEqual((s["id has letters"], s["id has letters not small"], s["id has small letters"],
                          s["id has a minus"], s["id has an under line"]), (True, True, True, False, False))

    def test_each_id_shape_says_its_own_yes(self):
        names = ("id has letters", "id has letters not small", "id has small letters", "id has a minus",
                 "id has an under line")
        for inv, want in (("ABCD1234", (True, True, False, False, False)),
                          ("abcd1234", (True, False, True, False, False)),
                          ("1234-5678", (False, False, False, True, False)),
                          ("1234_5678", (False, False, False, False, True))):
            # A capital id is read since #251, so its row stops on the
            # address instead, and says the same shape.
            s = self.shape([odd_row(inv, more="&zqvxkw=1")])
            self.assertEqual(tuple(s[n] for n in names), want, inv)
        stop = self.stop([odd_row("12345678", more="&zqvxkw=1")])
        self.assertEqual(stop.facts["check"], site.NOT_ITS_PDF)
        s = plain(stop.facts["shape"])
        self.assertEqual(tuple(s[n] for n in names), (False,) * 5)

    def test_the_other_address_keys_are_named_masked_and_never_valued(self):
        s = self.shape([odd_row()])
        self.assertEqual(s["other address keys"], 2)
        self.assertEqual(s["other address key names"], {"aaaaaa": 1, "page": 1})
        flat = json.dumps(s)
        for word in ("zqvxkw", "invoiceId", "invoiceid", ODD_ID, ODD_ID.lower(), '"7"', '"2"'):
            self.assertNotIn(word, flat, word)

    def _private_names(self):
        coded = "".join("%%%02X" % ord(c) for c in FAKE_ACCOUNT)
        names = (FAKE_ACCOUNT, coded, FAKE_ACCOUNT[-4:], "Example", ODD_ID)
        return odd_row(more="".join(f"&{n}=4417q" for n in names)), coded

    def test_a_private_key_name_is_masked_everywhere(self):
        row, coded = self._private_names()
        app, said, written = self._everything(Page(rows=[row]))
        names = self.failure_file(app)["extra"]["list_stop"]["shape"]["other_address_key_names"]
        self.assertTrue(names)
        for name in names:
            self.assertRegex(name, r"^[a9_]+$", name)
        for word in (FAKE_ACCOUNT, coded, "Example", ODD_ID, ODD_ID.lower(), "4417q", FAKE_TOKEN):
            self.assertNotIn(word, said + written, word)
        diagnostics = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*")
                              if p.is_file())
        self.assertNotIn(FAKE_ACCOUNT[-4:], diagnostics)

    def test_the_written_file_keeps_every_fact_whole(self):
        app, said = self._discover(Page(rows=[odd_row()]))
        report = self.failure_file(app)
        got = report["extra"]["list_stop"]
        want = set(site.statement_facts({"id": "1", "url": "u", "date": "d"}, "c", 1, 1))
        self.assertEqual(set(got), {k.replace(" ", "_") for k in want} | {"listed_before_it_stopped"})
        self.assertEqual(set(got["shape"]), {k.replace(" ", "_") for k in SHAPE_KEYS})
        self.assertEqual(got["shape"]["other_address_key_names"], {"aaaaaa": 1, "page": 1})
        self.assertEqual(nulls(report["extra"]), [])
        self.assertLessEqual(widest(report), 20)

    # Nothing refused before is accepted

    def test_every_id_refused_before_still_stops_the_list(self):
        for inv in (ODD_ID, "x1", "1234-5678", "1234_5678", "123", "1234567890123", " 12345678",
                    "１２３４５６７８", "123456789012\n"):
            stop = self.stop([odd_row(inv, more="")] + ROWS)
            self.assertEqual(stop.facts["check"], site.UNREADABLE_ID, repr(inv))
            self.assertEqual(stop.docs, [], repr(inv))

    ODD_URLS = ("&zqvxkw=1", "&token=abc", "&invoiceId=50000009")

    def test_a_number_id_with_another_address_key_still_stops(self):
        for more in self.ODD_URLS:
            stop = self.stop([odd_row("50000009", more=more)] + ROWS)
            self.assertEqual(stop.facts["check"], site.NOT_ITS_PDF, more)
            self.assertEqual(stop.docs, [], more)

    def test_no_odd_id_or_address_makes_a_pdf_address(self):
        for inv in (ODD_ID, "x1", "1234-5678", "1234_5678", "123", "1234567890123", " 12345678",
                    "１２３４５６７８", "123456789012\n"):
            self.assertEqual(site.invoice_url(inv), "", repr(inv))
            # urlsplit drops a newline, so that address alone reads as its
            # id without it. is_download_url is only asked of what
            # invoice_url built, and invoice_url refuses the id first.
            if not inv.endswith("\n"):
                self.assertFalse(site.is_download_url(PDF_AT + inv), repr(inv))
        for more in self.ODD_URLS:
            self.assertFalse(site.is_download_url(PDF_AT + "50000009" + more), more)
        self.assertIsNone(site.BILL_ID_RE.fullmatch("bill-1234-AB12cd34"))
        page = Page()
        out = Path(tempfile.mkdtemp()) / "bill.pdf"
        self.assertFalse(site.download_bill(page, None, "2026-07-13", out, href=site.DOWNLOAD_PATH,
                                            document_id="bill-1234-AB12cd34"))
        self.assertEqual(page.asked, [])
        self.assertFalse(out.exists())

    def test_a_plain_list_still_reads_whole(self):
        got = site.bills_of(answer(ROWS), FAKE_ACCOUNT)
        self.assertEqual([d.title for d in got], ["Ziply Fiber Bill 2026-10-13", "Ziply Fiber Bill 2026-09-13",
                                                  "Ziply Fiber Bill 2026-08-13"])
        self.assertEqual([d.document_id for d in got],
                         ["bill-1234-50000003", "bill-1234-50000002", "bill-1234-50000001"])
        row = dict(stmt("2026-08-13", 50000001), url=PDF_AT + "50000001")
        self.assertEqual([d.document_id for d in site.bills_of(answer([row]), FAKE_ACCOUNT)],
                         ["bill-1234-50000001"])

    # Adverse and malformed rows

    def test_odd_ids_and_addresses_never_crash_or_leak(self):
        long_id = "Q" * 300
        for inv in (None, "", {"zebulon": 4417}, ["zebulon"], True, long_id):
            for url in (None, 4417, "http://[::1", PDF_AT.split("?")[0], PDF_AT + "1&zqvxkw=4417"):
                row = {"status": "CLOSED", "date": "2026-07-13", "amount_due": "4417.17", "id": inv, "url": url}
                facts = site.statement_facts(row, site.UNREADABLE_ID, 1, 1)
                self.assertEqual((facts["check"], facts["statement"], facts["statements"]),
                                 (site.UNREADABLE_ID, 1, 1))
                shape = facts["shape"]
                for k, v in shape.items():
                    if k == "other address key names":
                        self.assertTrue(all(type(n) is int for n in v.values()), (inv, url))
                    else:
                        self.assertIn(type(v), (bool, int), (k, inv, url))
                flat = json.dumps(facts, default=str)
                for word in ("zebulon", "4417", long_id):
                    self.assertNotIn(word, flat, (inv, url))
                stop = self.stop([row])
                self.assertIn(stop.facts["check"], (site.UNREADABLE_ID, site.NOT_ITS_PDF), (inv, url))

    def test_repeated_blank_and_many_names_are_counted_not_listed_whole(self):
        s = self.shape([odd_row("50000009", more="&a=1&a=2&=5")])
        self.assertEqual(s["other address key names"], {"a": 1})
        self.assertEqual(s["other address keys"], 1)
        many = "".join(f"&{'q' * n}=1" for n in range(1, 31))
        s = self.shape([odd_row("50000009", more=many)])
        self.assertEqual(s["other address keys"], 30)
        self.assertLessEqual(len(s["other address key names"]), 12)
        app, said = self._discover(Page(rows=[odd_row(more=many)]))
        report = self.failure_file(app)
        self.assertEqual(report["extra"]["list_stop"]["shape"]["other_address_keys"], 30)
        self.assertEqual(nulls(report["extra"]), [])
        self.assertLessEqual(widest(report), 20)

    def test_facts_that_cannot_be_taken_still_ask_for_the_file(self):
        original = site.statement_facts
        site.statement_facts = lambda *a, **k: 1 / 0
        try:
            stop = self.stop([odd_row()])
        finally:
            site.statement_facts = original
        self.assertEqual(stop.facts, {"check": site.UNREADABLE_ID, "statement": 1, "statements": 1})
        extra = docs.App._stop_facts(stop)
        self.assertEqual(extra["report number"], 251)
        self.assertEqual(extra["list stop"]["check"], site.UNREADABLE_ID)

    def test_what_was_read_before_the_odd_statement_is_kept_and_the_list_not_whole(self):
        rows = ROWS[:2] + [odd_row()]
        self.assertEqual(len(self.stop(rows).docs), 2)
        app, said = self._discover(Page(rows=rows))
        self.assertEqual(sorted(r["document_id"] for r in app.discovery.data.values()),
                         ["bill-1234-50000002", "bill-1234-50000003"])
        note = json.loads((app.paths.root / "last-listing.json").read_text(encoding="utf-8"))
        self.assertIs(note["complete"], False)

    # The message and the file ask for #251

    def test_discover_asks_for_the_file_on_issue_251(self):
        page = Page(rows=[odd_row()])
        app, said = self._discover(page)
        folded = " ".join(said.split())
        self.assertIn("in a form this app does not read yet", folded)
        self.assertIn("issue #251", folded)
        extra = self.failure_file(app)["extra"]
        self.assertEqual(extra["report_number"], 251)
        self.assertEqual(extra["id_form"], "a form this app does not read yet")
        self.assertEqual(extra["asked"], "please send this file to report")
        self.assertEqual((page.lists_asked(), page.bills_asked()), (1, []))

    def test_the_same_stop_while_a_bill_is_sought_asks_too(self):
        app = make_app(tempfile.mkdtemp(), "--resume")
        stop = self.stop([odd_row()])
        with redirect_stdout(io.StringIO()) as said:
            try:
                app.list_changed(stop)
            except SystemExit:
                pass
        self.assertIn("issue #251", " ".join(said.getvalue().split()))
        extra = self.failure_file(app)["extra"]
        self.assertEqual(extra["report_number"], 251)
        self.assertEqual(extra["list_stop"]["shape"]["other_address_key_names"], {"aaaaaa": 1, "page": 1})

    def test_a_stop_after_an_earlier_failure_file_asks_for_the_next_discover(self):
        """A run writes one failure file. When an earlier one was written,
        this stop's shape is in no file, so the ask is for the next
        Discover's file and never for "that file"."""
        app = make_app(tempfile.mkdtemp(), "--resume")
        with redirect_stdout(io.StringIO()):
            app.write_failure("open the receipt", "something else went wrong")
        stop = self.stop([odd_row()])
        with redirect_stdout(io.StringIO()) as said:
            try:
                app.list_changed(stop)
            except SystemExit:
                pass
        folded = " ".join(said.getvalue().split())
        self.assertIn("run Discover again and attach the file it writes to issue #251", folded)
        self.assertNotIn("attach that file", folded)
        self.assertNotIn("extra", self.failure_file(app))

    def test_every_word_of_the_facts_and_the_ask_is_on_the_list_unchanged(self):
        """The facts and the ask are spelled in words the core list already
        holds, and this fix adds no word to it (#251 review). A word added
        there would be kept in every app's recordings and Diagnose."""
        import subprocess
        from paperpull_core import words
        root = HERE.parent.parent
        try:
            base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=root, capture_output=True,
                                  text=True, timeout=30).stdout.strip()
            source = subprocess.run(["git", "show", f"{base}:core/paperpull_core/words.py"], cwd=root,
                                    capture_output=True, text=True, encoding="utf-8", timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            source = ""
        if not base or not source:
            self.skipTest("no git history of origin/main here")
        then = {}
        exec(compile(source, "words_at_origin_main.py", "exec"), then)
        self.assertEqual(words.KNOWN, then["KNOWN"])
        self.assertEqual(words.KINDS, then["KINDS"])
        facts = site.statement_facts(odd_row(), site.UNREADABLE_ID, 1, 1)
        ask = docs.App._issue_ask(site.ListStopped("x", None, {"check": site.UNREADABLE_ID}))
        said = list(facts) + list(facts["shape"]) + list(ask) + [v for v in ask.values() if isinstance(v, str)]
        for text in said:
            self.assertEqual(words.shape(text), text, text)

    def test_the_other_stops_print_what_they_did(self):
        cases = {
            "not its pdf": (Page(rows=[odd_row("50000009", more="&zqvxkw=1")]), "is not its own PDF"),
            "not a day": (Page(rows=[stmt("7/13/2026", "50000009")]), "is not a calendar date"),
            "twice": (Page(rows=ROWS + [stmt("2026-07-13", "50000003")]), "two statements carry one id"),
            "two accounts": (Page(accounts=(FAKE_ACCOUNT, OTHER_ACCOUNT)), "asked about 2 accounts"),
            "stalled": (StallsFor(2), "did not finish loading"),
        }
        for name, (page, line) in cases.items():
            site._RUN.clear()
            app, said = self._discover(page)
            folded = " ".join(said.split())
            self.assertIn(line, folded, name)
            self.assertNotIn("#251", folded, name)
            self.assertNotIn("does not read yet", folded, name)
            self.assertNotIn("report_number", self.failure_file(app)["extra"], name)

    # Diagnose

    def test_diagnose_writes_the_shape_and_the_masked_names(self):
        row, coded = self._private_names()
        row["amount_due"] = "4417.17"
        app, said, written = self._everything(Page(rows=[row]))
        found = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
        got = plain(found["list_stop"])
        self.assertEqual(got["check"], site.UNREADABLE_ID)
        s = plain(got["shape"])
        self.assertEqual((s["id has letters"], s["id has letters not small"], s["other address keys"]), (True, True, 4))
        for name in s["other address key names"]:
            self.assertRegex(name, r"^[a9_]+$", name)
        for word in (FAKE_ACCOUNT, coded, "Example", ODD_ID, ODD_ID.lower(), "4417", FAKE_TOKEN):
            self.assertNotIn(word, written, word)

    # Privacy across every output

    def test_one_canary_run_leaves_nothing_of_the_statement_anywhere(self):
        row = odd_row("QZ44kw17", more=f"&zqvxkw=4417q&{FAKE_ACCOUNT}=4417q")
        row["amount_due"] = "4417.17"
        app, said, written = self._everything(Page(rows=ROWS[:1] + [row]))
        # The names were written, masked, so the scan below covers them.
        self.assertIn('"other_address_key_names"', written)
        for word in ("QZ44kw17", "qz44kw17", "zqvxkw", "4417", FAKE_ACCOUNT, FAKE_TOKEN, "fake-token"):
            self.assertNotIn(word, said + written, word)

    # Retried and interrupted runs

    def test_two_runs_write_the_same_facts_whatever_the_key_order(self):
        got = []
        for more in ("&zqvxkw=7&page=2&tok=1", "&tok=1&page=2&zqvxkw=7"):
            site._RUN.clear()
            app, said = self._discover(Page(rows=[odd_row(more=more)]))
            got.append(self.failure_file(app)["extra"]["list_stop"])
        self.assertEqual(got[0], got[1])
        names = list(got[0]["shape"]["other_address_key_names"])
        self.assertEqual(names, sorted(names))


# An invented id of the tester's shape (#251), 8 capitals and digits.
CAPS_ID = "K7Q2M9X4"


class CapitalIds(unittest.TestCase):
    """The 0.73.0 failure file said the tester's statement ids are 8
    characters of capitals with no small letter, dash or underscore (#251).
    Such an id is read, and nothing else refused before is."""

    def setUp(self):
        site._RUN.clear()
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def rows(self):
        return [stmt("2026-10-13", CAPS_ID, "OPEN"), stmt("2026-09-13", "Z0Z0Z0Z0"), stmt("2026-08-13", "0000ABCD")]

    def test_a_list_of_capital_ids_reads_whole(self):
        got = site.bills_of(answer(self.rows()), FAKE_ACCOUNT)
        self.assertEqual([d.document_id for d in got],
                         [f"bill-1234-{CAPS_ID}", "bill-1234-Z0Z0Z0Z0", "bill-1234-0000ABCD"])
        self.assertEqual([d.date_text for d in got], ["2026-10-13", "2026-09-13", "2026-08-13"])

    def test_a_capital_id_bill_is_fetched_at_its_own_address(self):
        page = Page(rows=self.rows())
        self.assertTrue(site.download_bill(page, None, "2026-10-13", self.out, href=site.DOWNLOAD_PATH,
                                           document_id=f"bill-1234-{CAPS_ID}"))
        self.assertEqual(self.out.read_bytes(), PDF)
        self.assertEqual(page.bills_asked(), [PDF_AT + CAPS_ID])

    def test_stored_number_ids_still_read(self):
        for doc_id in ("bill-1234-50000003", "bill-1234-1234", "bill-1234-123456789012"):
            self.assertIsNotNone(site.BILL_ID_RE.fullmatch(doc_id), doc_id)
        self.assertEqual(site.invoice_url("50000003"), PDF_AT + "50000003")

    def test_a_capital_id_names_a_file_apart_as_itself(self):
        rec = {"document_id": f"bill-1234-{CAPS_ID}"}
        self.assertEqual(docs.told_apart_by(rec), CAPS_ID)

    def test_no_other_id_form_is_read(self):
        for inv in ("AB12cd34", "abcd1234", "K7Q2M", "ABCD", "ABC", "ABCDEFGHIJKLM", "K7Q2M9X4AB12C", "K7Q2-M9X", "K7Q2_M9X",
                    "K7Q2.M9X", "K7Q2/M9X", "K7Q2\\M9X", "..", "K7Q2 M9X", "ＫＱＭＸ1234", "K7Q2M9X4\n",
                    "ÄBCD1234"):
            self.assertEqual(site.invoice_url(inv), "", repr(inv))
            self.assertIsNone(site.BILL_ID_RE.fullmatch(f"bill-1234-{inv}"), repr(inv))
            with self.assertRaises(site.ListStopped, msg=repr(inv)) as stop:
                site.bills_of(answer([stmt("2026-07-13", inv)] + ROWS), FAKE_ACCOUNT)
            self.assertEqual(stop.exception.facts["check"], site.UNREADABLE_ID, repr(inv))



# An invented source value of a plain word's shape (#251).
SOURCE = "QX7src"


def sourced(inv=CAPS_ID, more=f"&source={SOURCE}", day="2026-10-13"):
    return dict(stmt(day, inv), url=PDF_AT + inv + more)


class SourceKey(unittest.TestCase):
    """The 0.73.0 failure file said the tester's PDF address carries one
    key besides invoiceId, named source (#251). An address with exactly one
    source of letters and digits is the bill's own, and the PDF is asked
    with that source. Any other key, value or writing still stops the list,
    and the stop says the value's shape, never the value."""

    def setUp(self):
        site._RUN.clear()
        site.set_private_words([])
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def stop(self, rows):
        with self.assertRaises(site.ListStopped) as stop:
            site.bills_of(answer(rows), FAKE_ACCOUNT)
        return stop.exception

    def test_the_tester_list_reads_whole(self):
        rows = [sourced(), sourced("Z0Z0Z0Z0", day="2026-09-13"), sourced("50000001", day="2026-08-13")]
        got = site.bills_of(answer(rows), FAKE_ACCOUNT)
        self.assertEqual([d.document_id for d in got],
                         [f"bill-1234-{CAPS_ID}", "bill-1234-Z0Z0Z0Z0", "bill-1234-50000001"])
        self.assertEqual({d.source for d in got}, {SOURCE})

    def test_source_written_first_reads_too(self):
        row = dict(stmt("2026-10-13", CAPS_ID),
                   url=f"https://ziplyfiber.com/api/myacc/billinginvoice?source={SOURCE}&invoiceId={CAPS_ID}")
        self.assertEqual([d.document_id for d in site.bills_of(answer([row]), FAKE_ACCOUNT)],
                         [f"bill-1234-{CAPS_ID}"])

    def test_the_bill_is_asked_with_its_source(self):
        page = Page(rows=[sourced(), sourced("Z0Z0Z0Z0", day="2026-09-13")])
        self.assertTrue(site.download_bill(page, None, "2026-10-13", self.out, href=site.DOWNLOAD_PATH,
                                           document_id=f"bill-1234-{CAPS_ID}"))
        self.assertEqual(self.out.read_bytes(), PDF)
        self.assertEqual(page.bills_asked(), [PDF_AT + CAPS_ID + f"&source={SOURCE}"])

    def test_a_plain_address_is_asked_without_one(self):
        page = Page()
        self.assertTrue(site.download_bill(page, None, "2026-09-13", self.out, href=site.DOWNLOAD_PATH,
                                           document_id="bill-1234-50000002"))
        self.assertEqual(page.bills_asked(), [PDF_AT + "50000002"])

    ODD_SOURCES = ("&source=", "&source=QX7&source=QX8", "&source=QX/7", "&source=QX%2F7", "&source=%51X7",
                   "&source=QX+7", "&source=QX%207", "&source=QX 7", "&source=QX=7", "&source=QX;7",
                   "&source=" + "Q" * 65, "&source=QX7&zqvxkw=1", "&source=QX7#x", "&Source=QX7&source=QX7",
                   "&source=ＱX7", "&source=QXé7", "&source=QX7&invoiceId=50000009", "&source", "&SoUrCe1=QX7",
                   "&sourcé=QX7", "&source=QX7&")

    def test_every_other_source_still_stops(self):
        for more in self.ODD_SOURCES:
            stop = self.stop([sourced(more=more)] + ROWS)
            self.assertEqual(stop.facts["check"], site.NOT_ITS_PDF, repr(more))
            self.assertEqual(stop.docs, [], repr(more))
            self.assertFalse(site.is_download_url(PDF_AT + CAPS_ID + more), repr(more))

    def test_no_odd_source_makes_a_pdf_address(self):
        for value in ("", "QX/7", "QX 7", "Q" * 65, "ＱX7", "QX7&a=1", "QX7#x", "QX=7", "QX+7", "QX%7"):
            self.assertEqual(site.invoice_url(CAPS_ID, value) if value else "", "", repr(value))
        self.assertEqual(site.invoice_url("x1", SOURCE), "")
        self.assertEqual(site.invoice_url(CAPS_ID, SOURCE), PDF_AT + CAPS_ID + f"&source={SOURCE}")

    def test_a_refused_source_says_its_shape_never_its_value(self):
        stop = self.stop([sourced(more="&source=zqvx/kw44")])
        s = plain(stop.facts["shape"])
        self.assertEqual(s["other address key names"], {"source": 1})
        self.assertEqual((s["source value length"], s["source value has letters"],
                          s["source value has letters not small"], s["source value has small letters"],
                          s["source value is a number"], s["source value has other"]),
                         (9, True, False, True, False, True))
        flat = json.dumps(stop.facts, default=str)
        for word in ("zqvx", "kw44", CAPS_ID):
            self.assertNotIn(word, flat, word)
        stop = self.stop([sourced("50000009", more="&zqvxkw=1")])
        s = plain(stop.facts["shape"])
        self.assertEqual((s["source value length"], s["source value has letters"], s["source value has other"]),
                         (0, False, False))

    def test_a_refused_source_writes_every_fact_whole(self):
        app = make_app(tempfile.mkdtemp(), "--discover")
        app.check_session = lambda p: None
        app._on_its_site = lambda: Page(rows=[sourced(more="&source=zqvx/kw44")])
        with redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit):
            app.cmd_discover()
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        got = json.loads(text)["extra"]["list_stop"]
        self.assertEqual(set(got["shape"]), {k.replace(" ", "_") for k in SHAPE_KEYS})
        self.assertEqual(got["shape"]["source_value_length"], 9)
        self.assertIn("is not its own PDF", " ".join(said.getvalue().split()))
        for word in ("zqvx", "kw44", CAPS_ID):
            self.assertNotIn(word, text + said.getvalue(), word)


class SourceReview(unittest.TestCase):
    """Review of the #251 fix. The failure file writes a key name in small
    letters, so the key may be Source or SOURCE on the page. Its value was
    never seen, so the plain marks an address carries as they are, dot,
    dash, underscore and tilde, are taken too. A source the app still
    cannot read asks for the file on #251. Ids of 6 to 12 capitals and
    digits are read, since only one of the 18 statements was described."""

    def setUp(self):
        site._RUN.clear()
        site.set_private_words([])
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def stop(self, rows):
        with self.assertRaises(site.ListStopped) as stop:
            site.bills_of(answer(rows), FAKE_ACCOUNT)
        return stop.exception

    def test_a_source_key_in_capitals_is_read_and_asked_as_written(self):
        for name in ("Source", "SOURCE", "sOURCE"):
            site._RUN.clear()
            page = Page(rows=[sourced(more=f"&{name}={SOURCE}")])
            self.assertTrue(site.download_bill(page, None, "2026-10-13", self.out, href=site.DOWNLOAD_PATH,
                                               document_id=f"bill-1234-{CAPS_ID}"), name)
            self.assertEqual(page.bills_asked(), [PDF_AT + CAPS_ID + f"&{name}={SOURCE}"], name)
        row = dict(stmt("2026-10-13", CAPS_ID),
                   url=f"https://ziplyfiber.com/api/myacc/billinginvoice?Source={SOURCE}&invoiceId={CAPS_ID}")
        self.assertEqual(len(site.bills_of(answer([row]), FAKE_ACCOUNT)), 1)

    def test_the_source_name_says_whether_it_had_capitals(self):
        for name, want in (("Source", True), ("source", False)):
            stop = self.stop([sourced(more=f"&{name}=zqvx/kw44")])
            s = plain(stop.facts["shape"])
            self.assertEqual((s["address has a source"], s["source name has letters not small"]), (True, want), name)
        s = plain(self.stop([sourced("50000009", more="&zqvxkw=1")]).facts["shape"])
        self.assertEqual((s["address has a source"], s["source name has letters not small"]), (False, False))

    def test_plain_marks_in_a_source_value_are_read(self):
        for value in ("bill-history", "my_account", "web.portal", "a~b", "Q" * 64, "..", "-"):
            site._RUN.clear()
            got = site.bills_of(answer([sourced(more=f"&source={value}")]), FAKE_ACCOUNT)
            self.assertEqual([d.document_id for d in got], [f"bill-1234-{CAPS_ID}"], value)
            self.assertEqual(site.invoice_url(CAPS_ID, value), PDF_AT + CAPS_ID + f"&source={value}", value)

    def test_a_source_this_cannot_read_asks_for_the_file_on_251(self):
        app = make_app(tempfile.mkdtemp(), "--discover")
        app.check_session = lambda p: None
        app._on_its_site = lambda: Page(rows=[sourced(more="&source=zqvx/kw44")])
        with redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit):
            app.cmd_discover()
        folded = " ".join(said.getvalue().split())
        self.assertIn("PDF address is in a form this app does not read yet", folded)
        self.assertIn("issue #251", folded)
        self.assertNotIn("id is in a form", folded)
        extra = json.loads(next(app.paths.diagnostics.glob("failure-*.json")).read_text(encoding="utf-8"))["extra"]
        self.assertEqual(extra["report_number"], 251)
        self.assertEqual(extra["address_form"], "a form this app does not read yet")
        self.assertNotIn("id_form", extra)
        self.assertNotIn("zqvx", json.dumps(extra))

    def test_the_ask_words_are_on_the_list_unchanged(self):
        from paperpull_core import words
        stop = self.stop([sourced(more="&Source=zqvx/kw44")])
        ask = docs.App._issue_ask(stop)
        said = list(stop.facts["shape"]) + list(ask) + [v for v in ask.values() if isinstance(v, str)]
        for text in said:
            self.assertEqual(words.shape(text), text, text)

    def test_ids_of_6_to_12_capitals_and_digits_are_read(self):
        for inv in ("K7Q2M9", "K7Q2M9X", "K7Q2M9X4A", "K7Q2M9X4AB12", "ABCDEF"):
            site._RUN.clear()
            got = site.bills_of(answer([stmt("2026-10-13", inv)]), FAKE_ACCOUNT)
            self.assertEqual([d.document_id for d in got], [f"bill-1234-{inv}"], inv)
            self.assertIsNotNone(site.BILL_ID_RE.fullmatch(f"bill-1234-{inv}"), inv)
        for inv in ("K7Q2M", "K7Q2M9X4AB12C", "k7q2m9"):
            self.assertEqual(site.invoice_url(inv), "", inv)

    def test_a_source_address_written_otherwise_says_so(self):
        stop = self.stop([sourced(more=f"&source={SOURCE}&")])
        self.assertEqual(stop.facts["check"], site.NOT_ITS_PDF)
        self.assertIs(plain(stop.facts)["address written otherwise"], True)
        stop = self.stop([sourced(more="&source=zqvx/kw44")])
        self.assertIs(plain(stop.facts)["address written otherwise"], False)


if __name__ == "__main__":
    unittest.main()
