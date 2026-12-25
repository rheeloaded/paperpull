"""Bank identity regression using the App, native histories and fixtures."""
import json
from pathlib import Path

import pytest

from atruvia_docs import App, Document, build_parser, check_history_bank
from atruvia_mailbox import Mailbox, MailboxError
import atruvia_site as site
from paperpull_core.models import State
from paperpull_core.run_reporting import NOTHING_OPENED
from paperpull_core.storage import on_provider_site
from storage import SPEC

BANK_A = "https://www.bank.example"
BANK_B = "https://www.example-bank.de"
SOURCE = Path(__file__).resolve().parents[1]
ROW = dict(holder="123", holder_name="Test", item_id=json.dumps(["document", "123", "456"]),
           title="Kontoauszug", date="2024-01-02", account="account", source="ARCHIV",
           kind="Kontoauszug")


def cfg_for(tmp_path, bank=BANK_A):
    cfg = json.loads((SOURCE / "config.example.json").read_text())
    cfg.update(base_url=bank, owner="Test", output_dir=str(tmp_path / "out"),
               profile_dir=str(tmp_path / "profile"))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return path


def run_app(path):
    return App(build_parser().parse_args(["--config", str(path), "--discover"]))


def record_for(bank, monkeypatch):
    site.configure(bank)
    mailbox = Mailbox(object(), site)
    monkeypatch.setattr(mailbox, "execute", lambda *a, **k: dict(
        ok=True, rows=[ROW], summary=dict(customers=1, documents=1, attachments=0,
        messages=0, text_only_messages=0, other_attachments=0, pages=1)))
    doc = Document(**mailbox.collect()[0])
    doc.state = State.COMPLETED.value
    doc.downloaded_ok = True
    return doc


@pytest.mark.parametrize("filename", ["progress.json", "discovery.json"])
def test_bank_switch_refused_without_history_write(tmp_path, monkeypatch, filename):
    doc = record_for(BANK_A, monkeypatch)
    cfg = cfg_for(tmp_path, BANK_B)
    out = tmp_path / "out"
    out.mkdir()
    history = out / filename
    history.write_text(json.dumps({doc.key: doc.to_dict()}))
    before = history.read_bytes()
    with pytest.raises(SystemExit, match="another or unconfirmed bank"):
        run_app(cfg)
    assert history.read_bytes() == before
    assert set(out.iterdir()) == {history}
    assert not (tmp_path / "profile").exists()


def test_old_same_bank_ids_remain_usable(tmp_path, monkeypatch):
    doc = record_for(BANK_A, monkeypatch)
    cfg = cfg_for(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "progress.json").write_text(json.dumps({doc.key: doc.to_dict()}))
    app = run_app(cfg)
    assert app._already_done(doc)
    assert app.progress.get(doc.key)["bank"] == "www.bank.example"
    assert doc.key == "atruvia:" + doc.document_id


def test_native_key_and_bank_must_agree(monkeypatch):
    doc = record_for(BANK_B, monkeypatch)
    rec = dict(doc.to_dict(), bank="www.bank.example")
    with pytest.raises(SystemExit, match="inconsistent bank identity"):
        check_history_bank({doc.key: rec}, "www.bank.example")


@pytest.mark.parametrize("record", [None, {}, {"bank": ""}, {"bank": "foreign.example"}])
def test_unconfirmed_legacy_history_refused(record):
    with pytest.raises(SystemExit, match="another or unconfirmed bank"):
        check_history_bank({"legacy:0": record}, "www.bank.example")


def test_matching_legacy_bank_retained_without_claiming_native_id():
    check_history_bank({"legacy:0": {"bank": "www.bank.example", "api_identity": False}},
                       "www.bank.example")


def test_same_native_id_two_banks_never_same_document(monkeypatch, tmp_path):
    a = record_for(BANK_A, monkeypatch)
    b = record_for(BANK_B, monkeypatch)
    assert a.key != b.key and a.account_folder != b.account_folder
    mailbox = Mailbox(object(), site)
    monkeypatch.setattr(mailbox, "execute", lambda *a, **k: pytest.fail("foreign fetch"))
    with pytest.raises(MailboxError, match="foreign identity"):
        mailbox.download(a, tmp_path / "fixture.pdf")
    assert not (tmp_path / "fixture.pdf").exists()


def test_empty_example_refuses_before_creating_output(tmp_path):
    cfg = cfg_for(tmp_path, "")
    with pytest.raises(SystemExit, match="base_url"):
        run_app(cfg)
    assert not (tmp_path / "out").exists()


