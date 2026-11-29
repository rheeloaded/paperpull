"""A signed-in page that carries a notice is not a challenge (#266).

A tester signed in on My Account, with the usual tabs, and Discover
stopped at once with the passcode message. A notice on a signed-in page,
"Some services are temporarily unavailable tonight." say, was read as
throttling by detect_security_challenge, which read the first 3,000
characters of any page. A page that is on the signed-in address and draws
the signed-in tabs is now never a challenge for its words, and a real
challenge page (no tabs) still is. The failure file of a list that stops
now says which check stopped it, in this app's own words.

Invented values only, on the same made-up pages as test_treasurydirect_site."""
import ast
import io
import json
import re
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from test_treasurydirect_site import (  # noqa: E402
    FAKE_ACCOUNT, FAKE_CONFIRM, FAKE_NAME, FAKE_PROCESS, GATEWAY, HOST, MINE, OTP, PAGES,
    UNAVAILABLE, Page, Pressing, frame, h1_pdf, href, make_app, managedirect)
import treasurydirect_site as site  # noqa: E402
from paperpull_core import failure, receipt_pdf  # noqa: E402

NOTICE = "Some services are temporarily unavailable tonight."
MARKERS = site.SECURITY_CHALLENGE_MARKERS + site.RATE_LIMIT_MARKERS
WELCOME = GATEWAY + f"?uiFrom=x&primary=true&processID={FAKE_PROCESS}&UIHandler=misc.DisplayWelcome"


def with_notice(html, notice=NOTICE):
    """The page with a notice drawn just above its heading."""
    return html.replace("<h1>", f"<p class='notice'>{notice}</p><h1>", 1)


def noticed_pages(notice=NOTICE):
    return {h: (lambda f=f: with_notice(f(), notice)) for h, f in PAGES.items()}


def notice_tab(notice=NOTICE, at="misc.DisplayWelcome"):
    return Page(at=at, pages=noticed_pages(notice))


def bare(body):
    """A page with no top tabs, on the gateway address."""
    return f"<html><body><h1>TreasuryDirect</h1><p>{body}</p></body></html>"


def failure_files(app):
    return [json.loads(p.read_text(encoding="utf-8")) for p in app.paths.diagnostics.rglob("failure-*.json")]


class TheBugItself(Pressing):
    def test_a_notice_on_the_welcome_page_is_no_challenge(self):
        self.assertIsNone(site.detect_security_challenge(notice_tab()))

    def test_no_notice_word_on_a_signed_in_page_is_a_challenge(self):
        self.assertTrue(site.NOTICE_MARKERS <= set(MARKERS), "each notice word is a marker")
        for m in sorted(site.NOTICE_MARKERS):
            with self.subTest(marker=m):
                self.assertIsNone(site.detect_security_challenge(notice_tab("Please note, %s." % m)))

    def test_identity_and_maintenance_banners_on_a_signed_in_page(self):
        for notice in ("Please verify your identity before your next purchase.",
                       "Scheduled maintenance. Some services are temporarily unavailable, try again later."):
            with self.subTest(notice=notice):
                self.assertIsNone(site.detect_security_challenge(notice_tab(notice)))

    def test_the_notice_on_every_tab_page(self):
        for h in ("ch.DisplayCurrentHoldings", "hist.DisplayHistory", "md.DisplayManageDirect"):
            with self.subTest(page=h):
                self.assertIsNone(site.detect_security_challenge(notice_tab(at=h)))

    def test_discover_on_the_notice_page_lists_the_snapshots(self):
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = notice_tab()
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out:
            app.cmd_discover()
        self.assertEqual(len(app.discovery.data), 3)
        self.assertNotIn("passcode", out.getvalue())

    def test_login_says_success_and_diagnose_sees_no_challenge(self):
        app = make_app(tempfile.mkdtemp(), "--login")
        tab = notice_tab()
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out:
            app.cmd_login()
        self.assertIn("Success", out.getvalue())
        self.assertNotIn("!!", out.getvalue())
        app = make_app(tempfile.mkdtemp(), "--diagnose")
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()):
            app.cmd_diagnose()
        info = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
        self.assertIn("challenge", info)
        self.assertIsNone(info["challenge"])

    def test_a_notice_far_down_the_page_is_no_challenge(self):
        rows = "".join("<tr><td>Series I Savings Bond row</td><td>$1.00</td></tr>" for _ in range(60))
        html = PAGES["misc.DisplayWelcome"]().replace("</h1>", f"</h1><table>{rows}</table><p>{NOTICE}</p>", 1)
        text = site._text_of(site.read_page(html))
        self.assertTrue(2000 < text.index("temporarily unavailable") < 3000, "the notice is inside what is read")
        self.assertIsNone(site.detect_security_challenge(Page(html=html, url=WELCOME)))


