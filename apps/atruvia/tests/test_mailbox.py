"""Regression tests for the API path, including real PaperPull stores."""
import base64
from pathlib import Path
import json
import pytest
import atruvia_site as site
from atruvia_mailbox import Mailbox, MailboxError, parse_date
from atruvia_docs import App, Document, build_parser
from paperpull_core.models import State
from pypdf import PdfWriter

class Page:
    url = "https://www.bank.example/services_cloud/portal/webcomp/epostfach/postfach"

def row(holder="one",native="id",day="2024-01-02", section="ARCHIV"):
    return {"holder":holder,"holder_name":"Test "+holder,"item_id":json.dumps(["document",holder,native]),
            "title":"Kontoauszug", "date":day,"account":"account-"+holder,"source":section,"kind":"Kontoauszug"}

def response(rows):
    return {"ok":True,"rows":rows,"summary":dict(customers=len({r["holder"] for r in rows}),
           documents=len(rows),attachments=0,messages=0,text_only_messages=0,other_attachments=0,pages=2)}

def setup_mailbox(monkeypatch, rows):
    m=Mailbox(Page(),site)
    monkeypatch.setattr(m,"execute",lambda op,**kw:response(rows))
    return m

def test_id_is_stable_across_section_and_list_order(monkeypatch):
    a=setup_mailbox(monkeypatch,[row(),row("two")]).collect()
    b=setup_mailbox(monkeypatch,[row("two",section="POSTEINGANG"),row(section="POSTEINGANG")]).collect()
    assert a[0]["document_id"]==b[1]["document_id"]
    assert a[1]["document_id"]==b[0]["document_id"]
    assert a[0]["account_folder"]!=a[1]["account_folder"]
    assert a[0]["mailbox"]!=a[1]["mailbox"]
    assert len({Document(**r).key for r in a})==2

@pytest.mark.parametrize("date,value",[("2024-01-02","2024-01-02"),("2024-06-01T22:30:00Z","2024-06-02"),
    ("2024-12-01T23:30:00Z","2024-12-02"),("31.12.2024","2024-12-31")])
def test_berlin_date(date,value):
    assert parse_date(date)==value

def test_year_scope_is_local(monkeypatch):
    m=setup_mailbox(monkeypatch,[row(native="a"),row(native="b",day="2015-01-01")])
    assert len(m.collect(lambda y:y=="2015"))==1
    assert len(m.rows)==2

def test_unreadable_date_fails_whole_listing(monkeypatch):
    m=setup_mailbox(monkeypatch,[row(),row(native="b",day="unknown")])
    with pytest.raises(MailboxError):
        m.collect()
    assert m.rows is None

def test_different_holder_or_document_cannot_download(monkeypatch,tmp_path):
    m=setup_mailbox(monkeypatch,[row()])
    r=m.collect()[0]
    with pytest.raises(MailboxError):
        m.download(Document(**dict(r,mailbox="other")),tmp_path/"a.pdf")
    with pytest.raises(MailboxError):
        m.download(Document(**dict(r,api_identity=False)),tmp_path/"a.pdf")
    assert not list(tmp_path.iterdir())

def test_bad_pdf_relists_before_individual_failure(monkeypatch,tmp_path):
    m=setup_mailbox(monkeypatch,[row()])
    doc=Document(**m.collect()[0])
    calls=[]
    def exec(op,**kw):
        calls.append(op)
        return response([row()]) if op=="collect" else {"ok":False}
    monkeypatch.setattr(m,"execute",exec)
    assert m.download(doc,tmp_path/"bad.pdf") is False
    assert calls==["download","collect"]
    assert not (tmp_path/"bad.pdf").exists()

def test_bad_pdf_signed_out_on_relist_stops(monkeypatch,tmp_path):
    m=setup_mailbox(monkeypatch,[row()])
    doc=Document(**m.collect()[0])
    def exec(op,**kw):
        if op=="collect":raise site.SessionExpired("expired")
        return {"ok":False}
    monkeypatch.setattr(m,"execute",exec)
    with pytest.raises(site.SessionExpired):
        m.download(doc,tmp_path/"bad.pdf")

