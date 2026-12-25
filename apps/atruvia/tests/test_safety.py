import json
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
import atruvia_site as site
import storage


@pytest.mark.parametrize("url", [
    "https://www.bank.example/services_cloud/portal",
    "https://www.bank.example/services_auth/auth-frontend/",
])
def test_known_bank_addresses(url):
    assert site.is_safe_url(url)


@pytest.mark.parametrize("url", [
    "http://www.bank.example/services_cloud/portal",
    "https://www.bank.example.evil.example/",
    "https://other.bank.example/",
    "https://www.bank.example@evil.example/",
    "https://evil.example@www.bank.example/",
    "https://www.bank.example:8443/",
    "https://evil.example\\@www.bank.example/",
    "https://www.other-bank.example/",
])
def test_refuse_other_origins(url):
    assert not site.is_safe_url(url)


@pytest.mark.parametrize("label", [
    "Überweisung", "Überweisen", "Dauerauftrag", "Lastschrift",
    "Echtzeitüberweisung", "Umbuchung", "Wertpapierorder", "Verkaufen",
    "PIN ändern", "TAN eingeben", "SecureGo plus", "Dokument löschen",
    "Als gelesen markieren", "Nachricht archivieren", "Nachricht schreiben",
    "Postfach Einstellungen", "PDF herunterladen | Überweisung",
    "PDF herunterladen und bestätigen", "Zustimmen", "Abmelden",
    "Transfer funds", "Change settings", "Pay now", "Confirm",
])
def test_dangerous_controls_refused(label):
    assert not site.is_safe_control(label)


@pytest.mark.parametrize("label", ["Postfach", "Dokumente", "Kontoauszüge", "Herunterladen", "PDF herunterladen"])
def test_document_control_labels(label):
    assert site.is_safe_control(label)


def test_config_defaults_and_profile():
    config = json.loads((APP / "config.example.json").read_text())
    assert config["document_types"] == storage.ALL_CATEGORIES + [storage.OTHER]
    assert config["document_types"] == storage.SPEC.config_defaults["document_types"]
    assert config["profile_dir"] == "./atruvia-browser-profile"
    assert storage.SPEC.countries == ("DE",)
    assert config["base_url"] == ""
    assert site.URLS["login"] == site.BASE + site.PORTAL_PATH

@pytest.mark.parametrize("address", [
    "https://www.example-bank.de",
    "https://www.example-bank.de/services_cloud/portal",
    "https://www.example-bank.de/services_cloud/portal/",
])
def test_configure_other_bank(address):
    site.configure(address)
    assert site.URLS["login"] == "https://www.example-bank.de/services_cloud/portal"
    assert site.is_safe_url("https://www.example-bank.de/services_auth/auth-frontend/")
    assert not site.is_safe_url("https://www.bank.example/")
    assert not site.is_safe_url("https://www.example-bank.de.evil.example/")
    assert not site.is_safe_url("https://sub.www.example-bank.de/")


@pytest.mark.parametrize("address", [
    "", None, "http://www.example-bank.de", "https://www.example-bank.de:8080",
    "https://www.example-bank.de@evil.example", "https://www.example-bank.de/?session=secret",
    "https://www.example-bank.de/services_auth/auth-frontend/", "https://127.0.0.1",
    "https://localhost", "https://www.example-bank.de/#/login",
])
def test_bad_configuration_fails_closed(address):
    with pytest.raises(ValueError):
        site.configure(address)
    assert not site.is_safe_url("https://www.bank.example/")
    assert not site.URLS


def test_server_config_accepts_only_reviewed_bank_domain():
    from paperpull_core.storage import on_provider_site
    domains = storage.SPEC.url_settings["base_url"]
    assert domains == ("rb-kirchweihtal.de",)
    reviewed = "https://www.rb-kirchweihtal.de"
    assert on_provider_site(reviewed, domains)
    assert not on_provider_site("https://www.bank.example", domains)
    assert not on_provider_site("https://www.example-bank.de", domains)
    assert not on_provider_site(reviewed + ".evil.example", domains)
