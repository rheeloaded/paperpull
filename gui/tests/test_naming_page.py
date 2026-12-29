"""The File names page (#50).

It reads an app's records to preview with and writes a pattern into
config. These pin down that it previews what a run would build, writes
only where it was asked, keeps a copy of what it replaced, refuses a
pattern that cannot be used, and writes nothing in the sample.

The endpoints are called directly, the way the rest of this suite does.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
pytest.importorskip("fastapi")
from fastapi import HTTPException            # noqa: E402

naming = app_module._naming()
if naming is None:
    pytest.skip("the core is not beside the panel", allow_module_level=True)


class _Req:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def make_install(root: Path, folder: str, provider: str, kind: str,
                 records=None, config=None, extra_configs=None):
    d = root / "apps" / folder
    out = root / "out" / folder
    d.mkdir(parents=True)
    out.mkdir(parents=True)
    script = provider.lower() + ("_receipts.py" if kind == "RECEIPT" else "_docs.py")
    (d / script).write_text("", encoding="utf-8")
    (d / "storage.py").write_text(
        "SPEC = AppSpec(provider=%r, kind=%s)\n" % (provider, kind), encoding="utf-8")
    cfg = {"output_dir": str(out)}
    cfg.update(config or {})
    (d / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    (d / "config.example.json").write_text("{}", encoding="utf-8")
    for name, extra in (extra_configs or {}).items():
        (d / name).write_text(json.dumps(extra), encoding="utf-8")
    if records is not None:
        (out / "progress.json").write_text(
            json.dumps({str(i): r for i, r in enumerate(records)}), encoding="utf-8")
    return d


RECEIPTS = [
    {"purchase_date": "2026-01-05", "summary": "Paper towels", "order_number": "111",
     "total": "12.00", "pdf_filename": "2026-01-05 Target Paper Towels Receipt.pdf"},
    {"purchase_date": "2026-03-09", "summary": "Coffee", "order_number": "333",
     "pdf_filename": "2026-03-09 Target Coffee Receipt.pdf"},
    {"purchase_date": "2026-02-01", "summary": "Soap", "order_number": "222",
     "pdf_filename": "2026-02-01 Target Soap Receipt.pdf"},
    {"purchase_date": "2025-12-01", "summary": "Old", "order_number": "000",
     "pdf_filename": "2025-12-01 Target Old Receipt.pdf"},
    {"purchase_date": "2026-04-01", "summary": "Never saved", "order_number": "444"},
]


@pytest.fixture
def apps(tmp_path, monkeypatch):
    target = make_install(tmp_path, "Target Receipts", "Target", "RECEIPT",
                          records=RECEIPTS, config={"owner": "Sam"},
                          extra_configs={"config.partner.json": {"owner": "Alex"}})
    walmart = make_install(tmp_path, "Walmart Receipts", "Walmart", "RECEIPT")
    chase = make_install(tmp_path, "Chase Statements", "Chase", "DOCUMENT",
                         records=[{"date": "2026-02-28", "summary": "Checking",
                                   "category": "Statement", "account": "x1234",
                                   "pdf_filename": "2026-02-28 Chase Checking.pdf"}])
    found = {"target": target, "walmart": walmart, "chase": chase}
    monkeypatch.setattr(app_module, "discover_apps",
                        lambda: {k: {"dir": str(v)} for k, v in found.items()})
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    return found


def cfg(d: Path, name="config.json"):
    return json.loads((d / name).read_text(encoding="utf-8"))


def preview(body):
    return asyncio.run(app_module.api_naming_preview(_Req(body)))


def save(body):
    return asyncio.run(app_module.api_naming_save(_Req(body)))


# -- reading -------------------------------------------------------------------

def test_the_page_knows_the_app_its_kind_and_what_it_fills(apps):
    d = app_module.api_naming("target")
    assert d["available"] is True
    assert d["kind"] == "receipts"
    assert d["provider"] == "Target"
    assert d["shared"] == "" and d["own"] == ""
    assert d["fill"]["records"] == 5
    assert d["fill"]["filled"]["number"] == 5
    assert d["fill"]["filled"]["total"] == 1
    assert d["fill"]["filled"]["store"] == 0


def test_a_statements_app_is_a_statements_app(apps):
    assert app_module.api_naming("chase")["kind"] == "statements"


def test_an_app_with_no_records_yet_still_opens(apps):
    d = app_module.api_naming("walmart")
    assert d["fill"]["records"] == 0


def test_an_unknown_app_is_refused(apps):
    with pytest.raises(HTTPException) as e:
        app_module.api_naming("nobody")
    assert e.value.status_code == 404


def test_the_fill_rates_are_counts_and_never_a_value(apps):
    text = json.dumps(app_module.api_naming("target")["fill"])
    for r in RECEIPTS:
        for v in r.values():
            assert v not in text or v.isdigit()


def test_records_are_found_under_a_relative_output_dir(tmp_path, monkeypatch):
    d = make_install(tmp_path, "Gap Receipts", "Gap", "RECEIPT",
                     config={"output_dir": "archive"})
    (d / "archive").mkdir()
    (d / "archive" / "progress.json").write_text(
        json.dumps({"a": RECEIPTS[0]}), encoding="utf-8")
    monkeypatch.setattr(app_module, "discover_apps", lambda: {"gap": {"dir": str(d)}})
    assert app_module.api_naming("gap")["fill"]["records"] == 1


# -- previewing ----------------------------------------------------------------

def test_the_preview_is_the_three_newest_saved_files(apps):
    names = preview({"app": "target", "pattern": ""})["names"]
    assert [n["current"] for n in names] == [
        "2026-03-09 Target Coffee Receipt.pdf",
        "2026-02-01 Target Soap Receipt.pdf",
        "2026-01-05 Target Paper Towels Receipt.pdf"]
    assert all(n["new"] == n["current"] for n in names)


def test_the_preview_is_what_a_run_would_build(apps):
    names = preview({"app": "target",
                     "pattern": "{date:yyyymmdd} - {provider}[ -- {number}]"})["names"]
    assert names[0]["new"] == "20260309 - Target -- 333.pdf"


def test_the_preview_uses_the_configured_owner(apps):
    names = preview({"app": "target", "pattern": "{owner} {date}"})["names"]
    assert names[0]["new"] == "Sam 2026-03-09.pdf"


def test_a_statement_previews_its_category_as_its_kind(apps):
    names = preview({"app": "chase", "pattern": "{date} {provider} {account} {kind}"})["names"]
    assert names[0]["new"] == "2026-02-28 Chase x1234 Statement.pdf"


def test_a_broken_pattern_says_what_is_wrong_and_changes_nothing(apps):
    d = preview({"app": "target", "pattern": "{date} {nosuchfield}"})
    assert d["problem"] and "nosuchfield" in d["problem"]
    assert all(n["new"] == n["current"] for n in d["names"])


# -- folders from a pattern (#101) ---------------------------------------------

def test_a_pattern_with_folders_previews_them(apps):
    d = preview({"app": "chase", "pattern": "{provider}/{account}/{date} {kind}"})
    assert d["problem"] is None
    assert d["names"][0]["new"] == "Chase/x1234/2026-02-28 Statement.pdf"


def test_a_file_in_folders_previews_where_it_is_now(tmp_path, monkeypatch):
    """The newest files now are shown with the folders a pattern filed them
    in, inside the folder of their kind, and the default, which names no
    folder, shows each going back to the folder of its kind."""
    out = tmp_path / "out" / "Chase Statements"
    name = "2026-02-28 Chase Checking.pdf"
    where = out / "Statements" / "Chase" / "2026" / name
    d = make_install(tmp_path, "Chase Statements", "Chase", "DOCUMENT", records=[
        {"date": "2026-02-28", "summary": "Checking", "category": "Statement",
         "pdf_filename": name, "pdf_path": str(where)},
        {"date": "2026-01-31", "summary": "Checking", "category": "Statement",
         "pdf_filename": "flat.pdf", "pdf_path": str(out / "Statements" / "flat.pdf")},
        {"date": "2025-12-31", "summary": "Checking", "category": "Statement",
         "pdf_filename": "elsewhere.pdf", "pdf_path": str(tmp_path / "x" / "y" / "elsewhere.pdf")}])
    monkeypatch.setattr(app_module, "discover_apps", lambda: {"chase": {"dir": str(d)}})
    names = preview({"app": "chase", "pattern": ""})["names"]
    assert [n["current"] for n in names] == ["Chase/2026/" + name, "flat.pdf", "elsewhere.pdf"]
    assert [n["new"] for n in names] == [name, "flat.pdf", "elsewhere.pdf"]
    names = preview({"app": "chase", "pattern": "{provider}/{year}/{date} {summary}"})["names"]
    assert names[0]["new"] == "Chase/2026/2026-02-28 Checking.pdf"


def test_a_pattern_with_folders_is_saved(apps):
    pattern = "{provider}/[{account}/]{date} {summary}"
    assert save({"app": "chase", "scope": "own", "pattern": pattern})["written"] == 1
    assert cfg(apps["chase"])["filename_pattern"] == pattern


@pytest.mark.parametrize("pattern,says", [
    ("Statements/{date}", "names no field"),
    ("/{provider}/{date}", "at the start"),
    ("{provider}/{year}/{month}/{account}/{date}", "at most 3 folders deep"),
])
def test_a_folder_pattern_that_cannot_be_used_is_refused_and_says_why(apps, pattern, says):
    d = preview({"app": "chase", "pattern": pattern})
    assert d["problem"] and says in d["problem"]
    with pytest.raises(HTTPException) as e:
        save({"app": "chase", "scope": "own", "pattern": pattern})
    assert e.value.status_code == 400 and says in e.value.detail
    assert "filename_pattern" not in cfg(apps["chase"])


# -- saving --------------------------------------------------------------------

def test_shared_goes_into_every_install_of_that_kind_and_every_account(apps):
    r = save({"app": "target", "scope": "shared", "pattern": "{date} {provider}"})
    assert r["key"] == "filename_pattern_receipts"
    assert r["installs"] == 2
    assert r["written"] == 3
    for d, name in ((apps["target"], "config.json"),
                    (apps["target"], "config.partner.json"),
                    (apps["walmart"], "config.json")):
        assert cfg(d, name)["filename_pattern_receipts"] == "{date} {provider}"
    assert "filename_pattern_receipts" not in cfg(apps["chase"])
    assert "filename_pattern_statements" not in cfg(apps["chase"])


def test_the_example_config_is_never_written(apps):
    save({"app": "target", "scope": "shared", "pattern": "{date} {provider}"})
    assert cfg(apps["target"], "config.example.json") == {}


def test_own_goes_into_this_app_only(apps):
    r = save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    assert r["key"] == "filename_pattern"
    assert cfg(apps["target"])["filename_pattern"] == "{date} {number}"
    assert "filename_pattern" not in cfg(apps["walmart"])


def test_the_rest_of_the_config_survives(apps):
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    c = cfg(apps["target"])
    assert c["owner"] == "Sam" and c["output_dir"].endswith("Target Receipts")


def test_a_copy_of_what_was_replaced_is_kept(apps):
    before = (apps["target"] / "config.json").read_text(encoding="utf-8")
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    backups = list((apps["target"] / "Backups").glob("naming-*/config.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == before


def test_saving_the_same_pattern_twice_writes_nothing_the_second_time(apps):
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    assert save({"app": "target", "scope": "own", "pattern": "{date} {number}"})["written"] == 0


def test_an_empty_pattern_or_the_default_clears_the_key(apps):
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    save({"app": "target", "scope": "own", "pattern": naming.DEFAULT_RECEIPTS})
    assert "filename_pattern" not in cfg(apps["target"])
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    save({"app": "target", "scope": "own", "pattern": ""})
    assert "filename_pattern" not in cfg(apps["target"])


def test_a_pattern_that_cannot_be_used_is_refused_and_nothing_written(apps):
    before = (apps["target"] / "config.json").read_text(encoding="utf-8")
    with pytest.raises(HTTPException) as e:
        save({"app": "target", "scope": "own", "pattern": "{date} {nosuchfield}"})
    assert e.value.status_code == 400
    assert (apps["target"] / "config.json").read_text(encoding="utf-8") == before


def test_an_unknown_scope_is_refused(apps):
    with pytest.raises(HTTPException) as e:
        save({"app": "target", "scope": "everything", "pattern": "{date}"})
    assert e.value.status_code == 400


def test_a_saved_pattern_is_what_the_page_reads_back(apps):
    save({"app": "target", "scope": "shared", "pattern": "{date} {provider}"})
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    d = app_module.api_naming("target")
    assert d["shared"] == "{date} {provider}" and d["own"] == "{date} {number}"


def test_what_the_page_writes_is_what_a_run_reads(apps, monkeypatch):
    """The keys the page writes are the keys a run looks up, for both
    kinds, and an app's own still wins over the shared one."""
    from types import SimpleNamespace
    from paperpull_core import storage
    from paperpull_core.spec import DOCUMENT, RECEIPT
    for name in ("_SPEC", "spec", "_FILENAME_PATTERN", "_PATTERN_OWNER"):
        monkeypatch.setattr(storage, name, getattr(storage, name))
    monkeypatch.setattr(storage, "_SPEC", object())

    def run_reads(d, kind):
        monkeypatch.setattr(storage, "spec", lambda: SimpleNamespace(kind=kind))
        return storage.set_filename_patterns(cfg(d))

    save({"app": "target", "scope": "shared", "pattern": "{date} R"})
    save({"app": "chase", "scope": "shared", "pattern": "{date} S"})
    assert run_reads(apps["target"], RECEIPT) == "{date} R"
    assert run_reads(apps["walmart"], RECEIPT) == "{date} R"
    assert run_reads(apps["chase"], DOCUMENT) == "{date} S"
    save({"app": "walmart", "scope": "own", "pattern": "{date} W"})
    assert run_reads(apps["walmart"], RECEIPT) == "{date} W"
    assert run_reads(apps["target"], RECEIPT) == "{date} R"


