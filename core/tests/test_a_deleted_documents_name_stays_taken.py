"""A missing PDF still has a name in the index or run state."""
import csv
import importlib.util
import sys
from pathlib import Path

import pytest

from paperpull_core import renaming, storage

APPS = Path(__file__).resolve().parents[2] / "apps"


def fixtures(monkeypatch, provider, module):
    app = APPS / provider
    for name in ("storage", f"{provider}_site", f"{provider}_docs", f"{provider}_receipts"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(app))
    spec = importlib.util.spec_from_file_location(module, app / "tests" / (module + ".py"))
    tests = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tests)
    return tests


@pytest.mark.parametrize("history", ["both", "index", "progress", "older-index"])
def test_a_second_sonic_bill_cannot_take_a_deleted_bills_name(
        tmp_path, monkeypatch, capsys, history):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    storage.set_filename_patterns({})
    page = sonic.Page()
    app = sonic._app(tmp_path, monkeypatch, page)
    assert app.cmd_discover() == 2
    first, second = app._select()
    app.process([first])
    missing = Path(app.progress.get(first.key)["pdf_path"])
    first_pdf = missing.read_bytes()
    second_pdf, = set(page.pdfs.values()) - {first_pdf}
    missing.unlink()

    if history == "progress":
        app.index_csv.path.unlink()
    if history == "index":
        app.paths.progress_json.unlink()
    if history == "older-index":
        with app.index_csv.path.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            columns = [name for name in reader.fieldnames if name != "Document Key"]
            rows = list(reader)
        with app.index_csv.path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    app = sonic._app(tmp_path, monkeypatch, page)
    if history == "older-index":
        app.args.redownload = True
        app.process([first])
        assert Path(app.progress.get(first.key)["pdf_path"]) != missing
        assert not missing.exists()
        older, newer = app.index_csv.read_all()
        assert older["Document Key"] == ""
        assert newer["Document Key"] == storage.document_digest(first.key)
        return

    app.process([second])
    other = Path(app.progress.get(second.key)["pdf_path"])
    assert other != missing
    assert not missing.exists()
    assert other.read_bytes() == second_pdf
    if history == "both":
        app.cmd_verify()
        assert "1 problem(s)" in capsys.readouterr().out
    app.args.redownload = True
    app.process([first])
    assert Path(app.progress.get(first.key)["pdf_path"]) == missing
    assert missing.read_bytes() == first_pdf


def test_rename_keeps_a_missing_amazon_invoices_name_for_its_order(tmp_path, monkeypatch):
    amazon = fixtures(monkeypatch, "amazon", "test_every_invoice_of_a_split_order")
    second_order = "111-2223334-4445557"
    first, _ = amazon.run(tmp_path, monkeypatch, amazon.LINKS)
    missing = first.paths.online / amazon.name(2)
    missing.unlink()

    with monkeypatch.context() as other:
        other.setattr(amazon, "ORDER", second_order)
        invoices = {url: amazon.invoice(url, order=second_order) for url in amazon.LINKS}
        app, _ = amazon.run(tmp_path, other, amazon.LINKS, invoices,
                            filename_pattern=amazon.NUMBERED)
        storage.set_filename_patterns({})
        renaming.run_for(app, apply_changes=True)
        assert not missing.exists()
        path = Path(amazon.stored(app)["invoices"][1]["file"])
        assert path.read_bytes() == invoices[amazon.LINKS[1]]
        assert renaming.run_for(app, apply_changes=True).renamed == 0

    restored, asked = amazon.run(tmp_path, monkeypatch, amazon.LINKS, redownload=True)
    assert asked == [amazon.LINKS[1]]
    assert restored.stats["new_files"] == [str(missing)]
    assert missing.read_bytes() == amazon.BODIES[amazon.LINKS[1]]
