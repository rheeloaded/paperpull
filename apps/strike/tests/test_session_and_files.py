"""A session proven by the list itself, the app's own port, and a statement's
CSV followed through a Rename and found by Verify where it really is.

The page and Strike's answers are stood in for. Every value is invented.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import storage  # noqa: F401  binds this provider's AppSpec
import strike_docs as app_mod
import strike_site as site
from paperpull_core import renaming
from paperpull_core import storage as core_storage
from paperpull_core.journal import Journal
from paperpull_core.testkit import StrictDelivery, sample_pdf

APP_DIR = Path(__file__).resolve().parents[1]
HEADER = ",".join(site.CSV_COLUMNS)


class Page:
    """A signed-in dashboard tab whose statements list answers `answer`."""

    def __init__(self, answer, url="https://dashboard.strike.me/documents"):
        self.url, self.answer = url, answer

    def locator(self, sel):
        class L:
            def count(self):
                return 0
        return L()

    def evaluate(self, js, arg=None):
        return self.answer


# -- a session is proven by the list ------------------------------------------

def test_a_list_that_reads_proves_the_session():
    body = {"items": [{"type": "Month", "year": 2026, "month": 10}], "count": 1}
    assert site.goto_documents(Page({"status": 200, "type": "application/json", "json": body}))


@pytest.mark.parametrize("answer", [
    {"status": 200, "type": "text/html", "json": None},          # a sign-in page at 200
    {"status": 200, "type": "application/json", "json": {}},     # an empty body
    {"status": 200, "type": "application/json", "json": {"items": "x"}},
    {"status": 200, "type": "application/json",
     "json": {"items": [{"kind": "something else"}]}},
    {"status": 500, "type": "text/plain", "json": None},
])
def test_a_200_alone_does_not_prove_a_session(answer):
    assert not site.goto_documents(Page(answer))


def test_a_403_on_the_statements_list_is_no_session():
    assert not site.goto_documents(Page({"status": 403, "type": "application/json",
                                         "json": {"code": "QZX_SAMPLE"}}))


# -- the tax forms list refused (#274) ------------------------------------------

REFUSED = {"status": 403, "type": "application/json",
           "json": {"message": "Sample refusal words", "code": "QZX_SAMPLE",
                    "traceId": "trace-sample-0001", "status": 403}}


def test_a_refused_tax_forms_list_is_not_a_sign_out():
    with pytest.raises(Exception) as got:
        site.list_tax_documents(Page(REFUSED))
    assert not isinstance(got.value, site.SessionExpired)
    assert "QZX" not in str(got.value) and "Sample" not in str(got.value)


def test_a_401_on_the_tax_forms_list_is_still_a_sign_out():
    with pytest.raises(site.SessionExpired):
        site.list_tax_documents(Page({"status": 401, "type": "", "json": None}))


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("path, want", [
    (site.STATEMENTS_API, "json"),
    (site.statement_path(2026, 10), "pdf"),
    (site.statement_path(2025, None), "csv"),
    (site.TAX_API + "/orig-111/download", "pdf"),
])
def test_every_other_call_answering_401_or_403_is_a_sign_out(path, want, status):
    with pytest.raises(site.SessionExpired):
        site._api(Page({"status": status, "type": "", "json": None}), path, want)


# -- the app's own port ---------------------------------------------------------

def test_the_app_is_on_its_own_port():
    cfg = json.loads((APP_DIR / "config.example.json").read_text(encoding="utf-8"))
    assert cfg["cdp_url"] == "http://127.0.0.1:9332"
    for name in ("login.bat", "README.md", "strike_docs.py"):
        text = (APP_DIR / name).read_text(encoding="utf-8")
        assert "9332" in text and "9327" not in text, name


# -- the CSV beside a statement's PDF -------------------------------------------

ANOTHER = "{provider}/{date:yyyy-mm-dd} Renamed[ {kind}]"


@pytest.fixture(autouse=True)
def reset_patterns():
    yield
    core_storage.set_filename_owner("")
    core_storage.set_filename_patterns({})


def make_app(tmp_path, monkeypatch, csv_bytes):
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
    app.write_failure = lambda *a, **kw: None
    monkeypatch.setattr(site, "ensure_statements", lambda page: True)
    monkeypatch.setattr(site, "list_statements",
                        lambda page: [{"type": "Month", "year": 2026, "month": 10}])
    monkeypatch.setattr(site, "list_tax_documents", lambda page: [])
    monkeypatch.setattr(site, "statement_bytes",
                        lambda page, y, m, fmt: sample_pdf() if fmt == "pdf" else csv_bytes)
    StrictDelivery().install(monkeypatch)
    return app


def month_csv(*dates):
    return ("\n".join([HEADER] + ["r%d,%s,Deposit,1.00,,,,,,,," % (i, d)
                                   for i, d in enumerate(dates)]) + "\n").encode()


def download(app):
    app.cmd_discover(quiet=True)
    app.process(app._select())
    (rec,) = app.progress.data.values()
    assert rec["downloaded_ok"] and rec["csv_ok"]
    return rec


def test_a_rename_takes_the_csv_with_its_pdf(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, month_csv("Oct 15 2026 12:00:00"))
    rec = download(app)
    pdf, csv = Path(rec["pdf_path"]), Path(rec["csv_path"])
    pdf_bytes, csv_bytes = pdf.read_bytes(), csv.read_bytes()

    core_storage.set_filename_patterns({"filename_pattern_statements": ANOTHER})
    said = []
    renaming.run_for(app, apply_changes=True, say=said.append)
    assert not pdf.exists() and not csv.exists(), "\n".join(said)
    rec = json.loads(app.paths.progress_json.read_text(encoding="utf-8"))[
        next(iter(app.progress.data))]
    moved = [Path(e["file"]) for e in rec["invoices"]]
    assert [p.read_bytes() for p in moved] == [pdf_bytes, csv_bytes]
    assert Path(rec["pdf_path"]).read_bytes() == pdf_bytes
    assert moved[1].suffix == ".csv" and "Renamed" in moved[1].name
    assert app._csv_of(rec) == str(moved[1]), "the record names a CSV that is gone"


def test_verify_checks_the_csv_where_the_record_says_it_is(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, monkeypatch, month_csv("Oct 15 2026 12:00:00"))
    rec = download(app)
    pdf, csv = Path(rec["pdf_path"]), Path(rec["csv_path"])
    # Saved under another name than the PDF's with .csv, as unique_path
    # names a CSV whose name was taken, and then spoiled.
    elsewhere = csv.with_name(csv.stem + " (2).csv")
    csv.replace(elsewhere)
    key = next(iter(app.progress.data))
    app.progress.update(key, {"csv_path": str(elsewhere),
                              "invoices": [{"file": str(pdf), "kept": True, "part": "1 of 2"},
                                           {"file": str(elsewhere), "kept": True,
                                            "part": "2 of 2"}]})
    elsewhere.write_bytes(b"not a statement csv at all")
    capsys.readouterr()
    app.cmd_verify()
    out = capsys.readouterr().out
    assert "BAD " + elsewhere.name in out, out
    assert "1 problem(s)" in out, out