# -- guards --------------------------------------------------------------------

def _deps(path, method):
    for route in app_module.app.routes:
        if getattr(route, "path", None) == path and method in route.methods:
            return {d.call for d in route.dependant.dependencies}
    raise AssertionError("no route " + path)


def test_every_naming_route_refuses_another_site():
    for path, method in (("/api/naming", "GET"), ("/api/naming/preview", "POST"),
                         ("/api/naming/save", "POST")):
        assert app_module._same_origin_only in _deps(path, method)


def test_saving_is_refused_in_the_sample():
    assert app_module._not_in_sample in _deps("/api/naming/save", "POST")


# -- what the rename offer is made for -----------------------------------------

def test_the_offer_names_every_app_a_shared_save_changed(apps):
    r = save({"app": "target", "scope": "shared", "pattern": "{date} {provider}"})
    assert sorted(r["changed"]) == ["target", "walmart"]


def test_an_app_with_its_own_pattern_is_not_offered_after_a_shared_save(apps):
    """Its files are named by its own pattern, so the shared one changed
    nothing about them and renaming them would be for nothing."""
    save({"app": "walmart", "scope": "own", "pattern": "{date} W"})
    r = save({"app": "target", "scope": "shared", "pattern": "{date} {provider}"})
    assert r["changed"] == ["target"]


