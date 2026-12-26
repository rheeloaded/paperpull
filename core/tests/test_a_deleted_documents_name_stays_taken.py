"""A missing PDF still has a name in the index or run state."""
import csv
import errno
import importlib.util
import io
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from paperpull_core import receipt_pdf, renaming, storage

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
    if history == "older-index":
        # The next row has no column for the key either.
        missing.unlink()
        app.process([first])
        assert Path(app.progress.get(first.key)["pdf_path"]) == missing
        assert missing.read_bytes() == first_pdf
        assert all("Document Key" not in row for row in app.index_csv.read_all())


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


@pytest.mark.parametrize("source", ["index", "progress"])
def test_download_sees_another_writers_rows_and_edits(tmp_path, monkeypatch, source):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    before = folder / "First.pdf"
    after = folder / "Other.pdf"
    app.index_csv.append_rows([{"PDF Full Path": str(folder / "Already indexed.pdf")}])
    assert storage.unique_path(folder, before.name) == before
    if source == "progress":
        path = app.paths.progress_json
        path.write_text(json.dumps({"other": {"pdf_path": str(before)}}), encoding="utf-8")
    else:
        path = app.index_csv.path
        columns = ["My Column", *app.index_csv.columns]
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, columns)
            writer.writeheader()
            writer.writerow({"PDF Full Path": str(before), "My Column": "one"})
        # An append of our own must not hide the other writer's row.
        app.index_csv.append_rows([{"PDF Full Path": str(folder / "Mine.pdf")}])
        expected = dict.fromkeys(columns, "")
        expected["PDF Full Path"] = str(folder / "Mine.pdf")
        assert app.index_csv.read_all()[-1] == expected
    assert storage.unique_path(folder, before.name).name == "First (2).pdf"

    stamp = path.stat()
    path.write_bytes(path.read_bytes().replace(b"First.pdf", b"Other.pdf"))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
    assert storage.unique_path(folder, before.name) == before
    assert storage.unique_path(folder, after.name).name == "Other (2).pdf"


