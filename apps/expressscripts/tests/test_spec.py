"""Locks in the facts that must not drift once an archive exists."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage


def test_provider_string_is_unchanged():
    """This string is embedded in every PDF filename."""
    storage.set_filename_owner("")
    assert storage.build_pdf_filename("2026-01-02", "thing", "Statement") == \
        "2026-01-02 Express Scripts Thing Statement.pdf"


def test_csv_filenames_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "Express Scripts Document Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ['Backups', 'Claim Details', 'Diagnostics', 'Logs', 'Manual Review']


def test_every_declared_route_resolves(tmp_path):
    paths = storage.Paths(tmp_path)
    for key in storage.SPEC.routes:
        assert paths.folder_for(key).is_dir()


def test_the_orchestrator_imports():
    import importlib
    module = importlib.import_module("expressscripts_docs")
    assert hasattr(module, "main") and hasattr(module, "App")

def test_only_the_named_hosts_and_the_two_pressed_labels():
    import expressscripts_site as site
    for host in site.ALLOWED_HOSTS:
        assert site.is_safe_url("https://" + host + "/")
        assert not site.is_safe_url("https://" + host + ".elsewhere.invalid/")
    assert not site.is_safe_url("https://" + site.DATA_HOST + "/"), "the data host is never a page"
    assert not site.is_safe_url("https://" + site.LOGIN_HOST + "/")
    for ok in ("View claim details", "2", "12"):
        assert site.is_safe_control(ok)
    for label in ("Pay now", "Refill", "Reorder", "Order", "Print", "Download page", "Submit",
                  "Ask a question", "Change address", "Transfer", "Sign out", "1234",
                  "View claim details and refill", "Download PDF"):
        assert not site.is_safe_control(label), label
        assert not site.is_safe_control("View claim details | " + label), label


def test_a_claim_link_is_checked_by_its_words_before_the_medication():
    import expressscripts_site as site
    assert site.details_link_words("View claim details, Example Drug 10mg") == "View claim details"
    assert site.details_link_words("  View claim details  ") == "View claim details"
    for other in ("View claim details and refill, X", "Refill, View claim details", "View claims", ""):
        assert site.details_link_words(other) == ""


def test_only_the_data_hosts_own_answers_are_heard():
    import expressscripts_site as site
    good = "https://" + site.DATA_HOST + site.SUMMARY_PATH
    assert site.is_data_answer(good, site.SUMMARY_PATH)
    for bad in (good.replace("https:", "http:"), good.replace(site.DATA_HOST, site.DATA_HOST + ".elsewhere.invalid"),
                good.replace(site.DATA_HOST, "evil." + site.DATA_HOST), good.replace(site.DATA_HOST, site.DATA_HOST + ":8443"),
                good.replace("https://", "https://user@"), good + "/more", good.replace("summary", "details")):
        assert not site.is_data_answer(bad, site.SUMMARY_PATH), bad