def test_an_own_save_offers_that_app_alone(apps):
    assert save({"app": "target", "scope": "own", "pattern": "{date} {number}"})["changed"] == ["target"]


def test_a_save_that_changed_nothing_offers_nothing(apps):
    save({"app": "target", "scope": "own", "pattern": "{date} {number}"})
    assert save({"app": "target", "scope": "own", "pattern": "{date} {number}"})["changed"] == []


# -- account_aliases (#281) ------------------------------------------------------

def _alias(d: Path, aliases) -> None:
    written = cfg(d)
    written["account_aliases"] = aliases
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")


def test_the_preview_names_an_account_by_its_alias(apps):
    _alias(apps["chase"], {"x1234": "Everyday Card"})
    d = preview({"app": "chase", "pattern": "{provider}/{account}/{date} {kind}"})
    assert d["names"][0]["new"] == "Chase/Everyday Card/2026-02-28 Statement.pdf"


def test_a_preview_under_a_map_a_run_refuses_says_so_and_renames_nothing(apps):
    """Every saving run stops on such a map, so the page says why, by the
    entry's place, and shows no new name."""
    _alias(apps["chase"], {"x1234": "Card", "y5678": "card"})
    d = preview({"app": "chase", "pattern": "{provider}/{account}/{date} {kind}"})
    assert d["problem"] and "Entry 2 of account_aliases" in d["problem"], d
    assert "stops until it is changed" in d["problem"]
    assert "Card" not in d["problem"] and "x1234" not in d["problem"], d["problem"]
    assert all(n["new"] == n["current"] for n in d["names"]), d["names"]


