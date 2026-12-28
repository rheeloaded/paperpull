"""Rocket Mortgage's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import rocketmortgage_docs as app_mod
import rocketmortgage_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "Rocket Mortgage"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ['Statements', 'Tax Documents', 'Other Documents']
    assert storage.SPEC.routes == {"Statement": "statements", "Tax Document": "tax_documents"}
    assert storage.SPEC.default_route == "other_documents"


def test_an_install_starts_with_statements_and_tax_documents():
    every = ["Statement", "Tax Document"]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9347"


@pytest.mark.parametrize("title,kind,summary", [
    ("December mortgage statement", "Statement", "Monthly Statement"),
    ("Escrow analysis statement", "Statement", "Escrow Analysis"),
    ("1098 (Rocket Mortgage)", "Tax Document", "1098 Tax Form"),
    ("Federal privacy notice", "Other Document", "Document"),
    ("Account Correspondence", "Other Document", "Document"),
])
def test_titles_classify(title, kind, summary):
    rules = doc_types.load_rules()
    assert doc_types.classify_document(title, rules)[:2] == (kind, summary)
    assert not doc_types.should_skip(title, rules)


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
def test_paying_and_changing_the_loan_or_account_are_never_safe(name):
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


@pytest.mark.parametrize("name", ["Next", "Next page", "Go to next page", "Previous page",
                                  "Go to previous page"])
def test_the_lists_own_arrows_are_safe(name):
    assert site.is_safe_control(name)


@pytest.mark.parametrize("name", ["Next step", "Next payment", "Next: pay", "Go to payments page",
                                  "Continue to next page and submit"])
def test_no_other_next_is_safe(name):
    assert not site.is_safe_control(name)


def test_a_verb_stem_inside_another_word_is_not_a_refusal():
    assert site.is_safe_control("Credit documents")  # "edit" inside "Credit"


def test_only_the_two_rocket_domains_and_their_subdomains_are_allowed():
    assert site.is_safe_url("https://www.rocket.com/")
    assert site.is_safe_url("https://account.rocketmortgage.com/login")
    assert site.is_safe_url("https://rocket.com/")
    assert site.is_safe_url("https://rocketmortgage.com/")
    assert not site.is_safe_url("http://www.rocket.com/")                       # not https
    assert not site.is_safe_url("https://www.rocket.com.example/")
    assert not site.is_safe_url("https://notrocket.com/")
    assert not site.is_safe_url("https://notrocketmortgage.com/")
    assert not site.is_safe_url("https://rocketmortgage.com.example/")
    assert not site.is_safe_url("https://www.rocket.com@evil.test/")
    assert not site.is_safe_url("https://www.rocket.com:8443/")
    assert not site.is_safe_url("https://www.rocketmortgage.ca/")
    assert not site.is_safe_url("https://www.rocketmortgage.net/")
    assert not site.is_safe_url("https://www.example.com/")


def test_the_sign_in_opens_the_front_page_the_request_names():
    """The request names the provider's front page, and the person presses its
    own Sign in link."""
    assert site.URLS["login"] == "https://www.rocket.com/"
    assert "/login" in site.LOGIN_URL_MARKERS
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_tells_two_accounts_apart():
    one = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 1111")
    two = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 2222")
    assert one.key != two.key
