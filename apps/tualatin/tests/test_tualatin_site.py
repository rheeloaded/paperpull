"""The checks that have to pass before this app touches a real account.
No browser, no network, invented values only."""
import ast
import io
import json
import logging
import re
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import tualatin_site as site  # noqa: E402
import tualatin_docs as docs  # noqa: E402
from paperpull_core import testkit  # noqa: E402

FAKE_ACCOUNT = "987654-321"
HEADS = ["Transaction Date", "Transaction Type", "Description", "Amount", "Balance"]
PRINTED = ("<html><body><h2>Bill Details</h2><p>Billing Date</p><p>8/31/2026</p><p>Due Date</p>"
           "<p>Total Amount Due</p><script>alert(1)</script></body></html>")
# What the print script reads off that page before anything is written in.
SAID = "Bill Details Billing Date 8/31/2026 Due Date Total Amount Due"


def billing(day, number):
    return {"cells": [day, "Billing", "", "$10.00", "$10.00"], "bills": [f"/secure/MyBill/{number}"]}


def payment(day):
    return {"cells": [day, "Payment", "Online payment", "($10.00)", "$0.00"], "bills": []}


ROWS = [payment("10/05/2026"), billing("09/30/2026", "10000003"), payment("09/05/2026"),
        billing("08/31/2026", "10000002"), billing("07/31/2026", "10000001")]


class Locator:
    def __init__(self, n=0):
        self.n = n

    def count(self):
        return self.n


class Page:
    def __init__(self, rows=ROWS, settled=None, table=True, printed=PRINTED, print_status=200,
                 print_type="text/html; charset=utf-8", said=SAID, password=False, dropped=(),
                 extra=None, redirected=False):
        self.rows, self.table = rows, table
        # Whether a print page is answered with a redirect, and how many
        # times Activity was opened.
        self.redirected, self.opened = redirected, 0
        self.said, self.password, self.dropped = said, password, list(dropped)
        # More of what the Activity script returns: a pager, a count, a
        # date filter, a choice of accounts.
        self.extra = extra or {}
        self.settled = settled or site.DOCUMENTS_URL
        self.url = "about:blank"
        self.printed, self.print_status, self.print_type = printed, print_status, print_type
        self.asked = []

    def goto(self, url, **k):
        self.url = self.settled
        self.opened += 1

    def wait_for_timeout(self, ms):
        pass

    def wait_for_function(self, js, **k):
        assert js == site._TABLE_DRAWN_JS
        if not self.table:
            raise TimeoutError("no table")

    def locator(self, sel):
        return Locator(1 if "password" in sel and "login" in self.settled.lower() else 0)

    def evaluate(self, js, arg=None):
        if arg is None:
            return dict({"table": self.table, "heads": HEADS, "rows": self.rows, "account": [FAKE_ACCOUNT]},
                        **self.extra)
        self.asked.append(arg[0])
        if self.redirected:
            return {"status": 0, "redirected": True}
        return {"status": self.print_status, "type": self.print_type, "html": self.printed,
                "said": self.said, "password": self.password, "dropped": self.dropped,
                "inlined": {"css": 1, "img": 0}}


# What one bill's print page can be answered with that reads as a sign-out,
# a 401, a 403, a redirect, and a page asking for a password.
REFUSALS = {"401": {"print_status": 401}, "403": {"print_status": 403},
            "redirect": {"redirected": True}, "password": {"password": True}}


class SignsOutAtTheBill(Page):
    """A session that ends as the bill is asked for. The bill is refused,
    and Activity opened again after it goes to the sign-in page."""

    def evaluate(self, js, arg=None):
        got = super().evaluate(js, arg)
        if arg is not None:
            self.settled = site.BASE + "/LoginRedirect.aspx"
        return got



class ListFailsAfterTheBill(Page):
    """A bill refused while the session still holds, after which Activity
    does not read. "500" draws the portal's error page with no table,
    "timeout" a table that times out as it is read, "malformed" an answer
    that is not the table's, "dead" a tab whose address can no longer be
    read, "empty" an Activity without a bill, and "network" an address that
    does not open, which leaves the tab on Chromium's own error page. None
    of them says the session ended. `refused` is the bill number refused,
    None for every bill asked."""

    dead = False

    def __init__(self, how, refused=None, **kw):
        self.how, self.refused, self.failing = how, refused, False
        super().__init__(**kw)

    @property
    def url(self):
        if self.dead:
            raise RuntimeError("Target page, context or browser has been closed")
        return self._url

    @url.setter
    def url(self, value):
        self._url = value

    def goto(self, url, **k):
        if self.failing and self.how == "network":
            self.url = "chrome-error://chromewebdata/"
            self.opened += 1
            raise RuntimeError("net::ERR_CONNECTION_RESET at made-up-host 4417")
        super().goto(url, **k)

    def wait_for_function(self, js, **k):
        if self.failing and self.how == "500":
            raise TimeoutError("no table")
        super().wait_for_function(js, **k)

    def evaluate(self, js, arg=None):
        if arg is None and self.failing:
            if self.how == "timeout":
                raise TimeoutError("Timeout 30000ms exceeded")
            if self.how == "malformed" and js == site._ROWS_JS:
                return "<html>Service Unavailable</html>"
            if self.how == "empty":
                self.rows = [payment("10/05/2026")]
        if arg is None:
            return super().evaluate(js, arg)
        number = next(n for n in PRINTED_DAYS if arg[0] == site.print_url(n))
        if self.refused is None or number == self.refused:
            self.asked.append(arg[0])
            self.failing = True
            self.dead = self.how == "dead"
            return {"status": 403, "type": "text/html"}
        day = PRINTED_DAYS[number]
        self.asked.append(arg[0])
        return {"status": 200, "type": "text/html; charset=utf-8",
                "html": PRINTED.replace("8/31/2026", day), "said": SAID.replace("8/31/2026", day),
                "password": False, "dropped": [], "inlined": {"css": 1, "img": 0}}


# Each listed bill's Billing Date as its print page says it.
PRINTED_DAYS = {"10000003": "9/30/2026", "10000002": "8/31/2026", "10000001": "7/31/2026"}
UNREAD = ("500", "timeout", "malformed", "dead", "empty", "network")


def drawn(page, html, out_path, base=None):
    """The inert render, drawing the page's text as a real PDF."""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    Path(out_path).write_bytes(testkit.text_pdf(textwrap.wrap(words, 80) or [""], min_bytes=2000))


def respaced(*swaps):
    """A render like `drawn` whose PDF carries the page's words rewritten,
    as a letter-spaced capital label comes back from pypdf (#250)."""
    def render(page, html, out_path, base=None):
        for old, new in swaps:
            html = html.replace(old, new)
        drawn(page, html, out_path, base)
    return render


# "Billing Date" as the Server's fonts drew it, its letters spaced apart.
SPACED_LABEL = respaced(("Billing Date", "B I L L I N G  D AT E"))


class BillPage(Page):
    """A print page for each listed bill, of its own Billing Date."""

    def evaluate(self, js, arg=None):
        if arg is None:
            return super().evaluate(js, arg)
        number = next(n for n in PRINTED_DAYS if arg[0] == site.print_url(n))
        day = PRINTED_DAYS[number]
        self.asked.append(arg[0])
        return {"status": 200, "type": "text/html; charset=utf-8",
                "html": self.printed.replace("8/31/2026", day), "said": self.said.replace("8/31/2026", day),
                "password": False, "dropped": [], "inlined": {"css": 1, "img": 0}}


class Hosts(unittest.TestCase):
    def test_only_the_portal_host_over_https(self):
        self.assertTrue(site.is_safe_url("https://tualatin.merchanttransact.com/secure/Activity"))
        for u in ("http://tualatin.merchanttransact.com/", "https://other.merchanttransact.com/",
                  "https://tualatin.merchanttransact.com.evil.test/", "https://tualatinoregon.gov/", "", None):
            self.assertFalse(site.is_safe_url(u), u)

    def test_a_bill_is_its_print_page_only(self):
        self.assertTrue(site.is_download_url(site.print_url("10000003")))
        for u in (site.BASE + "/secure/MyBill/10000003", site.BASE + "/secure/MyBill/abc/Print",
                  site.print_url("10000003") + "?x=1", site.BASE + "/api/agency/bill-attachments/x.pdf"):
            self.assertFalse(site.is_download_url(u), u)
        self.assertEqual(site.print_url("../../x"), "")