def make_app(tmp_path, monkeypatch, *args):
    config=json.loads((Path(__file__).parents[1]/"config.example.json").read_text())
    config.update(base_url="https://www.bank.example",owner="Test",output_dir=str(tmp_path/"out"),profile_dir=str(tmp_path/"profile"),min_pdf_bytes=100,delay_min_seconds=0,delay_max_seconds=0)
    cfg=tmp_path/"config.json"; cfg.write_text(json.dumps(config))
    app=App(build_parser().parse_args(["--config",str(cfg),*args]))
    monkeypatch.setattr(app,"page",lambda:Page())
    monkeypatch.setattr(app,"check_session",lambda p:None)
    monkeypatch.setattr(app,"_on_its_site",lambda:Page())
    monkeypatch.setattr(app,"_delay",lambda:None)
    return app

def test_discover_pilot_native_progress_and_holder_folders(tmp_path,monkeypatch):
    app=make_app(tmp_path,monkeypatch,"--year","2024")
    m=setup_mailbox(monkeypatch,[row("one","same"),row("two","same"),row("three","old","2015-01-01")])
    monkeypatch.setattr(site,"collect_documents",lambda page,keep,config:m.collect(keep))
    assert app.cmd_discover()==2
    assert len(app._select())==2
    pdf=tmp_path/"fixture.pdf"; w=PdfWriter(); w.add_blank_page(width=200,height=200); w.write(pdf)
    monkeypatch.setattr(m,"execute",lambda op,**kwargs:{"ok":True,"data":base64.b64encode(pdf.read_bytes()).decode()})
    monkeypatch.setattr(site,"download_document",lambda p,d,f:m.download(d,f))
    for doc in app._select():
        from atruvia_docs import build_pdf_filename
        filename=build_pdf_filename(doc.date,doc.summary,"",record=doc)
        app.download_one(Page(),doc,filename)
        assert app._already_done(doc)
        saved=Path(doc.pdf_path)
        assert saved.is_file() and saved.parent.name==doc.account_folder
        assert app.progress.get(doc.key)["state"]==State.COMPLETED.value
        saved.unlink()
        assert app._already_done(doc)
    assert len(app.progress.data)==2

def test_resume_requires_api_scan(tmp_path,monkeypatch):
    app=make_app(tmp_path,monkeypatch,"--resume")
    from paperpull_core.run_reporting import ListNotRead
    with pytest.raises(ListNotRead):
        app.cmd_resume()

@pytest.mark.parametrize("snapshot", ["missing", "damaged", "pipe"])
def test_resume_does_not_depend_on_obsolete_scan(tmp_path, monkeypatch, snapshot):
    import os
    app = make_app(tmp_path, monkeypatch, "--resume")
    docs = _listed_docs(app, monkeypatch, [row()])
    scan = app.paths.backups / "atruvia-last-scan.json"
    assert not scan.exists()
    if snapshot == "damaged":
        scan.write_text("invalid json", encoding="utf-8")
    elif snapshot == "pipe":
        if not hasattr(os, "mkfifo"):
            pytest.skip("FIFO is POSIX only")
        os.mkfifo(scan)
    restarted = make_app(tmp_path, monkeypatch, "--resume")
    # The obsolete file must not even be opened; fail fast if a regression
    # would block at the FIFO. A stale complete marker cannot be rewritten.
    read_text = Path.read_text
    def read_regular(path, *args, **kwargs):
        assert path != scan, "Resume attempted to read the obsolete scan"
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", read_regular)
    from paperpull_core import listing
    monkeypatch.setattr(listing, "_write", lambda *args, **kwargs: False)
    pending = []
    monkeypatch.setattr(restarted, "process", lambda batch, **kw: pending.extend(batch))
    restarted.cmd_resume()
    assert [doc.key for doc in pending] == [docs[0].key]
    assert not restarted.progress.data


