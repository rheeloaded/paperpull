"""1&1's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import oneandone_docs as app_mod
import oneandone_site as site

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "1&1"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ['Rechnungen']
    assert storage.SPEC.routes == {"Statement": "statements"}
    assert storage.SPEC.default_route == "statements"


def test_an_install_starts_with_invoices():
    every = ["Statement"]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9349"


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


@pytest.mark.parametrize("action", [
    "Rechnung herunterladen und bezahlen", "Jetzt bezahlen", "Zahlung freigeben",
    "Betrag überweisen", "Lastschrift einrichten",
    "Zahlungsbeleg einreichen (PDF)", "PDF-Rechnung zur Begleichung freigeben", "Beleg hochladen (PDF)", "Rechnung begleichen und herunterladen", "Zahlung herunterladen und freigeben",
    "Vertrag kündigen", "Vertrag kuendigen", "Vertragskündigung",
    "Vertrag widerrufen", "Widerspruch", "Auftrag stornieren", "Storno",
    "Bestellung abbrechen", "Abbruch", "Vertrag beenden", "Vertragsende",
    "Vertrag auflösen", "Vertrag schließen", "Tarif wechseln", "Tarif umstellen",
    "Vertrag pausieren", "Vertrag ruhen lassen", "Vertrag verlängern",
    "Vertrag ändern", "Vertragsaenderung", "Tarif_ändern", "Daten bearbeiten",
    "Daten aktualisieren", "Einstellungen", "Dokument löschen", "Eintrag entfernen",
    "Rechnung archivieren", "Option einrichten", "Option aktivieren", "Option deaktivieren",
])
def test_german_contract_and_account_actions_are_refused_even_with_pdf(action):
    assert not site.is_safe_control(f"{action} (PDF)")


@pytest.mark.parametrize("name", [
    "Statements", "View statement", "Download statement", "Download",
    "Download PDF", "PDF", "View", "Open", "Documents", "Tax forms",
    "Show more", "See all", "View older", "Rechnung herunterladen", "Zahlungsbeleg herunterladen (PDF)", "Nachweis zur Rechnungsbegleichung herunterladen (PDF)",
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
    assert site.is_safe_url("https://control-center.1und1.de/")
    assert site.is_safe_url("https://1und1.de/")
    assert site.is_safe_url("https://account.1und1.de/login")
    assert not site.is_safe_url("http://control-center.1und1.de/")
    assert not site.is_safe_url("https://1und1.de.example/")
    assert not site.is_safe_url("https://not1und1.de/")
    assert not site.is_safe_url("https://control-center.1und1.de@example.test/")
    assert not site.is_safe_url("https://control-center.1und1.de:8443/")
    assert not site.is_safe_url("https://www.rocket.com/")
    assert not site.is_safe_url("https://rocketmortgage.com/")


def test_the_sign_in_opens_the_address_the_request_names():
    assert site.URLS["login"] == "https://control-center.1und1.de/"
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_never_changes():
    """An archive is found again by it, so a new shape downloads everything again."""
    doc = app_mod.Document(category="Statement", date="2031-06-05", title="Rechnung 100000000001",
                           document_id="100000000001", filed="2031-06-05")
    assert doc.key == "invoice:100000000001:2031-06-05"


@pytest.mark.parametrize("value,day", [
    ("2031-06-05", "2031-06-05"), ("2031-06-05T00:00:00+02:00", "2031-06-05"),
    ("05.06.2031", "2031-06-05"), ("2031-02-31", ""), ("June 5", ""), ("", ""), (None, ""), (20310605, ""),
])
def test_a_day_is_read_only_when_it_is_one(value, day):
    assert site._day(value) == day


LINK = "documents;type=invoice;id=100000000001.pdf;date=2031-06-05"


@pytest.mark.parametrize("link", [
    {"href": "https://control-center.1und1.de/service/word/" + LINK, "path": LINK},
    {"path": "/word/" + LINK}, {"href": "/service/word/" + LINK}, LINK,
    # An address on some other host is not used, and the path beside it is.
    {"href": "https://inside.example/" + LINK, "path": LINK},
])
def test_an_invoices_link_gives_its_number_and_date(link):
    assert site.read_document_link(link) == ("100000000001", "2031-06-05")


@pytest.mark.parametrize("link", [
    None, 5, {}, "", {"href": "https://inside.example/" + LINK},
    "documents;type=contract;id=1.pdf;date=2031-06-05", LINK + ";more=1", LINK + "/../pay",
    "documents;type=invoice;id=../pay.pdf;date=2031-06-05", "documents;type=invoice;id=1.pdf",
    "documents;type=invoice;id=1%2F2.pdf;date=2031-06-05",
    "documents;type=invoice;id=1.pdf;date=2031-02-31", "http://[" + LINK,
    {"href": LINK, "path": LINK.replace("001.pdf", "002.pdf")},
])
def test_any_other_link_is_no_invoice(link):
    assert site.read_document_link(link) is None


LIST = "https://control-center.1und1.de/service/word/invoices;between=2031-01-01_2031-12-31;type=SINGLE;type=SUMMARY"


def test_the_archives_own_list_address_is_read():
    asked = site.read_list_address(LIST + "?per_page=9999")
    assert (asked["service"], asked["most"], str(asked["first"]), str(asked["last"])) == (
        "/service/word", 9999, "2031-01-01", "2031-12-31")
    again = site._list_path(asked, site.date(2030, 1, 1), site.date(2031, 1, 1))
    assert again == ("/service/word/invoices;between=2030-01-01_2031-01-01;type=SINGLE;type=SUMMARY"
                     "?per_page=9999")


@pytest.mark.parametrize("url", [
    LIST + "/monthly", LIST.replace("SUMMARY", "OTHER"), LIST + ";type=ONE_TIME", LIST + "?token=1",
    LIST.replace("https://control-center.", "https://other."), LIST.replace("1und1.de", "example.com"),
    LIST.replace("between=2031-01-01_2031-12-31;", ""), LIST.replace("2031-01-01", "2031-02-31"),
    LIST.replace("2031-01-01_2031-12-31", "2031-12-31_2031-01-01"),
    LIST.replace("/invoices;", "/payments;"), "https://control-center.1und1.de/service/word/invoices/monthly",
])
def test_no_other_request_is_taken_for_the_list(url):
    assert site.read_list_address(url) is None


@pytest.mark.parametrize("url,there", [
    ("https://control-center.1und1.de/invoice.html#/archive", True),
    ("https://control-center.1und1.de/invoice.html#/archive?source=menu", True),
    ("https://control-center.1und1.de/invoice.html#/archive/month", True),
    ("https://control-center.1und1.de/invoice.html", False),
    ("https://control-center.1und1.de/invoice.html#/archived", False),
    ("https://control-center.1und1.de/dialogCenter.html#/archive", False),
    ("https://shop.1und1.de/invoice.html#/archive", False),
])
def test_only_the_invoice_archive_is_the_archive(url, there):
    assert site.is_archive_url(url) is there