class Controls(unittest.TestCase):
    def test_the_bill_links_are_documents(self):
        for name in ("Billing", "Print My Bill"):
            self.assertTrue(site.is_safe_control(name), name)

    def test_everything_else_is_refused(self):
        for name in ("Pay Now", "Make a Payment", "AutoPay", "My Wallet", "Excel", "CSV", "Go Paperless",
                     "Edit profile", "Update payment method", "Sign Out", "", "   "):
            self.assertFalse(site.is_safe_control(name), name)

    def test_credit_is_not_edit(self):
        self.assertIsNone(site.FORBIDDEN_CONTROL_RE.search("Credit Statement"))
        self.assertIsNotNone(site.FORBIDDEN_CONTROL_RE.search("Edit profile"))


class Rows(unittest.TestCase):
    def test_billing_rows_only_dated_and_known_by_number(self):
        got = site.bills_of(HEADS, ROWS)
        self.assertEqual([d.date_text for d in got], ["2026-09-30", "2026-08-31", "2026-07-31"])
        self.assertEqual([d.document_id for d in got], ["10000003", "10000002", "10000001"])
        self.assertEqual(got[0].href, "/secure/MyBill/10000003")

    def test_unreadable_rows_stop_the_list_with_what_was_read(self):
        for broken in ({"cells": ["06/30/2026", "Billing", "", "$1", "$1"], "bills": []},
                       {"cells": ["06/30/2026", "Billing", "", "$1", "$1"], "bills": ["/secure/MyBill/1/2"]},
                       {"cells": ["02/30/2026", "Billing", "", "$1", "$1"], "bills": ["/secure/MyBill/10000009"]},
                       billing("06/30/2026", "10000003")):
            with self.assertRaises(site.ListStopped) as stop:
                site.bills_of(HEADS, ROWS + [broken])
            self.assertEqual(len(stop.exception.docs), 3, broken)

    def test_a_row_of_a_type_it_does_not_know_stops_the_list_and_is_named(self):
        """Named through the app's words, so a name in it never prints."""
        for kind, named in (("Late Fee", "'Late Fee'"), ("Final Bill", "'Final Bill'"),
                            ("Adjustment", "'Adjustment'"), ("Fee for Dana", "'Fee for aaaa'"),
                            ("Refund to Dana Smith", "'Refund to aaaa aaaaa'"), ("$9 <b>", "")):
            with self.assertRaises(site.ListStopped) as stop:
                site.bills_of(HEADS, ROWS + [{"cells": ["06/30/2026", kind, "", "$1", "$1"], "bills": []}])
            self.assertEqual(len(stop.exception.docs), 3, kind)
            self.assertIn("a type%s this app" % (" " + named if named else ""), str(stop.exception))

    def test_a_header_without_its_columns_stops(self):
        for heads in (["Date", "Type"], ["Transaction Date", "Transaction Date", "Transaction Type"], []):
            with self.assertRaises(site.ListStopped):
                site.bills_of(heads, ROWS)

    def test_rules_classify(self):
        self.assertIsInstance(json.loads((HERE / "document_rules.json").read_text()), dict)


class ListReady(unittest.TestCase):
    def test_activity_is_read(self):
        self.assertEqual(len(site.collect_download_docs(Page())), 3)
        self.assertIn(FAKE_ACCOUNT, site.private_words())

    def test_a_signed_out_or_moved_portal_is_session_expired(self):
        for page in (Page(settled="https://tualatin.merchanttransact.com/LoginRedirect.aspx"),
                     Page(settled="https://tualatin.merchanttransact.com/secure/MyBill")):
            with self.assertRaises(site.SessionExpired):
                site.collect_download_docs(page)

    def test_anything_saying_activity_is_not_whole_stops(self):
        for extra in ({"pager": True}, {"dated": True}, {"accounts": 2}, {"count": 6}, {"count": 4},
                      {"filtered": True}, {"tables": 2}):
            with self.assertRaises(site.ListStopped, msg=extra):
                site.collect_download_docs(Page(extra=extra))
        whole = {"pager": False, "dated": False, "accounts": 1, "count": 5, "filtered": False, "tables": 1}
        self.assertEqual(len(site.collect_download_docs(Page(extra=whole))), 3)

    def test_an_answer_not_the_tables_or_a_dead_tab_stops_the_list(self):
        """Either is a list that could not be read, never a crash of the
        run (review of #250)."""
        for how in ("malformed", "dead"):
            page = ListFailsAfterTheBill(how)
            page.failing = True
            page.dead = how == "dead"
            with self.assertRaises(site.ListStopped, msg=how):
                site.collect_download_docs(page)
        for answer in ("<html>Service Unavailable</html>", ["a", "list"], 7):
            page = Page()
            page.evaluate = lambda js, arg=None, answer=answer: (
                answer if js == site._ROWS_JS else Page.evaluate(page, js, arg))
            with self.assertRaises(site.ListStopped, msg=repr(answer)):
                site.collect_download_docs(page)

    def test_an_activity_with_no_bills_stops(self):
        for rows in ([], [payment("10/05/2026")]):
            with self.assertRaises(site.ListStopped):
                site.collect_download_docs(Page(rows=rows))

    def test_what_diagnose_says_of_the_table(self):
        facts = site.table_facts(Page(extra={"dated": True, "accounts": 3}))
        self.assertEqual(facts, {"heads": HEADS, "rows": 5, "pager": False, "count": None,
                                 "date_filter": True, "account_choices": 3, "filtered": False,
                                 "tables": 0})

    def test_a_table_that_never_draws_stops(self):
        with self.assertRaises(site.ListStopped):
            site.collect_download_docs(Page(table=False))

    def test_a_count_that_fails_or_a_tab_that_goes_away_is_not_settled(self):
        """A first count that could not be taken was once a table that had
        settled, and a tab closed during the wait raised past the stops."""
        class Uncounted(Page):
            def evaluate(self, js, arg=None):
                if js == site._ROW_COUNT_JS:
                    raise RuntimeError("Target closed")
                return super().evaluate(js, arg)

        class Gone(Page):
            def wait_for_timeout(self, ms):
                raise RuntimeError("Target closed")
        for page in (Uncounted(), Gone()):
            with self.assertRaises(site.ListStopped):
                site.collect_download_docs(page)

    def test_a_count_or_wait_that_fails_on_the_sign_in_page_is_a_sign_out(self):
        """The portal moving to its sign-in page while the rows are counted
        says the session ended, as it does while the table is waited for,
        not that the list stopped."""
        class SignedOutWhileCounted(Page):
            def evaluate(self, js, arg=None):
                if js == site._ROW_COUNT_JS:
                    self.url = "https://tualatin.merchanttransact.com/LoginRedirect.aspx"
                    raise RuntimeError("Execution context was destroyed")
                return super().evaluate(js, arg)

        class SignedOutWhileWaiting(Page):
            def wait_for_timeout(self, ms):
                self.url = "https://tualatin.merchanttransact.com/LoginRedirect.aspx"
                raise RuntimeError("Execution context was destroyed")
        class SignedOutOnceSettled(Page):
            # Both counts read the same, then the rows are read on the
            # sign-in page, which has no transaction table.
            def evaluate(self, js, arg=None):
                if js == site._ROWS_JS:
                    self.url = "https://tualatin.merchanttransact.com/LoginRedirect.aspx"
                    return {"table": False}
                return super().evaluate(js, arg)
        for page in (SignedOutWhileCounted(), SignedOutWhileWaiting(), SignedOutOnceSettled()):
            with self.assertRaises(site.SessionExpired):
                site.collect_download_docs(page)

    def test_login_gives_why_unless_the_table_never_drew(self):
        class Drawing(Page):
            def evaluate(self, js, arg=None):
                if js == site._ROW_COUNT_JS:
                    self.n = getattr(self, "n", 0) + 1
                    return self.n
                return super().evaluate(js, arg)
        self.assertEqual(site.bill_list_state(Drawing()), (False, "the Activity table was still drawing rows"))
        self.assertEqual(site.bill_list_state(Page(table=False)), (False, ""))

        class NotOpened(Page):
            def goto(self, url, **k):
                raise TimeoutError("net::ERR_CONNECTION_RESET")
        self.assertEqual(site.bill_list_state(NotOpened()), (False, ""))
        signed_out = Page(settled="https://tualatin.merchanttransact.com/LoginRedirect.aspx")
        self.assertEqual(site.bill_list_state(signed_out), (False, ""))
        self.assertEqual(site.bill_list_state(Page()), (True, ""))

    def test_login_never_says_activity_opened_on_a_list_it_did_not_read(self):
        """A session is proven by the list. A tab that has gone, an answer
        that is not the table's, or a table that never drew, is a Login that
        says so and ends non-zero, never "Activity opened" (review of #250)."""
        def login(page):
            app = make_app(tempfile.mkdtemp(), "--login")
            app.page = lambda: page
            with redirect_stdout(io.StringIO()) as said:
                try:
                    app.cmd_login()
                    code = None
                except SystemExit as e:
                    code = e.code
            return code, " ".join(said.getvalue().split())

        dead = ListFailsAfterTheBill("dead")
        dead.failing = dead.dead = True
        code, said = login(dead)
        self.assertEqual(code, 1, said)
        self.assertIn("browser tab could not be read", said)
        self.assertNotIn("Activity opened", said)
        self.assertNotIn("Success", said)
        malformed = ListFailsAfterTheBill("malformed")
        malformed.failing = True
        for page in (malformed, Page(table=False), Page(extra={"pager": True})):
            code, said = login(page)
            self.assertEqual(code, 1, said)
            self.assertNotIn("Success", said)
        code, said = login(Page())
        self.assertIsNone(code, said)
        self.assertIn("Success", said)

    def test_bill_list_opens(self):
        self.assertTrue(site.bill_list_opens(Page()))
        self.assertFalse(site.bill_list_opens(Page(table=False)))