def test_all_dates_resume_after_scoped_discover(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch)
    raw = [row(native="recent"), row(native="old", day="2015-04-01")]
    all_docs = _listed_docs(app, monkeypatch, raw)
    scoped = make_app(tmp_path, monkeypatch, "--year", "2024")
    assert len(_listed_docs(scoped, monkeypatch, raw)) == 1
    resumed = make_app(tmp_path, monkeypatch, "--resume")
    pending = []
    monkeypatch.setattr(resumed, "process", lambda docs, **kw: pending.extend(docs))
    resumed.cmd_resume()
    assert {d.key for d in pending} == {d.key for d in all_docs}


def test_test_path_guard(tmp_path,monkeypatch):
    monkeypatch.setenv("ATRUVIA_TEST_ROOT",str(tmp_path/"isolated"))
    with pytest.raises(SystemExit,match="outside isolated"):
        make_app(tmp_path,monkeypatch)
    assert not (tmp_path/"out").exists()

def test_disappeared_row_never_downloads_another(monkeypatch,tmp_path):
    m=setup_mailbox(monkeypatch,[row()])
    doc=Document(**m.collect()[0])
    monkeypatch.setattr(m,"execute",lambda op,**kw:response([row(native="different")]) if op=="collect" else pytest.fail("download must not happen"))
    m.fresh()
    assert m.download(doc,tmp_path/"bad.pdf") is False
    assert not (tmp_path/"bad.pdf").exists()

def test_resume_selects_only_pending_new_identity(tmp_path,monkeypatch):
    app=make_app(tmp_path,monkeypatch,"--resume","--year","2024")
    m=setup_mailbox(monkeypatch,[row("one","a"),row("two","b"),row("three","c","2015-01-01")])
    monkeypatch.setattr(site,"collect_documents",lambda page,keep,config:m.collect(keep))
    app.cmd_discover()
    first=app._select()[0]
    app._record(first,State.COMPLETED)
    app.progress.save()
    pending=[]
    monkeypatch.setattr(app,"process",lambda docs,**kw:pending.extend(docs))
    app.cmd_resume()
    assert len(pending)==1 and pending[0].key!=first.key and pending[0].api_identity

def test_output_path_guard_for_config_inside_test_root(tmp_path,monkeypatch):
    root=tmp_path/"isolated";root.mkdir()
    cfg=json.loads((Path(__file__).parents[1]/"config.example.json").read_text())
    cfg.update(base_url="https://www.bank.example",owner="Test",output_dir=str(tmp_path/"prod"),profile_dir=str(root/"profile"))
    path=root/"config.json";path.write_text(json.dumps(cfg))
    monkeypatch.setenv("ATRUVIA_TEST_ROOT",str(root))
    with pytest.raises(SystemExit,match="outside isolated"):
        App(build_parser().parse_args(["--config",str(path)]))
    assert not (tmp_path/"prod").exists()


def test_aliases_keep_stable_ids_and_distinct_folders(monkeypatch):
    from atruvia_mailbox import digest
    raw = [dict(row(h), holder_name="") for h in ("one", "two", "three")]
    m = setup_mailbox(monkeypatch, raw)
    old = m.fresh()
    tags = {h: digest(site.ALLOWED_HOSTS[0], h)[:16] for h in ("one", "two")}
    m.config["mailbox_names"] = {tag: "Identischer sehr langer Name für beide" for tag in tags.values()}
    new = m.fresh()
    assert old.keys() == new.keys()
    assert len({r["account_folder"] for r in new.values()}) == 3
    for k, r in new.items():
        if r["mailbox"] in tags:
            assert tags[r["mailbox"]] in r["account_folder"]
            assert r["account"].startswith("Identischer")
        else:
            assert r["account_folder"] == old[k]["account_folder"]


