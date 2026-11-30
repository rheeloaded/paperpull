"""BBVA opens only a message the bank already shows as read (PR #218).

Asking the bank for a message's detail (/announcements/V01/<id>/) or its
PDF may mark that message read, and PaperPull only reads. So a message, or
one of the bank's own letters, is asked for only when its own list row
says it is read. A row that says unread is listed as one to open first in
the Postfach, a row that does not say is not opened either, and a list
where no row says stops with nothing opened.

The stand-in bank, the page and the run are the ones of
test_a_run_against_the_postfach.py. Every customer, id, subject and date
is invented.
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bbva_site as site  # noqa: E402
from paperpull_core.run_reporting import ListNotRead  # noqa: E402
import test_a_run_against_the_postfach as stand_in  # noqa: E402
from test_a_run_against_the_postfach import (  # noqa: E402
    CUSTOMER, LIST, inline, letter, linked, message)

# The stand-in bank's browser and home, the very fixtures of that file.
chromium = stand_in.chromium
home = stand_in.home

READ = ("isRead", True)
UNREAD = ("isRead", False)
# The subject and day of every unread row, so nothing of one can be found
# anywhere it should not be.
SECRET = "Zwetschgenkuchen"
SECRET_DAY = "2031-07-17"


def asked_paths(home) -> list:
    """Every path asked of the bank's API but the list itself."""
    return [path for method, host, path in home.bank.requests
            if host == "de-net.bbva.com" and path != LIST]


def never_opened(home, ids) -> None:
    for path in asked_paths(home):
        for ident in ids:
            assert "/announcements/V01/%s/" % ident not in path, path
            assert "/bankingVirtualMails/V02/%s/" % ident not in path, path


def only_reads(home, read_ids) -> None:
    """Case 11. Every request a GET, to the portal's own page, the list or
    a read row's own detail or PDF, and nothing to any other host."""
    assert home.bank.elsewhere == []
    for method, host, path in home.bank.requests:
        assert method == "GET", (method, path)
        assert host in ("web.bbva.de", "de-net.bbva.com"), host
        if host != "de-net.bbva.com" or path == LIST:
            continue
        assert any(path in ("/announcements/V01/%s/" % i, "/announcements/V01/%s/pdf/" % i,
                            "/bankingVirtualMails/V02/%s/bankingVirtualDocument/" % i)
                   for i in read_ids), path


def fresh(home) -> None:
    home.bank.requests = []
    home.bank.asked = []
    home.bank.sizes = []


def failure_files(home) -> list:
    folder = home.out / "Diagnostics"
    return sorted(p for p in folder.glob("failure-*.json")) if folder.exists() else []


def nothing_private(home, said, private) -> None:
    """Case 24. No word of `private` in what the run printed, its logs or
    any file in Diagnostics."""
    texts = [said]
    for folder in (home.out / "Diagnostics", home.out / "logs"):
        if folder.exists():
            texts += [p.read_text(encoding="utf-8", errors="replace")
                      for p in folder.rglob("*") if p.is_file()]
    for text in texts:
        for word in private:
            assert word not in text, word


def set_pilot_count(home, count) -> None:
    home.config["pilot_count"] = count
    home.cfg.write_text(json.dumps(home.config), encoding="utf-8")


# -- what is asked for ------------------------------------------------------------

def read_postfach():
    return [message("M2", day="2031-03-03", attachments=[linked("M2", "Brief.pdf")]),
            message("M1", attachments=[linked("M1", "Brief.pdf")]),
            letter("D1")]


def test_read_rows_are_saved_and_only_their_own_paths_asked(home):
    """Case 6."""
    home.bank.rows = read_postfach()
    fresh(home)
    code, _said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]
    assert set(asked_paths(home)) == {
        "/announcements/V01/M1/", "/announcements/V01/M2/",
        "/announcements/V01/M1/pdf/", "/announcements/V01/M2/pdf/",
        "/bankingVirtualMails/V02/D1/bankingVirtualDocument/"}
    only_reads(home, ["M1", "M2", "D1"])


