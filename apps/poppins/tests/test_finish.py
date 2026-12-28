"""Poppins Payroll: what the review of #269 asked for. A session that ends
while documents are taken, a Complete row whose link cannot be read, two
employees, a repeated page, a payment history whose status changes, and the
launchers and words. Every name, amount and id here is invented."""
import re
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401  (binds the AppSpec)
import poppins_site as site
import poppins_docs

import importlib.util as _util

# The page builders of test_site.py, loaded by path under a name of this
# app's own, so no other app's test_site is ever taken for it.
_spec = _util.spec_from_file_location("poppins_test_site", Path(__file__).with_name("test_site.py"))
_pages = _util.module_from_spec(_spec)
_spec.loader.exec_module(_pages)
_payroll_page, _payroll_row, _tax_page = _pages._payroll_page, _pages._payroll_row, _pages._tax_page

B = "https://app.poppinspayroll.com"
PDF = b"%PDF-1.4\n" + b"0" * 3000


# --- a page whose session answers what a test says --------------------------

class Resp:
    def __init__(self, status=200, body=b"", headers=None, url=""):
        self.status = status
        self._body = body
        self.headers = headers or {}
        self.url = url

    @property
    def ok(self):
        return 200 <= self.status < 300

    def body(self):
        return self._body

    def dispose(self):
        pass


class Request:
    def __init__(self, answers):
        # address -> Resp, or a function of the address
        self.answers = answers
        self.asked = []

    def get(self, url, max_redirects=0, **kw):
        self.asked.append(url)
        a = self.answers(url) if callable(self.answers) else self.answers[url]
        a.url = a.url or url
        return a


class Context:
    def __init__(self, answers):
        self.request = Request(answers)


class Page:
    def __init__(self, answers):
        self.context = Context(answers)


STUB = B + "/v2/payroll/1000002/paystub"


# --- blocker 2, a session that ends while documents are taken ----------------

@pytest.mark.parametrize("answer", [
    Resp(302, headers={"location": "/login"}),
    Resp(302, headers={"location": B + "/login?next=/v2/payroll"}),
    Resp(302, headers={"location": "https://example.test/x.pdf"}),
    Resp(401),
    Resp(403),
    Resp(200, b"<html><form><input type='email'><input type='password'></form></html>",
         {"content-type": "text/html"}),
])
def test_a_signed_out_answer_to_a_document_is_a_session_that_ended(tmp_path, answer):
    page = Page({STUB: answer})
    with pytest.raises(site.SessionExpired):
        site.download_pdf(page, "/v2/payroll/1000002/paystub", tmp_path / "a.pdf")
    assert not (tmp_path / "a.pdf").exists()


def test_a_document_that_answers_a_pdf_is_saved(tmp_path):
    page = Page({STUB: Resp(200, PDF, {"content-type": "application/pdf"})})
    assert site.download_pdf(page, "/v2/payroll/1000002/paystub", tmp_path / "a.pdf")
    assert (tmp_path / "a.pdf").read_bytes() == PDF


def test_a_form_follows_its_redirect_to_the_stored_pdf(tmp_path):
    stored = B + "/accounts/storage/22222/ee1.w2.20251231.pdf"
    page = Page({B + "/v2/documents/500002": Resp(302, headers={"location": stored}),
                 stored: Resp(200, PDF)})
    assert site.download_pdf(page, "/v2/documents/500002", tmp_path / "w2.pdf")


def test_a_setup_form_stored_with_no_pdf_ending_is_saved(tmp_path):
    stored = B + "/accounts/storage/22222/er22222.ss4.20250909"
    page = Page({B + "/v2/documents/500001": Resp(302, headers={"location": stored}),
                 stored: Resp(200, PDF)})
    assert site.download_pdf(page, "/v2/documents/500001", tmp_path / "ss4.pdf")
    assert (tmp_path / "ss4.pdf").read_bytes() == PDF