@pytest.mark.parametrize("aliases", [[], {"not-a-tag": "Name"}, {"a"*16: "../\nName"}, {"a"*16: 42}])
def test_invalid_alias_rejected_before_fetch(monkeypatch, aliases):
    m = Mailbox(Page(), site, {"mailbox_names": aliases})
    monkeypatch.setattr(m, "execute", lambda *a, **k: pytest.fail("must not fetch"))
    with pytest.raises(MailboxError):
        m.fresh()


@pytest.mark.parametrize("source", ["alias", "automatic"])
def test_upgrade_rename_without_download_or_identity_change(tmp_path, monkeypatch, source):
    from atruvia_mailbox import digest
    from paperpull_core.storage import set_filename_patterns
    from atruvia_docs import build_pdf_filename
    app = make_app(tmp_path, monkeypatch)
    raw = [dict(row(h, n), holder_name="") for h, n in (("one","a"),("one","b"),("two","a"))]
    m = setup_mailbox(monkeypatch, raw)
    monkeypatch.setattr(site, "collect_documents", lambda page, keep, config: m.collect(keep))
    set_filename_patterns({"filename_pattern": ""})
    assert app.cmd_discover() == 3
    pdf = tmp_path / "fixture.pdf"
    w = PdfWriter(); w.add_blank_page(width=200,height=200); w.write(pdf)
    monkeypatch.setattr(m,"execute",lambda op,**kw: response(raw) if op=="collect" else
                        {"ok":True,"data":base64.b64encode(pdf.read_bytes()).decode()})
    monkeypatch.setattr(site,"download_document",lambda p,d,f:m.download(d,f))
    for doc in app._select():
        app.download_one(Page(),doc,build_pdf_filename(doc.date,doc.summary,"",record=doc))
    before = {k: v["pdf_path"] for k,v in app.progress.data.items()}
    assert len(set(before.values())) == 3
    assert all("Atruvia" in Path(p).name for p in before.values())
    if source == "alias":
        m.config["mailbox_names"] = {digest(site.ALLOWED_HOSTS[0],h)[:16]: "Name "+h for h in ("one","two")}
    else:
        for r in raw:
            r["holder_name"] = "Name "+r["holder"]
    set_filename_patterns(app.config)
    assert app.cmd_discover() == 0
    monkeypatch.setattr(site,"download_document",lambda *a: pytest.fail("must not download"))
    app.cmd_rename()
    assert all(Path(p).is_file() for p in before.values())
    app.args.apply = True
    app.cmd_rename()
    after = {k: v["pdf_path"] for k,v in app.progress.data.items()}
    assert before.keys() == after.keys()
    assert len(set(after.values())) == 3
    assert all(Path(p).is_file() and "Atruvia" not in Path(p).name and "Name " in Path(p).parent.name for p in after.values())
    assert all(not Path(p).exists() for p in before.values())
    assert {r["PDF Full Path"] for r in app.index_csv.read_all()} == set(after.values())
    assert all(app._already_done(doc) for doc in app._select())
    app.cmd_rename()
    assert after == {k:v["pdf_path"] for k,v in app.progress.data.items()}


def _fixture_pdf(width):
    import io
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=200)
    writer.write(buf)
    return buf.getvalue()


def _download_fixture(app, doc, monkeypatch, content):
    from atruvia_docs import build_pdf_filename

    def capture(_page, _doc, target):
        target.write_bytes(content)
        return True

    monkeypatch.setattr(site, "download_document", capture)
    app.download_one(Page(), doc, build_pdf_filename(doc.date, doc.summary, "", record=doc))
    return Path(doc.pdf_path)


def _listed_docs(app, monkeypatch, raw):
    mailbox = setup_mailbox(monkeypatch, raw)
    monkeypatch.setattr(site, "collect_documents", lambda page, keep, config: mailbox.collect(keep))
    app.cmd_discover()
    return app._select()