def test_unread_rows_are_never_opened_and_said_to_be_opened_first(home):
    """Case 7. fix-218 asked detail:M3 and fetched D2."""
    home.bank.rows = read_postfach() + [
        message("M3", subject=SECRET, day=SECRET_DAY, attachments=[inline("F3")], flag=UNREAD),
        letter("D2", subject=SECRET, day=SECRET_DAY, flag=UNREAD)]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["M3", "D2"])
    only_reads(home, ["M1", "M2", "D1"])
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]
    assert "2 message(s) are to be opened first in the BBVA Postfach" in said
    assert "never opens an unread message" in said
    assert home.listed_whole()
    assert failure_files(home) == []
    assert "M3" not in home.store("message-attachments.json")
    nothing_private(home, said, [SECRET, SECRET_DAY, "M3", "D2", CUSTOMER])


def test_a_row_with_no_flag_beside_read_ones_is_not_opened(home):
    """Case 8. Counted apart from the unread ones, as not told read."""
    home.bank.rows = read_postfach() + [
        message("M4", subject=SECRET, day=SECRET_DAY, attachments=[inline("F4")], flag=None)]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["M4"])
    only_reads(home, ["M1", "M2", "D1"])
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]
    assert ("1 message(s) were not opened, since the Postfach list does not say whether "
            "they are read") in said
    assert "to be opened first" not in said


@pytest.mark.parametrize("flag", [
    ("isRead", "true"), ("isRead", 1), ("isRead", 0), ("isRead", None),
    ("isRead", {"value": True}), ("isRead", [True]), ("read", "yes"), ("isReadOnly", True),
])
def test_a_row_whose_flag_has_another_shape_is_not_opened(home, flag):
    """Case 9."""
    home.bank.rows = read_postfach() + [
        message("M5", subject=SECRET, day=SECRET_DAY, attachments=[inline("F5")], flag=flag),
        letter("D5", subject=SECRET, day=SECRET_DAY, flag=flag)]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["M5", "D5"])
    only_reads(home, ["M1", "M2", "D1"])
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]
    assert "2 message(s) were not opened" in said


def test_a_pilot_never_opens_an_unread_newest_message_nor_counts_it(home):
    """Case 10."""
    set_pilot_count(home, 2)
    home.bank.rows = [message("M9", subject=SECRET, day="2031-09-09",
                              attachments=[linked("M9", "Brief.pdf")], flag=UNREAD)
                      ] + read_postfach()
    fresh(home)
    code, said = home.run("--pilot")
    never_opened(home, ["M9"])
    only_reads(home, ["M1", "M2", "D1"])
    assert "1 message(s) are to be opened first in the BBVA Postfach" in said
    # The Pilot's two are the two newest read documents, the unread one
    # not among them and not counted toward them.
    assert home.on_disk() == ["fileM1", "fileM2"]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["M9"])
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]


# -- no flag anywhere ---------------------------------------------------------------

def unflagged_postfach():
    rows = [message("M%d" % n, subject=SECRET, day="2031-03-0%d" % n,
                    attachments=[inline("F%d" % n)], flag=None) for n in range(1, 6)]
    rows[0]["readDate"] = "2031-03-02"
    rows[1]["isRead"] = "true"
    rows += [letter("D1", flag=None), letter("D2", flag=None)]
    return rows


def test_a_list_with_no_read_flag_opens_nothing_and_says_so(home):
    """Case 12. Nothing beyond the list is asked, one failure file names the
    reason, nothing is recorded, and a Resume after it is not clean."""
    home.bank.rows = unflagged_postfach()
    fresh(home)
    with pytest.raises(SystemExit) as stop:
        home.run_all()
    said = " ".join(home.capsys.readouterr().out.split())
    assert stop.value.code == 1
    assert asked_paths(home) == []
    only_reads(home, [])
    assert ("The BBVA Postfach list did not say which messages are read, so none was "
            "opened") in said
    files = failure_files(home)
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8"))["reason"] == \
        "the list did not say which messages are read"
    assert home.held() == {}
    assert home.store("discovery.json") == {}
    assert not home.listed_whole()
    assert home.on_disk() == []
    nothing_private(home, said, [SECRET, "M1", "D1", CUSTOMER, "2031-03-0"])
    # Resume reads no list, and with the list not read it ends as a run
    # whose list was not read, never as a clean one.
    with pytest.raises(ListNotRead):
        home.run("--resume")
    assert asked_paths(home) == []