def test_a_stored_file_with_no_pdf_ending_that_is_not_a_pdf_is_not_saved(tmp_path):
    stored = B + "/accounts/storage/22222/er22222.ss4.20250909"
    page = Page({B + "/v2/documents/500001": Resp(302, headers={"location": stored}),
                 stored: Resp(200, b"<html><p>Something went wrong</p></html>")})
    assert site.download_pdf(page, "/v2/documents/500001", tmp_path / "ss4.pdf") is False
    assert not (tmp_path / "ss4.pdf").exists()


@pytest.mark.parametrize("answer", [
    Resp(500),
    Resp(404),
    Resp(200, b"<html><p>Something went wrong</p></html>"),
])
def test_other_failures_stay_one_documents_failure(tmp_path, answer):
    page = Page({STUB: answer})
    assert site.download_pdf(page, "/v2/payroll/1000002/paystub", tmp_path / "a.pdf") is False


# A refused document is weighed against the payroll list (refused.list_again).

LIST = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                  "Complete", "/v2/payroll/1000002/paystub", "Download"))


def _stub_doc():
    return site.RawDoc(title="Pay Stub", date_text="2026-03-20",
                       href="/v2/payroll/1000002/paystub", kind=site.PAYSTUB,
                       document_id="paystub-1000002")


@pytest.mark.parametrize("answer", [
    Resp(403),
    # A redirect off the allowlist, which the core helper hands back unasked.
    Resp(302, headers={"location": "https://example.test/x.pdf"}),
])
def test_a_refused_document_with_a_list_that_reads_fails_alone(tmp_path, answer):
    page = Page({STUB: answer, B + "/v2/payroll": Resp(200, LIST.encode())})
    assert site.download_document(page, _stub_doc(), tmp_path / "a.pdf") is False
    assert page.context.request.asked == [STUB, B + "/v2/payroll"]


@pytest.mark.parametrize("answer", [Resp(302, headers={"location": "/login"}), Resp(401)])
def test_a_refused_document_with_the_list_refused_too_is_a_session_that_ended(tmp_path, answer):
    page = Page({STUB: Resp(403), B + "/v2/payroll": answer})
    with pytest.raises(site.SessionExpired):
        site.download_document(page, _stub_doc(), tmp_path / "a.pdf")


@pytest.mark.parametrize("answer", [Resp(500), Resp(200, b"<html><body></body></html>")])
def test_a_refused_document_with_a_list_that_says_neither_stops_unread(tmp_path, answer):
    page = Page({STUB: Resp(403), B + "/v2/payroll": answer})
    with pytest.raises(site.ListStopped):
        site.download_document(page, _stub_doc(), tmp_path / "a.pdf")


# --- should-fix 3, a Complete row whose link cannot be read ----------------

def test_a_complete_row_with_no_readable_stub_link_stops_the_list():
    page = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                      "Complete", "/v2/payroll/1000003/stub.pdf", "Download"))
    with pytest.raises(site.ListStopped):
        site.paystubs_of(site.read_html(page))


def test_an_unreadable_row_beside_a_stub_of_the_same_day_and_employee_stops_the_list():
    # An off-cycle payroll paid the same employee on the same pay day. Its
    # link cannot be read, and the other stub of that day is no reason to
    # pass it by.
    page = _payroll_page(
        _payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                     "/v2/payroll/1000002/paystub", "Download")
        + _payroll_row("Alex Sample", "Bonus", "Mar 20, 2026", "Complete",
                       "/v2/payroll/1000004/stub.pdf", "Download"))
    with pytest.raises(site.ListStopped):
        site.paystubs_of(site.read_html(page))


def test_a_row_with_no_employee_beside_a_stub_of_the_same_day_stops_the_list():
    page = _payroll_page(
        _payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                     "/v2/payroll/1000002/paystub", "Download")
        + _payroll_row(" ", "", "Mar 20, 2026", "Complete", "", "Download"))
    with pytest.raises(site.ListStopped):
        site.paystubs_of(site.read_html(page))


def test_the_same_payroll_drawn_twice_is_still_one_stub():
    docs = site.paystubs_of(site.read_html(_payroll_page(_payroll_row(
        "Alex Sample", "March 7-13, 2026", "Mar 20, 2026", "Complete",
        "/v2/payroll/1000002/paystub", "Download"))))
    assert {d.document_id for d in docs} == {"paystub-1000002"}


