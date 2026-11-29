"""A tax form is known by Strike's id, never by its place in the list.

Two forms can share a name and a year, as a corrected form beside the
original would. Nothing checks a tax form's PDF against its record, so a
form taken by its place is filed under another form's name unseen. These
run the real App, its real progress and discovery files and the real
Discover, with the page and Strike's answers stood in for. Every value is
invented.
"""
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import storage  # noqa: F401  binds this provider's AppSpec
import strike_docs as app_mod
import strike_site as site
from paperpull_core.journal import Journal
from paperpull_core.testkit import StrictDelivery, sample_pdf

NAME = "Form-QZX-Sample.pdf"
ORIGINAL = {"id": "orig-111", "year": 2025, "file_name": NAME}
CORRECTED = {"id": "corr-222", "year": 2025, "file_name": NAME}


def make_app(tmp_path, monkeypatch, forms):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"output_dir": str(tmp_path / "out"), "owner": "Sample",
                               "document_types": ["Statement", "Tax Document"],
                               "min_pdf_bytes": 10, "max_path_length": 240,
                               "delay_min_seconds": 0, "delay_max_seconds": 0}),
                   encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--config", str(cfg), "--yes"]))
    app._journal = Journal()
    app.page = lambda: object()
    app._on_its_site = lambda: object()
    app.check_session = lambda page: None
    app.failures = []
    app.write_failure = lambda *a, **kw: app.failures.append(a)
    monkeypatch.setattr(site, "ensure_statements", lambda page: True)
    monkeypatch.setattr(site, "list_statements", lambda page: [])
    monkeypatch.setattr(site, "list_tax_documents", lambda page: [dict(f) for f in forms])
    asked = []

    def tax_bytes(page, doc_id):
        asked.append(doc_id)
        return sample_pdf()
    monkeypatch.setattr(site, "tax_bytes", tax_bytes)
    return app, asked


def tax_records(app):
    return {k: v for k, v in app.discovery.data.items() if v.get("kind") == "Tax"}


def run(app):
    app.cmd_discover(quiet=True)
    app.process(app._select())