class AChallengeIsStillCaught(Pressing):
    def _discover_stops(self, html, url=WELCOME):
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = Page(html=html, url=url)
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            app.cmd_discover()
        self.assertEqual(tab.pressed, [])
        self.assertEqual(app.discovery.data, {})
        return out.getvalue()

    def test_a_page_with_no_tabs_asking_to_verify_is_a_challenge(self):
        html = bare("Please verify your identity to continue")
        self.assertIn("Security challenge", site.detect_security_challenge(Page(html=html, url=WELCOME)))
        self.assertIn("passcode", self._discover_stops(html))

    def test_a_page_with_no_tabs_saying_too_many_requests_is_rate_limiting(self):
        html = bare("Too many requests, try again later")
        self.assertIn("rate limiting", site.detect_security_challenge(Page(html=html, url=WELCOME)))
        self.assertIn("passcode", self._discover_stops(html))

    def test_the_tabs_off_the_gateway_path_are_no_exemption(self):
        url = f"https://{HOST}/indiv/help/"
        html = with_notice(PAGES["misc.DisplayWelcome"](), "Please verify your identity")
        self.assertIsNotNone(site.detect_security_challenge(Page(html=html, url=url)))
        out = self._discover_stops(html, url)
        self.assertTrue("passcode" in out or "not on a page of your account" in out, out)

    def test_the_tabs_and_a_password_field_are_signed_out(self):
        for notice in ("", "Please verify your identity"):
            html = with_notice(PAGES["misc.DisplayWelcome"](), notice).replace(
                "</body>", '<input type="password" name="pw"></body>')
            self.assertIn("signed out", self._discover_stops(html))
            if notice:
                self.assertIsNotNone(site.detect_security_challenge(Page(html=html, url=WELCOME)))

    def test_a_tab_bar_missing_one_tab_is_no_exemption(self):
        html = with_notice(PAGES["misc.DisplayWelcome"](), "Please verify your identity").replace(
            f'<li><a href="{href("hist.DisplayHistory")}">History</a></li>', "")
        self.assertFalse(site._has_tabs(site.read_page(html)))
        self.assertIsNotNone(site.detect_security_challenge(Page(html=html, url=WELCOME)))
        self._discover_stops(html)

    def test_tabs_with_the_wrong_handlers_are_no_exemption(self):
        html = with_notice(PAGES["misc.DisplayWelcome"](), "Please verify your identity").replace(
            f'<a href="{href("misc.DisplayWelcome")}">My Account</a>',
            f'<a href="{href("misc.DisplayExit")}">My Account</a>')
        self.assertIsNotNone(site.detect_security_challenge(Page(html=html, url=WELCOME)))
        self._discover_stops(html)

    def test_a_plain_marker_is_counted_on_a_signed_in_page(self):
        plain = [m for m in MARKERS if m not in site.NOTICE_MARKERS]
        self.assertEqual(set(plain), {"captcha", "are you a robot", "too many requests",
                                      "http error 429", "unusual traffic"})
        for m in plain:
            with self.subTest(marker=m):
                self.assertIsNotNone(site.detect_security_challenge(notice_tab("Please note, %s." % m)))

    def test_a_throttle_drawn_inside_the_tabs_stops_the_run(self):
        # The review's case. Every page keeps its tab bar and says it is
        # throttled, and the run stops as before, with nothing pressed.
        throttle = "Too many requests. Please try again later."
        self.assertIn("rate limiting", site.detect_security_challenge(notice_tab(throttle)))
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = notice_tab(throttle)
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            app.cmd_discover()
        self.assertIn("passcode", out.getvalue())
        self.assertNotIn("Discovery complete", out.getvalue())
        self.assertEqual(tab.pressed, [])
        self.assertEqual(app.discovery.data, {})

    def test_the_passcode_answers_are_unchanged(self):
        self.assertTrue(site.html_asks_for_code(OTP))
        welcome = frame("Welcome", '<input type="text" name="iesinglesubmithack"><p>The Traditional login method '
                                   'and security questions will be retired. Enter the code</p>')
        self.assertFalse(site.html_asks_for_code(welcome))
        self.assertIn("passcode", site.detect_security_challenge(Page(html=OTP, url=WELCOME)))

    def test_a_marker_in_a_script_is_not_read_and_bad_html_never_raises(self):
        html = "<html><body><h1>x</h1><script>var s='verify your identity'</script>" \
               "<style>.captcha{}</style></body></html>"
        self.assertIsNone(site.detect_security_challenge(Page(html=html, url=WELCOME)))
        for broken in ("<html><body><p>unclosed <div><a href='x'", "", None):
            self.assertIsNone(site.detect_security_challenge(Page(html=broken, url=WELCOME)))