class Download(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def save(self, page, number="10000002", date="2026-08-31", href=None, trace=None):
        with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn) as draw:
            ok = site.download_bill(page, None, date, self.out, href=href or f"/secure/MyBill/{number}",
                                    document_id=number, trace=trace)
        return ok, draw

    def test_the_print_page_of_that_bill_is_drawn_inert(self):
        page = Page()
        ok, draw = self.save(page)
        self.assertTrue(ok)
        self.assertEqual(page.asked, [site.print_url("10000002")])
        self.assertEqual(draw.call_args.kwargs.get("base"), site.BASE + "/")
        self.assertEqual(self.out.read_bytes()[:5], b"%PDF-")

    def test_a_record_that_does_not_match_is_not_fetched(self):
        for number, date, href in (("10000002", "2026-07-31", None), ("10000099", "2026-08-31", None),
                                   ("10000002", "2026-08-31", "/other"), ("12/34", "2026-08-31", None)):
            page = Page()
            ok, draw = self.save(page, number, date, href)
            self.assertFalse(ok)
            self.assertEqual(page.asked, [])
            draw.assert_not_called()

    def test_a_list_that_cannot_be_read_again_stops(self):
        """The list read for a bill is the list every bill after it reads
        too, so a list that stops is raised to the run, never this bill's
        False."""
        page = Page(extra={"pager": True})
        with self.assertRaises(site.ListStopped):
            self.save(page)
        self.assertEqual(page.asked, [], "no bill is asked for")
        self.assertFalse(self.out.exists())

    def test_a_page_that_is_not_a_bill_is_not_drawn(self):
        for page in (Page(said="Something else"), Page(print_status=500),
                     Page(print_type="application/json"), Page(said=SAID.replace("8/31", "7/31")),
                     Page(said=SAID.replace("Billing Date 8/31/2026", "Billing Date"))):
            ok, draw = self.save(page)
            self.assertFalse(ok)
            draw.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_a_bill_refused_while_the_list_still_reads_fails_alone(self):
        """A 401, a 403, a redirect or a page asking for a password where one
        bill's print page should be was read as a sign-out, so every run
        stopped at that bill and Continue stopped there again (#124).
        Activity is read again with the read that proves a session, and a
        list that still reads leaves the refusal that bill's own."""
        for how, kw in REFUSALS.items():
            page = Page(**kw)
            trace = []
            ok, draw = self.save(page, trace=trace)
            self.assertFalse(ok, how)
            draw.assert_not_called()
            self.assertFalse(self.out.exists(), how)
            # The bill is asked for once, and Activity is opened for it and
            # once more after the refusal.
            self.assertEqual(page.asked, [site.print_url("10000002")], how)
            self.assertEqual(page.opened, 2, how)
            self.assertIn({"note": "refused, the list still reads"}, trace, how)

    def test_a_bill_refused_and_a_list_refused_after_it_is_a_sign_out(self):
        """A session that ended sends Activity to the sign-in page too, and
        only that stops the run as signed out."""
        for how, kw in REFUSALS.items():
            page = SignsOutAtTheBill(**kw)
            with self.assertRaises(site.SessionExpired, msg=how):
                self.save(page)
            self.assertEqual(page.asked, [site.print_url("10000002")], how)
            self.assertEqual(page.opened, 2, how)
            self.assertFalse(self.out.exists(), how)

    def test_a_list_that_does_not_read_after_a_refusal_is_unread_not_a_sign_out(self):
        """A 500, a timeout, an answer that is not the table, a tab that
        cannot be read or an Activity with no bill, after one bill's
        refusal, says nothing of the session. Each stops the run with the
        list unread, never as signed out and never as that bill's own
        failure, and the bill is asked for once."""
        for how in UNREAD:
            page = ListFailsAfterTheBill(how)
            with self.assertRaises(site.ListStopped, msg=how):
                self.save(page)
            self.assertEqual(page.asked, [site.print_url("10000002")], how)
            self.assertEqual(page.opened, 2, how)
            self.assertFalse(self.out.exists(), how)

    def test_a_list_that_stops_after_a_refusal_reaches_the_run(self):
        class PagerAfter(Page):
            def evaluate(self, js, arg=None):
                got = super().evaluate(js, arg)
                if arg is not None:
                    self.extra = {"pager": True}
                return got
        page = PagerAfter(print_status=403)
        with self.assertRaises(site.ListStopped):
            self.save(page)
        self.assertEqual(page.asked, [site.print_url("10000002")])
        self.assertFalse(self.out.exists())

    def test_a_password_rule_in_a_stylesheet_is_not_a_sign_in_page(self):
        css = "<style>input[type=\"password\"] { border: 1px }</style>"
        ok, draw = self.save(Page(printed=PRINTED.replace("<body>", "<body>" + css)))
        self.assertTrue(ok)
        draw.assert_called_once()

    def test_the_type_is_read_whatever_its_case(self):
        ok, _ = self.save(Page(print_type="TEXT/HTML; charset=utf-8"))
        self.assertTrue(ok)

    def test_what_was_left_out_of_the_page_is_in_the_trace(self):
        """An image left out is noted and the bill kept. A stylesheet left
        out is noted and the bill is not kept, so the next run asks again."""
        for kind, kept in (("image", True), ("stylesheet", False)):
            self.out.unlink(missing_ok=True)
            trace = []
            with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn) as draw:
                ok = site.download_bill(Page(dropped=[{"kind": kind, "why": "timed out"}]), None,
                                        "2026-08-31", self.out, trace=trace, href="/secure/MyBill/10000002",
                                        document_id="10000002")
            self.assertIs(ok, kept, kind)
            self.assertIs(draw.called, kept, kind)
            self.assertIs(self.out.exists(), kept, kind)
            self.assertIn({"note": "left out", "kind": kind, "why": "timed out"}, trace)


