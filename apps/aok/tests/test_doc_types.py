"""AOK's guard, host allowlist and document kinds.
Invented values only, never a real account's."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # binds this provider's AppSpec
import aok_docs as app_mod
import aok_site as site
from paperpull_core import doc_types

APP = Path(__file__).resolve().parents[1]


def test_the_folders_and_categories_are_what_the_index_expects():
    assert storage.SPEC.provider == "AOK"
    assert [f.name for f in storage.SPEC.folders
            if not f.name.startswith(("Backups", "Logs", "Diagnostics", "Manual"))] == \
        ["Bescheinigungen", "Bescheide und Abrechnungen", "Steuerbescheinigungen",
         "Schreiben", "Sonstige Dokumente"]
    assert storage.SPEC.routes[storage.INSURANCE] == "insurance_documents"
    assert storage.SPEC.routes[storage.STATEMENT] == "statements"
    assert storage.SPEC.routes[storage.TAX] == "tax_documents"
    assert storage.SPEC.routes[storage.MESSAGE] == "messages"


def test_an_install_starts_with_every_kind_the_request_lists():
    """An install keeps the document_types it was set up with, and a kind
    added to the template later reaches new installs only, so a tester who
    sets up this shell would never get one. Every kind a health insurer's
    postbox usually holds, certificates, notices, the tax certificate and
    letters, is in from the first build, the template and the defaults
    alike."""
    every = storage.ALL_CATEGORIES + [storage.OTHER]
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["document_types"] == every
    assert storage.SPEC.config_defaults["document_types"] == every
    assert {"Insurance Document", "Statement", "Tax Document", "Message"} <= set(every)


@pytest.mark.parametrize("title,category,summary", [
    ("Mitgliedsbescheinigung", "Insurance Document", "Mitgliedsbescheinigung"),
    ("Versicherungsbescheinigung für den Arbeitgeber", "Insurance Document",
     "Versicherungsbescheinigung"),
    ("Bescheinigung über die Familienversicherung", "Insurance Document", "Familienversicherung"),
    ("Bescheinigung über gezahlte Beiträge 2025", "Tax Document", "Beitragsbescheinigung"),
    ("Beitragsbescheinigung 2025", "Tax Document", "Beitragsbescheinigung"),
    ("Beitragsbescheid 2026", "Statement", "Beitragsbescheid"),
    ("Krankengeld Abrechnung", "Statement", "Krankengeld"),
    ("Ihre Kostenerstattung", "Statement", "Kostenerstattung"),
    ("Bewilligung Ihrer Leistung", "Statement", "Bescheid"),
    ("Ihr Schreiben vom 01.01.2026", "Statement", "Schreiben"),
])
def test_health_insurer_titles_classify(title, category, summary):
    rules = doc_types.load_rules()
    got = doc_types.classify_document(title, rules)
    assert (got[0], got[1]) == (category, summary)


# The controls a portal of contracts shows that change something, in German
# and English. Each is also tested beside a contract's word, so only the
# blocklist can refuse it.
@pytest.mark.parametrize("name", [
    # Canceling and revoking
    "Kündigen", "Vertrag kündigen", "Kündigung", "Kündigung einreichen", "Jetzt kündigen",
    "Kündigungsservice", "Widerruf", "Widerrufen", "Widerrufsformular", "Stornieren",
    "Storno", "Widerspruch einlegen", "Ruhendstellung", "Vertrag pausieren",
    "Cancel", "Cancel contract", "Cancellation", "Terminate", "Revoke", "Withdraw",
    # Switching a tariff or a provider
    "Wechseln", "Jetzt wechseln", "Tarif wechseln", "Tarifwechsel", "Anbieterwechsel",
    "Wechselservice", "Tarif umstellen", "Umzug melden", "Switch", "Switch tariff",
    "Switch provider", "Renew",
    # Taking out, buying, booking, ordering and renewing
    "Abschließen", "Jetzt abschließen", "Vertrag abschließen", "Abschluss",
    "Kaufen", "Buchen", "Jetzt buchen", "Bestellen", "Jetzt bestellen", "Nachbestellen",
    "Beantragen", "Antrag", "Anfragen", "Angebot annehmen", "Angebot anfordern",
    "Verlängern", "Vertrag verlängern", "Upgrade", "Vertrag optimieren",
    "Vertrag hinzufügen", "Vertrag erfassen", "Vertrag importieren", "Konto verknüpfen",
    "Jetzt vergleichen", "Jetzt sparen", "Buy", "Purchase", "Book", "Book now", "Order",
    "Sign up", "Subscribe", "Get a quote", "Apply",
    # Paying and how a contract is paid
    "Zahlen", "Bezahlen", "Rechnung bezahlen", "Zahlungsart ändern", "Zahlungsmethode",
    "Zahlungsdaten", "Bankverbindung", "Bankverbindung ändern", "IBAN", "SEPA-Mandat",
    "Lastschriftmandat", "Überweisen", "Ratenzahlung", "Stundung beantragen",
    "Punkte einlösen", "Gutschein einlösen", "Pay", "Pay now", "Payment method",
    "Bank details", "Direct debit", "Transfer", "Redeem",
    # Credit
    "Kredit", "Ratenkredit", "Kredit beantragen", "Finanzierung anfragen", "Loan",
    # Claims and contact
    "Schaden melden", "Schadensmeldung", "Schadenmeldung", "Rückruf anfordern",
    "Kontakt aufnehmen", "Kontaktformular", "Nachricht schreiben", "Antworten",
    "Bewerten", "Bewertung abgeben", "Weiterempfehlen", "Claim", "Report a claim",
    "Contact", "Reply",
    # Confirming and approving
    "Bestätigen", "Bestätigt", "Freigeben", "Zustimmen", "Akzeptieren", "Einwilligen",
    "Unterschreiben", "Absenden", "Confirm", "Accept",
    # Sending, uploading, printing and sharing
    "Senden", "Verschicken", "Teilen", "Drucken", "Ausdrucken", "Druck", "Hochladen",
    "Per Post", "Duplikat", "Upload", "Send", "Resend", "Forward", "Share", "Print",
    "Request", "Request copy", "E-Sign",
    # The person's data and settings
    "Einstellungen", "Persönliche Daten", "Kontaktdaten", "Passwort ändern",
    "E-Mail ändern", "Adresse", "Telefon", "Benachrichtigungen", "Newsletter",
    "Profil", "Datenschutz", "Ändern", "Bearbeiten", "Löschen", "Entfernen",
    "Archivieren", "Abmelden", "Settings", "Edit", "Update", "Delete", "Remove",
    "Log out", "Logout", "Sign out",
    # A document's read mark, folder and presence
    "Als gelesen markieren", "Als ungelesen markieren", "Ausblenden", "Verbergen",
    "Verschieben", "Mark as read", "Mark as unread", "Hide", "Move", "Archive",
    # A money word beside a download, refused whole
    "PDF herunterladen | Kündigen",
])
def test_canceling_switching_buying_paying_and_settings_are_never_safe(name):
    assert not site.is_safe_control(name), name
    # Beside a contract's own word, so only the blocklist can refuse it.
    assert not site.is_safe_control("Vertrag " + name), name
    assert not site.is_safe_control(name + " PDF"), name


@pytest.mark.parametrize("name", [
    "Dokumente", "Documents", "Unterlagen", "Vertragsunterlagen", "Meine Verträge",
    "Verträge", "Vertrag", "Postfach", "Posteingang", "Herunterladen", "PDF herunterladen",
    "Download PDF", "Versicherungsschein", "Police", "Policen", "Rechnung", "Rechnungen",
    "Beitragsrechnung", "Jahresabrechnung", "Kündigungsbestätigung",
    "Kündigungsbestätigung herunterladen", "Auftragsbestätigung", "Vertragsbestätigung",
    "Buchungsbestätigung", "Bestellbestätigung", "Wechselbestätigung",
    "Änderungsbestätigung", "Vertragsänderung", "Zahlungsbestätigung", "Kreditvertrag",
    "Bescheinigung", "Beitragsbescheinigung", "Widerrufsbelehrung", "Mitteilung",
    "Bestätigung", "Dokument öffnen", "Anzeigen", "Öffnen", "PDF anzeigen", "Mehr anzeigen",
    "Open", "View", "View invoice", "Invoices", "Policy", "Contract", "Contracts",
    "Cancellation confirmation", "Order confirmation", "Show more", "Archiv",
])
def test_reading_a_document_is_safe(name):
    assert site.is_safe_control(name), name


@pytest.mark.parametrize("name", ["Übersicht", "Tarifrechner", "Vergleich", "Overview",
                                  "Hilfe", "Strom", "Kfz-Versicherung", "Tarifrechner öffnen",
                                  "Angebote", "Open calculator", "Punkte"])
def test_a_control_that_names_no_document_is_refused(name):
    """The allowlist, which refuses whatever names no document, however
    harmless it reads."""
    assert not site.is_safe_control(name)


def test_only_the_two_hosts_the_recording_shows_are_allowed_here():
    assert site.is_safe_url("https://meine.aok.de/")
    assert site.is_safe_url("https://meine.aok.de/postfach")
    assert not site.is_safe_url("https://login.meine.aok.de/")
    assert not site.is_safe_url("http://meine.aok.de/")      # not https
    # The regional AOKs' public pages, under aok.de but not Meine AOK
    assert not site.is_safe_url("https://www.aok.de/")
    assert not site.is_safe_url("https://aok.de/")
    assert not site.is_safe_url("https://www.aok.de/pk/bayern/")
    assert not site.is_safe_url("https://meine.aok.de.example/")
    assert not site.is_safe_url("https://notmeine.aok.de/")
    assert not site.is_safe_url("https://meine.aok.de@evil.test/")
    assert not site.is_safe_url("https://evil.test@meine.aok.de.evil.test/")
    assert not site.is_safe_url("https://meine.aok.de:8443/")
    assert not site.is_safe_url("https://meine.aok.com/")
    assert not site.is_safe_url("https://meine-aok.de/")


def test_the_sign_in_window_opens_the_address_the_request_names():
    """The request names only Meine AOK (#303), so its root, and no path
    guessed at."""
    assert site.URLS["login"] == "https://meine.aok.de/"
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_the_document_key_tells_two_insured_people_apart():
    one = app_mod.Document(category="Insurance Document", date="2026-03-31",
                           title="Mitgliedsbescheinigung", account="Versicherte 1111")
    two = app_mod.Document(category="Insurance Document", date="2026-03-31",
                           title="Mitgliedsbescheinigung", account="Familie 2222")
    assert one.key != two.key


# What the review of 02b98a6c found the guard let through beside a
# contract's or a document's word (review-shell-290.md, MAJOR-1). Ending a
# contract, a cancellation glued into another word or joined by an
# underscore, asking for or making a document, securing, moving or resting a
# contract, settling or refunding a bill, a delete without its umlaut, and an
# unsubscribe.
@pytest.mark.parametrize("name", [
    "Vertrag beenden", "Vertragsende Dokument", "Vertrag auflösen", "Vertrag schließen",
    "End contract document", "Close contract", "Vertragskündigung PDF", "Vertragkündigen",
    "Vertrag_kündigen", "Kündigungsbestätigung anfordern", "Kündigungsbestätigung erstellen",
    "Wechselbestätigung anfordern", "Rechnung anfordern", "Dokument anfordern",
    "Jetzt Vertrag sichern", "Vertrag übertragen", "Vertrag ruhen lassen",
    "Rechnung begleichen", "Rechnung erstatten", "loschen", "Unsubscribe",
    # The same words in the other spellings the fix names
    "Beenden", "Vertragsende", "Auflösen", "Aufloesen", "Schliessen", "End", "Close",
    "Sonderkündigung", "Gekündigt", "Anfordern", "Erstellen", "Sichern", "Uebertragen",
    "Ruhen", "Begleichen", "Erstatten", "Loeschen", "Dokument_loeschen",
])
def test_ending_or_changing_a_contract_is_never_safe_beside_a_documents_word(name):
    assert not site.is_safe_control(name), name
    assert not site.is_safe_control("Vertrag " + name), name
    assert not site.is_safe_control(name + " PDF"), name


@pytest.mark.parametrize("name", [
    "Kündigungsbestätigung", "Wechselbestätigung", "Änderungsbestätigung",
    "Auftragsbestätigung", "Widerrufsbelehrung", "Rechnung", "Vertrag", "Police",
    "Kündigungsbestätigung PDF", "Vertrag PDF", "Kalender-Rechnung", "Enclosed document",
])
def test_a_documents_own_name_still_passes_after_the_review(name):
    """End and close are refused as whole words only, never inside calendar
    or enclosed, and a Bestätigung's name is never taken for its action."""
    assert site.is_safe_control(name), name


# What a statutory health insurer's portal offers that sends, applies,
# changes or grants something (#303). Each is also tested beside a
# certificate's word, so only the blocklist can refuse it.
@pytest.mark.parametrize("name", [
    "Krankmeldung einreichen", "AU einreichen", "Rechnung einreichen", "Einreichen",
    "Unterlagen übermitteln", "Übermitteln", "Uebermitteln",
    "Familienversicherung anmelden", "Familienmitglied anmelden", "Ummelden",
    "Familienversicherung beantragen", "Gesundheitskarte beantragen", "Befreiung beantragen",
    "Mitgliedsbescheinigung anfordern", "Bescheinigung anfordern", "Bescheinigung erstellen",
    "Mitgliedschaft kündigen", "Wahltarif", "Wahltarif abschließen", "Termin vereinbaren",
    "Terminservice", "Elektronische Patientenakte", "ePA", "ePA freigeben",
    "Berechtigung erteilen", "Vollmacht erteilen", "Vertreter einrichten", "Zugriff erlauben",
    "Foto hochladen", "Bonuspunkte einlösen", "Bonus einlösen", "Bonusprogramm teilnehmen",
    "Kostenerstattung beantragen", "Erstattung einreichen", "Bankverbindung ändern",
    "Adresse ändern", "Nachricht senden", "Antwort senden", "Widerspruch einlegen",
    "Book an appointment", "Authorize", "Grant access", "Give consent",
])
def test_what_a_health_insurer_sends_applies_or_grants_is_never_safe(name):
    assert not site.is_safe_control(name), name
    assert not site.is_safe_control("Bescheinigung " + name), name
    assert not site.is_safe_control(name + " PDF"), name


@pytest.mark.parametrize("name", [
    "Postfach", "Mein Postfach", "Nachrichten", "Briefe", "Schreiben", "Bescheid",
    "Bescheide", "Beitragsbescheid", "Mitgliedsbescheinigung", "Versicherungsbescheinigung",
    "Beitragsbescheinigung", "Bescheinigung herunterladen", "Leistungsbescheid",
    "Dokument öffnen", "PDF herunterladen", "Letters", "Notice", "Kostenerstattung Bescheid",
    "Erstattung Bescheid", "Bonusprogramm Bescheinigung",
])
def test_reading_a_postbox_document_is_safe(name):
    assert site.is_safe_control(name), name