def test_a_corrected_form_listed_ahead_of_a_saved_one_takes_a_key_of_its_own(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    forms = [ORIGINAL]
    app, asked = make_app(tmp_path, monkeypatch, forms)
    run(app)
    assert asked == ["orig-111"]
    (saved_key,) = tax_records(app)

    # Strike lists a corrected form of the same name and year ahead of it.
    forms[:] = [CORRECTED, ORIGINAL]
    asked.clear()
    run(app)
    records = tax_records(app)
    assert records[saved_key]["tax_id"] == "orig-111", \
        "the saved form's key now names the corrected form"
    (new_key,) = set(records) - {saved_key}
    assert records[new_key]["tax_id"] == "corr-222"
    assert asked == ["corr-222"], "the saved form was taken again for the new one"


def test_the_stored_id_is_used_while_it_is_listed_wherever_it_stands(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [CORRECTED, ORIGINAL])
    doc = app_mod.App.tax_doc(ORIGINAL, occurrence=0)
    assert app._tax_id(object(), doc) == "orig-111"


def test_a_form_whose_id_is_gone_is_not_taken_by_its_place(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [CORRECTED])
    doc = app_mod.App.tax_doc(ORIGINAL, occurrence=0)
    with pytest.raises(RuntimeError):
        app._tax_id(object(), doc)


def test_a_form_with_no_id_is_never_downloaded(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [CORRECTED])
    doc = app_mod.App.tax_doc(dict(CORRECTED, id=""), occurrence=0)
    with pytest.raises(RuntimeError):
        app._tax_id(object(), doc)


def test_a_tax_forms_name_stays_out_of_the_log_when_it_fails(tmp_path, monkeypatch, caplog):
    app, _ = make_app(tmp_path, monkeypatch, [ORIGINAL])

    def broken(page, doc_id):
        raise OSError("invented failure")
    monkeypatch.setattr(site, "tax_bytes", broken)
    app.cmd_discover(quiet=True)
    with caplog.at_level(logging.INFO):
        app.process(app._select())
    assert app.stats["failed"] == 1
    assert "QZX" not in caplog.text, "the form's name reached the log"


def test_a_corrected_form_listed_in_place_of_a_saved_one_is_fetched_beside_it(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    forms = [ORIGINAL]
    app, asked = make_app(tmp_path, monkeypatch, forms)
    run(app)
    (saved_key,) = tax_records(app)
    saved_file = Path(app.progress.get(saved_key)["pdf_path"])
    saved_bytes = saved_file.read_bytes()

    # Strike drops the saved form and lists a corrected one of the same name
    # and year under a new id.
    forms[:] = [CORRECTED]
    asked.clear()
    run(app)
    records = tax_records(app)
    assert records[saved_key]["tax_id"] == "orig-111"
    (new_key,) = set(records) - {saved_key}
    assert records[new_key]["tax_id"] == "corr-222"
    assert asked == ["corr-222"], "the corrected form was taken as already downloaded"
    new_file = Path(app.progress.get(new_key)["pdf_path"])
    assert new_file != saved_file and new_file.is_file()
    assert saved_file.read_bytes() == saved_bytes, "the saved form was written over"

    # And the run after that changes nothing.
    asked.clear()
    run(app)
    assert set(tax_records(app)) == {saved_key, new_key} and asked == []


SECOND = {"id": "corr-333", "year": 2025, "file_name": NAME}


def test_a_second_correction_in_place_of_the_first_is_fetched_beside_both(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    forms = [ORIGINAL]
    app, asked = make_app(tmp_path, monkeypatch, forms)
    run(app)
    forms[:] = [CORRECTED]
    run(app)
    before = {k: Path(app.progress.get(k)["pdf_path"]).read_bytes() for k in tax_records(app)}
    assert len(before) == 2

    # A second correction replaces the first, under an id of its own.
    forms[:] = [SECOND]
    asked.clear()
    run(app)
    records = tax_records(app)
    (new_key,) = set(records) - set(before)
    assert records[new_key]["tax_id"] == "corr-333"
    assert asked == ["corr-333"], "the second correction was never fetched"
    assert app.progress.get(new_key)["downloaded_ok"]
    for key, body in before.items():
        assert Path(app.progress.get(key)["pdf_path"]).read_bytes() == body
    assert {records[k]["tax_id"] for k in before} == {"orig-111", "corr-222"}

    # The first correction comes back beside it, and keeps its own record.
    forms[:] = [SECOND, CORRECTED]
    asked.clear()
    run(app)
    assert set(tax_records(app)) == set(before) | {new_key} and asked == []


def test_a_form_that_cannot_be_told_apart_is_held_and_said(tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    forms = [ORIGINAL]
    app, asked = make_app(tmp_path, monkeypatch, forms)
    run(app)
    forms[:] = [CORRECTED]
    run(app)
    known = set(tax_records(app))

    # A row with no id at all, where two saved forms share its name and year.
    forms[:] = [dict(SECOND, id="")]
    asked.clear()
    app.failures.clear()
    app.stats["manual_review"] = 0
    run(app)
    assert asked == [] and set(tax_records(app)) == known
    assert app.stats["manual_review"] == 1, "the form was passed over without a word"
    assert app.failures, "no failure file was written"
    assert all("QZX" not in str(part) for call in app.failures for part in call)


def test_a_history_moved_without_its_ids_does_not_fetch_a_saved_form_again(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    app, asked = make_app(tmp_path, monkeypatch, [ORIGINAL])
    run(app)
    (key,) = tax_records(app)
    # As --minimal moves it, the saved record without Strike's id and no
    # discovery at all.
    rec = dict(app.progress.get(key))
    rec.pop("tax_id")
    app.progress.data = {key: rec}
    app.discovery.data = {}
    asked.clear()
    run(app)
    assert asked == [], "a form saved before was fetched again"


def test_a_saved_form_renamed_into_the_name_of_one_not_yet_fetched_misses_neither(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    x = {"id": "form-xxx", "year": 2025, "file_name": "A-Sample.pdf"}
    y = {"id": "form-yyy", "year": 2025, "file_name": "B-Sample.pdf"}
    forms = [x]
    app, asked = make_app(tmp_path, monkeypatch, forms)
    run(app)
    # Y is listed and recorded, and not yet fetched.
    forms[:] = [x, y]
    app.cmd_discover(quiet=True)
    ids_before = {k: v["tax_id"] for k, v in tax_records(app).items()}
    # Then Strike lists X under Y's name.
    forms[:] = [y, dict(x, file_name="B-Sample.pdf")]
    asked.clear()
    run(app)
    records = tax_records(app)
    for key, tax_id in ids_before.items():
        assert records[key]["tax_id"] == tax_id, "a record's id was rewritten"
    assert "form-yyy" in asked, "the form not yet fetched was never fetched"
    assert asked.count("form-xxx") <= 1


def test_no_record_ever_has_its_id_changed_across_the_correction_chain(
        tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    forms = []
    app, asked = make_app(tmp_path, monkeypatch, forms)
    first_id = {}
    for listed in ([ORIGINAL], [CORRECTED], [SECOND], [ORIGINAL],
                   [ORIGINAL, CORRECTED, SECOND], [SECOND, ORIGINAL]):
        forms[:] = listed
        run(app)
        for store in (app.discovery.data, app.progress.data):
            for key, rec in store.items():
                if rec.get("kind") == "Tax" and rec.get("tax_id"):
                    assert first_id.setdefault(key, rec["tax_id"]) == rec["tax_id"], key
    assert sorted(asked) == ["corr-222", "corr-333", "orig-111"], asked
