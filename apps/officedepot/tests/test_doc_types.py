"""Office Depot's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import officedepot_docs as app_mod
import officedepot_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "Office Depot"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ['Receipts']
    assert storage.SPEC.routes == {}
    assert storage.SPEC.default_route == "receipts"


def test_an_install_starts_with_every_kind_the_real_build_may_file():
    """An install keeps the document_types it was set up with, and a kind
    added to the template later reaches new installs only, so a tester who
    sets up this shell would never get one. Every kind is in from the
    first build, the template and the defaults alike."""
    every = [storage.OTHER]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9344"


@pytest.mark.parametrize("title,category,summary", [('Receipt', 'Other Document', 'Document'), ('Order 12345 receipt', 'Other Document', 'Document')])
def test_titles_classify(title, category, summary):
    rules = doc_types.load_rules()
    got = doc_types.classify_document(title, rules)
    assert (got[0], got[1]) == (category, summary)


@pytest.mark.parametrize("name", ['Password', 'Profile', 'Settings', 'Preferences', 'Address', 'Email', 'Phone', 'Contact information', 'Chat with us', 'Edit', 'Update', 'Delete', 'Remove', 'Cancel', 'Submit', 'Confirm', 'Accept', 'Agree', 'Mark as read', 'Archive', 'Sign off', 'Sign out', 'Log out', 'Logout', 'Lock account', 'Change PIN', 'Report fraud', 'Dispute a charge', 'Alerts', 'Notifications', 'Enroll', 'Register', 'Nickname', 'Make a payment', 'Pay now', 'Payments', 'Autopay', 'Transfer funds', 'Send money', 'Request a copy', 'Upload document', 'Sign document', 'Go paperless', 'Delivery preferences', 'Apply now', 'Buy', 'Buy again', 'Buy it again', 'Add to cart', 'Cart', 'Checkout', 'Check out', 'Reorder', 'Order again', 'Place order', 'Return items', 'Start a return', 'Cancel order', 'Track package', 'Track order', 'Write a review', 'Rate this item', 'Gift card', 'Credit card', 'Pay with card', 'Join', 'Renew membership', 'Upgrade membership', 'Rewards', 'Coupons', 'Refill prescription', 'Pharmacy', 'Photo prints', 'Copy and print services', 'Protection plan', 'Download PDF | Buy again'])
def test_buying_paying_and_changing_the_account_are_never_safe(name):
    assert not site.is_safe_control(name), name
    # Beside a document's own word, so only the blocklist can refuse it.
    assert not site.is_safe_control("Receipts " + name), name


@pytest.mark.parametrize("name", ['Receipts', 'Receipt', 'Download', 'Download PDF', 'PDF', 'View receipt', 'Download receipt', 'View', 'Open', 'Order details', 'Order history', 'Purchase history', 'Invoice', 'Documents', 'Show more', 'See all', 'View older'])
def test_reading_a_document_is_safe(name):
    assert site.is_safe_control(name), name


@pytest.mark.parametrize("name", ['Overview', 'Account', 'Home', 'Help', 'Lists', 'View cart', 'View item', 'Locations', 'Orders and purchases hub'])
def test_a_control_that_names_no_document_is_refused(name):
    """The allowlist, which refuses whatever names no document, however
    harmless it reads."""
    assert not site.is_safe_control(name)


def test_a_verb_stem_inside_another_word_is_not_a_refusal():
    assert site.is_safe_control("Credit receipt" if "officedepot" != "progressive" else "Credit documents")   # "edit" inside "Credit"


def test_only_officedepot_com_and_its_subdomains_are_allowed():
    assert site.is_safe_url("https://www.officedepot.com/")
    assert site.is_safe_url("https://account.officedepot.com/login")
    assert site.is_safe_url("https://officedepot.com/")
    assert not site.is_safe_url("http://www.officedepot.com/")                       # not https
    assert not site.is_safe_url("https://www.officedepot.com.example/")
    assert not site.is_safe_url("https://notofficedepot.com/")
    assert not site.is_safe_url("https://www.officedepot.com@evil.test/")
    assert not site.is_safe_url("https://www.officedepot.com:8443/")
    assert not site.is_safe_url("https://www.officedepot.ca/")
    assert not site.is_safe_url("https://www.officedepot.net/")
    assert not site.is_safe_url("https://www.example.com/")


def test_the_sign_in_opens_the_front_page_the_request_names():
    """The request names the provider's front page, and the person presses its
    own Sign in link. Where that leads waits on a recording."""
    assert site.URLS["login"] == "https://www.officedepot.com/"
    assert "/login" in site.LOGIN_URL_MARKERS
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_tells_two_accounts_apart():
    one = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 1111")
    two = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 2222")
    assert one.key != two.key