class WhyRefused(unittest.TestCase):
    """Every way a bill is not kept names its check in the trace, with yes
    or no facts and counts only, so the failure file says which (#250,
    where every refusal read "the document would not render")."""

    def setUp(self):
        self.out = Path(tempfile.mkdtemp()) / "Statements" / "bill.pdf"

    def why(self, page, render=drawn, number="10000002", date="2026-08-31", href=None):
        trace = []
        with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=render):
            ok = site.download_bill(page, None, date, self.out, href=href or f"/secure/MyBill/{number}",
                                    document_id=number, trace=trace)
        self.assertFalse(ok)
        self.assertFalse(self.out.exists())
        return site.refusal(trace), trace

    def test_each_refusal_names_its_check(self):
        cases = [
            (Page(), {"number": "12/34"}, site.NO_RECORD),
            (Page(), {"number": "10000099"}, site.NO_SINGLE_ROW),
            (Page(print_status=500), {}, site.NOT_A_PAGE),
            (Page(print_type="application/json"), {}, site.NOT_A_PAGE),
            (Page(said="Something else"), {}, site.NOT_A_BILL),
            (Page(said=SAID.replace("8/31", "7/31")), {}, site.OTHER_BILLING_DATE),
            (Page(said=SAID.replace("Billing Date 8/31/2026", "Billing Date")), {}, site.NO_BILLING_DATE),
            (Page(dropped=[{"kind": "stylesheet", "why": "answered 404"}]), {}, site.STYLESHEET_LEFT_OUT),
            (Page(print_status=403), {}, site.REFUSED_WHILE_LISTED),
        ]
        for page, kw, want in cases:
            got, _ = self.why(page, **kw)
            self.assertIsNotNone(got, want)
            self.assertEqual(got["why"], want)

    def test_what_the_page_lacks_is_said_as_yes_or_no(self):
        got, _ = self.why(Page(said=SAID.replace("Total Amount Due", "Amount")))
        self.assertEqual(got["why"], site.NOT_A_BILL)
        self.assertEqual((got["text read"], got["has bill details"], got["has billing date"],
                          got["has total amount due"], got["billing date found"], got["same billing date"]),
                         (True, True, True, False, True, True))
        got, _ = self.why(Page(said=SAID.replace("8/31", "7/31")))
        self.assertEqual((got["billing date found"], got["same billing date"]), (True, False))

    def test_a_drawing_that_fails_or_does_not_read_as_the_bill_says_so(self):
        def raises(*a, **k):
            raise TimeoutError("drawing took too long at made-up-host 4417")
        got, _ = self.why(Page(), render=raises)
        self.assertEqual((got["why"], got["error"]), (site.DRAW_FAILED, "timeouterror"))

        def blank(page, html, out_path, base=None):
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"not a pdf")
        got, _ = self.why(Page(), render=blank)
        self.assertEqual((got["why"], got["pdf written"]), (site.DRAW_FAILED, True))

        def capitals_lost(page, html, out_path, base=None):
            drawn(page, html.replace("Total Amount Due", "Total"), out_path, base)
        got, trace = self.why(Page(dropped=[{"kind": "image", "why": "not fetched"}]), render=capitals_lost)
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertEqual((got["text read"], got["has total amount due"], got["same billing date"],
                          got["images left out"], got["css left out"]), (True, False, True, 1, 0))
        self.assertIn({"note": "drawn pdf is not the bill"}, trace)

    def test_a_drawn_pdf_whose_text_cannot_be_read_says_so(self):
        with mock.patch.object(site.pdf_reader, "page_texts", side_effect=ValueError("unreadable")):
            got, _ = self.why(Page())
        self.assertEqual((got["why"], got["text read"], got["has bill details"]),
                         (site.DRAWN_NOT_THE_BILL, False, False))

    def test_a_stylesheet_left_out_says_how(self):
        got, _ = self.why(Page(dropped=[{"kind": "stylesheet", "why": "answered 404"}]))
        self.assertEqual((got["css left out"], got["css answered"]), (1, 404))
        got, _ = self.why(Page(dropped=[{"kind": "stylesheet", "why": "timed out"}]))
        self.assertEqual(got["css why"], "timed out")
        got, _ = self.why(Page(dropped=[{"kind": "stylesheet", "why": "Jane Q Example"}]))
        self.assertEqual(got["css why"], "other")

    def test_a_kept_bill_leaves_no_refusal(self):
        trace = []
        with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn):
            ok = site.download_bill(Page(), None, "2026-08-31", self.out, href="/secure/MyBill/10000002",
                                    document_id="10000002", trace=trace)
        self.assertTrue(ok)
        self.assertIsNone(site.refusal(trace))

    def kept(self, render, page=None, date="2026-08-31"):
        trace = []
        with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=render):
            ok = site.download_bill(page or Page(), None, date, self.out, href="/secure/MyBill/10000002",
                                    document_id="10000002", trace=trace)
        return ok, trace

    def assert_kept(self, render, page=None):
        ok, trace = self.kept(render, page)
        self.assertTrue(ok, site.refusal(trace))
        self.assertTrue(self.out.is_file())
        self.assertIsNone(site.refusal(trace))
        self.assertEqual(list(self.out.parent.glob("*.drawing")), [])

    def test_a_drawn_label_read_letter_spaced_is_the_bill(self):
        """#250. The print page read as the bill and the PDF drawn from it
        gave its Billing Date with its letters spaced apart."""
        self.assert_kept(SPACED_LABEL)

    def test_a_drawn_label_and_date_read_letter_spaced_is_the_bill(self):
        self.assert_kept(respaced(("Billing Date</p><p>8/31/2026",
                                   "B I L L I N G  D A T E  8 / 3 1 / 2 0 2 6")))

    def test_every_drawn_marker_read_letter_spaced_is_the_bill(self):
        self.assert_kept(respaced(("Bill Details", "B I L L  D E T A I L S"),
                                  ("Billing Date", "B I L L I N G  D A T E"),
                                  ("Total Amount Due", "T O T A L  A M O U N T  D U E")))

    def test_any_whitespace_inside_a_drawn_label_is_the_bill(self):
        text = "Bill\u00a0Details Bil\tling\nDa\u2009te 8/31/2026 Total Amount Due"
        with mock.patch.object(site.pdf_reader, "page_texts", return_value=[text]):
            self.assert_kept(drawn)

    def test_a_drawn_label_split_across_pages_is_the_bill(self):
        with mock.patch.object(site.pdf_reader, "page_texts",
                               return_value=["Bill Details BILL", "ING DATE 8/31/2026 Total Amount Due"]):
            self.assert_kept(drawn)

    def test_the_squeezed_reading_is_its_own_yes_or_no(self):
        facts = site.text_facts("Bill Details B I L L I N G  D AT E 8/31/2026 Total Amount Due",
                                "2026-08-31")
        self.assertIs(facts["has billing date"], False)
        self.assertIs(facts["billing date found"], False)
        self.assertIs(facts["has billing date closed up"], True)
        self.assertIs(facts["billing date found closed up"], True)
        self.assertIs(facts["same billing date closed up"], True)
        self.assertTrue(all(isinstance(v, bool) for v in facts.values()), facts)

    def test_a_drawn_pdf_with_no_billing_date_is_refused(self):
        got, _ = self.why(Page(), render=respaced(("<p>Billing Date</p>", "")))
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertIs(got["same billing date"], False)
        self.assertIs(got["same billing date closed up"], False)
        self.assertIs(got["has billing date closed up"], False)

    def test_a_drawn_spaced_label_of_another_date_is_refused(self):
        got, _ = self.why(Page(), render=respaced(("Billing Date</p><p>8/31/2026",
                                                   "B I L L I N G  D A T E 7/31/2026")))
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertIs(got["billing date found closed up"], True)
        self.assertIs(got["same billing date closed up"], False)
        self.assertIs(got["same billing date"], False)

    def test_a_drawn_spaced_label_never_takes_the_due_date(self):
        render = respaced(("Billing Date</p><p>8/31/2026</p><p>Due Date",
                           "B I L L I N G  D A T E</p><p>Due Date 9/15/2026"))
        got, _ = self.why(Page(), render=render)
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertIsNone(site.drawn_billing_date(
            "Bill Details B I L L I N G  D A T E Due Date 9/15/2026 Total Amount Due"))

    def test_squeezing_makes_no_marker_of_other_words(self):
        for other in ("Billing Due Date", "Billing Data"):
            got, _ = self.why(Page(), render=respaced(("Billing Date", other)))
            self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL, other)

    def test_a_malformed_date_after_a_spaced_label_is_refused(self):
        for bad in ("13/45/2026", "8/31/26", "8//2026"):
            got, _ = self.why(Page(), render=respaced(("Billing Date</p><p>8/31/2026",
                                                       "B I L L I N G  D A T E " + bad)))
            self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL, bad)
            self.assertIsNone(site.drawn_billing_date("B I L L I N G  D A T E " + bad + " Due"), bad)

    def test_a_later_label_of_another_date_does_not_refuse_the_bill(self):
        """The bill's own label drawn spaced with the row's date, then a
        previous bill's label drawn plain with its own date. The first label
        is the bill's, so it is kept."""
        self.assert_kept(respaced(("Billing Date</p><p>8/31/2026",
                                   "B I L L I N G  D A T E 8/31/2026</p><p>Previous Billing Date 7/31/2026")))
        self.assertEqual(site.drawn_billing_date(
            "B I L L I N G  D A T E 8/31/2026 Previous Billing Date 7/31/2026"), "2026-08-31")

    def test_a_soft_hyphen_inside_a_drawn_label_is_the_bill(self):
        text = "Bill Details Bill\u00ading Date 8/31/2026 Total Amount Due"
        with mock.patch.object(site.pdf_reader, "page_texts", return_value=[text]):
            self.assert_kept(drawn)

    def test_two_readings_of_different_dates_are_refused(self):
        """A spaced label of one date before a plain label of the row's date
        is not taken as the row's bill, since the first label is the bill's.
        Identity takes no friendlier match."""
        render = respaced(("Bill Details", "Bill Details B I L L I N G  D A T E 7/31/2026"))
        got, _ = self.why(Page(), render=render)
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertIs(got["two billing dates"], True)
        self.assertEqual(site.drawn_billing_date(
            "B I L L I N G  D A T E 7/31/2026 Billing Date 8/31/2026"), "2026-07-31")

    def test_a_drawing_without_its_total_still_refuses_with_every_fact(self):
        def capitals_lost(page, html, out_path, base=None):
            drawn(page, html.replace("Total Amount Due", "Total"), out_path, base)
        got, _ = self.why(Page(), render=capitals_lost)
        self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
        self.assertTrue(set(site.text_facts("", "2026-08-31")) <= set(got))
        self.assertIs(got["has total amount due closed up"], False)

    def test_an_empty_or_unreadable_drawing_has_every_fact_false(self):
        for patch in ({"side_effect": ValueError("unreadable")}, {"return_value": [""]}):
            with mock.patch.object(site.pdf_reader, "page_texts", **patch):
                got, _ = self.why(Page())
            self.assertEqual(got["why"], site.DRAWN_NOT_THE_BILL)
            for key in site.text_facts("", "2026-08-31"):
                self.assertIs(got[key], False, key)

    def test_a_spaced_label_on_the_fetched_page_is_still_not_a_bill(self):
        said = SAID.replace("Billing Date", "B I L L I N G  D A T E")
        with mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf") as draw:
            ok = site.download_bill(Page(said=said), None, "2026-08-31", self.out,
                                    href="/secure/MyBill/10000002", document_id="10000002", trace=[])
        self.assertFalse(ok)
        draw.assert_not_called()
        got, _ = self.why(Page(said=said))
        self.assertEqual(got["why"], site.NOT_A_BILL)

    def test_the_fetched_page_is_read_as_before(self):
        self.assertTrue(site.is_printed_bill(SAID))
        self.assertTrue(site.is_printed_bill(SAID.upper()))
        self.assertTrue(site.is_printed_bill(SAID.replace(" ", "  ")))
        self.assertFalse(site.is_printed_bill(SAID.replace("Billing Date", "B I L L I N G D A T E")))
        for said in (SAID, SAID.upper(), SAID.replace(" ", "  ")):
            self.assertEqual(site.billing_date(said), "2026-08-31", said)
        self.assertIsNone(site.billing_date(SAID.replace("Billing Date", "B I L L I N G D A T E")))

    def test_the_new_facts_are_in_every_refusal(self):
        keys = set(site.text_facts("", "2026-08-31"))
        self.assertTrue({"has bill details closed up", "has billing date closed up",
                         "has total amount due closed up", "billing date found closed up",
                         "same billing date closed up", "two billing dates"} <= keys, keys)

    def test_every_fact_comes_back_whole(self):
        """A failure file writes any word not on its list as its shape, so
        every key a refusal can carry is sent through a real one."""
        from paperpull_core import failure
        keys = set(site.text_facts("", "2026-08-31"))
        keys |= set(site.left_out_facts([{"kind": "stylesheet", "why": "answered 404"}]))
        keys |= set(site.left_out_facts([{"kind": "stylesheet", "why": "timed out"}]))
        keys |= {"error", "status", "html type", "pdf written", "matches", "sign in page"}
        whys = sorted(site._LEFT_OUT_WHYS | {"other"})
        # A failure file keeps twenty keys of a table, and the most one
        # refusal carries is the text's facts and what was left out.
        most = len(site.text_facts("", "2026-08-31")) + max(
            len(site.left_out_facts([{"kind": "stylesheet", "why": why}, {"kind": "image"}]))
            for why in ("answered 404", "timed out"))
        self.assertLessEqual(most, 20)
        keys = sorted(keys)
        for part in (keys[:20], keys[20:]):
            tmp = Path(tempfile.mkdtemp())
            with redirect_stdout(io.StringIO()):
                path = failure.write_failure(tmp, command="all", step="capture the document",
                                             reason=site.DRAWN_NOT_THE_BILL, provider="Tualatin Water",
                                             extra={"refused": {k: True for k in part},
                                                    "words": {f"w{i}": w for i, w in enumerate(whys)}})
            got = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertEqual(got["reason"], site.DRAWN_NOT_THE_BILL)
            self.assertEqual(set(got["extra"]["refused"]), {k.replace(" ", "_") for k in part})
            self.assertEqual(sorted(got["extra"]["words"].values()), whys)

    def test_every_why_is_words_a_failure_file_keeps(self):
        from paperpull_core import failure
        whys = [v for k, v in vars(site).items() if k.isupper() and isinstance(v, str)
                and v in (site.NO_RECORD, site.NO_SINGLE_ROW, site.NOT_FETCHED, site.TOO_LARGE,
                          site.NOT_A_PAGE, site.NOT_A_BILL, site.NO_BILLING_DATE,
                          site.OTHER_BILLING_DATE, site.STYLESHEET_LEFT_OUT, site.DRAW_FAILED,
                          site.DRAWN_NOT_THE_BILL, site.REFUSED_WHILE_LISTED)]
        self.assertEqual(len(set(whys)), 12)
        for why in whys:
            self.assertRegex(why, failure._STEP_RE, why)

    def test_the_failure_file_names_the_check_and_nothing_of_the_page(self):
        """The run's failure file takes the refusal's words as its reason
        and its facts as extra, and no word or number of the page."""
        canary = "Zebulon Canary 4417"
        page = Page(said=SAID.replace("Total Amount Due", canary),
                    printed=PRINTED.replace("Total Amount Due", canary))
        app = make_app(tempfile.mkdtemp(), "--all")
        for r in site.bills_of(HEADS, ROWS):
            app._record_rawdoc(r, site.BILLING_URL)
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        app._delay = lambda *a, **k: None
        with redirect_stdout(io.StringIO()) as said, \
                mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn):
            app.process(app._select(limit=1))
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual((report["step"], report["reason"]), ("capture the document", site.NOT_A_BILL))
        self.assertEqual(report["extra"]["refused"]["has_total_amount_due"], False)
        self.assertEqual(report["extra"]["refused"]["has_bill_details"], True)
        self.assertIn(f"Why: {site.NOT_A_BILL}.", said.getvalue())
        # What a tester attaches, the diagnostics folder, holds none of it.
        written = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*")
                          if p.is_file())
        self.assertTrue((app.paths.diagnostics / "download-attempt.json").is_file())
        self.assertIn(site.NOT_A_BILL, written)
        attempt = json.loads((app.paths.diagnostics / "download-attempt.json").read_text(encoding="utf-8"))
        refusal = [r for r in attempt["responses"] if r.get("note") == "refused"]
        self.assertEqual(refusal[0]["why"], site.NOT_A_BILL)
        self.assertIs(refusal[0]["has total amount due"], False)
        for word in ("Zebulon", "Canary", "4417", "10000003", "8/31/2026"):
            self.assertNotIn(word, written + said.getvalue(), word)


