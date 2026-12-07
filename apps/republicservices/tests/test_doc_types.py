"""Republic Services' guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import republicservices_docs as app_mod
import republicservices_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "Republic Services"
    assert storage.SPEC.countries == ("US",)
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ["Bills", "Other Documents"]
    assert storage.SPEC.routes[storage.STATEMENT] == "bills"
    assert storage.SPEC.default_route == "other_documents"


def test_an_install_starts_with_every_kind_the_real_build_may_file():
    """An install keeps the document_types it was set up with, and a kind
    added to the template later reaches new installs only, so a tester who
    sets up this shell would never get one. Every kind is in from the
    first build, the template and the defaults alike."""
    every = storage.ALL_CATEGORIES + [storage.OTHER]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9338"


def test_the_port_is_this_apps_alone():
    """9338, after the 9337 of the comdirect shell built beside it, and no
    other app's template names it."""
    taken = []
    for other in sorted((APP.parent).iterdir()):
        cfg = other / "config.example.json"
        if other.name != APP.name and cfg.exists() and ":9338" in cfg.read_text(encoding="utf-8"):
            taken.append(other.name)
    assert taken == []
    assert '"9338"' in (APP / "republicservices_docs.py").read_text(encoding="utf-8")
    assert "port 9338" in (APP / "login.bat").read_text(encoding="utf-8")


@pytest.mark.parametrize("title,category,summary", [
    ("Invoice", "Statement", "Invoice"),
    ("Invoice 1/2026", "Statement", "Invoice"),
    ("Monthly invoice", "Statement", "Invoice"),
    ("Invoices", "Statement", "Invoice"),
    ("Bill", "Statement", "Invoice"),
    ("eBill", "Statement", "Invoice"),
    ("Billing statement", "Statement", "Invoice"),
])
def test_invoice_titles_classify(title, category, summary):
    rules = doc_types.load_rules()
    got = doc_types.classify_document(title, rules)
    assert (got[0], got[1]) == (category, summary)


@pytest.mark.parametrize("name", [
    # Paying and moving money
    "Pay now", "Pay bill", "Pay my bill", "Make a payment", "Payments", "One-time payment",
    "Autopay", "Auto Pay", "Set up AutoPay", "Payment methods", "Add a credit card",
    "Add a bank account", "Saved cards", "Wallet", "Promise to pay", "Payment extension",
    "Balance due", "Refund", "Transfer", "Deposit", "Withdraw", "Send", "Stop",
    # Pickups, containers and service
    "Schedule a pickup", "Schedule pickup", "Pickup schedule", "Extra pickup",
    "Bulk item pickup", "Bulk pickup", "Request a pick-up", "Special collection",
    "Order a container", "Request a container", "Swap container", "New cart", "Extra cart",
    "Bins", "Dumpster rental", "Roll-off", "Rolloff", "Start service", "Add service",
    "Change service", "Change my service", "Move service", "Transfer service",
    "Pause service", "Suspend service", "Resume service", "Stop service", "Cancel service",
    "New service", "Service request", "Service requests", "Vacation hold", "Hold",
    "Moving", "Missed pickup", "Report a missed pickup", "Report an issue",
    "Dispute a charge", "File a claim", "Feedback", "Take our survey", "Write a review",
    "Get a quote", "Apply now", "Buy", "Purchase", "Shop", "Upgrade", "Downgrade",
    "Offers", "Deals", "Promotions",
    # Opening, adding, linking and closing
    "Open an account", "Open a new account", "Open new service", "Add an account",
    "Add a property", "Add an address", "Add location", "Add a user", "Link an account",
    "Link my property", "Close account", "Close my account",
    # Ordering, requesting, signing, uploading and how bills arrive
    "Order", "Request a copy", "Request a statement copy", "Duplicate invoice",
    "Reprint invoice", "Upload document", "Sign document", "eSign",
    "Paper bill", "Go paperless", "Paperless billing", "Switch to paperless",
    "Switch to paper", "Delivery preferences", "Go green",
    # The account and the person's data
    "Alerts", "Notifications", "Pickup reminders", "Reminders", "Text alerts",
    "Text messages", "Enroll", "Enrol", "Register", "Nickname", "Authorize",
    "Password", "Passcode", "Username", "Profile", "Settings", "Preferences", "Address",
    "Email", "E-mail", "Phone", "Contact us", "Contact information", "Chat", "Edit",
    "Update", "Change", "Modify", "Set up", "Delete", "Remove", "Cancel", "Submit",
    "Confirm", "Accept", "Agree", "Mark as read", "Archive", "Sign out", "Sign off",
    "Log out", "Logout", "Log off",
    # Printing, sending on and the paperless sign-up, found by the review
    "Print invoice", "Print", "Resend invoice", "Re-send", "Forward invoice", "Share invoice",
    "Share", "Email invoice", "Send invoice", "eBill", "E-bill", "eBills", "View eBill",
    "QuickPay invoice", "Quick Pay", "Paybills", "ePay", "Payment history",
    "Download PDF | Pay now",
])
def test_paying_scheduling_and_changing_service_are_never_safe(name):
    assert not site.is_safe_control(name), name
    # Beside a document's own word, so only the blocklist can refuse it.
    assert not site.is_safe_control("Invoice " + name), name