def test_the_documents_page_says_a_refused_map_and_where_a_document_belongs_is_not_told(apps):
    d = apps["chase"]
    written = cfg(d)
    written.update(filename_pattern="{account}/{date} {kind}",
                   account_aliases={"x1234": "Card", "y5678": "card"})
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    meta = {"dir": str(d)}
    record = {"date": "2026-02-28", "category": "Statement", "account": "x1234"}
    assert app_module._pattern_folder(meta, "primary", record) is None
    said = app_module._aliases_refused(meta, "primary")
    assert "Entry 2 of account_aliases" in said and "Card" not in said, said
    written["account_aliases"] = {"x1234": "Card"}
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    assert app_module._aliases_refused(meta, "primary") == ""


def test_the_folder_a_document_belongs_in_is_the_one_its_alias_names(apps):
    """What the Move and its counts ask, so an aliased document already in
    its alias's folder is where it belongs."""
    d = apps["chase"]
    written = cfg(d)
    written.update(filename_pattern="{account}/{date} {kind}",
                   account_aliases={"x1234": "Everyday Card"})
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    record = {"date": "2026-02-28", "category": "Statement", "account": "x1234"}
    assert app_module._pattern_folder({"dir": str(d)}, "primary", record) == "Everyday Card"
    written.pop("account_aliases")
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    assert app_module._pattern_folder({"dir": str(d)}, "primary", record) == "x1234"