@pytest.mark.parametrize("href", [
    B + "/v2/payroll/1000002/paystub",
    "/v2/payroll/1000002/paystub?employee_id=44",
    "/v2/payroll/1000002/paystub/",
])
def test_a_stub_link_in_another_shape_of_the_same_address_is_read(href):
    page = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                      "Complete", href, "Download"))
    docs = site.paystubs_of(site.read_html(page))
    assert {d.document_id for d in docs} == {"paystub-1000002"}
    assert site.is_safe_url(site._absolute(docs[0].href))


def test_a_stub_link_to_another_site_is_never_read():
    page = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                      "Complete", "https://example.test/v2/payroll/1/paystub",
                                      "Download"))
    with pytest.raises(site.ListStopped):
        site.paystubs_of(site.read_html(page))


def test_the_open_payroll_still_passes_by():
    page = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                      "Open", "/v2/payroll/1000003", "Edit payroll"))
    assert site.paystubs_of(site.read_html(page)) == []


# --- should-fix 4, two employees --------------------------------------------

def test_two_employees_each_keep_their_own_stub():
    page = _payroll_page(
        _payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                     "/v2/payroll/1000011/paystub", "Download")
        + _payroll_row("Sam Example", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                       "/v2/payroll/1000012/paystub", "Download"))
    docs = site.paystubs_of(site.read_html(page))
    by_id = {d.document_id: d.account for d in docs}
    assert by_id == {"paystub-1000011": "Alex Sample", "paystub-1000012": "Sam Example"}


def test_one_payroll_listed_for_two_employees_stops_the_list():
    # Not seen on Poppins. One link for two people's stubs could hand over
    # one PDF under both names, so the list stops rather than guess.
    page = _payroll_page(
        _payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                     "/v2/payroll/1000011/paystub", "Download")
        + _payroll_row("Sam Example", "March 7-13, 2026", "Mar 20, 2026", "Complete",
                       "/v2/payroll/1000011/paystub", "Download")
        + _payroll_row("Alex Sample", "March 1-6, 2026", "Mar 13, 2026", "Complete",
                       "/v2/payroll/1000010/paystub", "Download"))
    with pytest.raises(site.ListStopped) as stop:
        site.paystubs_of(site.read_html(page))
    # Neither stub of the shared payroll is kept as anyone's.
    assert all(d.document_id != "paystub-1000011" for d in stop.value.docs)


def test_one_payroll_on_two_pages_for_two_employees_stops_the_list():
    one = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                     "Complete", "/v2/payroll/1000011/paystub", "Download"))
    two = _payroll_page(_payroll_row("Sam Example", "March 7-13, 2026", "Mar 20, 2026",
                                     "Complete", "/v2/payroll/1000011/paystub", "Download"))
    answers = {B + "/v2/payroll": one, B + "/v2/payroll?year=2026": one,
               B + "/v2/payroll?year=2025": two}
    empty = "<html><body><table></table></body></html>"
    page = Page(lambda url: Resp(200, answers.get(url, empty).encode()))
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(page)
    assert all(d.document_id != "paystub-1000011" for d in stop.value.docs)


def test_two_employees_stubs_on_one_day_get_two_files(tmp_path):
    a = poppins_docs.Document(title="Pay Stub March 7-13, 2026", category="Statement",
                              summary="Pay Stub", date="2026-03-20",
                              document_id="paystub-1000011", account="Alex Sample")
    b = poppins_docs.Document(title="Pay Stub March 7-13, 2026", category="Statement",
                              summary="Pay Stub", date="2026-03-20",
                              document_id="paystub-1000012", account="Sam Example")
    assert a.key != b.key
    name = storage.build_pdf_filename(a.date, a.summary, "", record=a)
    first = storage.unique_path(tmp_path, name, 240, distinguisher=a.document_id[-6:])
    first.write_bytes(PDF)
    second = storage.unique_path(tmp_path, name, 240, distinguisher=b.document_id[-6:])
    assert second != first
    assert "Alex" not in second.name and "Sam" not in second.name