def test_diagnose_writes_the_rows_field_names_and_none_of_their_values(home):
    """Case 13."""
    from paperpull_core.words import shape_tree, words_for
    home.bank.rows = unflagged_postfach()
    home.bank.rows[2]["Zwetschgenkuchen7"] = "Mahnung Dana"
    fresh(home)
    code, said = home.run("--diagnose")
    assert asked_paths(home) == []
    report = (home.out / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    fields = json.loads(report)["list_fields"]
    names = sorted({"id", "origin", "subject", "sendDate", "document", "readDate", "isRead",
                    "Zwetschgenkuchen7"})
    words = words_for("BBVA", site)
    # Sorted and each once, each written as the shared word list writes it.
    assert fields == [shape_tree(n, words) for n in names]
    # The names the shared list holds are written as they are, the rest as
    # their shape, the invented private one among them.
    for name in ("id", "document", "isRead", "readDate"):
        assert name in fields
    for value in ("Information", "Kontoauszug", "r-D1", '"M1"', "2031-03-02", CUSTOMER,
                  '"true"', "Zwetschgenkuchen", "Mahnung"):
        assert value not in report, value
    nothing_private(home, said, [SECRET, "Mahnung Dana", CUSTOMER, "r-D1"])


def test_an_empty_postfach_is_an_empty_list_not_the_no_flag_stop(home):
    """Case 14."""
    home.bank.rows = []
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    assert home.listed_whole()
    assert failure_files(home) == []
    assert "did not say which messages are read" not in said


def test_a_postfach_all_unread_is_a_whole_list_with_nothing_to_open(home):
    """Case 15."""
    home.bank.rows = [message("M%d" % n, subject=SECRET, day=SECRET_DAY,
                              attachments=[inline("F%d" % n)], flag=UNREAD) for n in range(3)]
    home.bank.rows.append(letter("D1", subject=SECRET, day=SECRET_DAY, flag=UNREAD))
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    assert asked_paths(home) == []
    assert home.listed_whole()
    assert failure_files(home) == []
    assert "4 message(s) are to be opened first in the BBVA Postfach" in said
    assert "could not be read whole" not in said
    assert "did not say which messages are read" not in said


# -- several pages and the 20/40/60 stop ----------------------------------------------

def paged(count, unread):
    """`count` rows, newest first, each its own day, a letter or a message
    by turns, unread where `unread(n)` says."""
    rows = []
    for n in range(count):
        day = (date(2031, 12, 31) - timedelta(days=n)).isoformat()
        flag = UNREAD if unread(n) else READ
        if n % 2:
            rows.append(message("M%02d" % n, subject="Information %d" % n, day=day,
                                attachments=[linked("M%02d" % n, "Brief.pdf")], flag=flag))
        else:
            rows.append(letter("L%02d" % n, subject="Kontoauszug %d" % n, day=day, flag=flag))
    return rows


def ident(row):
    return row["document"]["id"] if row["origin"] == "CORRESPONDENCE" else row["id"]


def test_forty_rows_half_unread_on_two_full_pages(home):
    """Case 16. Read at 20 and again at 19, called whole, the read rows
    saved, the unread never opened, and no detail asked before both reads
    of the list finish."""
    home.bank.rows = paged(40, lambda n: n % 4 in (0, 3))
    read = [ident(r) for r in home.bank.rows if r["isRead"]]
    unread = [ident(r) for r in home.bank.rows if not r["isRead"]]
    assert len(read) == len(unread) == 20
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    assert [s for s, _ in home.bank.sizes[:5]] == [20, 20, 19, 19, 19]
    assert home.listed_whole()
    assert "20 message(s) are to be opened first in the BBVA Postfach" in said
    never_opened(home, unread)
    only_reads(home, read)
    assert len(home.on_disk()) == 20
    first_detail = next(i for i, a in enumerate(home.bank.asked) if a.startswith("detail:"))
    assert home.bank.asked[:5] == ["list"] * 5 and first_detail >= 5
    nothing_private(home, said, unread + [CUSTOMER])


def test_sixty_rows_with_every_unread_one_on_the_last_page(home):
    """Case 17."""
    home.bank.rows = paged(60, lambda n: n >= 40)
    unread = [ident(r) for r in home.bank.rows[40:]]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    assert [s for s, _ in home.bank.sizes[:7]] == [20, 20, 20, 19, 19, 19, 19]
    assert home.listed_whole()
    never_opened(home, unread)
    only_reads(home, [ident(r) for r in home.bank.rows[:40]])
    assert len(home.on_disk()) == 40
    assert "20 message(s) are to be opened first in the BBVA Postfach" in said


def test_a_flag_that_changes_between_the_two_reads_is_not_opened(home, monkeypatch):
    """Case 18. Every read of the list in one run must say read. One the
    person opened while the list was read twice is left for the next run,
    and one marked unread again is never opened."""
    home.bank.rows = paged(20, lambda n: n in (1, 4))
    flips = {"M01": True, "L02": False}   # false to true, and true to false
    original = home.bank._list

    def second_read_flips(route, query):
        if query["pageSize"][0] == "19":
            saved = home.bank.rows
            home.bank.rows = [dict(r, isRead=flips[ident(r)]) if ident(r) in flips else r
                              for r in saved]
            try:
                return original(route, query)
            finally:
                home.bank.rows = saved
        return original(route, query)

    monkeypatch.setattr(home.bank, "_list", second_read_flips)
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    assert 19 in [s for s, _ in home.bank.sizes]
    never_opened(home, ["M01", "L02", "L04"])
    assert len(home.on_disk()) == 17
    assert "2 message(s) were not opened, since the Postfach list" in said
    assert "1 message(s) are to be opened first" in said


# -- later runs and records ------------------------------------------------------------

def test_an_unread_message_is_saved_on_the_run_after_it_is_read(home):
    """Case 20 and case 22."""
    home.bank.rows = read_postfach() + [
        message("M5", subject=SECRET, day=SECRET_DAY, attachments=[linked("M5", "Brief.pdf")],
                flag=UNREAD)]
    fresh(home)
    assert home.run_all()[0] == 0
    never_opened(home, ["M5"])
    assert not any("M5" in key for key in home.states())
    assert not any(rec.get("downloaded_ok") for key, rec in home.store("progress.json").items()
                   if isinstance(rec, dict) and "M5" in str(rec.get("item_id")))
    assert "M5" not in home.store("message-attachments.json")
    # Resume counts nothing of M5 as done, and Verify finds no file for it.
    code, said = home.run("--resume")
    assert not any("M5" in key for key in home.states())
    home.run("--verify")
    index = "".join(p.read_text(encoding="utf-8") for p in home.out.rglob("*.csv"))
    assert SECRET not in index
    # The person opens it in the Postfach.
    home.bank.rows[-1]["isRead"] = True
    fresh(home)
    assert home.run_all()[0] == 0
    assert home.details() == ["detail:M5"]
    assert asked_paths(home) == ["/announcements/V01/M5/", "/announcements/V01/M5/pdf/"]
    assert home.states()["message:M5:0"] == "Completed"
    assert "fileM5" in home.on_disk()


def test_a_saved_message_marked_unread_again_is_left_as_it_was(home):
    """Case 21."""
    home.bank.rows = read_postfach()
    assert home.run_all()[0] == 0
    before = home.store("progress.json")
    files = {p: p.read_bytes() for p in home.out.rglob("*.pdf")}
    home.bank.rows[1]["isRead"] = False
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["M1"])
    assert asked_paths(home) == []
    after = home.store("progress.json")
    assert {k: v for k, v in after.items() if "M1" in str(v.get("item_id"))} == \
        {k: v for k, v in before.items() if "M1" in str(v.get("item_id"))}
    assert {p: p.read_bytes() for p in home.out.rglob("*.pdf")} == files
    assert "1 message(s) are to be opened first" in said


