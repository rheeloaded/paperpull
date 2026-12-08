"""A gap a person knows cannot be filled can be accepted, and then stops
making its account a gap (#283).

DKB's list can leave a document out, so no run of it ever settles a gap
(_LISTS_LEAVE_OUT), and a statement the bank no longer offers kept its row
saying Possible gap for good. Mark as done hid it for two weeks at most.
Now the account's page offers to accept one gap. It is kept by that gap's
own key in the account's folder, so only that stretch of dates in that
series stops counting, and a new or different gap still shows. Undo takes
it back. Nothing is deleted or downloaded.
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")

APP = "Bank Statements"


def _series(newest_days_ago, hole, account="", summary="", count=8, every=30, prefix="doc"):
    """Saved records one every `every` days with the one at `hole` missing,
    which status.py reads as a gap of one document in that series."""
    out = {}
    newest = date.today() - timedelta(days=newest_days_ago)
    for i in range(count):
        if i == hole:
            continue
        d = (newest - timedelta(days=every * i)).isoformat()
        rec = {"downloaded_ok": True, "state": "Completed", "date": d,
               "pdf_filename": "Statements/%s %s.pdf" % (d, prefix), "updated_at": d}
        if account:
            rec["account"] = account
        if summary:
            rec["summary"] = summary
        out["%s-%d" % (prefix, i)] = rec
    return out


@pytest.fixture()
def bank(tmp_path, monkeypatch):
    """An apps root with one statements account, current by its newest
    document and missing one statement in the middle."""
    apps = tmp_path / "apps"
    monkeypatch.setenv("APPS_ROOT", str(apps))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    monkeypatch.setattr(app_module, "_STATUS_MOD", None)
    app_module._RUNS.clear()
    folder = apps / APP
    folder.mkdir(parents=True)
    (folder / "bank_docs.py").write_text("print('not run')\n", encoding="utf-8")
    (folder / "storage.py").write_text('SPEC = AppSpec(\n    provider="Bank",\n    kind="DOCUMENT",\n)\n',
                                       encoding="utf-8")
    (folder / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    (folder / "progress.json").write_text(json.dumps(_series(5, hole=3)), encoding="utf-8")
    yield folder
    app_module._RUNS.clear()


def _row():
    return next(r for r in app_module.account_rows() if r["app"] == APP)


def _keys(row):
    return [k for g in row["gaps"] for k in g["keys"]]


def _accept(keys, accepted=True):
    return app_module._save_accepted_gaps({"app": APP, "account": "primary", "keys": keys,
                                           "accepted": accepted})


def test_an_accepted_gap_no_longer_makes_the_row_a_gap(bank):
    row = _row()
    assert row["state"] == "gap" and len(row["gaps"]) == 1 and row["accepted_gaps"] == []
    keys = _keys(row)
    assert keys == app_module._gap_keys(app_module._status_module().scan_install(bank)["gaps"])
    said = _accept(keys)
    assert said["accepted"] == keys
    row = _row()
    assert row["state"] == "current" and row["gaps"] == [] and row["settled"] is False
    assert [k for g in row["accepted_gaps"] for k in g["keys"]] == keys
    assert row["accepted_gaps"][0]["missing"] == 1


def test_the_acceptance_is_kept_in_the_accounts_own_folder(bank):
    keys = _keys(_row())
    _accept(keys)
    note = json.loads((bank / app_module.ACCEPTED_GAPS_FILE).read_text(encoding="utf-8"))
    assert sorted(note) == keys and all(isinstance(v, str) and v for v in note.values())
    # Read again from the file alone, as the next page load does.
    app_module._STATUS_MOD = None
    assert _row()["state"] == "current"


def test_a_new_gap_still_shows_after_one_is_accepted(bank):
    _accept(_keys(_row()))
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    records.update(_series(6, hole=4, account="SAVINGS *0000", summary="Savings Statement", prefix="sav"))
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    row = _row()
    assert row["state"] == "gap" and len(row["gaps"]) == 1
    assert "SAVINGS *0000" in _keys(row)[0]
    assert len(row["accepted_gaps"]) == 1


def test_the_same_window_in_another_series_still_shows(bank):
    """The page groups gaps that share a window. Accepting one series' gap
    leaves another series missing the same dates on the list."""
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    records.update(_series(5, hole=3, account="SAVINGS *0000", summary="Savings Statement", prefix="sav"))
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    row = _row()
    assert len(row["gaps"]) == 1 and row["gaps"][0]["count"] == 2
    first, second = row["gaps"][0]["keys"]
    _accept([first])
    row = _row()
    assert row["state"] == "gap" and _keys(row) == [second] and row["gaps"][0]["count"] == 1


def test_a_gap_whose_dates_change_shows_again(bank):
    """A document found inside the stretch makes a different gap of what
    is left, which is shown, since the person accepted the old one only."""
    records = _series(5, hole=None, count=10)
    for i in (3, 4, 5):
        records.pop("doc-%d" % i)
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    _accept(_keys(_row()))
    assert _row()["state"] == "current"
    back = _series(5, hole=None, count=10)["doc-4"]
    records["doc-4"] = back
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    assert _row()["state"] == "gap"


def test_undo_brings_the_gap_back(bank):
    keys = _keys(_row())
    _accept(keys)
    assert _row()["state"] == "current"
    said = _accept(keys, accepted=False)
    assert said["accepted"] == []
    row = _row()
    assert row["state"] == "gap" and _keys(row) == keys and row["accepted_gaps"] == []


@pytest.mark.parametrize("text", ["not json {", "[1, 2]", '"a string"', "null",
                                  json.dumps({"x": 1, "y": None})])
def test_a_malformed_note_is_read_as_nothing_accepted(bank, text):
    (bank / app_module.ACCEPTED_GAPS_FILE).write_text(text, encoding="utf-8")
    assert app_module._accepted_gaps(bank) == {}
    row = _row()
    assert row["state"] == "gap" and row["accepted_gaps"] == []
    # Accepting over it writes a good note again.
    _accept(_keys(row))
    assert _row()["state"] == "current"


@pytest.mark.parametrize("keys", [["nothing"], [], "not a list", [json.dumps(["", "x", "2020-01-01", "2020-03-01"])]])
def test_only_a_gap_the_account_shows_now_can_be_accepted(bank, keys):
    with pytest.raises(app_module.HTTPException) as refused:
        app_module._save_accepted_gaps({"app": APP, "account": "primary", "keys": keys, "accepted": True})
    assert refused.value.status_code in (400, 404)
    assert not (bank / app_module.ACCEPTED_GAPS_FILE).exists()


def test_an_account_no_longer_here_is_refused(bank):
    with pytest.raises(app_module.HTTPException) as refused:
        app_module._save_accepted_gaps({"app": "Nobody Statements", "keys": _keys(_row()), "accepted": True})
    assert refused.value.status_code == 404


def test_a_note_that_is_a_link_on_the_server_is_read_as_none(bank, tmp_path, monkeypatch):
    elsewhere = tmp_path / "config"
    elsewhere.mkdir()
    secret = elsewhere / "settings.json"
    secret.write_text(json.dumps({"session_secret": "an-invented-secret"}), encoding="utf-8")
    os.link(secret, bank / app_module.ACCEPTED_GAPS_FILE)
    assert app_module._accepted_gaps(bank) == {"session_secret": "an-invented-secret"}, "off the server"
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    assert app_module._accepted_gaps(bank) == {}


def test_accepting_writes_no_log_line(bank, caplog, capsys):
    """A gap's key holds the series' account, so nothing of it is logged."""
    keys = _keys(_row())
    with caplog.at_level("DEBUG"):
        _accept(keys)
        _accept(keys, accepted=False)
    out = capsys.readouterr()
    assert caplog.records == [] and out.out == "" and out.err == ""


class _Asked:
    """A request whose body is what the page sent, or one that is no JSON."""
    def __init__(self, body):
        self.body = body

    async def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def test_the_route_accepts_and_undoes(bank):
    """The page's own request, through the route's own function. Who may
    ask is held by the route census (test_every_route_answers_only_its_own_page)."""
    keys = _keys(_row())
    ask = lambda body: asyncio.run(app_module.api_account_gap(_Asked(body)))  # noqa: E731
    answer = ask({"app": APP, "account": "primary", "keys": keys, "accepted": True})
    assert answer["accepted"] == keys and _row()["state"] == "current"
    answer = ask({"app": APP, "account": "primary", "keys": keys, "accepted": False})
    assert answer["accepted"] == [] and _row()["state"] == "gap"
    with pytest.raises(app_module.HTTPException) as refused:
        ask(ValueError("not JSON"))
    assert refused.value.status_code == 400


# -- one series at a time, and a note that keeps to the gaps there now --------------

def _with_savings(bank, newest=5, hole=3):
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    records.update(_series(newest, hole=hole, account="SAVINGS *0000", summary="Savings Statement", prefix="sav"))
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")


def test_each_series_of_a_window_is_named_with_its_own_key(bank):
    _with_savings(bank)
    window = _row()["gaps"][0]
    assert sorted(x["key"] for x in window["series"]) == window["keys"] and len(window["keys"]) == 2
    assert sorted(x["label"] for x in window["series"]) == ["SAVINGS *0000 Savings Statement", "documents"]


def test_accept_takes_one_series_at_a_time(bank):
    _with_savings(bank)
    with pytest.raises(app_module.HTTPException) as refused:
        _accept(_keys(_row()))
    assert refused.value.status_code == 400
    assert not (bank / app_module.ACCEPTED_GAPS_FILE).exists()


def test_a_gap_since_filled_is_forgotten_at_the_next_write_and_shows_if_it_returns(bank):
    first = _keys(_row())
    _accept(first)
    # The missing statement turns up, so that gap is gone.
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    filled = dict(records, **{"doc-3": _series(5, hole=None)["doc-3"]})
    (bank / "progress.json").write_text(json.dumps(filled), encoding="utf-8")
    _with_savings(bank, newest=6, hole=4)
    other = _keys(_row())
    assert other and first[0] not in other
    _accept(other)
    note = json.loads((bank / app_module.ACCEPTED_GAPS_FILE).read_text(encoding="utf-8"))
    assert sorted(note) == other, "the filled gap's key is dropped"
    # It comes back, from a history put back, say, and shows again.
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    records.pop("doc-3")
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    row = _row()
    assert row["state"] == "gap" and _keys(row) == first


def test_undo_drops_keys_no_longer_there_too(bank):
    first = _keys(_row())
    (bank / app_module.ACCEPTED_GAPS_FILE).write_text(
        json.dumps({first[0]: "2026-12-01T09:00:00", json.dumps(["", "gone", "2001-01-01", "2001-04-01"]):
                    "2026-12-01T09:00:00"}), encoding="utf-8")
    _accept(first, accepted=False)
    assert json.loads((bank / app_module.ACCEPTED_GAPS_FILE).read_text(encoding="utf-8")) == {}


# -- what the rest of the row makes of an accepted gap -------------------------------

def _whole_run(ended, gaps_left):
    return {"action": "all", "account": "primary", "started": ended, "ended": ended, "exit_code": 0,
            "closed": False, "result": {"manual_review": 0, "failed": 0, "validation_failures": 0,
                                        "new_files": 0, "stopped": 0},
            "scope": [], "redownload": False, "saved": [], "gaps_left": gaps_left}


@pytest.mark.parametrize("newest", [45, 80])
def test_a_due_account_with_only_accepted_gaps_is_as_one_with_none(bank, newest):
    """_quieted calls a due account checked by a whole run a gap while it has
    gaps. With every gap accepted, it is up to date, as with none."""
    (bank / "progress.json").write_text(json.dumps(_series(newest, hole=3)), encoding="utf-8")
    row = _row()
    assert row["state"] in ("due", "overdue") and row["gaps"]
    keys = _keys(row)
    _accept(keys)
    row = _row()
    assert row["state"] in ("due", "overdue") and row["gaps"] == []
    just = datetime.now().replace(microsecond=0).isoformat()
    (bank / app_module.RUN_LOG).write_text(json.dumps([_whole_run(just, keys)]), encoding="utf-8")
    row = _row()
    assert (row["state"], row["checked_quiet"]) == ("current", just)
    _accept(keys, accepted=False)
    assert _row()["state"] == "gap"


def test_settled_reads_only_the_gaps_still_open(bank):
    """Two whole runs on two days noted the open series' gap. The accepted
    one, never noted, keeps nothing from settling."""
    _with_savings(bank)
    window = _row()["gaps"][0]
    savings = next(x["key"] for x in window["series"] if "SAVINGS" in x["label"])
    checking = next(k for k in window["keys"] if k != savings)
    (bank / app_module.RUN_LOG).write_text(json.dumps([
        _whole_run("2026-12-06T09:00:00", [checking]), _whole_run("2026-12-05T09:00:00", [checking])]),
        encoding="utf-8")
    assert _row()["settled"] is False, "the savings gap was never noted"
    _accept([savings])
    row = _row()
    assert row["state"] == "gap" and _keys(row) == [checking] and row["settled"] is True


def test_a_second_persons_account_keeps_its_own_note(bank):
    second = bank.parent / "Bank Statements - second"
    second.mkdir()
    (second / "progress.json").write_text(json.dumps(_series(5, hole=2)), encoding="utf-8")
    (bank / "config.second.json").write_text(json.dumps({"output_dir": "../Bank Statements - second"}),
                                             encoding="utf-8")
    rows = {r["account"]: r for r in app_module.account_rows() if r["app"] == APP}
    assert rows["primary"]["state"] == rows["second"]["state"] == "gap"
    keys = _keys(rows["second"])
    with pytest.raises(app_module.HTTPException):
        _accept(keys)  # the first person's account has no such gap
    app_module._save_accepted_gaps({"app": APP, "account": "second", "keys": keys, "accepted": True})
    rows = {r["account"]: r for r in app_module.account_rows() if r["app"] == APP}
    assert rows["second"]["state"] == "current" and rows["primary"]["state"] == "gap"
    assert (second / app_module.ACCEPTED_GAPS_FILE).exists()
    assert not (bank / app_module.ACCEPTED_GAPS_FILE).exists()


def test_on_the_server_the_note_is_written_inside_the_data_folder(bank, monkeypatch):
    """PaperPull Server writes it through server_mode.write_in_data, never
    by a plain write that could follow a link."""
    keys = _keys(_row())
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    wrote = []
    real = app_module.server_mode.write_in_data
    monkeypatch.setattr(app_module.server_mode, "write_in_data",
                        lambda path, data, *a, **k: (wrote.append(Path(path)), real(path, data, *a, **k)))
    _accept(keys)
    assert wrote == [bank / app_module.ACCEPTED_GAPS_FILE]
    assert app_module._accepted_gaps(bank) and sorted(app_module._accepted_gaps(bank)) == keys


# -- a scan that cannot be trusted forgets nothing -----------------------------------

def _two_accepted(bank):
    """Two series' gaps, each accepted on its own."""
    _with_savings(bank, newest=6, hole=4)
    keys = _keys(_row())
    assert len(keys) == 2
    for key in keys:
        _accept([key])
    return keys