@pytest.mark.parametrize("name", [
    "Invoices", "Invoice", "View invoice", "Open invoice", "Download invoice",
    "Bills", "View bill", "Billing history", "Billing statements", "Statements",
    "Documents", "Download", "Download PDF", "PDF", "View", "Open",
    "Open account invoice", "Open account bill", "Invoice details", "Show more",
    "Load more", "See all", "View older",
])
def test_reading_an_invoice_is_safe(name):
    assert site.is_safe_control(name), name


@pytest.mark.parametrize("name", ["Overview", "My Account", "Accounts", "Help", "Account 1111",
                                  "Open account details", "View service", "View services",
                                  "Service details", "Billing", "FAQ"])
def test_a_control_that_names_no_document_is_refused(name):
    """The allowlist, which refuses whatever names no document, however
    harmless it reads."""
    assert not site.is_safe_control(name), name


def test_a_verb_stem_inside_another_word_is_not_a_refusal():
    assert site.is_safe_control("Credit invoice")   # "edit" inside "Credit"
    assert not site.is_safe_control("Credit card")


def test_only_republicservices_com_and_its_subdomains_are_allowed():
    assert site.is_safe_url("https://www.republicservices.com/")
    assert site.is_safe_url("https://www.republicservices.com/a/billing")
    assert site.is_safe_url("https://account.republicservices.com/a")
    assert site.is_safe_url("https://republicservices.com/")
    assert not site.is_safe_url("http://www.republicservices.com/")              # not https
    assert not site.is_safe_url("https://www.republicservices.com.example/")
    assert not site.is_safe_url("https://notrepublicservices.com/")
    assert not site.is_safe_url("https://www.republicservices.com@evil.test/")
    assert not site.is_safe_url("https://www.republicservices.com:8443/")
    assert not site.is_safe_url("https://www.republicservices.net/")
    assert not site.is_safe_url("https://www.republic-services.com/")
    assert not site.is_safe_url("https://www.paymentus.com/")


def test_the_document_key_tells_two_accounts_apart():
    one = app_mod.Document(category="Statement", date="2026-03-31", title="Invoice",
                           account="Account 1111")
    two = app_mod.Document(category="Statement", date="2026-03-31", title="Invoice",
                           account="Account 2222")
    assert one.key != two.key


def test_a_word_that_only_ends_in_pay_is_not_a_refusal():
    assert site.is_safe_control("Display invoice")
    assert not site.is_safe_control("Paybills invoice")