def test_under_the_default_pattern_a_refused_map_shows_no_new_name(tmp_path, monkeypatch):
    """A file a pattern filed in folders would go back under the default,
    but every run stops on the map, so the preview shows it staying."""
    out = tmp_path / "out" / "Chase Statements"
    name = "2026-02-28 Chase Checking.pdf"
    where = out / "Statements" / "Everyday" / name
    d = make_install(tmp_path, "Chase Statements", "Chase", "DOCUMENT", records=[
        {"date": "2026-02-28", "summary": "Checking", "category": "Statement",
         "account": "x1234", "pdf_filename": name, "pdf_path": str(where)}],
        config={"account_aliases": {"x1234": "Everyday", "y5678": "everyday"}})
    monkeypatch.setattr(app_module, "discover_apps", lambda: {"chase": {"dir": str(d)}})
    d = preview({"app": "chase", "pattern": ""})
    assert d["problem"] and "Entry 2 of account_aliases" in d["problem"], d
    assert [(n["current"], n["new"]) for n in d["names"]] == [
        ("Everyday/" + name, "Everyday/" + name)], d["names"]


def test_the_documents_answer_says_a_refused_map(apps):
    d = apps["chase"]
    _alias(d, {"x1234": "Card", "y5678": "card"})
    meta = {"dir": str(d), "name": "chase", "accounts": ["primary"]}
    answer = app_module._documents_answer(meta, "primary", tmp_out(d),
                                          apps={"chase": meta})
    assert "Entry 2 of account_aliases" in answer["aliases_refused"], answer
    _alias(d, {"x1234": "Card"})
    answer = app_module._documents_answer(meta, "primary", tmp_out(d),
                                          apps={"chase": meta})
    assert answer["aliases_refused"] == ""


def tmp_out(d: Path) -> Path:
    return Path(cfg(d)["output_dir"])


# -- kind_aliases (#300) ---------------------------------------------------------

def _kinds(d: Path, kinds) -> None:
    written = cfg(d)
    written["kind_aliases"] = kinds
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")


def test_the_preview_names_a_kind_by_its_alias(apps):
    _kinds(apps["chase"], {"Statement": "Kontoauszüge"})
    d = preview({"app": "chase", "pattern": "{account}/{kind}/{date} {provider}"})
    assert d["names"][0]["new"] == "x1234/Kontoauszüge/2026-02-28 Chase.pdf"


@pytest.mark.parametrize(("alias", "warns"), [
    ("Tax Document", True),
    ("tax document", True),
    ("Kontoauszüge", False),
])
def test_the_custom_preview_checks_names_from_each_saved_kind(apps, alias, warns):
    d = apps["chase"]
    pattern = "{kind}/{year}"
    written = cfg(d)
    written.update(filename_pattern=pattern, kind_aliases={"Statement": alias})
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    records = [
        {"date": "2026-04-30", "category": "Statement", "pdf_filename": "April.pdf"},
        {"date": "2026-03-31", "category": "Statement", "pdf_filename": "March.pdf"},
        {"date": "2026-02-28", "category": "Statement", "pdf_filename": "February.pdf"},
        {"date": "2026-01-10", "category": "Tax Document", "pdf_filename": "Tax.pdf"},
        {"date": "2026-01-01", "category": "Tax Document", "pdf_filename": "Older Tax.pdf"},
    ]
    (tmp_out(d) / "progress.json").write_text(json.dumps(records), encoding="utf-8")

    settings = app_module.api_naming("chase")
    got = preview({"app": "chase", "pattern": settings["own"]})
    assert got["names"] == [
        {"current": r["pdf_filename"], "new": alias + "/2026.pdf"} for r in records[:3]
    ] + [{"current": "Tax.pdf", "new": "Tax Document/2026.pdf"}]
    if warns:
        assert got["problem"] == (
            "With this pattern, files of the two kinds could not be told apart in the preview.")
    else:
        assert got["problem"] is None

    default = preview({"app": "chase", "pattern": settings["default"]})
    assert default["problem"] is None
    assert default["names"] == [
        {"current": r["pdf_filename"], "new": r["pdf_filename"]} for r in records[:3]]