def test_old_download_again_copies_keep_mailbox_and_names(tmp_path, monkeypatch):
    from paperpull_core.storage import set_filename_patterns

    app = make_app(tmp_path, monkeypatch)
    raw = [row("one", "a"), row("one", "b"), row("two", "a")]
    docs = _listed_docs(app, monkeypatch, raw)
    assert len(docs) == 3
    set_filename_patterns({"filename_pattern": "{date:yyyy-mm-dd} {provider} {summary}"})
    # Two distinct documents with identical titles in the same mailbox,
    # and one in a different mailbox; the second is downloaded three times.
    one, two, foreign = (next(d for d in docs if d.mailbox == "one" and
                               json.loads(json.loads(d.document_id)[1])[-1] == "a"),
                         next(d for d in docs if d.mailbox == "one" and
                               json.loads(json.loads(d.document_id)[1])[-1] == "b"),
                         next(d for d in docs if d.mailbox == "two"))
    payloads = {i: _fixture_pdf(200 + i) for i in range(5)}
    before = {}
    for i, doc in enumerate((one, two, foreign, two, two)):
        # Each download starts from the native listing in a fresh App,
        # so the earlier copy claims must survive on disk between runs.
        app = make_app(tmp_path, monkeypatch)
        set_filename_patterns({"filename_pattern": "{date:yyyy-mm-dd} {provider} {summary}"})
        _listed_docs(app, monkeypatch, raw)
        fresh = Document.from_dict(app.discovery.get(doc.key))
        before[i] = _download_fixture(app, fresh, monkeypatch, payloads[i])
    assert len(set(before.values())) == 5
    assert {e["file"] for e in app.progress.get(two.key)["invoices"]} == {
        str(before[1]), str(before[3])}
    assert not app.progress.get(one.key).get("invoices")
    assert not app.progress.get(foreign.key).get("invoices")
    app.args.apply = True
    set_filename_patterns(app.config)
    monkeypatch.setattr(site, "download_document", lambda *a: pytest.fail("Rename must not fetch"))
    app.cmd_rename()
    rows = app.index_csv.read_all()
    paths = {Path(r["PDF Full Path"]).read_bytes(): Path(r["PDF Full Path"]) for r in rows}
    assert set(paths) == set(payloads.values())
    assert len(rows) == 5
    assert all("Atruvia" not in p.name for p in paths.values())
    for i in (0, 1, 3, 4):
        assert paths[payloads[i]].parent.name == one.account_folder
    assert paths[payloads[2]].parent.name == foreign.account_folder
    assert {e["file"] for e in app.progress.get(two.key)["invoices"]} == {
        str(paths[payloads[1]]), str(paths[payloads[3]])}
    assert app.progress.get(two.key)["pdf_path"] == str(paths[payloads[4]])
    app.cmd_rename()
    assert {Path(r["PDF Full Path"]) for r in app.index_csv.read_all()} == set(paths.values())
    assert len(app.progress.data) == 3
    assert all(app._already_done(d) for d in docs)