def test_download_sees_progress_replaced_as_its_own_save_finishes(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    path = folder / "Other.pdf"
    assert storage.unique_path(folder, path.name) == path
    write = storage.atomic_write_json

    def two_writes(target, data, **how):
        written = write(target, data, **how)
        write(target, {**data, "another bill": {"pdf_path": str(path)}})
        return written

    monkeypatch.setattr(storage, "atomic_write_json", two_writes)
    app.progress.update("my bill", {"pdf_path": str(folder / "Mine.pdf")})
    assert storage.unique_path(folder, path.name).name == "Other (2).pdf"


def test_rename_sees_a_progress_record_added_since_loading(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    assert app.cmd_discover() == 2
    first = app._select()[0]
    app.process([first])
    missing = Path(app.progress.get(first.key)["pdf_path"]).with_name("Sonic.pdf")
    record = {"pdf_path": str(missing)}
    storage.atomic_write_json(app.progress.path, {**app.progress.data, "other bill": record})
    monkeypatch.setattr(storage, "_FILENAME_PATTERN", "{provider}")

    assert renaming.run_for(app, apply_changes=True).renamed == 1
    assert not missing.exists()
    assert json.loads(app.progress.path.read_text(encoding="utf-8"))["other bill"] == record
    app.progress.path.unlink()
    assert renaming.run_for(app, apply_changes=True).renamed == 1
    assert missing.is_file()


def test_an_append_during_our_own_append_keeps_both_names(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    index = app.index_csv
    index.path.write_text(",".join(index.columns) + "\n", encoding="utf-8")
    other = folder / "Other.pdf"
    mine = folder / "Mine.pdf"
    assert storage.unique_path(folder, other.name) == other
    open_to_append = index._open_to_append

    def another_writer(tries):
        with index.path.open("a", encoding="utf-8", newline="") as file:
            csv.DictWriter(file, index.columns).writerow({"PDF Full Path": str(other)})
        return open_to_append(tries)

    monkeypatch.setattr(index, "_open_to_append", another_writer)
    index.append_rows([{"PDF Full Path": str(mine)}])
    for path in (mine, other):
        assert storage.unique_path(folder, path.name).stem == path.stem + " (2)"


def test_index_created_after_the_first_name_lookup(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    index = app.index_csv
    storage._LEDGERS.clear()
    assert storage.unique_path(folder, "Later.pdf").name == "Later.pdf"
    index.path.write_text("PDF Full Path\n" + str(folder / "Later.pdf") + "\n", encoding="utf-8")
    storage.CsvFile(index.path, index.columns)
    assert storage.unique_path(folder, "Later.pdf").name == "Later (2).pdf"


def test_download_reads_names_from_a_windows_csv(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    original = ("PDF Full Path,Notes\r\n" + str(folder / "Café.pdf") + ",saved\r\n").encode("cp1252")
    app.index_csv.path.write_bytes(original)
    assert storage.unique_path(folder, "Café.pdf").name == "Café (2).pdf"
    assert app.cmd_discover() == 2
    app.process(app._select()[:1])
    assert len(app.stats["new_files"]) == 1
    assert app.index_csv.path.read_bytes().startswith(original)
    assert app.index_csv.read_all()[0]["PDF Full Path"] == str(folder / "Café.pdf")


def test_download_uses_progress_and_disk_while_the_index_is_locked(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    app.index_csv.append_rows([{"PDF Full Path": str(folder / "Indexed.pdf")}])
    app.progress.update("other bill", {"pdf_path": str(folder / "Missing.pdf")})
    (folder / "Present.pdf").touch()
    read = storage.shared_folder.open_to_read

    def locked(path, *args, **kwargs):
        if path == app.index_csv.path:
            raise PermissionError()
        return read(path, *args, **kwargs)

    with monkeypatch.context() as held:
        held.setattr(storage.shared_folder, "open_to_read", locked)
        for name in ("Missing", "Present"):
            assert storage.unique_path(folder, name + ".pdf").name == name + " (2).pdf"
        assert app.cmd_discover() == 2
        app.process(app._select()[:1])
        assert len(app.stats["new_files"]) == 1
        assert app.index_csv.waiting_path.exists()
        # The last lookup saw the lock. Unlocking changes no file timestamp.
        storage.unique_path(folder, "Indexed.pdf")
    assert storage.unique_path(folder, "Indexed.pdf").name == "Indexed (2).pdf"


def test_a_pending_first_index_row_keeps_its_document_key(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    index = sonic._app(tmp_path, monkeypatch, sonic.Page()).index_csv

    def locked():
        raise PermissionError()

    with monkeypatch.context() as held:
        held.setattr(index, "_ensure_header", locked)
        index.append_rows([{"Document Key": "first", "PDF Full Path": str(tmp_path / "First.pdf")}])
        assert index.waiting_path.is_file()
    assert index.read_all()[0]["Document Key"] == "first"


def test_linux_names_in_two_unicode_forms_can_be_distinct(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert storage.unique_path(tmp_path, "Cafe\u0301.pdf", held={"Café.pdf"}).name == "Cafe\u0301.pdf"


@pytest.mark.parametrize("edit", ["semicolon", "renamed-column", "renamed-path", "blank"])
def test_an_edited_header_still_gets_the_whole_new_bill(tmp_path, monkeypatch, edit):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    index = app.index_csv
    columns = list(index.columns)
    delimiter = ";" if edit == "semicolon" else ","
    if edit == "renamed-column":
        columns[columns.index("Notes")] = "My notes"
    if edit == "renamed-path":
        columns[columns.index("PDF Full Path")] = "My path"
    with index.path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow([] if edit == "blank" else columns)
        writer.writerow(["first"] * len(columns))
    before = index.path.read_bytes()
    folder = app.paths.folder_for("Statement")
    path = storage.unique_path(folder, "Second.pdf")
    row = {"PDF Full Path": str(path), "Notes": "Second note"}
    index.append_rows([row])
    data = index.path.read_bytes()
    assert data.startswith(before)
    assert list(csv.reader(io.StringIO(data[len(before):].decode()))) == [
        [row.get(c, "") for c in index.columns]]
    assert storage.unique_path(folder, "Second.pdf").name == "Second (2).pdf"


@pytest.mark.parametrize("zipped", [False, True])
def test_a_download_keeps_its_name_in_manual_review(tmp_path, monkeypatch, zipped):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    assert app.cmd_discover() == 2
    first, second = app._select()
    folder = app.paths.folder_for("Statement")

    def review(doc):
        filename = storage.build_pdf_filename(doc.date, doc.summary, "", record=doc)
        main = storage.unique_path(folder, filename)
        if zipped:
            with zipfile.ZipFile(main, "w") as archive:
                archive.writestr("Bill.pdf", sonic.pdf())
            main = receipt_pdf.open_zip(main).pdf
            main.unlink()
        return storage.unique_path(app.paths.manual_review, main.name)

    original = review(first)
    app.progress.update(first.key, {"pdf_path": str(original)})
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    assert review(second) != original
    assert review(first) == original


def test_review_retry_skips_a_name_kept_for_another_document(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    source = tmp_path / "Bill.pdf"
    source.write_bytes(b"the incoming file")
    target = app.paths.manual_review / source.name
    target.write_bytes(b"already here")
    reserved = target.with_name("Bill (2).pdf")
    app.progress.update("another bill", {"pdf_path": str(reserved)})

    kept = receipt_pdf.move_to_review(source, target, 240)

    assert kept == target.with_name("Bill (3).pdf")
    assert kept.read_bytes() == b"the incoming file" and not reserved.exists()
    assert target.read_bytes() == b"already here" and not source.exists()


def test_a_review_archive_skips_names_kept_by_the_index_and_progress(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    source = app.paths.folder_for("Statement") / "Form.pdf"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("first.pdf", sonic.pdf())
        archive.writestr("second.pdf", sonic.pdf())
    incoming = source.read_bytes()
    folder = app.paths.manual_review
    indexed, recorded = folder / "FORM.ZIP", folder / "Form (2).zip"
    app.index_csv.append_rows([{"PDF Filename": indexed.name, "PDF Full Path": str(indexed)}])
    app.progress.update("another form", {"pdf_path": str(recorded)})
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())

    opened = receipt_pdf.open_zip(source, app.paths.manual_review)

    assert opened.pdf is None and opened.kept == folder / "Form (3).zip"
    assert opened.kept.read_bytes() == incoming and not source.exists()
    assert set(folder.iterdir()) == {opened.kept}


@pytest.mark.parametrize("reordered", [False, True])
def test_an_index_path_header_edit_keeps_its_reservations_after_restart(tmp_path, monkeypatch,
                                                                       reordered):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    folder = app.paths.folder_for("Statement")
    index_only = folder / "Index.pdf"
    progress_only = folder / "Progress.pdf"
    app.index_csv.append_rows([{"PDF Filename": index_only.name, "PDF Full Path": str(index_only)}])
    app.progress.update("another bill", {"pdf_path": str(progress_only)})
    assert storage.unique_path(folder, index_only.name) != index_only
    path = app.index_csv.path
    with path.open(encoding="utf-8-sig", newline="") as f:
        columns, first = csv.reader(f)
    columns[columns.index("PDF Full Path")] = "My path"
    if reordered:
        for fields in (columns, first):
            fields.reverse()
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([columns, first])
    review = app.paths.manual_review / "Review.pdf"
    app.index_csv.append_rows([{"PDF Filename": review.name, "PDF Full Path": str(review)}])

    sonic._app(tmp_path, monkeypatch, sonic.Page())

    assert storage.unique_path(folder, index_only.name) == folder / "Index (2).pdf"
    assert storage.unique_path(folder, progress_only.name) == folder / "Progress (2).pdf"
    assert storage.unique_path(review.parent, review.name).name == "Review (2).pdf"


def test_a_reordered_receipt_index_reserves_the_path_under_its_edited_heading(tmp_path):
    columns = ["PDF Filename", "PDF Full Path", "Notes"]
    path = tmp_path / "Receipt Index.csv"
    path.write_text("PDF Filename,Notes,My path\n", encoding="utf-8")
    row = {"PDF Filename": "Form.pdf", "PDF Full Path": str(tmp_path / "Form.pdf"), "Notes": "Held"}
    storage.CsvFile(path, columns).append_rows([row])
    assert storage.CsvFile(path, columns)._rows_for_names() == [row]


def test_sharp_s_and_double_s_are_distinct_download_names(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert storage.unique_path(tmp_path, "Strasse.pdf", held={"Straße.pdf"}).name == "Strasse.pdf"


def test_rename_keeps_progress_when_its_stat_is_refused(tmp_path, monkeypatch):
    sonic = fixtures(monkeypatch, "sonic", "test_bills")
    app = sonic._app(tmp_path, monkeypatch, sonic.Page())
    app.progress.update("other bill", {"pdf_path": str(tmp_path / "Other.pdf")})
    before = app.progress.path.read_bytes()
    stat = Path.stat

    def refused(path, *args, **kwargs):
        if path == app.progress.path:
            # Path.exists() treats a bad file descriptor as a missing file.
            raise OSError(errno.EBADF, "stat unavailable")
        return stat(path, *args, **kwargs)

    with monkeypatch.context() as locked:
        locked.setattr(Path, "stat", refused)
        app.progress.refresh_for_rename()
        app.progress.load()
    app.progress.save()
    assert app.progress.path.read_bytes() == before