def test_a_custom_kind_alias_preview_renders_the_saved_part(apps):
    d = apps["target"]
    _kinds(d, {"Invoice": "Rechnung"})
    (tmp_out(d) / "progress.json").write_text(json.dumps([{
        "purchase_date": "2026-03-09", "document_type": "Invoice", "order_number": "1234",
        "pdf_filename": "2026-03-09 Target Coffee Invoice (1 of 2) 1234.pdf",
    }]), encoding="utf-8")
    got = preview({"app": "target", "pattern": "{kind}/{date}[ ({part})]"})
    assert got["names"][0]["new"] == "Rechnung/2026-03-09 (1 of 2).pdf"


def test_a_custom_kind_alias_preview_checks_the_names_after_the_length_limit(apps):
    from paperpull_core.storage import NAME_MAX

    d = apps["target"]
    _kinds(d, {"Receipt": "Beleg", "Invoice": "Rechnung"})
    (tmp_out(d) / "progress.json").write_text(json.dumps([
        {"document_type": "Receipt", "pdf_filename": "Receipt.pdf"},
        {"document_type": "Invoice", "pdf_filename": "Invoice.pdf"},
    ]), encoding="utf-8")
    prefix = "x" * NAME_MAX
    got = preview({"app": "target", "pattern": prefix + " {kind}"})
    assert got["problem"]
    assert [n["new"] for n in got["names"]] == [prefix + ".pdf"] * 2


def test_a_preview_under_a_kind_map_a_run_refuses_says_so_and_renames_nothing(apps):
    _kinds(apps["chase"], {"Statement": "Belege", "Tax Document": "belege"})
    d = preview({"app": "chase", "pattern": "{account}/{kind}/{date} {provider}"})
    assert d["problem"] and "Entry 2 of kind_aliases" in d["problem"], d
    assert all(n["new"] == n["current"] for n in d["names"]), d["names"]


def test_the_documents_page_says_a_refused_kind_map(apps):
    d = apps["chase"]
    written = cfg(d)
    written.update(filename_pattern="{kind}/{date} {provider}",
                   kind_aliases={"Statement": "Belege", "Tax Document": "belege"})
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    meta = {"dir": str(d)}
    record = {"date": "2026-02-28", "category": "Statement", "account": "x1234"}
    assert app_module._pattern_folder(meta, "primary", record) is None
    assert "Entry 2 of kind_aliases" in app_module._aliases_refused(meta, "primary")
    written["kind_aliases"] = {"Statement": "Belege"}
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    assert app_module._aliases_refused(meta, "primary") == ""
    assert app_module._pattern_folder(meta, "primary", record) == "Belege"


def test_an_import_says_a_kind_map_it_left_out():
    said = app_module._left_out_note(["kind_aliases"])
    assert "Its kind_aliases map was left out" in said, said


def test_the_default_preview_shows_what_rename_proposes_with_an_alias(apps):
    written = cfg(apps["target"])
    written["kind_aliases"] = {"Receipt": "Beleg"}
    (apps["target"] / "config.json").write_text(json.dumps(written), encoding="utf-8")
    d = preview({"app": "target", "pattern": app_module._naming().DEFAULT_RECEIPTS})
    news = {n["current"]: n["new"] for n in d["names"]}
    assert news["2026-03-09 Target Coffee Receipt.pdf"] == "2026-03-09 Target Coffee Beleg.pdf"
    assert all(n["new"].endswith("Beleg.pdf") for n in d["names"]), d


def test_the_default_preview_without_an_alias_is_the_stored_name(apps):
    d = preview({"app": "target", "pattern": app_module._naming().DEFAULT_RECEIPTS})
    assert all(n["new"] == n["current"] for n in d["names"]), d


def test_the_default_preview_keeps_a_part_before_an_order_number(apps):
    d = apps["target"]
    written = cfg(d)
    written["kind_aliases"] = {"Receipt": "Beleg"}
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    out = tmp_out(d)
    (out / "progress.json").write_text(json.dumps({"0": {
        "purchase_date": "2026-03-09", "summary": "Coffee", "order_number": "1234",
        "pdf_filename": "2026-03-09 Target Coffee Receipt (1 of 2) 1234.pdf"}}), encoding="utf-8")
    got = preview({"app": "target", "pattern": app_module._naming().DEFAULT_RECEIPTS})
    assert got["names"][0]["new"] == "2026-03-09 Target Coffee Beleg (1 of 2) 1234.pdf", got