def test_restore_same_path_does_not_create_extra_copy_record(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    path = _download_fixture(app, doc, monkeypatch, _fixture_pdf(200))
    path.unlink()
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    replacement = _download_fixture(app, doc, monkeypatch, _fixture_pdf(201))
    assert replacement == path
    assert not app.progress.get(doc.key).get("invoices")
    assert replacement.is_file()


def test_failed_repeat_keeps_saved_copy_paths(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    first = _download_fixture(app, Document.from_dict(doc.to_dict()), monkeypatch, _fixture_pdf(200))
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    second = _download_fixture(app, Document.from_dict(doc.to_dict()), monkeypatch, _fixture_pdf(201))
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    monkeypatch.setattr(site, "download_document", lambda *a: False)
    from atruvia_docs import build_pdf_filename
    app.download_one(Page(), doc, build_pdf_filename(doc.date, doc.summary, "", record=doc))
    rec = app.progress.get(doc.key)
    assert rec["downloaded_ok"] and rec["pdf_path"] == str(second)
    assert rec["invoices"] == [{"file": str(first), "kept": True}]
    assert first.is_file() and second.is_file()


def test_repeat_invalid_copy_left_at_deleted_saved_path_is_not_completed(tmp_path, monkeypatch):
    from paperpull_core import shared_folder

    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    saved = _download_fixture(app, doc, monkeypatch, _fixture_pdf(200))
    saved.unlink()

    app = make_app(tmp_path, monkeypatch, "--redownload")
    doc = _listed_docs(app, monkeypatch, [row()])[0]

    def refused(*a, **k):
        raise OSError("test failure")

    monkeypatch.setattr(shared_folder, "move_to_review", refused)
    assert _download_fixture(app, doc, monkeypatch, b"not a valid PDF") == saved
    rec = app.progress.get(doc.key)
    assert rec["state"] == State.NEEDS_MANUAL_REVIEW.value
    assert not rec["downloaded_ok"]
    plain = make_app(tmp_path, monkeypatch)
    assert not plain._already_done(Document.from_dict(plain.discovery.get(doc.key)))


def test_manual_review_collision_preserves_occupied_target(tmp_path, monkeypatch):
    from paperpull_core import shared_folder

    if not hasattr(shared_folder, "move_to_review"):
        pytest.skip("This collision retry uses the current upstream core")
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    mover = shared_folder.move_to_review
    occupied = []

    def collision(src, target, *args, **kwargs):
        # A file arrives after unique_path's selection and before the move.
        target.write_bytes(b"already here")
        occupied.append(target)
        return mover(src, target, *args, **kwargs)

    monkeypatch.setattr(shared_folder, "move_to_review", collision)
    invalid = b"not a valid PDF"
    saved = _download_fixture(app, doc, monkeypatch, invalid)
    assert len(occupied) == 1
    assert occupied[0].read_bytes() == b"already here"
    assert saved != occupied[0] and saved.read_bytes() == invalid
    assert saved.parent == app.paths.manual_review / doc.account_folder
    rec = app.progress.get(doc.key)
    assert rec["state"] == State.NEEDS_MANUAL_REVIEW.value
    assert rec["pdf_path"] == str(saved) and not rec["downloaded_ok"]
    assert app.stats["manual_review"] == 1


def test_manual_review_move_failure_reports_original_path(tmp_path, monkeypatch, capsys):
    from paperpull_core import shared_folder

    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]

    def refused(*a, **k):
        raise OSError("test failure")

    monkeypatch.setattr(shared_folder, "move_to_review", refused, raising=False)
    saved = _download_fixture(app, doc, monkeypatch, b"not a valid PDF")
    assert saved.parent.name == doc.account_folder
    assert app.paths.manual_review not in saved.parents
    assert saved.read_bytes() == b"not a valid PDF"
    assert app.progress.get(doc.key)["pdf_path"] == str(saved)
    assert app.progress.get(doc.key)["state"] == State.NEEDS_MANUAL_REVIEW.value
    assert "flagged for Manual Review in place" in capsys.readouterr().out


def test_manual_review_source_change_stops_instead_of_claiming_file(tmp_path, monkeypatch):
    from paperpull_core import shared_folder

    if not hasattr(shared_folder, "ReviewSourceChanged"):
        pytest.skip("Current upstream core has the source-change exception")
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]

    def changed(*args, **kwargs):
        raise shared_folder.ReviewSourceChanged()

    monkeypatch.setattr(shared_folder, "move_to_review", changed)
    with pytest.raises(MailboxError, match="Review source changed"):
        _download_fixture(app, doc, monkeypatch, b"not a valid PDF")
    rec = app.progress.get(doc.key)
    assert rec["state"] == State.PDF_SAVED.value and not rec["downloaded_ok"]