class InterruptedOrRetried(Pressing):
    def test_discover_then_resume_on_the_notice_tab(self):
        tmp = tempfile.mkdtemp()
        tab = notice_tab()
        app = make_app(tmp, "--discover")
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()):
            app.cmd_discover()
        app = make_app(tmp, "--resume")
        app.page = lambda: tab
        app._on_its_site = lambda: tab
        app._delay = lambda *a, **k: None
        original = receipt_pdf.print_html_inert_to_pdf
        receipt_pdf.print_html_inert_to_pdf = h1_pdf
        try:
            with redirect_stdout(io.StringIO()) as out:
                app.cmd_resume()
        finally:
            receipt_pdf.print_html_inert_to_pdf = original
        self.assertNotIn("passcode", out.getvalue())
        states = [r.get("state") for r in app.progress.data.values()]
        self.assertEqual(states.count("Completed"), 3, out.getvalue())

    def test_a_read_that_fails_is_never_signed_in(self):
        class Flaky(Page):
            calls = 0

            def content(self):
                Flaky.calls += 1
                if Flaky.calls == 1:
                    raise RuntimeError("not yet")
                return super().content()
        tab = Flaky(pages=noticed_pages())
        self.assertFalse(site.goto_documents(tab), "the failed read")
        self.assertTrue(site.goto_documents(tab), "the read after it")

        class Unreadable(Page):
            def content(self):
                raise RuntimeError("never")
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = Unreadable(pages=noticed_pages())
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            app.cmd_discover()
        self.assertIn("not on a page of your account", out.getvalue())
        self.assertEqual(app.discovery.data, {})

    def test_a_session_that_ends_before_managedirect_stops_as_signed_out(self):
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = Page(pages=dict(noticed_pages(), **{"md.DisplayManageDirect": UNAVAILABLE}))
        app.page = lambda: tab
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            app.cmd_discover()
        self.assertIn("signed out", out.getvalue())
        self.assertEqual(tab.pressed, ["the ManageDirect tab"])
        # The listing is noted as one that stopped, so nothing calls it whole.
        note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
        self.assertIs(note.get("complete"), False)