def test_an_undo_while_the_history_reads_as_unreadable_keeps_the_other_acceptances(bank):
    """progress.json part way through a save, or a second name of it on the
    server, reads as unreadable with no gaps. Pruning by that scan erased
    every accepted key."""
    first, second = _two_accepted(bank)
    good = (bank / "progress.json").read_text(encoding="utf-8")
    (bank / "progress.json").write_text(good[:len(good) // 2], encoding="utf-8")
    assert app_module._status_module().scan_install(bank)["status"] == "unreadable"
    _accept([first], accepted=False)
    assert sorted(app_module._accepted_gaps(bank)) == [second]
    (bank / "progress.json").write_text(good, encoding="utf-8")
    assert [k for g in _row()["accepted_gaps"] for k in g["keys"]] == [second]


def test_an_undo_while_a_run_goes_keeps_the_other_acceptances(bank):
    first, second = _two_accepted(bank)
    # The run has just written the savings statement, so the scan no longer
    # shows that gap, though the run may yet change the records again.
    records = json.loads((bank / "progress.json").read_text(encoding="utf-8"))
    records["sav-4"] = _series(6, hole=None, account="SAVINGS *0000", summary="Savings Statement",
                               prefix="sav")["sav-4"]
    (bank / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    savings = next(k for k in (first, second) if "SAVINGS" in k)
    other = first if savings == second else second
    app_module._RUNS[(APP, "primary")] = {"action": "all", "started": "2026-12-07T09:00:00"}
    try:
        _accept([other], accepted=False)
    finally:
        app_module._RUNS.clear()
    assert sorted(app_module._accepted_gaps(bank)) == [savings]


def test_a_scan_that_fails_refuses_an_accept_and_lets_an_undo_through_unpruned(bank, monkeypatch):
    first, second = _two_accepted(bank)
    mod = app_module._status_module()

    def broken(root):
        raise RuntimeError("an invented failure naming " + str(root))
    monkeypatch.setattr(mod, "scan_install", broken)
    with pytest.raises(app_module.HTTPException) as refused:
        _accept([first])
    assert refused.value.status_code == 503 and str(bank) not in refused.value.detail
    _accept([first], accepted=False)
    assert sorted(app_module._accepted_gaps(bank)) == [second]


@pytest.mark.parametrize("said", ["yes", 1, None, "true", [True]])
def test_accepted_has_to_be_true_or_false(bank, said):
    with pytest.raises(app_module.HTTPException) as refused:
        app_module._save_accepted_gaps({"app": APP, "account": "primary", "keys": _keys(_row()),
                                        "accepted": said})
    assert refused.value.status_code == 400
    assert not (bank / app_module.ACCEPTED_GAPS_FILE).exists()