def test_two_same_day_receipts_keep_their_own_tails_in_the_default_preview(apps):
    d = apps["target"]
    written = cfg(d)
    written["kind_aliases"] = {"Receipt": "Beleg"}
    (d / "config.json").write_text(json.dumps(written), encoding="utf-8")
    (tmp_out(d) / "progress.json").write_text(json.dumps({
        "0": {"purchase_date": "2026-03-09", "summary": "Coffee", "order_number": "111",
              "pdf_filename": "2026-03-09 Target Coffee Receipt.pdf"},
        "1": {"purchase_date": "2026-03-09", "summary": "Coffee", "order_number": "1234",
              "pdf_filename": "2026-03-09 Target Coffee Receipt 1234.pdf"},
        "2": {"purchase_date": "2026-03-08", "summary": "Tea", "order_number": "5",
              "pdf_filename": "2026-03-08 Target Tea.pdf"}}), encoding="utf-8")
    got = preview({"app": "target", "pattern": app_module._naming().DEFAULT_RECEIPTS})
    news = {n["current"]: n["new"] for n in got["names"]}
    assert news["2026-03-09 Target Coffee Receipt.pdf"] == "2026-03-09 Target Coffee Beleg.pdf"
    assert news["2026-03-09 Target Coffee Receipt 1234.pdf"] == \
        "2026-03-09 Target Coffee Beleg 1234.pdf"
    assert news["2026-03-08 Target Tea.pdf"] == "2026-03-08 Target Tea.pdf"


def test_a_statements_app_with_an_alias_shows_its_stored_name_under_the_default(apps):
    out = tmp_out(apps["chase"])
    (out / "progress.json").write_text(json.dumps({"0": {
        "date": "2026-02-28", "summary": "Checking", "category": "Statement",
        "account": "x1234", "pdf_filename": "2026-02-28 Chase Checking Receipt.pdf"}}),
        encoding="utf-8")
    _kinds(apps["chase"], {"Statement": "Kontoauszüge", "Receipt": "Beleg"})
    d = preview({"app": "chase", "pattern": app_module._naming().DEFAULT_RECEIPTS})
    assert all(n["new"] == n["current"] == "2026-02-28 Chase Checking Receipt.pdf"
               for n in d["names"]), d


# -- the kind names set on the page, once for every provider (#300) ---------------

GERMAN = {"Statement": "Kontoauszüge", "Receipt": "Beleg"}


def save_kinds(body):
    return asyncio.run(app_module.api_naming_kinds(_Req(body)))


def test_the_page_offers_the_usual_kinds_and_this_providers_own(apps):
    out = tmp_out(apps["chase"])
    (out / "progress.json").write_text(json.dumps([
        {"date": "2026-02-28", "category": "Trade Confirmation"},
        {"date": "2026-02-28", "category": "statement"}]), encoding="utf-8")
    _kinds(apps["chase"], {"Escrow Letter": "Brief"})
    k = app_module.api_naming("chase")["kinds"]
    assert k["known"] == list(app_module.USUAL_KINDS) + ["Trade Confirmation", "Escrow Letter"]
    assert k["own"] == [["Escrow Letter", "Brief"]] and k["shared"] == []


def test_shared_kind_names_go_into_every_provider_of_both_kinds_and_every_account(apps):
    r = save_kinds({"app": "target", "scope": "shared", "kinds": dict(GERMAN, Invoice=" ")})
    assert r == {"written": 4, "installs": 3, "key": "shared_kind_aliases",
                 "changed": ["target", "walmart", "chase"]}
    for d, name in ((apps["target"], "config.json"), (apps["target"], "config.partner.json"),
                    (apps["walmart"], "config.json"), (apps["chase"], "config.json")):
        assert cfg(d, name)["shared_kind_aliases"] == GERMAN
    assert cfg(apps["target"], "config.example.json") == {}
    assert app_module.api_naming("chase")["kinds"]["shared"] == [list(i) for i in GERMAN.items()]
    assert len(list((apps["chase"] / "Backups").glob("naming-*/config.json"))) == 1
    assert save_kinds({"app": "target", "scope": "shared", "kinds": GERMAN})["changed"] == []


def test_a_kind_name_save_renames_no_file_and_touches_no_record(apps):
    before = {p: p.read_bytes() for d in apps.values() for p in tmp_out(d).rglob("*") if p.is_file()}
    save_kinds({"app": "target", "scope": "shared", "kinds": GERMAN})
    after = {p: p.read_bytes() for d in apps.values() for p in tmp_out(d).rglob("*") if p.is_file()}
    assert before and after == before


