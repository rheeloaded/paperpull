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
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "1&1"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ['Documents']
    assert storage.SPEC.routes == {}
    assert storage.SPEC.default_route == "oneandone_documents"


def test_an_install_starts_with_the_shells_document_defaults():
    every = [storage.OTHER]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert template["cdp_url"] == "http://127.0.0.1:9349"


@pytest.mark.parametrize("title", ["Document", "Account Correspondence"])
def test_titles_classify(title):
    rules = doc_types.load_rules()
    got = doc_types.classify_document(title, rules)
    assert (got[0], got[1]) == ("Other Document", "Document")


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


def test_the_document_key_tells_two_accounts_apart():
    one = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 1111")
    two = app_mod.Document(category="Other Document", date="2026-03-31", title="Document",
                           account="Account 2222")
    assert one.key != two.key