class SpacedOnTheServer(unittest.TestCase):
    """A Run All whose drawn PDFs give the Billing Date letter-spaced, as
    the Server's fonts drew it (#250)."""

    def run_app(self, app, page, render):
        with redirect_stdout(io.StringIO()) as said, \
                mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=render):
            app.process(app._select(limit=1))
        return said.getvalue()

    def app_for(self, page):
        app = make_app(tempfile.mkdtemp(), "--all")
        for r in site.bills_of(HEADS, ROWS):
            app._record_rawdoc(r, site.BILLING_URL)
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        app._delay = lambda *a, **k: None
        return app

    def test_the_bill_is_saved_under_its_own_date(self):
        page = BillPage()
        app = self.app_for(page)
        said = self.run_app(app, page, SPACED_LABEL)
        pdfs = list(app.paths.root.rglob("*.pdf"))
        self.assertEqual(len(pdfs), 1, said)
        self.assertIn("2026-09-30", pdfs[0].name)
        self.assertEqual(app.progress.get("id:10000003")["state"], "Completed")
        self.assertEqual(list(app.paths.diagnostics.glob("failure-*.json")), [])
        self.assertNotIn("Why:", said)

    def test_a_bill_refused_before_is_saved_once_when_it_reads(self):
        def capitals_lost(page, html, out_path, base=None):
            drawn(page, html.replace("Total Amount Due", "Total"), out_path, base)
        page = BillPage()
        app = self.app_for(page)
        self.run_app(app, page, capitals_lost)
        self.assertEqual(list(app.paths.root.rglob("*.pdf")), [])
        self.assertNotEqual((app.progress.get("id:10000003") or {}).get("state"), "Completed")
        asked = len(page.asked)
        said = self.run_app(app, page, SPACED_LABEL)
        pdfs = list(app.paths.root.rglob("*.pdf"))
        self.assertEqual(len(pdfs), 1, said)
        self.assertEqual(len(page.asked), asked + 1)
        self.assertEqual(app.progress.get("id:10000003")["state"], "Completed")

    def test_a_spaced_refusal_keeps_nothing_of_the_page(self):
        canary = "Z E B U L O N 4 4 1 7"
        render = respaced(("Billing Date</p><p>9/30/2026", "B I L L I N G  D A T E 7/31/2026 " + canary))
        page = BillPage()
        app = self.app_for(page)
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            said = self.run_app(app, page, render)
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        files = list(app.paths.diagnostics.glob("failure-*.json"))
        self.assertEqual(len(files), 1, said)
        report = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], site.DRAWN_NOT_THE_BILL)
        refused = report["extra"]["refused"]
        for key in ("has_billing_date_closed_up", "billing_date_found_closed_up",
                    "same_billing_date_closed_up", "two_billing_dates"):
            self.assertIsInstance(refused[key], bool, key)
        self.assertIs(refused["same_billing_date_closed_up"], False)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*")
                          if p.is_file())
        for word in ("Z E B U L O N", "ZEBULON", "zebulon", "4 4 1 7", "4417", "7/31", "9/30",
                     "10000003", "B I L L I N G"):
            self.assertNotIn(word, written + said + seen.getvalue(), word)
        self.assertNotIn(FAKE_ACCOUNT, written + said + seen.getvalue())

    def test_the_account_stays_out_with_a_spaced_drawing(self):
        page = BillPage()
        app = self.app_for(page)
        said = self.run_app(app, page, SPACED_LABEL)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*")
                          if p.is_file() and p.suffix in (".json", ".csv", ".txt", ".log"))
        self.assertNotIn(FAKE_ACCOUNT, said + written)