def test_a_provider_with_kind_names_of_its_own_is_not_offered_after_a_shared_save(apps):
    save_kinds({"app": "chase", "scope": "own", "kinds": {"Statement": "Auszug"}})
    assert "kind_aliases" not in cfg(apps["target"])
    r = save_kinds({"app": "target", "scope": "shared", "kinds": GERMAN})
    assert r["changed"] == ["target", "walmart"]
    assert cfg(apps["chase"])["shared_kind_aliases"] == GERMAN
    d = preview({"app": "chase", "pattern": "{kind}/{date}"})
    assert d["names"][0]["new"] == "Auszug/2026-02-28.pdf"


def test_a_second_person_without_names_of_their_own_is_offered_the_shared_ones(apps):
    _kinds(apps["target"], {"Receipt": "Bon"})
    r = save_kinds({"app": "chase", "scope": "shared", "kinds": GERMAN})
    assert "target" in r["changed"]


def test_no_kind_names_clears_the_map_and_offers_the_rename_back(apps):
    save_kinds({"app": "chase", "scope": "shared", "kinds": GERMAN})
    save_kinds({"app": "chase", "scope": "own", "kinds": {"Statement": "Auszug"}})
    r = save_kinds({"app": "chase", "scope": "own", "kinds": {"Statement": ""}})
    assert r["changed"] == ["chase"] and "kind_aliases" not in cfg(apps["chase"])
    d = preview({"app": "chase", "pattern": "{kind}/{date}"})
    assert d["names"][0]["new"] == "Kontoauszüge/2026-02-28.pdf"
    r = save_kinds({"app": "chase", "scope": "shared", "kinds": {}})
    assert sorted(r["changed"]) == ["chase", "target", "walmart"]
    assert "shared_kind_aliases" not in cfg(apps["walmart"])


@pytest.mark.parametrize("kinds,says", [
    ({"Statement": "Belege", "Tax Document": "belege"},
     "The name for Tax Document cannot be used, since it gives a kind the name the entry "
     "for Statement gives another kind"),
    ({"Statement": "a/b"}, "The name for Statement cannot be used"),
    ({"Statement": "x (1 of 2)"}, "part marker"),
])
def test_kind_names_a_run_would_refuse_are_never_saved(apps, kinds, says):
    before = (apps["chase"] / "config.json").read_bytes()
    for scope in ("shared", "own"):
        with pytest.raises(HTTPException) as e:
            save_kinds({"app": "chase", "scope": scope, "kinds": kinds})
        assert e.value.status_code == 400 and says in e.value.detail, e.value.detail
    assert (apps["chase"] / "config.json").read_bytes() == before
    d = preview({"app": "chase", "pattern": "{kind}/{date}", "kinds": kinds, "kinds_scope": "own"})
    assert says in d["problem"] and all(n["new"] == n["current"] for n in d["names"])


@pytest.mark.parametrize("body", [
    {"scope": "everything", "kinds": {}}, {"scope": "shared"}, {"scope": "shared", "kinds": []},
    {"scope": "shared", "kinds": {"Statement": 3}}])
def test_a_kind_name_save_that_is_not_one_is_refused(apps, body):
    with pytest.raises(HTTPException) as e:
        save_kinds(dict(body, app="chase"))
    assert e.value.status_code == 400


def test_the_preview_shows_kind_names_before_they_are_saved(apps):
    asked = {"app": "chase", "pattern": "{kind}/{date}", "kinds": GERMAN, "kinds_scope": "shared"}
    assert preview(asked)["names"][0]["new"] == "Kontoauszüge/2026-02-28.pdf"
    assert "shared_kind_aliases" not in cfg(apps["chase"])
    _kinds(apps["chase"], {"Statement": "Auszug"})
    assert preview(asked)["names"][0]["new"] == "Auszug/2026-02-28.pdf"
    asked.update(kinds={}, kinds_scope="own")
    assert preview(asked)["names"][0]["new"] == "Statement/2026-02-28.pdf"


def test_a_shared_map_written_by_hand_that_a_run_refuses_is_said(apps):
    written = cfg(apps["chase"])
    written["shared_kind_aliases"] = {"Statement": "a/b"}
    (apps["chase"] / "config.json").write_text(json.dumps(written), encoding="utf-8")
    d = preview({"app": "chase", "pattern": "{kind}/{date}"})
    assert "Entry 1 of shared_kind_aliases in this config.json cannot be used" in d["problem"]
    assert "Its shared_kind_aliases map was left out" in app_module._left_out_note(
        ["shared_kind_aliases"])


def test_saving_kind_names_is_held_to_the_same_guards():
    deps = _deps("/api/naming/kinds", "POST")
    assert {app_module._same_origin_only, app_module._terms_first,
            app_module._not_in_sample} <= deps
