"""A missing PDF still has a name in the index or run state."""
import csv
import importlib.util
import io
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
        assert "Document Key" not in older
        assert "Document Key" not in newer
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


@pytest.mark.parametrize("change", ["column", "extra-fields", "torn-line", "held-for-replace"])
def test_sonic_appends_to_an_existing_index_without_replacing_it(tmp_path, monkeypatch, change):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    index = app.index_csv
    columns = [name for name in index.columns if name != "Document Key"]
    if change == "column":
        columns.insert(1, "My Note")
    row = {"Document Summary": "First bill", "My Note": "Paid by check"}
    with index.path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        values = [row.get(name, "") for name in columns]
        if change == "extra-fields":
            values += ["extra", "fields"]
        writer.writerow(values)
    if change == "torn-line":
        with index.path.open("ab") as file:
            file.write(b"Partial,")
    if change == "held-for-replace":
        def refuse(*args, **kwargs):
            raise PermissionError()

        monkeypatch.setattr(index, "_replace_rows", refuse)

    before = index.path.read_bytes()
    index.append_rows([{"Document Summary": "Second bill"}])

    appended = io.StringIO(newline="")
    csv.writer(appended).writerow(
        ["Second bill" if name == "Document Summary" else "" for name in columns])
    separator = b"\r\n" if change == "torn-line" else b""
    assert index.path.read_bytes() == before + separator + appended.getvalue().encode()
    assert not index.waiting_path.exists()


def test_downloads_read_the_index_once_and_reserve_new_rows_and_progress(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    old = folder / "Old.pdf"
    app.index_csv.append_rows([{"PDF Full Path": str(old)}])
    read = app.index_csv._rows_for_names
    reads = []

    def counted():
        reads.append(1)
        return read()

    monkeypatch.setattr(app.index_csv, "_rows_for_names", counted)
    assert storage.unique_path(folder, old.name).name == "Old (2).pdf"

    indexed = folder / "New index row.pdf"
    app.index_csv.append_rows([{"PDF Full Path": str(indexed)}])
    progress = folder / "New progress record.pdf"
    app.progress.update("another bill", {"pdf_path": str(progress)})
    assert storage.unique_path(folder, indexed.name).name == "New index row (2).pdf"
    assert storage.unique_path(folder, progress.name).name == "New progress record (2).pdf"
    app.progress.update("another bill", {"pdf_path": str(folder / "Moved.pdf")})
    assert storage.unique_path(folder, progress.name) == progress
    assert storage.unique_path(folder, "Moved.pdf").name == "Moved (2).pdf"
    assert len(reads) == 1


def test_download_reserves_a_recorded_name_in_another_unicode_form(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    app.index_csv.append_rows([{"PDF Full Path": str(folder / "Café.pdf")}])
    monkeypatch.setattr(sys, "platform", "darwin")
    assert storage.unique_path(folder, "CAFE\u0301.pdf").name == "CAFE\u0301 (2).pdf"