def make_app(tmp, *args):
    config = json.loads((HERE / "config.example.json").read_text())
    config.update({"owner": "Tester Example", "output_dir": str(Path(tmp) / "out")})
    cfg = Path(tmp) / "config.json"
    cfg.write_text(json.dumps(config))
    return docs.App(docs.build_parser().parse_args([*args, "--config", str(cfg)]))


class Orchestrator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_persisted_record_is_keyed_by_the_bill_number(self):
        app = make_app(self.tmp, "--discover")
        for r in site.bills_of(HEADS, ROWS):
            app._record_rawdoc(r, site.BILLING_URL)
        app.discovery.save()
        rec = app.discovery.get("id:10000003")
        self.assertEqual((rec["href"], rec["document_id"]), ("/secure/MyBill/10000003", "10000003"))
        self.assertNotIn(FAKE_ACCOUNT, app.paths.discovery_json.read_text())

    def test_an_expired_session_stops_the_run_and_records_nothing(self):
        app = make_app(self.tmp, "--all")
        for r in site.bills_of(HEADS, ROWS):
            app._record_rawdoc(r, site.BILLING_URL)
        app.check_session = lambda page: None
        app._on_its_site = lambda: Page()
        app._delay = lambda *a, **k: None

        def expired(*a, **k):
            raise site.SessionExpired("signed out")
        original = site.download_bill
        site.download_bill = expired
        try:
            with redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit):
                app.process(app._select())
        finally:
            site.download_bill = original
        self.assertIn("signed out", said.getvalue())
        self.assertEqual(app.progress.data, {})


    def _run_with(self, page):
        """A Run All's downloads over the three listed bills, with what it
        printed and logged."""
        app = make_app(tempfile.mkdtemp(), "--all")
        for r in site.bills_of(HEADS, ROWS):
            app._record_rawdoc(r, site.BILLING_URL)
        app.check_session = lambda p: None
        app._on_its_site = lambda: page
        app._delay = lambda *a, **k: None
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        ended = None
        try:
            with redirect_stdout(seen), mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf",
                                                   side_effect=drawn):
                app.process(app._select())
        except SystemExit as e:
            ended = e
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        return app, ended, seen.getvalue()

    def test_a_list_unread_from_the_first_bill_stops_the_run_with_nothing_failed(self):
        """Activity answered with something not its table, or the tab died,
        from the first bill on. Every bill was recorded Failed and the run
        ended looking finished. Now the run stops with the list unread and
        nothing recorded (review of #250)."""
        from paperpull_core.run_reporting import ListNotRead
        for how in ("malformed", "dead"):
            page = ListFailsAfterTheBill(how)
            page.failing = True
            page.dead = how == "dead"
            app, ended, said = self._run_with(page)
            self.assertIsInstance(ended, ListNotRead, (how, said))
            self.assertEqual(app.progress.data, {}, how)
            self.assertEqual(app.stats["failed"] + app.stats["manual_review"], 0, how)
            self.assertEqual(page.asked, [], how)

    def test_one_bill_refused_and_a_list_that_does_not_read_stop_the_run_unread(self):
        """The list read again after a refusal answered with an error page,
        timed out, answered with something else, could not be read or held
        no bill. That proves no session and no sign-out, so the run stops
        with the list unread, nothing is recorded against the refused bill,
        and a run that lists first takes it again. A list that failed this
        way was recorded as that bill's failure, and the run went on with
        no session shown."""
        from paperpull_core.run_reporting import ListNotRead
        for how in UNREAD:
            page = ListFailsAfterTheBill(how, refused="10000002")
            app, ended, said = self._run_with(page)
            self.assertIsInstance(ended, ListNotRead, (how, said))
            states = {k: v["state"] for k, v in app.progress.data.items()}
            self.assertEqual(states, {"id:10000003": "Completed"}, how)
            self.assertEqual(app.stats["manual_review"] + app.stats["failed"], 0, how)
            text = " ".join(said.split())
            self.assertIn("so this run stops here", text, how)
            self.assertNotIn("signed out", text, how)
            self.assertEqual(page.asked, [site.print_url("10000003"), site.print_url("10000002")], how)


# Activity after its rolling window moved on, the oldest bill gone (#250).
DROPPED = [r for r in ROWS if r["bills"] != ["/secure/MyBill/10000001"]]
GONE = "id:10000001"
NLL = docs.State.NO_LONGER_LISTED.value


class MovedDay(BillPage):
    """A print page for each listed bill, 10000002's of 9/1/2026."""

    def evaluate(self, js, arg=None):
        if arg is not None and arg[0] == site.print_url("10000002"):
            self.asked.append(arg[0])
            return {"status": 200, "type": "text/html; charset=utf-8",
                    "html": self.printed.replace("8/31/2026", "9/1/2026"),
                    "said": self.said.replace("8/31/2026", "9/1/2026"),
                    "password": False, "dropped": [], "inlined": {"css": 1, "img": 0}}
        return super().evaluate(js, arg)


