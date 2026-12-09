"""The kinds an app says come as a regular series reach every account's
gaps, not only a first person's whose records sit beside the app's code
(#277). A second person's records, and an output_dir of its own, hold no
storage.py, so the declaration is read from the app's own folder, and on
PaperPull Server from the shipped template, never from the shared data
folder, where a planted storage.py could quiet every gap."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")

APP = "Notice Bank"

DECLARED = '''STATEMENT = "Statement"
SPEC = AppSpec(
    provider="Notice Bank",
    kind="DOCUMENT",
    gap_series=(STATEMENT,),
)
'''


def _series(category, summary, hole=3, count=9, every=30):
    out = {}
    newest = date.today() - timedelta(days=5)
    for i in range(count):
        if i in (hole, hole + 1):
            continue
        d = (newest - timedelta(days=every * i)).isoformat()
        out["%s-%d" % (summary, i)] = {
            "downloaded_ok": True, "state": "Completed", "date": d, "category": category,
            "summary": summary, "pdf_filename": "x/%s %s.pdf" % (d, summary), "updated_at": d}
    return out


@pytest.fixture()
def apps(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    monkeypatch.setenv("APPS_ROOT", str(root))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    monkeypatch.setattr(app_module, "_STATUS_MOD", None)
    app_module._RUNS.clear()
    folder = root / APP
    folder.mkdir(parents=True)
    (folder / "notice_docs.py").write_text("print('not run')\n", encoding="utf-8")
    (folder / "storage.py").write_text(DECLARED, encoding="utf-8")
    yield folder
    app_module._RUNS.clear()


def _row(account):
    return next(r for r in app_module.account_rows()
                if r["app"] == APP and r["account"] == account)


def _place(folder: Path, config: str, out: str, records: dict) -> Path:
    (folder / config).write_text(json.dumps({"output_dir": out}), encoding="utf-8")
    where = (folder / out).resolve()
    where.mkdir(parents=True, exist_ok=True)
    (where / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    return where


def test_a_second_persons_notices_make_no_gap(apps):
    (apps / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    _place(apps, "config.spouse.json", "../%s - spouse" % APP,
           _series("Other Document", "Document"))
    row = _row("spouse")
    assert row["gaps"] == [], row["gaps"]


def test_a_second_persons_statements_still_show_their_gap(apps):
    (apps / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    _place(apps, "config.spouse.json", "../%s - spouse" % APP,
           _series("Statement", "Kontoauszug"))
    assert len(_row("spouse")["gaps"]) == 1


def test_an_output_dir_of_its_own_makes_no_gap_for_notices(apps, tmp_path):
    root = _place(apps, "config.json", str(tmp_path / "Documents" / "Notices"),
                  _series("Message", "Servicemitteilung"))
    assert not (root / "storage.py").exists()
    assert _row("primary")["gaps"] == []
    assert app_module._gaps_left(root, app_module.discover_apps()[APP]) == []


def test_on_the_server_only_the_template_is_read(tmp_path, monkeypatch):
    """A storage.py in /data is never read for it, whatever it declares."""
    monkeypatch.setattr(app_module.server_mode, "enabled", lambda: True)
    mod = app_module._status_module()
    template, data = tmp_path / "template", tmp_path / "data"
    template.mkdir()
    data.mkdir()
    (template / "storage.py").write_text(DECLARED, encoding="utf-8")
    (data / "storage.py").write_text('SPEC = AppSpec(gap_series=("Nothing",))\n', encoding="utf-8")
    meta = {"dir": str(data), "template_dir": str(template)}
    assert app_module._gap_series_of(mod, meta) == ("Statement",)
    # No template, no declaration, and so every kind a series, as before.
    assert app_module._gap_series_of(mod, {"dir": str(data), "template_dir": None}) == ()


def test_on_the_desktop_the_apps_own_folder_is_read(apps):
    mod = app_module._status_module()
    assert app_module._gap_series_of(mod, {"dir": str(apps), "template_dir": None}) == ("Statement",)