def test_two_read_look_alikes_keep_their_own_bytes_beside_an_unread_one(home):
    """Case 23."""
    home.bank.rows = [
        message("R1", subject="Kontoauszug", attachments=[linked("R1", "Brief.pdf")]),
        message("U1", subject="Kontoauszug", attachments=[linked("U1", "Brief.pdf")],
                flag=UNREAD),
        message("R2", subject="Kontoauszug", attachments=[linked("R2", "Brief.pdf")])]
    assert home.run_all()[0] == 0
    first = home.held()
    assert sorted(first.values()) == ["fileR1", "fileR2"]
    never_opened(home, ["U1"])
    home.bank.rows[1]["isRead"] = True
    fresh(home)
    assert home.run_all()[0] == 0
    second = home.held()
    # Each saved key keeps its own bytes, and the third is saved beside them.
    assert {k: v for k, v in second.items() if k in first} == first
    assert sorted(second.values()) == ["fileR1", "fileR2", "fileU1"]


# -- the review of 2026-11-30 -------------------------------------------------------

def test_a_document_named_by_a_read_and_an_unread_row_is_not_opened(home):
    """One document named by two rows is opened only when every row naming
    it says read."""
    shared = letter("D7", subject=SECRET, day=SECRET_DAY, flag=UNREAD)
    shared["id"] = "r-D7b"
    home.bank.rows = read_postfach() + [letter("D7"), shared]
    fresh(home)
    code, said = home.run_all()
    assert code == 0
    never_opened(home, ["D7"])
    only_reads(home, ["M1", "M2", "D1"])
    assert home.on_disk() == ["D1", "fileM1", "fileM2"]
    assert "1 message(s) were not opened, since the Postfach list" in said