def test_workspace_bank_address_unchanged_under_server():
    assert SPEC.slug == "atruvia" and SPEC.provider == "Atruvia"
    domains = SPEC.url_settings["base_url"]
    assert domains == ("rb-kirchweihtal.de",)
    assert on_provider_site("https://www.rb-kirchweihtal.de", domains)
    assert not on_provider_site(BANK_A, domains)
    assert not on_provider_site(BANK_B, domains)


@pytest.mark.parametrize("bank", ["", "http://secret-account.example", "https://example-bank.de/?session=secret"])
@pytest.mark.parametrize("name", ["config.json", "config.private-label.json"])
def test_open_browser_without_valid_bank_reports_nothing_opened(tmp_path, monkeypatch, capsys, bank, name):
    from atruvia_docs import main

    cfg = cfg_for(tmp_path, bank)
    target = tmp_path / name
    if cfg != target:
        cfg.rename(target)
    before = target.read_bytes()
    monkeypatch.setattr("atruvia_docs.browser_launcher.open_signin_browser",
                        lambda *a, **k: pytest.fail("browser opened"))
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(target), "--open-browser"])
    assert exc.value.code == NOTHING_OPENED
    said = capsys.readouterr().out
    assert "base_url" in said and "config.json" in said and "config.<label>.json" in said
    assert "https://www.example-bank.de" in said
    assert "secret" not in said and "private-label" not in said
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "profile").exists()
    assert target.read_bytes() == before


@pytest.mark.parametrize("field,value,reason", [
    ("bank", 5, "another or unconfirmed bank"),
    ("bank", {"broken": "text"}, "another or unconfirmed bank"),
    ("document_id", ["not", "an id"], "inconsistent bank identity"),
    ("document_id", '["foreign.example","id"]', "inconsistent bank identity"),
])
def test_rename_refuses_damaged_identity_without_moving_pdf(tmp_path, monkeypatch,
                                                           field, value, reason):
    doc = record_for(BANK_A, monkeypatch)
    cfg = cfg_for(tmp_path)
    out = tmp_path / "out"
    folder = out / "Kontoauszuege" / doc.account_folder
    folder.mkdir(parents=True)
    pdf = folder / "old name.pdf"
    contents = b"%PDF-1.4\n% synthetic document\n%%EOF\n"
    pdf.write_bytes(contents)
    doc.pdf_path, doc.pdf_filename = str(pdf), pdf.name
    history = out / "progress.json"
    rec = dict(doc.to_dict(), **{field: value})
    history.write_text(json.dumps({doc.key: rec}), encoding="utf-8")
    index = out / "Atruvia Document Index.csv"
    index.write_text("PDF Filename,PDF Full Path\nold name.pdf," + str(pdf) + "\n",
                     encoding="utf-8")
    before = history.read_bytes(), index.read_bytes()
    args = build_parser().parse_args(["--config", str(cfg), "--rename", "--apply"])
    with pytest.raises(SystemExit, match=reason):
        App(args)
    assert (history.read_bytes(), index.read_bytes()) == before
    assert list(folder.iterdir()) == [pdf]
    assert pdf.read_bytes() == contents


def test_minimal_native_history_reopens_only_under_its_bank(tmp_path, monkeypatch):
    # The export already carries the exact key; no extra native/customer ID
    # or bank fields are needed in the record itself.
    doc = record_for(BANK_A, monkeypatch)
    cfg = cfg_for(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    history = out / "progress.json"
    cut = {"state": State.COMPLETED.value, "downloaded_ok": True,
           "pdf_path": "", "notes": ""}
    history.write_text(json.dumps({doc.key: cut}), encoding="utf-8")
    before = history.read_bytes()
    app = run_app(cfg)
    assert app._already_done(doc)
    assert app.progress.get(doc.key) == cut
    cfg_for(tmp_path, BANK_B)
    with pytest.raises(SystemExit, match="another or unconfirmed bank"):
        run_app(cfg)
    assert history.read_bytes() == before


@pytest.mark.parametrize("key,extra", [
    ('atruvia:["www.bank.example",42]', {}),
    ('atruvia:broken', {}),
    ('atruvia:["www.bank.example","not-a-native-id"]', {}),
    ('atruvia:["foreign.example","id"]', {}),
    ('atruvia:["www.bank.example","id"]', {"document_id": '["foreign.example","id"]'}),
    ('atruvia:["www.bank.example","id"]', {"bank": ""}),
])
def test_minimal_history_still_refuses_inconsistent_or_unconfirmed_bank(key, extra):
    record = dict({"state": State.COMPLETED.value, "downloaded_ok": True}, **extra)
    with pytest.raises(SystemExit, match="another or unconfirmed bank|inconsistent bank identity"):
        check_history_bank({key: record}, "www.bank.example")