def _literals():
    """Every message this app's source raises ListStopped with, a count
    filled in where the message takes one."""
    tree = ast.parse((HERE.parent / "treasurydirect_site.py").read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ListStopped" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.append(arg.value)
            elif isinstance(arg, ast.BinOp) and isinstance(arg.left, ast.Constant):
                found.append(arg.left.value % 2)
    return found


class TheFailureFileReason(Pressing):
    def _stopped_file(self, stop=None, pages=None):
        app = make_app(tempfile.mkdtemp(), "--discover")
        tab = Page(pages=pages or {"md.DisplayManageDirect": lambda: managedirect("<li>odd</li>")})
        app.page = lambda: tab
        app._work_page = tab
        original = site.collect_download_docs
        if stop is not None:
            def raise_it(page, today=None):
                raise site.ListStopped(stop, [site._snapshot(site.HOLDINGS, "2026-10-13", MINE)])
            site.collect_download_docs = raise_it
        try:
            with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as code:
                app.cmd_discover()
        finally:
            site.collect_download_docs = original
        files = failure_files(app)
        self.assertEqual(len(files), 1)
        written = "".join(p.read_text(errors="ignore") for p in app.paths.diagnostics.rglob("*.json"))
        return files[0], out.getvalue(), code.exception.code, written

    def test_the_file_names_the_check_that_stopped_the_list(self):
        report, _, _, _ = self._stopped_file()
        self.assertEqual(report["reason"], "the list stopped partway")
        self.assertNotEqual(report["reason"], "unnamed step")
        self.assertEqual(report["extra"]["list_stop"]["check"], "a manage my taxes item does not read as a tax year")
        self.assertEqual(report["extra"]["list_stop"]["listed_before_it_stopped"], 3)

    def test_every_stop_this_app_raises_comes_through_by_its_own_words(self):
        literals = _literals()
        self.assertGreaterEqual(len(literals), 14)
        self.assertEqual({re.sub(r"[0-9]+", "%d", m) for m in literals}, set(site.STOP_CHECKS),
                         "every stop the source raises has its words, and no words are left over")
        seen = set()
        for message in literals:
            with self.subTest(message=message):
                report, _, _, written = self._stopped_file(message)
                check = report["extra"]["list_stop"]["check"]
                self.assertEqual(failure._step(check), check)
                self.assertNotEqual(check, site.UNNAMED_STOP)
                self.assertEqual(check, site.ListStopped(message).check)
                self.assertNotRegex(check, r"[0-9A-Z,]")
                self.assertNotRegex(written, r'"check": "[^"]*a{3}', "no word of it is shaped")
                seen.add(check)
        self.assertEqual(len(seen), len(set(literals)), "each stop has words of its own")

    def test_no_account_detail_or_page_text_reaches_the_file(self):
        pages = dict(noticed_pages(), **{"md.DisplayManageDirect": lambda: with_notice(managedirect("<li>odd</li>"))})
        _, _, _, written = self._stopped_file(pages=pages)
        for word in (FAKE_PROCESS, FAKE_NAME, FAKE_ACCOUNT, FAKE_CONFIRM, NOTICE, "temporarily", "tonight"):
            self.assertNotIn(word, written, word)

    def test_a_stop_the_app_did_not_write_is_the_generic_check(self):
        report, _, _, written = self._stopped_file("%s's list ended" % FAKE_NAME)
        self.assertEqual(report["extra"]["list_stop"]["check"], site.UNNAMED_STOP)
        self.assertNotIn(FAKE_NAME, written)
        self.assertNotIn("ended", written)

    def test_a_list_that_changes_while_saving_names_its_check(self):
        app = make_app(tempfile.mkdtemp(), "--all")
        tab = Page()
        app._work_page = tab
        stop = site.ListStopped("the page names more than one account",
                                [site._snapshot(site.HOLDINGS, "2026-10-13")])
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            app.list_changed(stop)
        files = failure_files(app)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["reason"], "the list changed or stopped")
        self.assertEqual(files[0]["extra"]["list_stop"],
                         {"check": "the page names more than one account", "listed_before_it_stopped": 1})
        app = make_app(tempfile.mkdtemp(), "--all")
        app._work_page = tab
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            app.list_changed(RuntimeError("%s's page" % FAKE_NAME))
        self.assertEqual(failure_files(app)[0]["extra"]["list_stop"]["check"], site.UNNAMED_STOP)

    def test_the_console_line_is_unchanged(self):
        _, out, code, _ = self._stopped_file()
        self.assertIn("The TreasuryDirect list stopped partway", out)
        self.assertIn("The 3 document(s) listed before it stopped are kept", out)
        self.assertEqual(code, 1)


class Identity(Pressing):
    def test_each_snapshot_on_the_notice_page_is_of_this_account(self):
        docs = site.collect_download_docs(notice_tab(), today="2026-10-13")
        self.assertEqual({d.account for d in docs}, {MINE})


class ProviderName(Pressing):
    def test_the_provider_is_written_whole(self):
        welcome = PAGES["misc.DisplayWelcome"]().replace("<h1>", "<p>Welcome to TreasuryDirect®</p><h1>", 1)
        pages = dict(noticed_pages(), **{"misc.DisplayWelcome": lambda: welcome,
                                         "md.DisplayManageDirect": lambda: managedirect("<li>odd</li>")})
        for html in [welcome] + [p() for p in pages.values() if callable(p)]:
            site.guard_private(html, WELCOME)
        report, _, _, _ = TheFailureFileReason._stopped_file(self, pages=pages)
        self.assertEqual(report["provider"], "TreasuryDirect")
        app = make_app(tempfile.mkdtemp(), "--diagnose")
        tab = Page(pages=pages)
        app.page = lambda: tab
        app._work_page = tab
        with redirect_stdout(io.StringIO()):
            app.cmd_diagnose()
            # What --diagnose runs after it (main), the survey a tester sends.
            app.write_survey()
        detailed = (app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8")
        self.assertIn("TreasuryDirect", detailed)
        self.assertNotIn("aaaaaaaaDirect", detailed)
        surveys = [json.loads(p.read_text(encoding="utf-8")) for p in app.paths.diagnostics.rglob("survey-*.json")]
        self.assertEqual(len(surveys), 1, "the survey was written")
        self.assertEqual(surveys[0]["provider"], "TreasuryDirect")


TheFailureFileReason._stopped_file.__test__ = False


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