class NoLongerListed(unittest.TestCase):
    """A bill not yet saved that Activity's rolling window no longer lists
    (#250). The tester's oldest bill was refused with NO_SINGLE_ROW on
    every run, since discovery kept it and Activity had nothing of it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.seen = io.StringIO()

    def app(self, *args, page=None):
        app = make_app(self.tmp, *args)
        app.check_session = lambda p: None
        app._delay = lambda *a, **k: None
        app._on_its_site = lambda: self.page
        if page is not None:
            self.page = page
        return app

    def quietly(self, call):
        """Run `call` with stdout and every log line kept in self.seen, and
        the inert render drawing each page."""
        handler = logging.StreamHandler(self.seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            with redirect_stdout(self.seen), \
                    mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn):
                return call()
        finally:
            root.removeHandler(handler)
            root.setLevel(old)

    def discover(self, rows, *args, page=None):
        app = self.app("--discover", *args, page=page or Page(rows=rows))
        self.quietly(lambda: app.cmd_discover(quiet=True))
        return app

    def state(self, app, key=GONE):
        return ((app.progress.get(key) or {}).get("state"), (app.discovery.get(key) or {}).get("state"))

    def failures(self, app):
        return sorted(app.paths.diagnostics.glob("failure-*.json"))

    def setup_w(self):
        """W: a whole discovery of ROWS, then the oldest bill refused with
        NO_SINGLE_ROW by a run that met Activity without it, as in the
        tester's file."""
        self.discover(ROWS)
        app = self.app("--all", "--yes", page=Page(rows=DROPPED))
        doc = docs.Document.from_dict(app.discovery.get(GONE))
        self.quietly(lambda: app.process([doc]))
        rec = app.progress.get(GONE)
        self.assertEqual(rec["state"], "Failed")
        self.assertEqual(self.page.asked, [])
        report = json.loads(self.failures(app)[-1].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], site.NO_SINGLE_ROW)
        return app

    def marked(self):
        """W, then a whole discovery of the two bills left (case 1)."""
        self.setup_w()
        return self.discover(DROPPED)

    # -- the bug --------------------------------------------------------

    def test_a_whole_discovery_without_the_bill_marks_it_no_longer_listed(self):
        before = self.discover(ROWS)
        kept = {k: dict(before.discovery.get(k)) for k in ("id:10000003", "id:10000002")}
        self.setup_w()
        app = self.discover(DROPPED)
        self.assertEqual(self.state(app), (NLL, NLL))
        for key, rec in kept.items():
            self.assertEqual(app.discovery.get(key)["state"], rec["state"], key)
            self.assertIsNone(app.progress.get(key), key)
        from paperpull_core import listing
        self.assertEqual(listing.last(app), listing.COMPLETE)

    def test_a_run_all_asks_nothing_of_it_and_fails_nothing(self):
        self.setup_w()
        app = self.app("--all", "--yes", page=BillPage(rows=DROPPED))
        files = self.failures(app)
        self.quietly(lambda: app.cmd_run("all"))
        self.assertEqual(sorted(self.page.asked),
                         sorted([site.print_url("10000003"), site.print_url("10000002")]))
        self.assertEqual(app.stats["failed"], 0)
        self.assertEqual(app.stats["manual_review"], 0)
        self.assertEqual(app.stats.get("no_longer_listed"), 1)
        self.assertEqual(self.failures(app), files)
        self.assertEqual({k: v["state"] for k, v in app.progress.data.items()},
                         {"id:10000003": "Completed", "id:10000002": "Completed", GONE: NLL})
        app.write_run_summary()
        self.assertIn("No longer listed:          1", app.paths.run_summary.read_text(encoding="utf-8"))

    def test_it_is_done_and_skipped_without_a_count_of_saved_or_failed(self):
        app = self.marked()
        doc = docs.Document.from_dict(app.discovery.get(GONE))
        self.assertTrue(app._already_done(doc))
        self.seen = io.StringIO()
        self.quietly(lambda: app.process([doc]))
        self.assertIn("no longer lists this bill", " ".join(self.seen.getvalue().split()))
        self.assertEqual((app.stats["skipped_completed"], app.stats["failed"]), (0, 0))
        self.assertEqual(app.stats.get("no_longer_listed"), 1)
        self.assertEqual(self.page.asked, [])

    def test_a_resume_asks_nothing_of_it(self):
        self.marked()
        app = self.app("--resume", page=BillPage(rows=DROPPED))
        rec = dict(app.progress.get(GONE))
        files = self.failures(app)
        self.quietly(app.cmd_resume)
        self.assertNotIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.progress.get(GONE), rec)
        self.assertEqual(app.stats["failed"], 0)
        self.assertEqual(self.failures(app), files)

    def test_a_capped_resume_with_redownload_excludes_a_bill_no_longer_listed(self):
        other = billing("08/31/2026", "10000002")
        self.discover([billing("09/30/2026", "10000001"), other])
        self.discover([other])
        app = self.app("--resume", "--redownload", "--max-docs", "1", page=BillPage(rows=[other]))
        self.assertEqual(self.state(app), (NLL, NLL))

        self.seen = io.StringIO()
        self.quietly(app.cmd_resume)

        self.assertEqual(self.page.asked, [site.print_url("10000002")])
        self.assertEqual(app.progress.get("id:10000002")["state"], "Completed")
        self.assertEqual(self.state(app), (NLL, NLL))
        self.assertNotIn("left for another run", self.seen.getvalue())

    def test_a_discovery_that_lists_it_again_puts_it_back(self):
        self.marked()
        app = self.discover(ROWS)
        self.assertEqual(self.state(app), ("Discovered", "Discovered"))
        app = self.app("--all", "--yes", page=BillPage(rows=ROWS))
        self.quietly(lambda: app.cmd_run("all"))
        self.assertIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.progress.get(GONE)["state"], "Completed")
        self.assertTrue(app.progress.get(GONE)["downloaded_ok"])

    def test_a_pilot_passes_over_it_and_is_not_failed_by_it(self):
        """A pilot chooses among the bills it can take, so a bill Activity
        no longer lists never fails the gate and never takes the place of
        one it could save."""
        self.marked()
        app = self.app("--pilot", "--year", "2026", page=BillPage(rows=DROPPED))
        app.config["pilot_count"] = 5
        self.quietly(app.cmd_pilot)
        self.assertNotIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.progress.get("id:10000003")["state"], "Completed")
        self.assertEqual(app.progress.get("id:10000002")["state"], "Completed")
        self.assertEqual(self.state(app), (NLL, NLL))
        self.assertEqual(app.stats["failed"], 0)

    def test_a_retried_discovery_marks_it_once(self):
        self.marked()
        app = self.discover(DROPPED)
        self.assertEqual(self.state(app), (NLL, NLL))
        self.assertEqual(app.progress.get(GONE)["notes"].count(docs.UNLISTED_NOTE), 1)

    def test_redownload_does_not_ask_for_it_either(self):
        self.marked()
        app = self.app("--all", "--yes", "--redownload", page=BillPage(rows=DROPPED))
        self.quietly(lambda: app.cmd_run("all"))
        self.assertNotIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.stats["failed"], 0)
        self.assertEqual(self.state(app), (NLL, NLL))

    # -- a discovery that did not read Activity whole marks nothing ---------

    def assert_unmarked(self, page, *gone):
        before = None
        app = self.app("--discover", page=page)
        before = json.dumps(app.progress.data, sort_keys=True)
        # A list that stops, or a sign-out, ends the run on SystemExit, an
        # answer that is not the table's and a tab that cannot say where it
        # is included.
        with self.assertRaises(SystemExit) as ended:
            self.quietly(lambda: app.cmd_discover(quiet=True))
        for key in gone or (GONE,):
            self.assertNotIn(NLL, self.state(app, key), key)
        self.assertEqual(json.dumps(app.progress.data, sort_keys=True), before)
        return ended.exception

    def test_a_pager_marks_nothing(self):
        self.setup_w()
        ended = self.assert_unmarked(Page(rows=DROPPED, extra={"pager": True}))
        self.assertEqual(ended.code, 1)

    def test_a_list_stopped_after_one_bill_marks_nothing(self):
        self.setup_w()
        rows = [payment("10/05/2026"), billing("09/30/2026", "10000003"),
                {"cells": ["09/15/2026", "Late Fee", "", "$1.00", "$1.00"], "bills": []},
                billing("08/31/2026", "10000002")]
        self.assert_unmarked(Page(rows=rows), GONE, "id:10000002")

    def test_an_activity_of_payments_only_marks_nothing(self):
        self.setup_w()
        self.assert_unmarked(Page(rows=[payment("10/05/2026")]), GONE, "id:10000002", "id:10000003")

    def test_a_sign_out_marks_nothing(self):
        self.setup_w()
        self.assert_unmarked(Page(rows=DROPPED, settled=site.BASE + "/LoginRedirect.aspx"))

    def test_an_unread_activity_marks_nothing(self):
        for how in UNREAD:
            self.tmp = tempfile.mkdtemp()
            self.setup_w()
            page = ListFailsAfterTheBill(how, rows=DROPPED)
            page.failing = True
            page.dead = how == "dead"
            try:
                self.assert_unmarked(page)
            except AssertionError as e:
                raise AssertionError(f"{how}: {e}")

    def test_a_scoped_run_marks_by_what_activity_listed(self):
        for scope in (("--start-date", "2026-08-01"), ("--year", "2025")):
            self.tmp = tempfile.mkdtemp()
            self.setup_w()
            app = self.discover(ROWS, *scope)
            self.assertEqual(self.state(app), ("Failed", "Failed"), scope)

    # -- saved records are never touched ------------------------------------

    def test_a_saved_bill_dropped_from_activity_stays_saved(self):
        self.discover(ROWS)
        app = self.app("--all", "--yes", page=BillPage(rows=ROWS))
        self.quietly(lambda: app.cmd_run("all"))
        rec = dict(app.progress.get(GONE))
        self.assertEqual(rec["state"], "Completed")
        pdfs = sorted(app.paths.root.rglob("*.pdf"))
        app = self.discover(DROPPED)
        self.assertEqual(app.progress.get(GONE), rec)
        self.assertEqual(app.discovery.get(GONE)["state"], "Completed")
        self.assertEqual(sorted(app.paths.root.rglob("*.pdf")), pdfs)
        self.assertTrue(Path(rec["pdf_path"]).exists())

    def test_redownload_of_a_saved_bill_no_longer_listed_skips_it_as_it_is(self):
        """--redownload has nothing to fetch for a saved bill Activity no
        longer lists, so it is skipped with a plain line, as Citi skips one,
        and its record and file stay exactly as they are. It used to be asked
        for and fail with no single row, a failure file and a failed count."""
        self.discover(ROWS)
        app = self.app("--all", "--yes", page=BillPage(rows=ROWS))
        self.quietly(lambda: app.cmd_run("all"))
        rec = dict(app.progress.get(GONE))
        listed = dict(app.discovery.get(GONE))
        held = Path(rec["pdf_path"]).read_bytes()
        app = self.app("--all", "--yes", "--redownload", page=BillPage(rows=DROPPED))
        files = self.failures(app)
        self.seen = io.StringIO()
        self.quietly(lambda: app.cmd_run("all"))
        self.assertNotIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.stats["failed"], 0)
        self.assertEqual(app.stats.get("no_longer_listed"), 1)
        self.assertEqual(self.failures(app), files)
        self.assertEqual(app.progress.get(GONE), rec)
        self.assertEqual(app.discovery.get(GONE), listed)
        self.assertEqual(Path(rec["pdf_path"]).read_bytes(), held)
        self.assertIn("no longer lists this bill", " ".join(self.seen.getvalue().split()))
        self.assertNotIn("no single activity row", self.seen.getvalue())

    def test_a_record_downloaded_once_in_another_state_stays(self):
        self.setup_w()
        app = self.app("--discover", page=Page(rows=DROPPED))
        app.progress.update(GONE, {"downloaded_ok": True})
        rec = dict(app.progress.get(GONE))
        self.quietly(lambda: app.cmd_discover(quiet=True))
        self.assertEqual(app.progress.get(GONE), rec)
        self.assertEqual(rec["state"], "Failed")

    def test_a_review_copy_still_there_stays_and_one_gone_is_marked(self):
        """A review copy still valid is kept as it is. One whose copy is gone
        has nothing kept, so it is marked like any bill not saved."""
        for still_there in (True, False):
            self.tmp = tempfile.mkdtemp()
            self.setup_w()
            app = self.app("--discover", page=Page(rows=DROPPED))
            copy = app.paths.manual_review / "review.pdf"
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(testkit.text_pdf(["Bill Details"], min_bytes=app.config["min_pdf_bytes"] + 100))
            app.progress.update(GONE, {"state": "Needs Manual Review", "pdf_path": str(copy)})
            if not still_there:
                copy.unlink()
            self.quietly(lambda: app.cmd_discover(quiet=True))
            want = "Needs Manual Review" if still_there else NLL
            self.assertEqual(app.progress.get(GONE)["state"], want, still_there)

    # -- identity -----------------------------------------------------------

    def test_marking_is_by_bill_number_never_by_date(self):
        self.setup_w()
        app = self.discover(DROPPED + [billing("07/31/2026", "10000004")])
        self.assertEqual(self.state(app), (NLL, NLL))
        new = app.discovery.get("id:10000004")
        self.assertEqual((new["state"], new["document_id"], new["date"]),
                         ("Discovered", "10000004", "2026-07-31"))
        self.assertIsNone(app.progress.get("id:10000004"))
        self.assertEqual(app.discovery.get(GONE)["document_id"], "10000001")
        self.assertEqual(app.progress.get(GONE)["document_id"], "10000001")

    def test_a_moved_transaction_date_is_taken_for_a_bill_not_saved(self):
        """Built. The bill is still listed by its number, so it is never No
        Longer Listed, and its record takes the date Activity gives it now,
        so the next run finds its row and fetches it."""
        moved = [billing("09/01/2026", "10000002") if r["bills"] == ["/secure/MyBill/10000002"] else r
                 for r in ROWS]
        self.discover(ROWS)
        app = self.discover(moved)
        rec = app.discovery.get("id:10000002")
        self.assertEqual((rec["date"], rec["state"]), ("2026-09-01", "Discovered"))
        app = self.app("--all", "--yes", page=MovedDay(rows=moved))
        self.quietly(lambda: app.cmd_run("all"))
        self.assertIn(site.print_url("10000002"), self.page.asked)
        rec = app.progress.get("id:10000002")
        self.assertEqual((rec["state"], rec["date"]), ("Completed", "2026-09-01"))
        self.assertIn("2026-09-01", rec["pdf_filename"])

    def test_a_moved_date_on_a_list_that_stopped_is_not_taken(self):
        """A list that stopped partway is not one to take a date from, even
        for a row read before it stopped."""
        self.discover(ROWS)
        rows = [payment("10/05/2026"), billing("09/30/2026", "10000003"),
                billing("09/02/2026", "10000002"),
                {"cells": ["09/15/2026", "Late Fee", "", "$1.00", "$1.00"], "bills": []}]
        app = self.app("--discover", page=Page(rows=rows))
        with self.assertRaises(SystemExit):
            self.quietly(lambda: app.cmd_discover(quiet=True))
        self.assertEqual(app.discovery.get("id:10000002")["date"], "2026-08-31")

    def test_a_moved_date_never_changes_a_saved_bill(self):
        moved = [billing("09/01/2026", "10000002") if r["bills"] == ["/secure/MyBill/10000002"] else r
                 for r in ROWS]
        self.discover(ROWS)
        app = self.app("--all", "--yes", page=BillPage(rows=ROWS))
        self.quietly(lambda: app.cmd_run("all"))
        rec = dict(app.progress.get("id:10000002"))
        listed = dict(app.discovery.get("id:10000002"))
        app = self.discover(moved)
        self.assertEqual(app.progress.get("id:10000002"), rec)
        self.assertEqual(app.discovery.get("id:10000002")["date"], listed["date"])
        self.assertTrue(Path(rec["pdf_path"]).exists())
        self.assertEqual(Path(rec["pdf_path"]).name, rec["pdf_filename"])

    def test_a_resume_that_meets_a_dropped_bill_not_marked_fails_it_alone(self):
        self.discover(ROWS)
        app = self.app("--resume", page=BillPage(rows=DROPPED))
        self.quietly(app.cmd_resume)
        self.assertNotIn(site.print_url("10000001"), self.page.asked)
        self.assertEqual(app.progress.get(GONE)["state"], "Failed")
        self.assertEqual(app.progress.get("id:10000003")["state"], "Completed")
        report = json.loads(self.failures(app)[-1].read_text(encoding="utf-8"))
        self.assertEqual(report["reason"], site.NO_SINGLE_ROW)
        self.assertEqual(report["extra"]["refused"]["matches"], 0)

    # -- privacy ------------------------------------------------------------

    def test_nothing_of_a_bill_is_said_or_written_by_the_new_lines(self):
        """The marking, the skip and the putting back say a count and fixed
        words only. The diagnostics folder and the run summary hold no bill
        number or date, and nothing anywhere holds the account. The records
        and the index keep the bill's number and date by design, and the
        line each bill opens with gives its date as before."""
        self.setup_w()
        mark_start = len(self.seen.getvalue())
        app = self.discover(DROPPED)
        app = self.app("--all", "--yes", page=BillPage(rows=DROPPED))
        self.quietly(lambda: app.cmd_run("all"))
        app.write_run_summary()
        self.discover(ROWS)
        said = self.seen.getvalue()[mark_start:]
        new_lines = [line for line in said.splitlines()
                     if "no longer" in line.lower() or "listed again" in line.lower()]
        self.assertTrue(new_lines, said)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*")
                          if p.is_file() and p.suffix in (".json", ".txt", ".log"))
        written += app.paths.run_summary.read_text(encoding="utf-8")
        for word in ("10000001", "10000002", "10000003", "2026-07-31", "07/31/2026", "7/31"):
            self.assertNotIn(word, "\n".join(new_lines) + written, word)
        everything = "".join(p.read_text(errors="ignore") for p in app.paths.root.rglob("*")
                             if p.is_file() and p.suffix in (".json", ".csv", ".txt", ".log"))
        self.assertNotIn(FAKE_ACCOUNT, said + everything)


class Privacy(unittest.TestCase):
    def test_the_account_stays_out_of_logs_stdout_and_files(self):
        tmp = tempfile.mkdtemp()
        app = make_app(tmp, "--all")
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            with redirect_stdout(seen), \
                    mock.patch("paperpull_core.receipt_pdf.print_html_inert_to_pdf", side_effect=drawn):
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
        self.assertNotIn(FAKE_ACCOUNT, seen.getvalue() + written)


class NothingPressed(unittest.TestCase):
    def test_the_site_layer_never_clicks_fills_selects_or_presses(self):
        tree = ast.parse((HERE / "tualatin_site.py").read_text(encoding="utf-8"))
        called = {n.func.attr for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        for verb in ("click", "dblclick", "tap", "fill", "type", "press", "select_option", "check",
                     "uncheck", "set_input_files", "dispatch_event", "press_sequentially"):
            self.assertNotIn(verb, called, verb)


if __name__ == "__main__":
    unittest.main()
