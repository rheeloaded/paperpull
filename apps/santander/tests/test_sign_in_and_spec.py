"""The sign-in page reader, the Postbox address, the port and the facts
that must not drift once an archive exists. Invented values only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: E402
import santander_site as site  # noqa: E402

APP = Path(__file__).resolve().parents[1]
PORT = "9335"


class Count:
    def __init__(self, n=0, text=""):
        self.n, self.text = n, text

    def count(self):
        return self.n

    def inner_text(self, timeout=None):
        return self.text


class Page:
    """A tab. `password` is how many password fields it shows."""

    def __init__(self, url, password=0, text="Postbox", title="Openbank"):
        self._url, self.password, self.text, self._title = url, password, text, title

    @property
    def url(self):
        if isinstance(self._url, Exception):
            raise self._url
        return self._url

    def title(self):
        return self._title

    def locator(self, selector):
        if selector == "body":
            return Count(1, self.text)
        if "password" in selector:
            return Count(self.password)
        return Count(0)


@pytest.mark.parametrize("url, password, signed_out", [
    ("https://meine.openbank.de/olb/#/communications/postbox", 0, False),
    ("https://meine.openbank.de/olb/#/overview", 0, False),
    ("https://meine.openbank.de/olb/", 0, True),
    ("https://meine.openbank.de/olb/#/communications/postbox", 1, True),
    ("http://meine.openbank.de/olb/#/communications/postbox", 0, True),
    ("https://meine.openbank.de.elsewhere.invalid/olb/#/communications/postbox", 0, True),
    ("https://kunden.openbankpay.com/#/postbox", 0, True),
    ("about:blank", 0, True),
    ("", 0, True),
])
def test_the_sign_in_reader(url, password, signed_out):
    assert site.looks_signed_out(Page(url, password)) is signed_out


def test_a_tab_that_cannot_say_where_it_is_reads_as_signed_out():
    assert site.looks_signed_out(Page(RuntimeError("Target closed"))) is True


@pytest.mark.parametrize("text, found", [
    ("Bitte TAN eingeben", True),
    ("Ihre Sitzung ist abgelaufen", True),
    ("Too many requests", True),
    ("Postbox Alle Dokumente Kreditkartenabrechnung", False),
])
def test_a_challenge_is_named_and_an_ordinary_page_is_not(text, found):
    assert bool(site.detect_security_challenge(
        Page("https://meine.openbank.de/olb/#/communications/postbox", text=text))) is found


@pytest.mark.parametrize("url, postbox", [
    ("https://meine.openbank.de/olb/#/communications/postbox", True),
    ("https://meine.openbank.de/olb/#/postbox", False),
    ("https://meine.openbank.de/olb/#/communications/postbox/", True),
    ("https://meine.openbank.de/olb/#/overview", False),
    ("https://meine.openbank.de.elsewhere.invalid/olb/#/communications/postbox", False),
    ("http://meine.openbank.de/olb/#/communications/postbox", False),
])
def test_the_postbox_is_known_by_its_own_address(url, postbox):
    assert site.is_postbox(Page(url)) is postbox


@pytest.mark.parametrize("name, safe", [
    ("Alle Dokumente Kreditkartenabrechnung", True),
    ("PDF herunterladen", True),
    ("Alle Dokumente Änderung der Bedingungen", False),
    ("Überweisung", False),
    ("Karte sperren", False),
    ("Abmelden", False),
])
def test_the_control_guard(name, safe):
    assert site.is_safe_control(name) is safe


def test_only_the_portals_own_host_is_safe():
    assert site.is_safe_url("https://meine.openbank.de/olb/")
    assert not site.is_safe_url("https://elsewhere.invalid/olb/")
    assert not site.is_safe_url("http://meine.openbank.de/olb/")


# -- the port ----------------------------------------------------------------

def test_the_example_config_names_this_apps_own_port():
    cfg = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert cfg["cdp_url"] == f"http://127.0.0.1:{PORT}"
    assert f"port {PORT}" in (APP / "login.bat").read_text(encoding="utf-8")


def test_a_config_without_a_port_opens_the_sign_in_on_this_apps_port(tmp_path, monkeypatch):
    import santander_docs
    from paperpull_core import browser as launcher

    asked = []
    monkeypatch.setattr(launcher, "open_signin_browser",
                        lambda profile, port, url, **k: asked.append((port, url)) or "Chromium")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner": "", "output_dir": str(tmp_path / "out"),
                               "profile_dir": str(tmp_path / "profile"), "cdp_url": ""}),
                   encoding="utf-8")
    assert santander_docs.main(["--open-browser", "--config", str(cfg)]) == 0
    assert asked == [(PORT, "https://meine.openbank.de/olb/")]


# -- facts that must not drift -----------------------------------------------

def test_provider_string_is_unchanged():
    """This string is embedded in every PDF filename."""
    storage.set_filename_owner("")
    assert storage.build_pdf_filename("2026-01-02", "thing", "Statement") == \
        "2026-01-02 Santander 1Plus Visa Card Thing Statement.pdf"


def test_csv_filenames_are_unchanged(tmp_path):
    assert storage.Paths(tmp_path).document_index_csv.name == \
        "Santander 1Plus Visa Card Document Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ["Backups", "Diagnostics", "Kontoauszuege",
                    "Kreditkartenabrechnungen", "Logs", "Manual Review",
                    "Steuerbescheinigungen", "Wertpapierdokumente"]


def test_every_declared_route_resolves(tmp_path):
    paths = storage.Paths(tmp_path)
    for key in storage.SPEC.routes:
        assert paths.folder_for(key).is_dir()


@pytest.mark.parametrize("limit", [[], ["--max-docs", "1"]], ids=["unlimited", "capped"])
def test_dry_run_resume_previews_a_notice_without_recording_it(tmp_path, capsys, limit):
    import santander_docs as docs

    out = tmp_path / "out"
    out.mkdir()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner": "Sample", "output_dir": str(out),
                               "document_types": ["Statement"], "default_start_date": ""}),
                   encoding="utf-8")
    saved = docs.Document(title="Kreditkartenabrechnung", category="Statement",
                          summary="Statement", date="2026-10-31")
    notice = docs.Document(title="Änderung der Bedingungen", category="Statement",
                           summary="Account Notice", date="2026-09-30")
    discovery = out / "discovery.json"
    discovery.write_text(json.dumps({d.key: d.to_dict() for d in (saved, notice)}),
                         encoding="utf-8")
    progress = out / "progress.json"
    progress.write_text(json.dumps({saved.key: dict(saved.to_dict(), downloaded_ok=True)}),
                        encoding="utf-8")
    before = (discovery.read_bytes(), progress.read_bytes())

    assert docs.main(["--resume", "--dry-run", "--config", str(cfg), *limit]) == 0

    assert (discovery.read_bytes(), progress.read_bytes()) == before
    assert not storage.Paths(out).document_index_csv.exists()
    assert "DRY RUN - would be left for a download by hand." in capsys.readouterr().out