def test_a_document_every_row_says_is_read_is_opened_once(home):
    twin = letter("D7")
    twin["id"] = "r-D7b"
    home.bank.rows = read_postfach() + [letter("D7"), twin]
    fresh(home)
    assert home.run_all()[0] == 0
    assert "D7" in home.on_disk()
    assert asked_paths(home).count("/bankingVirtualMails/V02/D7/bankingVirtualDocument/") == 1


def test_diagnose_names_the_flag_candidates_by_type_only(home):
    """Finding 1. A flag name off the shared list, leido or gelesen, is
    written as itself under flag_candidates, with its type and, for a
    boolean, how many rows are true and false, never a value."""
    home.bank.rows = unflagged_postfach()
    home.bank.rows[0]["leido"] = True
    home.bank.rows[1]["leido"] = False
    home.bank.rows[2]["gelesen"] = SECRET
    home.bank.rows[3]["readFlag"] = None
    fresh(home)
    code, said = home.run("--diagnose")
    assert asked_paths(home) == []
    text = (home.out / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    report = json.loads(text)
    found = report["flag_candidates"]
    assert found["leido"] == {"type": "boolean", "true_rows": 1, "false_rows": 1}
    assert found["gelesen"] == {"type": "string"}
    assert found["readFlag"] == {"type": "null"}
    assert found["readDate"]["type"] == "string"
    assert found["isRead"]["type"] == "string"
    assert found["visto"] == "absent"
    assert "list_fields" in report
    for value in (SECRET, "2031-03-02", '"true"', "Information", CUSTOMER):
        assert value not in text, value


UNREAD_NOTE = "shows this message as unread"


def notes_of(home, ident) -> list:
    """The notes progress and the listing keep for `ident`'s documents."""
    out = []
    for store in ("progress.json", "discovery.json"):
        for rec in home.store(store).values():
            if isinstance(rec, dict) and ident in str(rec.get("item_id")):
                out.append(str(rec.get("notes") or ""))
    return out


def test_a_saved_row_now_unread_says_so_plainly(home):
    """Finding 4. A message whose PDF failed, and whose row now says unread,
    is said as unread, not as a document the list no longer shows, and not
    opening it is the rule working, so the run does not fail for it."""
    home.bank.rows = read_postfach()
    home.bank.refuse = {"fileM1": 500}
    assert home.run_all()[0] == 1
    home.bank.refuse = {}
    home.bank.rows[1]["isRead"] = False
    for _ in range(2):
        fresh(home)
        code, said = home.run_all()
        assert code == 0
        never_opened(home, ["M1"])
        assert UNREAD_NOTE in said
        assert "1 message(s) are to be opened first in the BBVA Postfach" in said
    notes = notes_of(home, "M1")
    assert notes and all("no longer shows this document" not in n for n in notes)
    # Said once in each record, never added again on every run.
    assert all(n.count(UNREAD_NOTE) <= 1 for n in notes)
    assert any(UNREAD_NOTE in n for n in notes)


def test_a_listed_message_now_unread_is_not_recorded_failed(home):
    """Recheck of finding 4. Listed by a Discover, unread by the run that
    would download it. Its record is not marked Failed, in progress or the
    listing, its note is kept once, and the run ends 0."""
    home.bank.rows = read_postfach()
    assert home.run("--discover")[0] == 0
    before = home.states()
    home.bank.rows[1]["isRead"] = False
    for _ in range(2):
        fresh(home)
        code, said = home.run_all()
        assert code == 0
        never_opened(home, ["M1"])
        assert UNREAD_NOTE in said
        assert "1 message(s) are to be opened first in the BBVA Postfach" in said
    states = {k: v for k, v in home.states().items() if "M1" in k}
    assert "Failed" not in states.values()
    assert states == {k: v for k, v in before.items() if "M1" in k}
    for rec in home.store("discovery.json").values():
        if "M1" in str(rec.get("item_id")):
            assert rec.get("state") != "Failed"
    assert all(n.count(UNREAD_NOTE) <= 1 for n in notes_of(home, "M1"))
    assert home.on_disk() == ["D1", "fileM2"]


def test_download_again_keeps_a_saved_message_now_unread_as_it_is(home):
    """Recheck of finding 4. Under Download again a saved message whose row
    now says unread keeps its record and file, is said as already saved and
    left as it is, and is no failure."""
    home.bank.rows = read_postfach()
    assert home.run_all()[0] == 0
    files = {p: p.read_bytes() for p in home.out.rglob("*.pdf")}
    saved = {k: v for k, v in home.store("progress.json").items()
             if "M1" in str(v.get("item_id"))}
    home.bank.rows[1]["isRead"] = False
    fresh(home)
    code, said = home.run_all("--redownload")
    assert code == 0
    never_opened(home, ["M1"])
    assert "already saved, left as it is" in said
    after = {k: v for k, v in home.store("progress.json").items()
             if "M1" in str(v.get("item_id"))}
    assert [v.get("downloaded_ok") for v in after.values()] == [True]
    assert [v.get("state") for v in after.values()] == [v.get("state") for v in saved.values()]
    # Its own file stays as it was, and no copy of it is added. The read
    # documents are saved again, as Download again does.
    mine = {p: body for p, body in files.items() if b"(document fileM1)" in body}
    assert mine and all(p.read_bytes() == body for p, body in mine.items())
    assert home.on_disk().count("fileM1") == 1


# -- Recheck 2 of 2026-11-30 ---------------------------------------------------------

def apps_of_the_run(monkeypatch) -> list:
    """The App of each run, kept as its loop starts, so its stats can be read
    after a run that ended on a stop."""
    import bbva_docs as docs
    seen = []
    original = docs.App.process

    def keep(app, *args, **kwargs):
        seen.append(app)
        return original(app, *args, **kwargs)

    monkeypatch.setattr(docs.App, "process", keep)
    return seen


def test_a_sign_out_on_the_list_read_for_a_download_says_so(home, monkeypatch):
    """The list read that tells whether a document is still read answers
    signed out. The run says to sign in again and counts the session as
    ended, as a sign-out on the download itself does."""
    home.bank.rows = read_postfach()
    assert home.run("--discover")[0] == 0
    home.bank.signs_out = "all"
    apps = apps_of_the_run(monkeypatch)
    fresh(home)
    with pytest.raises(SystemExit) as stop:
        home.run("--resume")
    assert stop.value.code == 0
    said = " ".join(home.capsys.readouterr().out.split())
    assert "Your session has expired" in said
    assert apps and apps[-1].stats.get("session_expired") == 1
    assert asked_paths(home) == []
    assert home.on_disk() == []


def test_the_fallback_for_a_row_not_shown_read_leaves_the_record_as_it_is(home, monkeypatch):
    """The fallback in resolve_item, met when the first check did not see the
    row, does what the first check does. The record keeps its state, its
    note is written once, and the run does not fail for it."""
    home.bank.rows = read_postfach()
    assert home.run("--discover")[0] == 0
    before = home.states()
    home.bank.rows[1]["isRead"] = False
    # The first check passes it by, so only resolve_item meets it.
    monkeypatch.setattr(site, "not_opened", lambda *a, **k: None)
    apps = apps_of_the_run(monkeypatch)
    for _ in range(2):
        fresh(home)
        code, said = home.run_all()
        assert code == 0
        never_opened(home, ["M1"])
        assert UNREAD_NOTE in said
        assert "1 message(s) are to be opened first in the BBVA Postfach" in said
        assert apps[-1].stats["failed"] == 0
    states = {k: v for k, v in home.states().items() if "M1" in k}
    assert "Failed" not in states.values()
    assert states == {k: v for k, v in before.items() if "M1" in k}
    assert all(n.count(UNREAD_NOTE) <= 1 for n in notes_of(home, "M1"))