def test_manual_review_server_link_out_stops_before_writing(tmp_path, monkeypatch):
    from paperpull_core import shared_folder

    if not hasattr(shared_folder, "move_to_review"):
        pytest.skip("Current upstream core review-move path")
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    outside = tmp_path / "outside"
    outside.mkdir()
    link = app.paths.manual_review / doc.account_folder
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable")
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(app.paths.root))
    with pytest.raises(shared_folder.LeadsOut):
        _download_fixture(app, doc, monkeypatch, b"not a valid PDF")
    assert not list(outside.iterdir())
    rec = app.progress.get(doc.key)
    assert rec["state"] == State.PDF_SAVED.value and not rec["downloaded_ok"]
    assert app.paths.manual_review not in Path(rec["pdf_path"]).parents


def test_collision_after_fetch_keeps_existing_pdf(tmp_path, monkeypatch):
    m = setup_mailbox(monkeypatch, [row()])
    doc = Document(**m.collect()[0])
    destination = tmp_path / "chosen.pdf"
    original = _fixture_pdf(200)
    replacement = _fixture_pdf(300)
    def fetch(op, **kwargs):
        assert op == "download"
        destination.write_bytes(original)
        return {"ok": True, "data": base64.b64encode(replacement).decode()}
    monkeypatch.setattr(m, "execute", fetch)
    assert not m.download(doc, destination)
    assert destination.read_bytes() == original
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize("name", ["", "Changed test name"])
def test_resume_uses_identity_not_holder_folder(tmp_path, monkeypatch, name):
    m = setup_mailbox(monkeypatch, [row()])
    doc = Document(**m.collect()[0])
    raw = dict(row(), holder_name=name)
    pdf = _fixture_pdf(200)
    monkeypatch.setattr(m, "execute", lambda op, **kw: response([raw]) if op == "collect"
                        else {"ok": True, "data": base64.b64encode(pdf).decode()})
    m.fresh()
    assert m.rows[doc.document_id]["account_folder"] != doc.account_folder
    path = tmp_path / doc.account_folder / "saved.pdf"
    assert m.download(doc, path)
    assert path.read_bytes() == pdf


@pytest.mark.parametrize("title,kind,category", [
    ("Abrechnung Kauf", "Wertpapierdokument", "Securities Document"),
    ("Kosteninformation", "Wertpapierdokument", "Securities Document"),
    ("Kosteninformation", "unknown", "Message"),
    ("Freistellungsauftrag", "Steuerdokument", "Tax Document"),
    ("Kreditkartenabrechnung", "Kreditkarte", "Credit Card Statement"),
])
def test_bank_category_wins(tmp_path, monkeypatch, title, kind, category):
    app = make_app(tmp_path, monkeypatch)
    docs = _listed_docs(app, monkeypatch, [dict(row(), title=title, kind=kind)])
    assert len(docs) == 1 and docs[0].category == category


def test_unmatched_private_title_not_in_filename_or_output(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, monkeypatch)
    title = "Tagesgeld PRIVATE-NAME DE00000000000000000000 12345 EUR"
    docs = _listed_docs(app, monkeypatch, [dict(row(), title=title, kind="Mitteilung")])
    doc = docs[0]
    assert app.discovery.get(doc.key)["title"] == title
    assert doc.summary == "Mitteilung"
    # A previous release may have put the original title into discovery.
    doc.summary = title
    monkeypatch.setattr(site, "download_document", lambda page, d, p: (p.write_bytes(_fixture_pdf(200)) > 0))
    app.process([doc])
    app._pilot_report([doc])
    assert Path(doc.pdf_path).name == "2024-01-02 Mitteilung.pdf"
    assert app.progress.get(doc.key)["title"] == title
    said = capsys.readouterr().out
    assert "PRIVATE-NAME" not in said and "DE000000" not in said and "12345 EUR" not in said