# --- nit, a repeated next page ----------------------------------------------

def test_a_next_page_that_repeats_stops_at_once():
    first = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                       "Complete", "/v2/payroll/1000002/paystub", "Download"))
    looping = _payroll_page(_payroll_row("Alex Sample", "March 7-13, 2026", "Mar 20, 2026",
                                         "Complete", "/v2/payroll/1000002/paystub", "Download"),
                            next_href="?year=2026&amp;page=2")
    page = Page(lambda url: Resp(200, (first if url == B + "/v2/payroll" else looping).encode()))
    with pytest.raises(site.ListStopped) as stop:
        site.collect_paystubs(page)
    asked = page.context.request.asked
    assert len(asked) <= 4, asked
    assert stop.value.docs


# --- nit, a payment history whose status changes -------------------------

def test_a_payment_whose_status_changes_makes_a_new_history():
    rows = [("Q2 2026", "Federal tax", "June 17, 2026", "$100.00")]
    done = site.payments_of(site.read_html(_tax_page(rows)))
    pending = [site.Payment(p.period, p.type, p.day, p.amount, "Pending") for p in done]
    assert site.payments_doc("federal", done).document_id != \
        site.payments_doc("federal", pending).document_id
    # The same rows read twice are the same document.
    again = site.payments_of(site.read_html(_tax_page(rows)))
    assert site.payments_doc("federal", done).document_id == \
        site.payments_doc("federal", again).document_id


def test_a_history_listed_pending_and_now_withdrawn_is_superseded(tmp_path):
    rows = [("Q2 2026", "Federal tax", "June 17, 2026", "$100.00")]
    done = site.payments_of(site.read_html(_tax_page(rows)))
    pending = [site.Payment(p.period, p.type, p.day, p.amount, "Pending") for p in done]
    listed = site.payments_doc("federal", pending).document_id
    page = Page({B + "/v2/taxes/federal": Resp(200, _tax_page(rows).encode())})
    with pytest.raises(site.Superseded):
        site.download_payments(page, listed, tmp_path / "h.pdf")


# --- blocker 1, the tab ------------------------------------------------------

def test_the_app_hands_its_tabs_to_tabs_pick():
    src = (APP / "poppins_docs.py").read_text(encoding="utf-8")
    assert "tabs.pick(" in src
    assert "dom[0]" not in src


# --- CDP port ----------------------------------------------------------------

def test_the_app_signs_in_on_port_9331():
    for name in ("config.example.json", "login.bat", "poppins_docs.py", "README.md"):
        text = (APP / name).read_text(encoding="utf-8")
        assert "9327" not in text, name
    assert "127.0.0.1:9331" in (APP / "config.example.json").read_text(encoding="utf-8")
    assert '"9331"' in (APP / "poppins_docs.py").read_text(encoding="utf-8")


# --- nits, the launchers and words ----------------------------------------

def test_login_command_says_to_leave_the_window_open():
    assert "LEAVE THAT BROWSER WINDOW OPEN" in (APP / "login.command").read_text(encoding="utf-8")


def test_the_pilot_is_said_as_three():
    src = (APP / "poppins_docs.py").read_text(encoding="utf-8")
    assert "5 newest" not in src
    assert '"pilot_count", 3' in src


def test_an_empty_account_is_said_to_read_as_a_list_that_did_not_load():
    said = " ".join(poppins_docs.LIST_DID_NOT_LOAD)
    assert "never run a payroll" in said


def test_the_app_readme_keeps_the_writing_rules():
    text = (APP / "README.md").read_text(encoding="utf-8")
    prose = re.sub(r"```.*?```", "", text, flags=re.S)
    assert ";" not in prose
    assert "—" not in prose
    assert not re.search(r"[A-Za-z]:\**(\s|$)", prose, re.M), \
        re.findall(r".{0,20}[A-Za-z]:\**(?:\s|$)", prose, re.M)


def test_the_app_readme_says_the_payment_history_may_hold_one_year():
    text = (APP / "README.md").read_text(encoding="utf-8")
    assert "earlier years" in text
