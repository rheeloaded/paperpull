"""How Scalable Capital's GetMailbox answer is read, without a browser (#170).

The shapes are the recording's, every value invented.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import scalable_site as site
from standin_mailbox import PORTFOLIO, doc


def answer(docs, **account):
    acct = {"id": "ACCT-1234", "wealthPortfolios": [{"id": PORTFOLIO}], "savingsAccounts": []}
    acct.update(account)
    return {"data": {"documentMailbox": {"documents": docs, "__typename": "DocumentMailbox"},
                     "account": acct}}


@pytest.mark.parametrize("value, day", [
    ("2031-03-04", "2031-03-04"),
    ("2031-03-04Z", "2031-03-04"), ("2031-03-04+02:00", "2031-03-04"),
    ("2031-03-04T10:00:00", "2031-03-04"),
    ("2031-03-04T10:00:00.123Z", "2031-03-04"),
    ("2031-03-03T23:30:00Z", "2031-03-04"),       # winter, one hour ahead
    ("2031-07-03T22:30:00Z", "2031-07-04"),       # summer, two hours ahead
    ("2031-07-03T21:30:00Z", "2031-07-03"),
    ("2031-07-04T00:30:00+02:00", "2031-07-04"),
    ("04.03.2031", ""), ("2031-02-30", ""), ("", ""), (None, ""), (20310304, ""),
])
def test_a_date_is_read_as_the_day_it_was_in_germany(value, day):
    assert site.parse_date(value) == day


@pytest.mark.parametrize("value, state", [
    (True, site.READ), (False, site.UNREAD), ("true", site.UNSAID), (1, site.UNSAID),
    (None, site.UNSAID),
])
def test_only_a_json_boolean_says_read_or_unread(value, state):
    assert site.read_state({"read": value}) == state
    assert site.read_state({}) == site.UNSAID


def test_the_mailbox_is_found_in_a_batch_or_alone():
    batch = [{"operationName": "personIdentity"}, {"operationName": "GetMailbox"}]
    assert site.mailbox_items(batch) == [1]
    assert site.mailbox_items({"operationName": "GetMailbox"}) == [0]
    assert site.mailbox_items([{"operationName": "markDocumentsRead"}]) == []


def test_a_mailbox_answer_is_read_with_its_rows_and_counts():
    box = site.read_mailbox(answer([doc("A", "2031-03-04"), doc("B", read=False),
                                    doc("C", portfolio="PF-9"), doc("D", portfolio="")]))
    assert box.account == "Account 1234"
    assert box.counts["documents"] == 4 and box.counts["read"] == 3
    assert box.counts["unread"] == 1 and box.counts["other_portfolio"] == 1
    assert box.row("A")["title"] == "Wertpapierabrechnung Kauf"
    assert box.row("D")["other_portfolio"] is False


@pytest.mark.parametrize("docs", [[doc("A"), doc("A")], [doc("A"), {"date": "2031-01-01"}],
                                  [doc("A"), "not an object"]])
def test_a_row_with_no_id_of_its_own_stops_the_listing(docs):
    with pytest.raises(site.ListStopped):
        site.read_mailbox(answer(docs))


def test_a_savings_account_counts_as_the_accounts_own():
    box = site.read_mailbox(answer([doc("A", portfolio="SV-1")], savingsAccounts=[{"id": "SV-1"}]))
    assert box.counts["other_portfolio"] == 0


@pytest.mark.parametrize("docs", [
    [doc("C", portfolio="PF-9")],
    [doc("C", portfolio="PF-9"), doc("E", portfolio="PF-8"), doc("D", portfolio="")],
])
def test_a_mailbox_where_no_portfolio_is_the_accounts_own_stops(docs):
    with pytest.raises(site.ListStopped) as stop:
        site.read_mailbox(answer(docs))
    assert "naming a portfolio names one of the account's own" in str(stop.value)


@pytest.mark.parametrize("docs", [
    [doc("D", portfolio="")],
    [doc("A"), doc("C", portfolio="PF-9")],
    [],
])
def test_a_mailbox_with_one_of_its_own_portfolios_or_none_named_reads(docs):
    site.read_mailbox(answer(docs))


class _Tab:
    url = "https://de.scalable.capital/standin/mailbox"


@pytest.mark.parametrize("path, ok", [
    ("/standin/download/A", True),
    ("download/A", True),
    ("https://de.scalable.capital/x/A.pdf", True),
    ("https://secure.scalable.capital/x/A.pdf", False),
    ("https://de.scalable.capital.evil.example/x", False),
    ("http://de.scalable.capital/x", False),
    ("//evil.example/x", False),
    ("javascript:alert(1)", False),
    ("", False),
])
def test_a_file_is_asked_only_on_the_mailboxs_own_host(path, ok):
    assert bool(site.file_address(_Tab(), path)) is ok


def test_the_day_is_checked_day_first():
    assert "04.03.2031" in site.date_forms("2031-03-04")
    assert "03.04.2031" not in site.date_forms("2031-03-04")
    assert "4. märz 2031" in site.date_forms("2031-03-04")


def test_two_accounts_whose_ids_end_alike_are_told_apart():
    """The tag shown for an account keeps the last four of its id, so two
    accounts can share it. Which account a document is of is held by the
    whole id, as a hash kept in this install's own records."""
    one = site.read_mailbox(answer([doc("A", "2031-03-04")], id="ACCT-ONE-1234"))
    two = site.read_mailbox(answer([doc("A", "2031-03-04")], id="ACCT-TWO-1234"))
    assert one.account == two.account
    assert one.account_ref and one.account_ref != two.account_ref
    assert "ACCT-ONE-1234" not in one.account_ref
    site._heard["box"] = two
    try:
        got = site.document_bytes(None, document_id="A", date="2031-03-04",
                                  account=one.account, account_ref=one.account_ref)
    finally:
        site._heard.pop("box", None)
    assert got.outcome == site.OTHER_ACCOUNT


