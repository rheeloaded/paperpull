"""Progressive's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import progressive_docs as app_mod
import progressive_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "Progressive"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ["Insurance Documents", "Other Documents"]
    assert storage.SPEC.routes[storage.INSURANCE] == "insurance_documents"
    assert storage.SPEC.default_route == "other_documents"


def test_an_install_starts_with_every_kind_the_real_build_may_file():
    """An install keeps the document_types it was set up with, and a kind
    added to the template later reaches new installs only, so a tester who
    sets up this shell would never get one. Every kind is in from the
    first build, the template and the defaults alike."""
    every = [storage.INSURANCE, storage.OTHER]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9343"


@pytest.mark.parametrize("title,category,summary", [('ID card', 'Insurance Document', 'Insurance ID Card'), ('Proof of insurance', 'Insurance Document', 'Insurance ID Card'), ('Auto policy declarations page', 'Insurance Document', 'Declarations Page'), ('Claim letter', 'Insurance Document', 'Claim Document'), ('Policy documents', 'Insurance Document', 'Policy Document'), ('Renewal notice', 'Insurance Document', 'Renewal Notice'), ('Letter from your insurer', 'Insurance Document', 'Insurance Letter')])
def test_titles_classify(title, category, summary):
    rules = doc_types.load_rules()
    got = doc_types.classify_document(title, rules)
    assert (got[0], got[1]) == (category, summary)


@pytest.mark.parametrize("name", ['Password', 'Profile', 'Settings', 'Preferences', 'Address', 'Email', 'Phone', 'Contact information', 'Chat with us', 'Edit', 'Update', 'Delete', 'Remove', 'Cancel', 'Submit', 'Confirm', 'Accept', 'Agree', 'Mark as read', 'Archive', 'Sign off', 'Sign out', 'Log out', 'Logout', 'Lock account', 'Change PIN', 'Report fraud', 'Dispute a charge', 'Alerts', 'Notifications', 'Enroll', 'Register', 'Nickname', 'Make a payment', 'Pay now', 'Payments', 'Autopay', 'Transfer funds', 'Send money', 'Request a copy', 'Upload document', 'Sign document', 'Go paperless', 'Delivery preferences', 'Apply now', 'Buy', 'Pay my bill', 'Make a payment on my policy', 'Premium due', 'File a claim', 'Start a claim', 'Report a claim', 'Open a claim', 'Add to claim', 'New claim', 'Get a quote', 'Renew policy', 'Renew now', 'Endorse policy', 'Bundle and save', 'Discounts', 'Snapshot', 'Add a vehicle', 'Add a driver', 'Add coverage', 'Change coverage', 'Policy changes', 'Switch to paperless', 'Request ID cards', 'Order ID cards', 'Email ID card', 'Add to Apple Wallet', 'Download the app', 'Compare rates', 'Find an agent', 'Download PDF | Pay my bill'])
def test_buying_paying_and_changing_the_account_are_never_safe(name):
    assert not site.is_safe_control(name), name
    # Beside a document's own word, so only the blocklist can refuse it.
    assert not site.is_safe_control("Documents " + name), name


@pytest.mark.parametrize("name", ['Documents', 'Policy documents', 'Download', 'Download PDF', 'PDF', 'ID card', 'ID cards', 'View ID card', 'Proof of insurance', 'Declarations page', 'Letters', 'View letter', 'Renewal notice', 'Policy endorsement', 'View', 'Open', 'Open document', 'Claim documents', 'View claim letter', 'Notices', 'Show more', 'See all', 'View older'])
def test_reading_a_document_is_safe(name):
    assert site.is_safe_control(name), name


@pytest.mark.parametrize("name", ['Overview', 'Accounts', 'Home', 'Help', 'Vehicles', 'Drivers', 'Open claim details', 'View vehicle', 'Billing'])
def test_a_control_that_names_no_document_is_refused(name):
    """The allowlist, which refuses whatever names no document, however
    harmless it reads."""
    assert not site.is_safe_control(name)


def test_a_verb_stem_inside_another_word_is_not_a_refusal():
    assert site.is_safe_control("Credit receipt" if "progressive" != "progressive" else "Credit documents")   # "edit" inside "Credit"


def test_only_progressive_com_and_its_subdomains_are_allowed():
    assert site.is_safe_url("https://www.progressive.com/")
    assert site.is_safe_url("https://account.progressive.com/login")
    assert site.is_safe_url("https://progressive.com/")
    assert not site.is_safe_url("http://www.progressive.com/")                       # not https
    assert not site.is_safe_url("https://www.progressive.com.example/")
    assert not site.is_safe_url("https://notprogressive.com/")
    assert not site.is_safe_url("https://www.progressive.com@evil.test/")
    assert not site.is_safe_url("https://www.progressive.com:8443/")
    assert not site.is_safe_url("https://www.progressive.ca/")
    assert not site.is_safe_url("https://www.progressive.net/")
    assert not site.is_safe_url("https://www.example.com/")


def test_the_sign_in_opens_the_front_page_the_request_names():
    """The request names the provider's front page, and the person presses its
    own Sign in link. Where that leads waits on a recording."""
    assert site.URLS["login"] == "https://www.progressive.com/"
    assert "/login" in site.LOGIN_URL_MARKERS
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_tells_two_accounts_apart():
    one = app_mod.Document(category="Insurance Document", date="2026-03-31", title="Document",
                           account="Account 1111")
    two = app_mod.Document(category="Insurance Document", date="2026-03-31", title="Document",
                           account="Account 2222")
    assert one.key != two.key
