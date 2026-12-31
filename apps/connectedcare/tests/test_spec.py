"""Locks in the facts that must not drift once an archive exists."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage


def test_provider_string_is_unchanged():
    """This string is embedded in every PDF filename."""
    storage.set_filename_owner("")
    assert storage.build_pdf_filename("2026-01-02", "thing", "Statement") == \
        "2026-01-02 Connected Care Thing Statement.pdf"


def test_csv_filenames_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "Connected Care Document Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ['Backups', 'Claim Details', 'Diagnostics', 'EOBs', 'Logs', 'Manual Review']


def test_every_declared_route_resolves(tmp_path):
    paths = storage.Paths(tmp_path)
    for key in storage.SPEC.routes:
        assert paths.folder_for(key).is_dir()


def test_the_orchestrator_imports():
    import importlib
    module = importlib.import_module("connectedcare_docs")
    assert hasattr(module, "main") and hasattr(module, "App")

def test_only_the_named_hosts_and_the_exact_survey_label():
    import connectedcare_site as site
    for host in site.ALLOWED_HOSTS:
        assert site.is_safe_url("https://" + host + "/")
        assert not site.is_safe_url("https://" + host + ".elsewhere.invalid/")
    assert site.is_safe_control("12345678-01")
    for label in ("Pay now", "Transfer", "Change address", "Submit", "Confirm", "Mark read",
                  "Print", "Ask a question about a claim"):
        assert not site.is_safe_control("12345678-01 | " + label)
        assert not site.is_safe_control(label)
    for not_a_claim in ("Show details", "Original EOB", "12345678", "1234-5678-01", "12345678-01 "):
        assert not site.is_safe_control(not_a_claim) or not_a_claim.strip() == "12345678-01"


def test_the_eob_host_is_asked_only_at_its_one_address():
    import connectedcare_site as site
    good = "https://secure.healthx.com/v3app/Utils/SFile.ashx?sid=1&bdataid=2&dispositionOverride=view&bc=x"
    assert site.is_eob_url(good)
    assert not site.is_safe_url(good), "the document host is never a page the run goes to"
    for bad in (good.replace("https:", "http:"),
                good.replace("secure.healthx.com", "secure.healthx.com.elsewhere.invalid"),
                good.replace("secure.healthx.com", "evil.secure.healthx.com"),
                good.replace("secure.healthx.com", "secure.healthx.com:8443"),
                good.replace("https://", "https://user@"),
                good.replace("/v3app/Utils/SFile.ashx", "/v3app/a/"),
                good.split("?")[0],
                good + "#frag"):
        assert not site.is_eob_url(bad), bad