# -- the days a document may print (#170, MelleD's 0.74.0 test) -----------------

@pytest.mark.parametrize("value, days", [
    # A day alone is that day and no other.
    ("2031-03-04", ["2031-03-04"]),
    ("2031-03-04Z", ["2031-03-04"]),
    # A time is the day it was in Germany first, then the day the same
    # moment was in UTC, when that is another.
    ("2031-03-03T23:30:00Z", ["2031-03-04", "2031-03-03"]),
    ("2031-07-03T22:30:00.000Z", ["2031-07-04", "2031-07-03"]),
    ("2031-03-04T00:30:00+01:00", ["2031-03-04", "2031-03-03"]),
    ("2031-03-04T10:00:00Z", ["2031-03-04"]),
    # A time with no zone is the day it says, then the day it would be in
    # Germany were it UTC.
    ("2031-03-03T23:30:00", ["2031-03-03", "2031-03-04"]),
    ("2031-03-04T10:00:00", ["2031-03-04"]),
    ("04.03.2031", []), (None, []),
])
def test_a_rows_date_can_be_printed_as_the_day_its_moment_was_in_germany_or_utc(value, days):
    assert site.row_days(value) == days
    assert (site.row_days(value) or [""])[0] == site.parse_date(value)


def _pdf(*lines):
    from paperpull_core.testkit import text_pdf
    return text_pdf(["Scalable Capital Musterbank", "Seite 1 von 1", *lines])


@pytest.mark.parametrize("line", [
    "Datum 03.03.2031", "M\u00fcnchen, 03.03.2031", "M\u00fcnchen,03.03.2031",
    "Berlin,3. M\u00e4rz 2031", "3. M\u00e4r. 2031", "03. Mrz. 2031", "3. Maerz 2031",
    "3 March 2031", "03 Mar 2031", "March 3, 2031", "Mar 03, 2031", "2031-03-03",
])
def test_a_pdf_printing_its_day_in_any_form_a_letter_uses_shows_it(line):
    assert site.check_day(_pdf(line), "2031-03-03") == site.SHOWS_ITS_DAY


@pytest.mark.parametrize("line", [
    "Datum 13.03.2031", "Betrag 1,03.03.2031", "M\u00fcnchen,03.03.20312",
    "03.04.2031", "3 March 2032", "March 13, 2031", "Datum 02.03.2031",
])
def test_a_pdf_printing_another_day_does_not_show_it(line):
    assert site.check_day(_pdf(line), "2031-03-03") == site.NOT_ITS_DAY


def test_a_pdf_may_print_any_day_its_rows_moment_is_and_no_other():
    pdf = _pdf("Datum 03.03.2031")
    assert site.check_day(pdf, "2031-03-04") == site.NOT_ITS_DAY
    assert site.check_day(pdf, "2031-03-04", also=["2031-03-03"]) == site.SHOWS_ITS_DAY
    assert site.check_day(pdf, "2031-03-05", also=["2031-03-04"]) == site.NOT_ITS_DAY
