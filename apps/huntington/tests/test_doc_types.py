"""Huntington Bank's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import huntington_docs as app_mod
import huntington_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "Huntington Bank"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ['Statements', 'Escrow Analyses', 'Tax Documents', 'Correspondence', 'Other Documents']
    assert storage.SPEC.routes == {
        "Statement": "statements", "Escrow Analysis": "escrow_analyses",
        "Tax Document": "tax_documents", "Correspondence": "correspondence"}
    assert storage.SPEC.default_route == "other_documents"
    assert "Account" in storage.DOCUMENT_INDEX_COLUMNS


def test_an_install_starts_with_every_kind_the_site_names():
    every = ["Statement", "Escrow Analysis", "Tax Document", "Correspondence"]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9350"


@pytest.mark.parametrize("title,summary", [
    ("2031 1098 YEAR-END STATEMENT", "1098 Tax Form"),
    ("2031 1099-INT", "1099-INT Tax Form"),
    ("2031 FORM 5498", "5498 Tax Form"),
])
def test_a_tax_form_is_named_by_its_number(title, summary):
    got = doc_types.classify_document(title, doc_types.load_rules())
    assert (got[0], got[1]) == ("Tax Document", summary)


@pytest.mark.parametrize("kind,title,start,end,said", [
    ("statement", "05/14/2031 - 06/13/2031", "2031-05-14", "2031-06-13",
     ("Statement", "2031-06-13", "05/14/2031 - 06/13/2031")),
    # The title's own closing day when the site gives no dates.
    ("statement", "05/14/2031 - 06/13/2031", "", "",
     ("Statement", "2031-06-13", "05/14/2031 - 06/13/2031")),
    ("statement", "02/11/2031 Escrow Analysis", "2031-02-11", "2031-02-11",
     ("Escrow Analysis", "2031-02-11", "")),
    ("taxDocument", "2031 1098 YEAR-END STATEMENT", "2031-01-01", "2031-12-31",
     ("Tax Document", "2031-12-31", "2031")),
    ("taxDocument", "2031 1098 YEAR-END STATEMENT", "", "", ("Tax Document", "2031-12-31", "2031")),
    ("correspondence", "03/04/2031 Correspondence", "2031-03-04", "2031-03-07",
     ("Correspondence", "2031-03-04", "")),
    ("somethingNew", "A thing", "2031-03-04", "2031-03-04", ("Other Document", "2031-03-04", "")),
    # A day no calendar has is no date.
    ("statement", "13/45/2031 Notice", "2031-02-31", "", ("Statement", "", "")),
])
def test_a_record_is_filed_by_the_kind_and_the_dates_the_site_gives(kind, title, start, end, said):
    got = site.classify_record({"recordType": kind, "title": title, "startDate": start, "endDate": end})
    assert got == (*said, title)


@pytest.mark.parametrize("name", [
    "Password", "Profile", "Settings", "Preferences", "Address", "Email",
    "Phone", "Contact information", "Chat with us", "Edit", "Update", "Delete",
    "Remove", "Cancel", "Submit", "Confirm", "Accept", "Agree", "Mark as read",
    "Archive", "Sign off", "Sign out", "Log out", "Logout", "Lock account",
    "Change PIN", "Report fraud", "Dispute a charge", "Alerts", "Notifications",
    "Enroll", "Register", "Nickname", "Make a payment", "Pay now", "Payments",
    "Autopay", "Transfer funds", "Send money", "Request a copy", "Upload document",
    "Sign document", "Go paperless", "Delivery preferences", "Apply now",
    "Schedule a payment", "Request a payoff", "Refinance", "Get a quote",
    "Loan modification", "Forbearance", "Loss mitigation", "Download PDF | Pay now",
])
def test_paying_and_changing_the_account_are_never_safe(name):
    assert not site.is_safe_control(name), name
    # Beside a document's own word, so only the blocklist can refuse it.
    assert not site.is_safe_control("Documents " + name), name


@pytest.mark.parametrize("name", [
    "Statements", "View statement", "Download statement", "Download",
    "Download PDF", "PDF", "View", "Open", "Documents", "Tax forms",
    "Show more", "See all", "View older",
])
def test_reading_a_document_is_safe(name):
    assert site.is_safe_control(name), name


@pytest.mark.parametrize("name", ["Overview", "Account", "Home", "Help", "View options"])
def test_a_control_that_names_no_document_is_refused(name):
    """The allowlist, which refuses whatever names no document, however
    harmless it reads."""
    assert not site.is_safe_control(name)


def test_a_verb_stem_inside_another_word_is_not_a_refusal():
    assert site.is_safe_control("Credit documents")  # "edit" inside "Credit"


def test_only_the_provider_domain_and_its_subdomains_are_allowed():
    assert site.is_safe_url("https://www.huntington.com/")
    assert site.is_safe_url("https://huntington.com/")
    assert site.is_safe_url("https://account.huntington.com/login")
    assert not site.is_safe_url("http://www.huntington.com/")
    assert not site.is_safe_url("https://huntington.com.example/")
    assert not site.is_safe_url("https://nothuntington.com/")
    assert not site.is_safe_url("https://www.huntington.com@example.test/")
    assert not site.is_safe_url("https://www.huntington.com:8443/")
    assert not site.is_safe_url("https://www.rocket.com/")
    assert not site.is_safe_url("https://rocketmortgage.com/")


def test_the_sign_in_opens_the_address_the_request_names():
    assert site.URLS["login"] == "https://www.huntington.com/"
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_tells_two_accounts_apart():
    long = "An Account With A Name Of More Than Forty Letters"
    one, two = (app_mod.Document(record_type="statement", start="2031-05-14", end="2031-06-13",
                                 title="05/14/2031 - 06/13/2031", account=f"{long} (...{last4})")
                for last4 in ("1111", "2222"))
    assert one.key != two.key


def test_the_document_key_never_changes():
    """An archive is found again by it, so a new shape downloads everything again."""
    doc = app_mod.Document(record_type="statement", start="2031-05-14", end="2031-06-13",
                           title="05/14/2031 - 06/13/2031", account="Checking (...1111)")
    assert doc.key == "Checking (...1111):statement:2031-05-14:2031-06-13:05142031 - 06132031"
    doc.occurrence = 1
    assert doc.key.endswith("06132031#1")


def test_records_with_neither_date_are_told_apart_by_the_one_in_the_title():
    one, two = (app_mod.Document(account="Checking (...1111)", record_type="correspondence",
                         title="Notice", date=day) for day in ("2031-01-15", "2031-02-15"))
    assert one.key != two.key
    # With either of the site's own dates, the one worked out stays out of it.
    dated = app_mod.Document(record_type="statement", start="2031-05-14", title="A", date="2031-06-13")
    assert dated.key.endswith(":2031-05-14::A")