def test_legacy_never_saved_marker_retries_after_restart(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch)
    docs = _listed_docs(app, monkeypatch, [row(native="legacy"), row(native="completed")])
    old = next(d for d in docs if "legacy" in d.document_id)
    good = next(d for d in docs if "completed" in d.document_id)
    app.progress.update(old.key, dict(old.to_dict(), state=State.COMPLETED.value,
                        downloaded_ok=True, notes="Verified duplicate PDF"))
    app.progress.update(good.key, dict(good.to_dict(), state=State.COMPLETED.value,
                        downloaded_ok=True, notes="Downloaded"))
    resumed = make_app(tmp_path, monkeypatch, "--resume")
    assert not resumed._already_done(old)
    assert resumed._already_done(good)
    # A failed retry must not be held as a previously saved copy.
    resumed._record(old, State.FAILED)
    assert not resumed.progress.get(old.key)["downloaded_ok"]
    assert resumed.progress.get(old.key)["state"] == State.FAILED.value


def test_invalid_alias_has_own_setup_error(tmp_path, monkeypatch, capsys):
    from atruvia_docs import main
    app = make_app(tmp_path, monkeypatch)
    cfg = tmp_path / "config.json"
    config = json.loads(cfg.read_text())
    config["mailbox_names"] = {"private-invalid-tag": "PRIVATE-NAME"}
    cfg.write_text(json.dumps(config))
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(cfg), "--open-browser"])
    from paperpull_core.run_reporting import NOTHING_OPENED
    assert exc.value.code == NOTHING_OPENED
    said = capsys.readouterr().out
    assert "mailbox_names" in said
    assert "PRIVATE-NAME" not in said and "private-invalid-tag" not in said


def test_manual_review_without_new_core_helper_keeps_and_flags(tmp_path, monkeypatch):
    from paperpull_core import shared_folder
    app = make_app(tmp_path, monkeypatch)
    doc = _listed_docs(app, monkeypatch, [row()])[0]
    monkeypatch.delattr(shared_folder, "move_to_review", raising=False)
    monkeypatch.delattr(shared_folder, "ReviewSourceChanged", raising=False)
    saved = _download_fixture(app, doc, monkeypatch, b"not a valid PDF")
    assert saved.read_bytes() == b"not a valid PDF"
    assert app.progress.get(doc.key)["state"] == State.NEEDS_MANUAL_REVIEW.value
    assert not app.progress.get(doc.key)["downloaded_ok"]


@pytest.mark.parametrize("outcome", ["saved", "not_placed"])
def test_native_delivery_contract(tmp_path, monkeypatch, outcome):
    from paperpull_core import delivery, testkit
    app = make_app(tmp_path, monkeypatch)
    m = setup_mailbox(monkeypatch, [row()])
    monkeypatch.setattr(site, "collect_documents", lambda page, keep, config: m.collect(keep))
    app.cmd_discover()
    pdf = _fixture_pdf(200)
    monkeypatch.setattr(m, "execute", lambda op, **kw: {"ok": True, "data": base64.b64encode(pdf).decode()})
    monkeypatch.setattr(site, "download_document", lambda p, d, f: m.download(d, f))
    saved = outcome == "saved"
    strict = testkit.StrictDelivery(delivery.SAVED if saved else delivery.NOT_PLACED).install(monkeypatch)
    doc = app._select()[0]
    app.process([doc])
    assert [call.name for call in strict.calls] == ["place"]
    assert strict.calls[0].arguments["data"] == pdf
    assert len(list(app.paths.root.rglob("*.pdf"))) == int(saved)
    assert app._already_done(doc) is saved
    assert app.progress.get(doc.key)["state"] == (State.COMPLETED.value if saved else State.FAILED.value)


def test_delivery_server_link_out_cannot_create_a_child_directory(tmp_path, monkeypatch):
    from paperpull_core import shared_folder
    m = setup_mailbox(monkeypatch, [row()])
    doc = Document(**m.collect()[0])
    root = tmp_path / "out"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable")
    pdf = _fixture_pdf(200)
    monkeypatch.setattr(m, "execute", lambda op, **kw: {
        "ok": True, "data": base64.b64encode(pdf).decode()})
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(root))
    with pytest.raises(shared_folder.LeadsOut):
        m.download(doc, link / "child" / "file.pdf")
    assert not list(outside.iterdir())
