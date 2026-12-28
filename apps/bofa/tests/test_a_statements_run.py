"""A Bank of America run through its own main, on a stand-in statements page
(standin_bank). Discover lists every account's statements, Pilot files a
statement only when its text names its own day and account better than any
it could be taken for, and everything else is kept in Manual Review or not
kept at all. Login says a session is signed in only when the list answered.
The one press is the Statements heading, when the page leaves it shut, and
paperpull_core.pressing.click is the stand-in's own here (standin_bank.press).
Every value is invented."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import bofa_docs as app_mod
import bofa_site as site
import standin_bank as sb
from paperpull_core import delivery, pressing, testkit
from paperpull_core.run_reporting import PREFIX

INVENTED = ("K-ALPHA-0001", "K-BRAVO-0002", "DOC000000000101", "TOKEN-T", "STANDINTOKEN",
            "lookupDocuments", "getpdf")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    site.forget()
    monkeypatch.setattr(pressing, "click", sb.press)
    yield
    site.forget()


def _config(tmp_path, **more):
    cfg = tmp_path / "config.json"
    data = {"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
            "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
            "document_types": ["Statement", "Tax Document"], "default_start_date": "",
            "min_pdf_bytes": 2000, "max_path_length": 240,
            "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}
    data.update(more)
    cfg.write_text(json.dumps(data), encoding="utf-8")
    return cfg


def statement_pdf(row, account=None, day=None):
    """A statement that names its own day and account, or the ones given."""
    when = day or row.get("date") or "2000-01-01"
    y, m, d = when.split("-")
    month = ("January February March April May June July August September October "
             "November December").split()[int(m) - 1]
    return testkit.text_pdf(["Bank of America", account or row.get("accountDisplayName", ""),
                             "Statement for the period ending %s %d, %s" % (month, int(d), y),
                             "Page 1 of 4"])


@pytest.fixture
def bank(monkeypatch):
    page = sb.Bank()
    page.pdf_maker = statement_pdf
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "browser", lambda self: None)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.tabs, "on_its_site", lambda app, *a, **k: page)
    return page


def run(tmp_path, *args, **config):
    cfg = _config(tmp_path, **config)
    try:
        code = app_mod.main([*args, "--config", str(cfg)])
    except SystemExit as e:
        code = ("exit", e.code)
    return code


def result(out):
    lines = [line for line in out.splitlines() if line.startswith(PREFIX)]
    payload = lines[-1][len(PREFIX):]
    return json.loads(payload if payload.startswith("{") else payload.split(" ", 1)[1])


def records(tmp_path, name="progress.json"):
    path = tmp_path / "out" / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def no_presses(page):
    assert not [a for a in page.asked if a[0] in sb.PRESSES or a[0] == "goto"], page.asked


def combined_list(bank, every_selected=False):
    """The first list names both accounts, but the page requests neither by
    its listed value. Each answer for one account then marks only that
    account selected, as GalmWing saw the bank answer (PR #288), unless
    `every_selected`, the shape the tests of 0.74.0 assumed."""
    listed = [dict(account, selected=True) for account in sb.ACCOUNTS]
    rows = [sb.STATEMENTS[(account[sb.KEY], "2026")][0] for account in listed]
    bank.first_body = {sb.KEY: "ALL-STANDIN", "docCategoryId": "CAT-STMT", "year": "2026"}
    bank.listed = sb.answer(rows, listed)
    bank.later_accounts = listed
    bank.selects_the_asked = not every_selected


# -- Discover ------------------------------------------------------------------

def test_discover_lists_every_accounts_statements(tmp_path, bank, capsys):
    assert run(tmp_path, "--discover") == 0
    out = capsys.readouterr().out
    known = records(tmp_path, "discovery.json")
    assert sorted((r["account"], r["date"]) for r in known.values()) == [
        ("Everyday Checking", "2025-12-15"), ("Everyday Checking", "2026-01-15"),
        ("Everyday Checking", "2026-02-15"), ("Travel Card", "2026-01-15")]
    assert all(r["document_id"] and r["account_ref"] and r["year"] for r in known.values())
    assert result(out)["stopped"] == 0
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is True
    no_presses(bank)


@pytest.mark.parametrize("reply", ["both accounts", "an unmarked row"])
def test_discover_does_not_finish_with_unconfirmed_accounts(tmp_path, bank, reply):
    combined_list(bank)
    original = bank.answer_list
    alpha, bravo = (a[sb.KEY] for a in sb.ACCOUNTS)

    def answer(body):
        if body[sb.KEY] == alpha:
            return original(body)
        if reply == "both accounts":
            return bank.listed["documentList"]
        return [{k: v for k, v in row.items() if k != sb.KEY} for row in original(body)]

    bank.answer_list = answer
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert {ask["body"][sb.KEY] for ask in bank.lists} == {alpha, bravo}
    assert not records(tmp_path, "discovery.json")


CHARLIE = {sb.KEY: "K-CHARLIE-0003", "accountDisplayName": "Home Loan", "productCode": "PC3",
           "productSubCode": "S3", "groupCode": "LOAN", "selected": True}


def three_accounts_combined(bank, empty_first=False):
    """Three accounts shown at once, the third with no statement in any
    year, as a loan or a new account that only gets notices."""
    listed = [dict(account, selected=True) for account in sb.ACCOUNTS]
    listed = [CHARLIE] + listed if empty_first else listed + [CHARLIE]
    rows = [sb.STATEMENTS[(account[sb.KEY], "2026")][0] for account in sb.ACCOUNTS]
    bank.first_body = {sb.KEY: "ALL-STANDIN", "docCategoryId": "CAT-STMT", "year": "2026"}
    bank.listed = sb.answer(rows, listed)
    bank.later_accounts = listed
    bank.selects_the_asked = True


@pytest.mark.parametrize("empty_first", [False, True])
def test_an_account_with_no_statement_is_taken_beside_others_statements_of_its_years(
        tmp_path, bank, empty_first, capsys):
    """Each answer is marked for the account asked alone. A third account
    whose answers hold no statement at all, read first or last, is taken as
    one with none, since the other accounts' lists of the same years held
    statements of their own, and Discover says how many (PR #288)."""
    three_accounts_combined(bank, empty_first)
    assert run(tmp_path, "--discover") == 0
    known = records(tmp_path, "discovery.json")
    assert sorted((r["account"], r["date"]) for r in known.values()) == [
        ("Everyday Checking", "2025-12-15"), ("Everyday Checking", "2026-01-15"),
        ("Everyday Checking", "2026-02-15"), ("Travel Card", "2026-01-15")]
    asked = [ask["body"]["year"] for ask in bank.lists if ask["body"][sb.KEY] == CHARLIE[sb.KEY]]
    assert sorted(asked) == ["2025", "2026"]
    out = capsys.readouterr().out
    assert "1 account(s) answered with no statements in any year." in out, out
    assert "Home Loan" not in out.split("Accounts with statements")[0]


def test_no_line_of_accounts_with_none_when_every_account_has_statements(tmp_path, bank,
                                                                         capsys):
    combined_list(bank)
    assert run(tmp_path, "--discover") == 0
    assert "answered with no statements" not in capsys.readouterr().out


def test_three_accounts_answered_with_one_list_still_stop(tmp_path, bank):
    three_accounts_combined(bank)
    bank.answer_list = lambda body: list(bank.listed["documentList"])
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")


def test_an_account_named_on_another_accounts_statement_still_stops_with_three(tmp_path, bank):
    three_accounts_combined(bank)
    original = bank.answer_list
    charlie, alpha = CHARLIE[sb.KEY], sb.ACCOUNTS[0][sb.KEY]
    bank.answer_list = lambda body: (original(dict(body, **{sb.KEY: alpha}))
                                     if body[sb.KEY] == charlie else original(body))
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")


def test_the_stop_for_an_unconfirmed_account_says_how_many_in_its_file(tmp_path, bank):
    combined_list(bank)
    bank.answer_list = lambda body: []
    assert run(tmp_path, "--discover") == ("exit", 0)
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    said = json.loads(written.read_text(encoding="utf-8"))["extra"]["postmortem"]
    assert (said["accounts_read_one_by_one"], said["accounts_not_confirmed"],
            said["accounts_with_their_own_statements"],
            said["accounts_not_shown_to_have_none"]) == (2, 2, 0, 2), said
    text = written.read_text(encoding="utf-8")
    for value in INVENTED + ("Everyday Checking", "Travel Card"):
        assert value not in text, value


@pytest.mark.parametrize("reply", ["the account before", "an account not listed"])
def test_discover_stops_on_an_answer_for_another_account(tmp_path, bank, reply):
    """A late answer, the one for the account asked before, or a row of an
    account the list does not show, is never taken for the account asked."""
    combined_list(bank)
    original = bank.answer_list
    alpha, bravo = (a[sb.KEY] for a in sb.ACCOUNTS)

    def answer(body):
        if body[sb.KEY] == alpha:
            return original(body)
        if reply == "the account before":
            return original(dict(body, **{sb.KEY: alpha}))
        return [dict(row, **{sb.KEY: "K-OTHER-7777"}) for row in original(body)]

    bank.answer_list = answer
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")


def test_a_scoped_run_confirms_an_account_with_no_statement_that_year(tmp_path, bank):
    """The travel card has no statement in 2025. A run of 2025 alone reads
    its 2026 list to prove the field names it, and keeps none of its rows."""
    combined_list(bank)
    assert run(tmp_path, "--discover", "--year", "2025") == 0
    known = records(tmp_path, "discovery.json")
    assert [(r["account"], r["date"]) for r in known.values()] == [("Everyday Checking", "2025-12-15")]
    bravo = sb.ACCOUNTS[1][sb.KEY]
    assert [ask["body"]["year"] for ask in bank.lists if ask["body"][sb.KEY] == bravo] == ["2025", "2026"]


def test_a_scoped_run_takes_an_account_with_none_beside_anothers_statements_of_that_year(
        tmp_path, bank, capsys):
    """The travel card answers no statement in any year. Its 2025 list was
    asked for it alone and held none, while the checking account's 2025
    list held its own, so the card is taken as one with none."""
    combined_list(bank)
    original = bank.answer_list
    bravo = sb.ACCOUNTS[1][sb.KEY]
    bank.answer_list = lambda body: [] if body[sb.KEY] == bravo else original(body)
    assert run(tmp_path, "--discover", "--year", "2025") == 0
    known = records(tmp_path, "discovery.json")
    assert [(r["account"], r["date"]) for r in known.values()] == [("Everyday Checking", "2025-12-15")]
    assert [ask["body"]["year"] for ask in bank.lists if ask["body"][sb.KEY] == bravo] == ["2025", "2026"]
    assert "1 account(s) answered with no statements in any year." in capsys.readouterr().out


def test_a_scoped_run_still_stops_when_no_account_has_a_statement(tmp_path, bank):
    combined_list(bank)
    bank.answer_list = lambda body: []
    assert run(tmp_path, "--discover", "--year", "2025") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")
    bravo = sb.ACCOUNTS[1][sb.KEY]
    assert [ask["body"]["year"] for ask in bank.lists if ask["body"][sb.KEY] == bravo] == ["2025", "2026"]


def test_a_scoped_run_stops_on_another_accounts_row_in_a_year_read_to_confirm(tmp_path, bank):
    combined_list(bank)
    original = bank.answer_list
    alpha, bravo = (a[sb.KEY] for a in sb.ACCOUNTS)

    def answer(body):
        if body[sb.KEY] == bravo and body["year"] == "2026":
            return original(dict(body, **{sb.KEY: alpha}))
        return original(body)

    bank.answer_list = answer
    assert run(tmp_path, "--discover", "--year", "2025") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")


def test_a_one_account_sign_in_reads_as_before(tmp_path, bank):
    """One account, selected and sent by its listed value, is never read
    the combined way, and its run asks what main asked."""
    one = dict(sb.ACCOUNTS[0])
    bank.listed = sb.answer(sb.STATEMENTS[(one[sb.KEY], "2026")], [one])
    bank.later_accounts = [one]
    assert run(tmp_path, "--discover") == 0
    assert site._learned["call"].verify_account_scope is False
    assert [(a["body"][sb.KEY], a["body"]["year"]) for a in bank.lists] == [
        (one[sb.KEY], "2026"), (one[sb.KEY], "2025")]
    assert len(records(tmp_path, "discovery.json")) == 3


def test_two_accounts_of_one_name_keep_their_statements_of_one_day(tmp_path, bank, monkeypatch):
    twin = dict(sb.ACCOUNTS[1], accountDisplayName="Everyday Checking")
    monkeypatch.setattr(sb, "ACCOUNTS", [sb.ACCOUNTS[0], twin])
    bank.listed = sb.answer(sb.STATEMENTS[("K-ALPHA-0001", "2026")], accounts=sb.ACCOUNTS)
    other = sb.row("DOC000000000201", twin, "2026-01-15")
    bank.answer_list = lambda body: ([other] if body[sb.KEY] == "K-BRAVO-0002" and body["year"] == "2026"
                                     else list(sb.STATEMENTS.get((body[sb.KEY], body["year"]), [])))
    assert run(tmp_path, "--discover") == 0
    known = records(tmp_path, "discovery.json")
    jan = sorted((r["occurrence"], r["account_ref"]) for r in known.values() if r["date"] == "2026-01-15")
    assert [o for o, _ in jan] == [0, 1] and {a for _, a in jan} == {"K-ALPHA-0001", "K-BRAVO-0002"}


def test_discover_off_the_statements_page_stops_and_says_where_to_go(tmp_path, bank, capsys):
    bank.url = "https://secure.bankofamerica.com/myaccounts/overview/?k=X"
    assert run(tmp_path, "--discover") == ("exit", 0)
    raw = capsys.readouterr().out
    assert "not on Statements & Documents" in " ".join(raw.split())
    assert result(raw)["stopped"] == 1
    assert bank.reloads == 0 and not bank.lists
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def test_a_page_the_app_does_not_know_stops_with_a_failure_file_of_counts(tmp_path, bank, capsys):
    bank.first_body = {"unknown": "K-ALPHA-0001", "other": "x", "year": "2026"}
    assert run(tmp_path, "--pilot") == ("exit", 0)
    out = " ".join(capsys.readouterr().out.split())
    assert "did not answer the way this app knows" in out and "a new issue" in out
    files = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert len(files) == 1
    written = files[0].read_text(encoding="utf-8")
    for value in INVENTED + ("Everyday Checking", "Dana"):
        assert value not in written, value
    assert not bank.pdfs and not list((tmp_path / "out").rglob("*.pdf"))


def test_with_no_browser_open_discover_says_to_sign_in_first(tmp_path, monkeypatch, capsys):
    def gone(self):
        raise SystemExit("Could not connect to your signed-in browser.\nRun login.bat first.")
    monkeypatch.setattr(app_mod.App, "browser", gone)
    monkeypatch.setattr(site, "collect_documents", lambda *a, **k: pytest.fail("the list was asked for"))
    code = run(tmp_path, "--discover")
    assert code[0] == "exit" and "Run login.bat first" in str(code[1])


# -- Pilot and the identity check ------------------------------------------------

def test_pilot_after_a_combined_list_files_the_right_statements_for_both_accounts(tmp_path, bank):
    combined_list(bank)
    assert run(tmp_path, "--pilot") == 0
    known = records(tmp_path, "discovery.json")
    expected = {(account_ref, row["docId"]) for (account_ref, _), rows in sb.STATEMENTS.items()
                for row in rows}
    assert {(r["account_ref"], r["document_id"]) for r in known.values()} == expected
    done = records(tmp_path)
    assert {(r["account_ref"], r["document_id"]) for r in done.values()
            if r["downloaded_ok"] and r["state"] == "Completed"} == expected
    assert sorted(bank.pdfs) == sorted(sb.LINK_BASE + doc_id for _, doc_id in expected)
    assert len(list((tmp_path / "out" / "Statements").glob("*.pdf"))) == len(expected)
    no_presses(bank)


def test_pilot_after_a_combined_list_read_again_in_another_order(tmp_path, bank):
    """The list read again for a download shows the accounts the other way
    round. Each statement is still asked for under its own account."""
    combined_list(bank)
    bank.later_accounts = list(reversed(bank.later_accounts))
    assert run(tmp_path, "--pilot") == 0
    expected = {(account_ref, row["docId"]) for (account_ref, _), rows in sb.STATEMENTS.items()
                for row in rows}
    done = records(tmp_path)
    assert {(r["account_ref"], r["document_id"]) for r in done.values()
            if r["downloaded_ok"] and r["state"] == "Completed"} == expected


def test_download_stops_if_the_scoped_list_no_longer_confirms_its_rows(tmp_path, bank, capsys):
    combined_list(bank)
    original = bank.answer_list

    def answer(body):
        rows = original(body)
        reads = sum(1 for ask in bank.lists if ask["body"] == body)
        if reads > 1:
            return [{k: v for k, v in row.items() if k != sb.KEY} for row in rows]
        return rows

    bank.answer_list = answer
    assert run(tmp_path, "--pilot", "--year", "2026") == ("exit", 0)
    assert result(capsys.readouterr().out)["list_not_read"] == 1
    assert len(records(tmp_path, "discovery.json")) == 3
    assert not bank.pdfs
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_pilot_files_each_statement_that_names_its_own_day_and_account(tmp_path, bank, capsys):
    assert run(tmp_path, "--pilot") == 0
    saved = sorted(p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf"))
    assert saved == ["2025-12-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Travel Card.pdf",
                     "2026-02-15 Bank of America Statement - Everyday Checking.pdf"]
    done = records(tmp_path)
    assert len(done) == 4 and all(r["downloaded_ok"] for r in done.values())
    assert result(capsys.readouterr().out)["new_files"] == 4
    assert sorted(bank.pdfs) == sorted(sb.LINK_BASE + d for d in (
        "DOC000000000091", "DOC000000000101", "DOC000000000102", "DOC000000000201"))
    no_presses(bank)


def test_pilot_on_a_page_whose_reload_shuts_the_statements_heading_files_its_statements(
        tmp_path, bank, capsys):
    """appchamp's first real run (#121, 2026-10-26). Discover listed every
    statement, then Pilot and Resume each stopped on the first one because
    the reload left the Statements heading shut and no Download PDF link was
    drawn. The heading is opened once, the way both recordings opened it."""
    bank.heading = bank.heading_on_reload = "shut"
    assert run(tmp_path, "--pilot", "--max-docs", "1") == 0
    saved = [p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")]
    assert saved == ["2026-02-15 Bank of America Statement - Everyday Checking.pdf"]
    assert [a for a in bank.asked if a[0] in sb.PRESSES] == [("click", "the Statements heading")]
    assert not [a for a in bank.asked if a[0] == "goto"]
    # Discover listed without it, and the download heard the page again.
    assert bank.reloads == 2


def test_pilot_on_a_page_whose_links_open_by_a_script_files_every_statement(tmp_path, bank, capsys):
    """appchamp's second real run (#121, 2026-10-27). The one link drawn had
    "#" for its address. One link is pressed, once, and every statement is
    asked with its own row's call, the PDF the press brought kept nowhere."""
    bank.links = sb.script_links(bank.listed["documentList"])
    bank.press_downloads = lambda row: ["blob:https://secure.bankofamerica.com/0f0e-sample"]
    assert run(tmp_path, "--pilot") == 0
    saved = sorted(p.name for p in (tmp_path / "out").rglob("*.pdf"))
    assert saved == ["2025-12-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Travel Card.pdf",
                     "2026-02-15 Bank of America Statement - Everyday Checking.pdf"]
    assert result(capsys.readouterr().out)["new_files"] == 4
    assert [a for a in bank.asked if a[0] in sb.PRESSES] == [
        ("click", "a statement's Download PDF link")]
    # Once again for the statement pressed, then once for each statement.
    asked = [json.loads(c["body"])["docId"] for c in bank.pdf_calls]
    assert asked[0] == "DOC000000000101" and sorted(asked[1:]) == [
        "DOC000000000091", "DOC000000000101", "DOC000000000102", "DOC000000000201"]
    assert ("delete", "blob:https://secure.bankofamerica.com/0f0e-sample") in bank.downloads_ended
    assert not bank.pdfs and not list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))


def test_pilot_at_the_second_address_files_every_statement(tmp_path, bank, capsys):
    """crazyhorse90210's run (#121, 2026-10-28) stopped on "The Bank of
    America tab is not on Statements & Documents" with the window on it, at
    /statements-documents/home/. The same page there files its statements,
    by the press its links need when they open by a script."""
    bank.url = sb.SECOND_PAGE_URL
    bank.links = sb.script_links(bank.listed["documentList"])
    assert run(tmp_path, "--pilot") == 0
    saved = sorted(p.name for p in (tmp_path / "out").rglob("*.pdf"))
    assert saved == ["2025-12-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Everyday Checking.pdf",
                     "2026-01-15 Bank of America Statement - Travel Card.pdf",
                     "2026-02-15 Bank of America Statement - Everyday Checking.pdf"]
    out = capsys.readouterr().out
    assert result(out)["new_files"] == 4 and "not on Statements & Documents" not in out


def test_something_over_a_download_pdf_link_stops_the_run(tmp_path, bank, capsys, monkeypatch):
    bank.links = sb.script_links(bank.listed["documentList"])

    def covered(page, el, *, css, what, words, step="press a control", **k):
        raise pressing.Covered(step, "something on the page is over the control",
                               ["Something on the page covers %s, so nothing was pressed." % what,
                                pressing.AGAIN], {"verdict": "covered"})
    monkeypatch.setattr(pressing, "click", covered)
    assert run(tmp_path, "--pilot") == ("exit", 0)
    raw = capsys.readouterr().out
    assert "covers a statement's Download PDF link, so nothing was pressed" in " ".join(raw.split())
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "download a statement" and report["extra"]["verdict"] == "covered"
    assert result(raw)["stopped"] == 1
    assert not bank.pdf_calls and not list((tmp_path / "out").rglob("*.pdf"))


def test_discover_and_login_on_a_shut_heading_press_nothing(tmp_path, bank, capsys):
    """A list needs no PDF link. appchamp's Discover listed every statement
    with the heading shut, and still does, pressing nothing."""
    bank.heading = bank.heading_on_reload = "shut"
    assert run(tmp_path, "--discover") == 0
    raw = capsys.readouterr().out
    assert result(raw)["stopped"] == 0 and len(records(tmp_path, "discovery.json")) == 4
    assert run(tmp_path, "--login") in (0, None)
    assert "Success: the statements list answered, with 2 account(s)." in capsys.readouterr().out
    no_presses(bank)


def test_a_page_whose_links_hide_their_address_stops_with_its_counts(tmp_path, bank, capsys):
    """What the failure file says when no form can be learned, so the next
    round knows why. Counts and fixed words only, never an address."""
    bank.heading = bank.heading_on_reload = "shut"
    bank.opened = sb.answer(sb.STATEMENTS[("K-ALPHA-0001", "2026")])
    bank.links = [{"name": "Download PDF for January Statement for Everyday Checking",
                   "href": "javascript:void(0)", "raw": "javascript:void(0)",
                   "data": ["DOC000000000101"]}]
    # Its press asks for something that is no PDF.
    bank.press_calls = lambda row: [dict(sb.json_call(row)[0], answer="application/json")]
    assert run(tmp_path, "--pilot", "--max-docs", "1") == ("exit", 0)
    out = " ".join(capsys.readouterr().out.split())
    assert "brought no PDF this app could hear" in out and "a new issue" in out
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "download a statement"
    assert report["reason"] == "no pdf url after the link was pressed"
    said = report["extra"]["postmortem"]
    assert said["statements_heading"] == "opened" and said["pdf_links"] == 1
    assert said["links_to_no_page"] == 1 and said["links_with_an_id_elsewhere"] == 1
    assert said["links_with_an_id"] == 0 and said["times_the_list_was_read"] == 2
    assert (said["pdf_link"], said["urls_read_after_the_link_was_pressed"], said["pdf_files_read"],
            said["pdf_urls"]) == ("pressed", 1, 0, 0)
    text = written.read_text(encoding="utf-8")
    for value in INVENTED + ("Everyday Checking", "Dana", "javascript"):
        assert value not in text, value
    assert not bank.pdfs and not list((tmp_path / "out").rglob("*.pdf"))


def test_something_over_the_statements_heading_stops_the_run(tmp_path, bank, capsys, monkeypatch):
    """A press the core will not make, a chat bubble over the heading say,
    stops the run with the stop said and a failure file of its facts."""
    bank.heading = bank.heading_on_reload = "shut"

    def covered(page, el, *, css, what, words, step="press a control", **k):
        raise pressing.Covered(step, "something on the page is over the control",
                               ["Something on the page covers %s, so nothing was pressed." % what,
                                pressing.AGAIN], {"verdict": "covered"})
    monkeypatch.setattr(pressing, "click", covered)
    assert run(tmp_path, "--pilot") == ("exit", 0)
    raw = capsys.readouterr().out
    assert "covers the Statements heading, so nothing was pressed" in " ".join(raw.split())
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "expand the statements heading"
    assert report["extra"]["verdict"] == "covered"
    assert result(raw)["stopped"] == 1
    assert not bank.pdfs and not list((tmp_path / "out").rglob("*.pdf"))


JANUARY_CHECKING = "2026-01-15 Bank of America Statement - Everyday Checking.pdf"


def names_the_card_for_januarys_checking(row):
    """The checking account's January statement naming the card, which has
    a statement of the same day. Every other statement is its own."""
    if row.get("docId") == "DOC000000000101":
        return statement_pdf(row, account="Travel Card")
    return statement_pdf(row)


def test_pilot_with_max_docs_takes_only_that_many(tmp_path, bank, capsys):
    assert run(tmp_path, "--pilot", "--max-docs", "1") == 0
    saved = [p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")]
    assert saved == ["2026-02-15 Bank of America Statement - Everyday Checking.pdf"]
    assert len(bank.pdfs) == 1


def test_a_statement_naming_another_accounts_is_kept_for_review_not_filed(tmp_path, bank, capsys):
    bank.pdf_maker = names_the_card_for_januarys_checking
    run(tmp_path, "--pilot")
    filed = {p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")}
    assert JANUARY_CHECKING not in filed and len(filed) == 3
    review = [p.name for p in (tmp_path / "out" / "Manual Review").glob("*.pdf")]
    assert review == [JANUARY_CHECKING], review
    got = result(capsys.readouterr().out)
    assert got["wrong_document"] == 1 and got["manual_review"] == 1
    assert list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))


def test_with_refuse_wrong_documents_set_a_wrong_statement_is_not_kept(tmp_path, bank, capsys):
    bank.pdf_maker = names_the_card_for_januarys_checking
    run(tmp_path, "--pilot", refuse_wrong_documents=True)
    assert JANUARY_CHECKING not in {p.name for p in (tmp_path / "out").rglob("*.pdf")}
    assert result(capsys.readouterr().out)["wrong_document"] == 1


def test_a_statement_sharing_its_day_with_another_account_is_still_checked_by_its_day(
        tmp_path, bank, capsys):
    """January's checking statement shares its day with the card's, so the
    check against that one tells them apart by account alone. It comes back
    as December's checking statement, which names the right account, and
    only the check against its own account's either side refuses it."""
    bank.pdf_maker = lambda row: (statement_pdf(row, day="2025-12-15")
                                  if row.get("docId") == "DOC000000000101" else statement_pdf(row))
    run(tmp_path, "--pilot")
    filed = {p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")}
    assert JANUARY_CHECKING not in filed and len(filed) == 3
    assert [p.name for p in (tmp_path / "out" / "Manual Review").glob("*.pdf")] == [JANUARY_CHECKING]
    assert result(capsys.readouterr().out)["wrong_document"] == 1


def test_with_refuse_wrong_documents_set_another_months_statement_is_not_kept(tmp_path, bank, capsys):
    bank.pdf_maker = lambda row: statement_pdf(row, day="2026-01-15" if row.get("date") == "2026-02-15" else None)
    run(tmp_path, "--pilot", refuse_wrong_documents=True)
    names = {p.name for p in (tmp_path / "out").rglob("*.pdf")}
    assert "2026-02-15 Bank of America Statement - Everyday Checking.pdf" not in names
    assert result(capsys.readouterr().out)["wrong_document"] == 1


def test_a_file_the_bank_names_for_another_day_is_never_filed(tmp_path, bank, capsys):
    bank.pdf_disposition = 'attachment; filename="eStmt_2024-11-30.pdf"'
    run(tmp_path, "--pilot")
    assert not list((tmp_path / "out" / "Statements").glob("*.pdf"))
    assert len(list((tmp_path / "out" / "Manual Review").glob("*.pdf"))) == 4
    got = result(capsys.readouterr().out)
    assert got["wrong_document"] == 4 and got["new_files"] == 0


def test_a_file_named_for_another_day_that_could_not_be_kept_is_a_failed_capture(tmp_path, bank, capsys,
                                                                                 monkeypatch):
    """It was said to be in Manual Review, with nothing there (#333)."""
    bank.pdf_disposition = 'attachment; filename="eStmt_2024-11-30.pdf"'
    monkeypatch.setattr(delivery, "place", lambda *a, **kw: delivery.Delivery(delivery.CUT_SHORT))
    run(tmp_path, "--pilot")
    said = capsys.readouterr().out
    got = result(said)
    assert got["failed"] == 4 and got["wrong_document"] == 0 and got["manual_review"] == 0
    assert "in Manual Review" not in said and "cut short" in said
    assert {r["state"] for r in records(tmp_path).values()} == {"Failed"}


def test_with_refuse_wrong_documents_set_a_file_named_for_another_day_is_not_kept(tmp_path, bank, capsys):
    bank.pdf_disposition = 'attachment; filename="eStmt_2024-11-30.pdf"'
    run(tmp_path, "--pilot", refuse_wrong_documents=True)
    assert not list((tmp_path / "out").rglob("*.pdf"))
    assert result(capsys.readouterr().out)["wrong_document"] == 4


def test_a_statement_alone_in_its_account_is_still_checked_by_its_day(tmp_path, bank, capsys):
    """The card has one statement, so it has nothing either side, and its
    day is checked all the same. It comes back as another month's, with no
    day in its file name."""
    bank.pdf_disposition = "inline"
    bank.pdf_maker = lambda row: (statement_pdf(row, day="2025-11-20")
                                  if row.get("docId") == "DOC000000000201" else statement_pdf(row))
    run(tmp_path, "--pilot")
    filed = {p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")}
    assert "2026-01-15 Bank of America Statement - Travel Card.pdf" not in filed and len(filed) == 3
    assert result(capsys.readouterr().out)["wrong_document"] == 1


def test_a_statement_the_page_could_not_ask_for_stops_the_run(tmp_path, bank, capsys):
    bank.pdf_raises = RuntimeError("TypeError: Failed to fetch")
    assert run(tmp_path, "--pilot") == ("exit", 0)
    got = result(capsys.readouterr().out)
    assert got["stopped"] == 1 and got["failed"] == 0 and len(bank.pdfs) == 1


def test_a_statement_whose_text_cannot_be_checked_is_kept_for_review(tmp_path, bank, capsys):
    bank.pdf_maker = lambda row: testkit.sample_pdf()
    run(tmp_path, "--pilot")
    assert not list((tmp_path / "out" / "Statements").glob("*.pdf"))
    assert len(list((tmp_path / "out" / "Manual Review").glob("*.pdf"))) == 4
    assert result(capsys.readouterr().out)["new_files"] == 0


def test_a_run_hands_the_bytes_to_place_with_their_identity_and_rivals(tmp_path, bank, monkeypatch):
    """January's two statements share a day, so each is handed to place
    with the other as what it could be taken for."""
    spy = testkit.StrictDelivery().install(monkeypatch)
    run(tmp_path, "--pilot", "--start-date", "2026-01-01", "--end-date", "2026-01-31")
    places = [c for c in spy.calls if c.name == "place"]
    assert len(places) == 2
    for call in places:
        expect, rivals = call.arguments["expect"], call.arguments["rivals"]
        assert expect.date == "2026-01-15" and expect.label in ("Everyday Checking", "Travel Card")
        assert [r.label for r in rivals] == [{"Everyday Checking": "Travel Card",
                                               "Travel Card": "Everyday Checking"}[expect.label]]


def test_a_statement_naming_another_month_of_its_account_is_kept_for_review(tmp_path, bank, capsys):
    """February's statement comes back naming January's day."""
    bank.pdf_maker = lambda row: statement_pdf(row, day="2026-01-15" if row.get("date") == "2026-02-15" else None)
    run(tmp_path, "--pilot")
    filed = {p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf")}
    assert "2026-02-15 Bank of America Statement - Everyday Checking.pdf" not in filed
    assert "2026-01-15 Bank of America Statement - Everyday Checking.pdf" in filed
    assert result(capsys.readouterr().out)["wrong_document"] == 1


def test_a_statement_no_longer_listed_is_not_asked_for(tmp_path, bank, capsys):
    assert run(tmp_path, "--discover") == 0
    bank.answer_list = lambda body: []
    run(tmp_path, "--resume", "--yes")
    assert not bank.pdfs and not list((tmp_path / "out").rglob("*.pdf"))


def test_a_sign_in_part_way_stops_the_run(tmp_path, bank, capsys):
    """The statement is refused and so is the list read after it, which
    is a session that ended."""
    real = bank.evaluate

    def signs_out(js, arg=None):
        got = real(js, arg)
        if "content-disposition" in js:
            bank.list_status = 401
        return got
    bank.evaluate = signs_out
    bank.pdf_status = 401
    code = run(tmp_path, "--pilot")
    assert code == 2 or code == ("exit", 0)
    out = capsys.readouterr().out
    assert "session has expired" in out and result(out)["new_files"] == 0
    assert result(out)["stopped"] == 1 and len(bank.pdfs) == 1
    assert "Nothing was saved, and the next run tries it again" not in out
    assert records(tmp_path) == {}


REFUSED = "DOC000000000101"


def refuses_one(bank, status=403):
    """A bank that refuses one statement's PDF with `status` while every
    list and every other statement reads."""
    real = bank.evaluate

    def refuse(js, arg=None):
        if "content-disposition" in js and isinstance(arg, str) and arg.endswith(REFUSED):
            bank.pdfs.append(arg)
            return {"status": status, "url": arg, "ct": "text/html", "cd": "", "b64": ""}
        return real(js, arg)
    bank.evaluate = refuse


@pytest.mark.parametrize("status", [401, 403])
def test_one_statement_refused_while_the_list_reads_fails_alone_and_the_rest_are_saved(
        tmp_path, bank, capsys, status):
    """The refused statement stopped the run before, so the statements
    after it were never asked for, and every later run, Continue included,
    stopped at it again (#124)."""
    refuses_one(bank, status)
    code = run(tmp_path, "--pilot")
    out = capsys.readouterr().out
    # 1 is a run that finished with a document failed, never a stop (2).
    assert code == 1, out
    got = result(out)
    assert got["stopped"] == 0 and got["new_files"] == 3 and got["failed"] == 1
    states = {r["document_id"]: r["state"] for r in records(tmp_path).values()}
    assert states == {"DOC000000000091": "Completed", "DOC000000000101": "Failed",
                      "DOC000000000102": "Completed", "DOC000000000201": "Completed"}
    assert out.count("Nothing was saved, and the next run tries it again") == 1
    assert "session has expired" not in out
    assert bank.pdfs.count(sb.LINK_BASE + REFUSED) == 1
    saved = sorted(p.name for p in (tmp_path / "out").rglob("*.pdf"))
    assert JANUARY_CHECKING not in saved and len(saved) == 3
    # The next run tries it again, and takes it once the bank gives it.
    bank.evaluate = sb.Bank.evaluate.__get__(bank)
    assert run(tmp_path, "--resume", "--yes") == 0
    states = {r["document_id"]: r["state"] for r in records(tmp_path).values()}
    assert set(states.values()) == {"Completed"}
    assert bank.pdfs.count(sb.LINK_BASE + REFUSED) == 2


# What the list read again after a refusal can answer that says neither
# that the session ended nor that it still holds.
NOT_ANSWERED = {
    "500": lambda bank: setattr(bank, "list_status", 500),
    "timeout": lambda bank: setattr(bank, "list_raises", TimeoutError("Timeout 30000ms exceeded")),
    "empty": lambda bank: setattr(bank, "answer_list", lambda body: []),
}


@pytest.mark.parametrize("how", sorted(NOT_ANSWERED))
def test_a_list_that_does_not_answer_after_a_refusal_stops_the_run_with_the_list_unread(
        tmp_path, bank, capsys, how):
    """Every statement after it reads the same list, so the run stops with
    the list unread, and the refused statement is left as it was for the
    next run that lists. It is neither a sign-out nor its own failure."""
    real = bank.evaluate

    def refuse(js, arg=None):
        if "content-disposition" in js and isinstance(arg, str) and arg.endswith(REFUSED):
            bank.pdfs.append(arg)
            NOT_ANSWERED[how](bank)
            return {"status": 403, "url": arg, "ct": "text/html", "cd": "", "b64": ""}
        return real(js, arg)
    bank.evaluate = refuse
    code = run(tmp_path, "--pilot")
    out = capsys.readouterr().out
    got = result(out)
    assert got["stopped"] == 1 and got.get("list_not_read") == 1, out
    assert got["failed"] == 0 and got["manual_review"] == 0
    assert code != 1
    assert "session has expired" not in out and "Nothing was saved, and the next run" not in out
    assert "reads the list first" in out
    states = {r["document_id"]: r["state"] for r in records(tmp_path).values()}
    assert REFUSED not in states
    assert bank.pdfs.count(sb.LINK_BASE + REFUSED) == 1
    # The failure file says why in our own words, never "unnamed step".
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert json.loads(written.read_text(encoding="utf-8"))["reason"] == "the list did not answer"


def test_run_all_asks_for_yes_first(tmp_path, bank, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *_a: "no")
    run(tmp_path, "--all")
    assert "Aborted" in capsys.readouterr().out and not bank.lists


# -- Login ---------------------------------------------------------------------

def _login(tmp_path, monkeypatch, page, own):
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: own)
    app_mod.main(["--login", "--config", str(_config(tmp_path))])


def test_login_says_signed_in_only_when_the_list_answered(tmp_path, capsys, monkeypatch):
    page = sb.Bank()
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split())
    assert "Success: the statements list answered, with 2 account(s)" in said
    no_presses(page)


@pytest.mark.parametrize("page", [
    sb.Bank(url="https://secure.bankofamerica.com/myaccounts/overview/"),
    sb.Bank(url="https://www.bankofamerica.com/"),
])
def test_login_off_the_statements_page_claims_nothing(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "success" not in said and "cannot say whether you are signed in" in said
    assert page.reloads == 0
    no_presses(page)


def test_login_says_when_the_list_did_not_answer(tmp_path, capsys, monkeypatch):
    page = sb.Bank()
    page.first_url = "https://secure.bankofamerica.com/sample/other/zone/x/v1/y"
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "success" not in said and "did not answer" in said


def test_login_names_a_sign_in_form(tmp_path, capsys, monkeypatch):
    page = sb.Bank(url="https://www.bankofamerica.com/", password=1)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in form" in " ".join(capsys.readouterr().out.split())


def test_login_opens_the_home_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = sb.Bank(url="about:blank", password=1)
    # The core's guard opens the page through the browser's own session,
    # which this stand-in page has none of. It stands in for that here.
    guards = []
    monkeypatch.setattr(site.redirects, "open_sign_in",
                        lambda pg, url, guard: guards.append(guard) or pg.goto(url) or True)
    _login(tmp_path, monkeypatch, page, own=True)
    assert guards == [site.is_safe_url]
    assert [a for a in page.asked if a[0] == "goto"] == [("goto", "https://www.bankofamerica.com/")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    page = sb.Bank(url="https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not [a for a in page.asked if a[0] == "goto"]
    assert "no tab is on bankofamerica.com" in " ".join(capsys.readouterr().out.split())


def test_login_names_a_check(tmp_path, capsys, monkeypatch):
    page = sb.Bank(text="Enter the code we sent you")
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out
    assert page.reloads == 0


# -- signed out, and Diagnose ----------------------------------------------------

def test_a_password_field_an_unreadable_page_or_the_sign_in_path_is_signed_out():
    assert site.looks_signed_out(sb.Bank(url="https://www.bankofamerica.com/", password=1))
    assert site.looks_signed_out(sb.Bank(url="https://secure.bankofamerica.com/login/sign-in/x.go"))
    assert site.looks_signed_out(sb.Bank(url=""))
    assert not site.looks_signed_out(sb.Bank(url="https://secure.bankofamerica.com/myaccounts/signin/x.go"))
    assert not site.looks_signed_out(sb.Bank())


def test_diagnose_writes_names_and_counts_and_never_the_owner_or_a_value(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, owner="Bill Grant")
    page = sb.Bank()
    page.title = lambda: "Bill Grant - Statements & Documents"
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    app_mod.main(["--diagnose", "--config", str(cfg)])
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    for value in INVENTED + ("Bill", "Grant"):
        assert value not in written, value
    info = json.loads(written)
    assert info["on_site"] is True and info["survey"]["list"]["accounts"] == 2
    assert "PDF links understood" in capsys.readouterr().out
    no_presses(page)


# -- which tab -----------------------------------------------------------------

OVERVIEW = "https://secure.bankofamerica.com/myaccounts/overview/?k=X"
ELSEWHERE = "https://mail.example/inbox"


class Browser:
    """The person's browser as page() reaches it, with these tabs open."""

    def __init__(self, *tabs):
        self.pages = list(tabs)

    def new_page(self):
        raise AssertionError("a tab of the run's own was opened")


def attached(monkeypatch, *tabs):
    ctx = Browser(*tabs)

    def browser(self):
        self._cdp_mode = True
        return ctx
    monkeypatch.setattr(app_mod.App, "browser", browser)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    return ctx


def an_app(tmp_path):
    cfg = _config(tmp_path)
    return app_mod.App(app_mod.build_parser().parse_args(["--discover", "--config", str(cfg)]))


def test_the_tab_on_statements_and_documents_is_the_one_worked_in(tmp_path, monkeypatch):
    """The first tab on the site used to be taken, so with the overview open
    before Statements & Documents a run worked in the overview."""
    overview, statements = sb.Bank(url=OVERVIEW), sb.Bank()
    attached(monkeypatch, sb.Bank(url=ELSEWHERE), overview, statements)
    assert an_app(tmp_path).page() is statements


def test_the_tab_at_the_second_address_is_the_one_worked_in(tmp_path, monkeypatch):
    """A second tester's Statements & Documents was at /statements-documents/home/,
    and 0.59.1 worked in another tab on the site, or stopped (#121)."""
    overview, statements = sb.Bank(url=OVERVIEW), sb.Bank(url=sb.SECOND_PAGE_URL)
    attached(monkeypatch, sb.Bank(url=ELSEWHERE), overview, statements)
    assert an_app(tmp_path).page() is statements


def test_a_tab_at_each_address_takes_neither(tmp_path, monkeypatch):
    attached(monkeypatch, sb.Bank(), sb.Bank(url=sb.SECOND_PAGE_URL))
    with pytest.raises(pressing.Stop) as stopped:
        an_app(tmp_path).page()
    assert stopped.value.facts == {"tabs_on_the_statements_page": 2}


def test_a_tab_on_statements_and_documents_and_one_on_the_card_page_takes_neither(tmp_path, monkeypatch):
    attached(monkeypatch, sb.Bank(), sb.Bank(url=sb.THIRD_PAGE_URL))
    with pytest.raises(pressing.Stop) as stopped:
        an_app(tmp_path).page()
    assert stopped.value.facts == {"tabs_on_the_statements_page": 2}


def test_a_tab_on_the_site_is_still_taken_when_none_is_on_the_statements_page(tmp_path, monkeypatch):
    overview = sb.Bank(url=OVERVIEW)
    attached(monkeypatch, sb.Bank(url=ELSEWHERE), overview)
    assert an_app(tmp_path).page() is overview


def test_two_tabs_on_statements_and_documents_take_neither(tmp_path, monkeypatch):
    first, second = sb.Bank(), sb.Bank()
    attached(monkeypatch, first, second)
    app = an_app(tmp_path)
    with pytest.raises(pressing.Stop) as stopped:
        app.page()
    assert stopped.value.step == "get the statements tab"
    assert stopped.value.facts == {"tabs_on_the_statements_page": 2}
    assert app._work_page is None


def test_a_run_with_two_statements_tabs_stops_and_says_so(tmp_path, monkeypatch, capsys):
    first, second = sb.Bank(), sb.Bank()
    attached(monkeypatch, first, second)
    assert run(tmp_path, "--pilot") == ("exit", 0)
    raw = capsys.readouterr().out
    assert "More than one Bank of America tab is on Statements & Documents" in " ".join(raw.split())
    assert result(raw)["stopped"] == 1
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "get the statements tab"
    assert report["reason"] == "several tabs are on the statements page"
    for tab in (first, second):
        assert tab.reloads == 0 and not tab.lists and not tab.pdfs and not tab.asked


# -- One account whose sent value differs from its listed value (#248) ---------

ONE_SAVED = ["2025-12-15 Bank of America Statement - Everyday Checking.pdf",
             "2026-01-15 Bank of America Statement - Everyday Checking.pdf",
             "2026-02-15 Bank of America Statement - Everyday Checking.pdf"]


def nothing_says_the_sent_value(tmp_path, out):
    assert sb.SENT not in out
    for path in (tmp_path / "out").rglob("*"):
        if path.is_file() and path.suffix in (".json", ".txt", ".log", ".csv"):
            assert sb.SENT not in path.read_text(encoding="utf-8", errors="replace"), path


def test_discover_on_one_account_sent_another_way_lists_it_under_its_listed_value(
        tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    assert run(tmp_path, "--discover") == 0
    out = capsys.readouterr().out
    known = records(tmp_path, "discovery.json")
    assert len(known) == 3 and {r["account_ref"] for r in known.values()} == {"K-ALPHA-0001"}
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is True and result(out)["stopped"] == 0
    assert bank.lists and all(c["body"][sb.KEY] == sb.SENT for c in bank.lists)
    no_presses(bank)
    nothing_says_the_sent_value(tmp_path, out)


def test_pilot_on_one_account_sent_another_way_files_every_statement(tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    assert run(tmp_path, "--pilot") == 0
    out = capsys.readouterr().out
    saved = sorted(p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf"))
    assert saved == ONE_SAVED and result(out)["new_files"] == 3
    assert sorted(bank.pdfs) == sorted(sb.LINK_BASE + d for d in (
        "DOC000000000091", "DOC000000000101", "DOC000000000102"))
    assert all(c["body"][sb.KEY] == sb.SENT for c in bank.lists)
    assert {r["account_ref"] for r in records(tmp_path).values()} == {"K-ALPHA-0001"}
    no_presses(bank)
    nothing_says_the_sent_value(tmp_path, out)


def test_pilot_on_one_account_sent_another_way_by_script_links_files_them(tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    bank.heading = bank.heading_on_reload = "shut"
    bank.links = sb.script_links(bank.listed["documentList"])
    assert run(tmp_path, "--pilot") == 0
    out = capsys.readouterr().out
    saved = sorted(p.name for p in (tmp_path / "out").rglob("*.pdf"))
    assert saved == ONE_SAVED and result(out)["new_files"] == 3
    assert [a for a in bank.asked if a[0] in sb.PRESSES] == [
        ("click", "the Statements heading"), ("click", "a statement's Download PDF link")]
    assert not [a for a in bank.asked if a[0] == "goto"]
    assert all(c["body"][sb.KEY] == sb.SENT for c in bank.lists)
    nothing_says_the_sent_value(tmp_path, out)


def test_a_bank_that_starts_sending_the_listed_value_files_nothing_twice(tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    assert run(tmp_path, "--pilot") == 0
    keys = sorted(records(tmp_path))
    asked = len(bank.pdfs)
    site.forget()
    # The bank fixed itself, and its call sends the listed value now.
    bank.first_body = dict(bank.first_body, **{sb.KEY: "K-ALPHA-0001"})
    bank.opened_body = dict(bank.first_body)
    rows = [dict(r, **{sb.KEY: "K-ALPHA-0001"}) for r in bank.listed["documentList"]]
    bank.listed["documentList"] = rows
    bank.answer_list = lambda body: [r for r in rows if r["date"][:4] == body.get("year")]
    capsys.readouterr()
    assert run(tmp_path, "--pilot") == 0
    assert result(capsys.readouterr().out)["new_files"] == 0
    assert len(bank.pdfs) == asked and sorted(records(tmp_path)) == keys


def test_a_history_of_a_matching_run_is_kept_by_a_run_sent_another_way(tmp_path, bank, capsys):
    sb.sent_another_way(bank, carry="K-ALPHA-0001")
    rows = bank.listed["documentList"]
    sent_answer = bank.answer_list
    bank.first_body = dict(bank.first_body, **{sb.KEY: "K-ALPHA-0001"})
    bank.opened_body = dict(bank.first_body)
    bank.answer_list = lambda body: [r for r in rows if r["date"][:4] == body.get("year")]
    assert run(tmp_path, "--pilot") == 0
    keys = sorted(records(tmp_path))
    asked = len(bank.pdfs)
    assert asked == 3
    site.forget()
    bank.first_body = dict(bank.first_body, **{sb.KEY: sb.SENT})
    bank.opened_body = dict(bank.first_body)
    bank.answer_list = sent_answer
    capsys.readouterr()
    assert run(tmp_path, "--pilot") == 0
    assert result(capsys.readouterr().out)["new_files"] == 0
    assert len(bank.pdfs) == asked and sorted(records(tmp_path)) == keys


def test_a_session_that_ends_after_the_first_list_is_a_sign_out(tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    real = bank.evaluate

    def ends(js, arg=None):
        got = real(js, arg)
        if "method: 'POST'" in js:
            bank.list_status = 401
        return got
    bank.evaluate = ends
    run(tmp_path, "--discover")
    out = capsys.readouterr().out
    assert "the session has ended" in " ".join(out.split()) and result(out)["stopped"] == 1
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is not True


def test_one_account_sent_another_way_with_no_statements_is_an_empty_account(tmp_path, bank, capsys):
    sb.sent_another_way(bank)
    bank.listed["documentList"] = []
    bank.answer_list = lambda body: []
    assert run(tmp_path, "--discover") == 0
    out = capsys.readouterr().out
    assert result(out)["stopped"] == 0 and "session has expired" not in out
    assert records(tmp_path, "discovery.json") == {}
    assert bank.lists and all(c["body"][sb.KEY] == sb.SENT for c in bank.lists)


def test_a_pdf_form_stop_on_one_account_sent_another_way_keeps_every_fact(tmp_path, bank, capsys):
    """A failure file keeps twenty entries of a dict. The facts of the
    account read another way are kept under one name, so the PDF's own
    facts and these both reach the file (#248 review)."""
    sb.sent_another_way(bank)
    bank.heading = bank.heading_on_reload = "shut"
    bank.links = [{"name": "Download PDF for January Statement for Everyday Checking",
                   "href": "javascript:void(0)", "raw": "javascript:void(0)",
                   "data": ["DOC000000000101"]}]
    bank.press_calls = lambda row: [dict(sb.json_call(row)[0], answer="application/json")]
    assert run(tmp_path, "--pilot", "--max-docs", "1") == ("exit", 0)
    out = capsys.readouterr().out
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["reason"] == "no pdf url after the link was pressed"
    said = report["extra"]["postmortem"]
    assert "pdf_urls" in said and "pdf_link" in said, sorted(said)
    assert (said["pdf_link"], said["pdf_urls"], said["pdf_files_read"]) == ("pressed", 0, 0)
    # Beside the stop's own facts, which fill the twenty entries a file keeps.
    field = report["extra"]["account_field"]
    assert field["read_with_another_text"] is True and field["rows_with_the_same_text"] == 3
    assert field["field_text_same_number_of_letters"] is False
    nothing_says_the_sent_value(tmp_path, out)


# -- What GalmWing saw on PR #288 ----------------------------------------------
# Each answer for one account marks only that account selected, and a combined
# checking and savings statement is listed under both accounts with one docId,
# and is the same PDF whichever account it is asked under.

@pytest.mark.parametrize("marks", ["every account", "the asked one and another", "another one"])
def test_an_answer_that_marks_more_or_other_than_the_asked_account_stops(tmp_path, bank, marks,
                                                                         capsys):
    """A list is taken as an account's only when its answer marks exactly
    that account selected. The shape the tests of 0.74.0 assumed, every
    account marked in every answer, now stops too, since it shows nothing of
    whom the list is for."""
    combined_list(bank, every_selected=marks == "every account")
    alpha, bravo = (a[sb.KEY] for a in sb.ACCOUNTS)
    if marks != "every account":
        original = sb.Bank.evaluate

        def evaluate(self, js, arg=None):
            got = original(self, js, arg)
            if "method: 'POST'" in js and isinstance(got, dict) and got.get("json"):
                asked = arg[2][sb.KEY]
                for a in got["json"]["accountList"]:
                    if marks == "another one":
                        a["selected"] = a[sb.KEY] != asked
                    else:
                        a["selected"] = a[sb.KEY] in (asked, alpha if asked == bravo else bravo)
            return got

        bank.evaluate = evaluate.__get__(bank)
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")
    out = " ".join(capsys.readouterr().out.split())
    assert "did not mark only the account asked for as selected" in out, out


def test_a_sign_in_whose_accounts_answer_no_statement_at_all_stops(tmp_path, bank, capsys):
    """Answers marked only for the asked account and empty in every year
    show nothing of whether the bank chose the list by the account, so the
    run stops and says so in plain words, never finishing with no statement."""
    combined_list(bank)
    bank.answer_list = lambda body: []
    assert run(tmp_path, "--discover") == ("exit", 0)
    out = " ".join(capsys.readouterr().out.split())
    assert "no other account's list of the same year held any" in out, out
    assert not records(tmp_path, "discovery.json")


def test_an_account_with_none_is_taken_beside_anothers_statements_of_the_same_year(tmp_path, bank,
                                                                                    capsys):
    combined_list(bank)
    original = bank.answer_list
    bravo = sb.ACCOUNTS[1][sb.KEY]
    bank.answer_list = lambda body: [] if body[sb.KEY] == bravo else original(body)
    assert run(tmp_path, "--discover") == 0
    known = records(tmp_path, "discovery.json")
    assert {r["account"] for r in known.values()} == {"Everyday Checking"} and len(known) == 3
    assert "1 account(s) answered with no statements in any year." in capsys.readouterr().out


SAVINGS = {sb.KEY: "K-DELTA-0004", "accountDisplayName": "Everyday Savings", "productCode": "PC4",
           "productSubCode": "S4", "groupCode": "DDA", "selected": False}
SHARED = "DOC000000000301"


def shared_statement(bank, monkeypatch, savings_day="2026-03-15", savings_own=True):
    """Checking and savings, each with a statement of its own, and one
    combined statement both list under one docId, each answer's row naming
    the account it was asked for. Its PDF names both accounts."""
    checking = sb.ACCOUNTS[0]
    statements = {
        (checking[sb.KEY], "2026"): sb.STATEMENTS[(checking[sb.KEY], "2026")]
        + [sb.row(SHARED, checking, "2026-03-15", "March Statement")],
        (checking[sb.KEY], "2025"): sb.STATEMENTS[(checking[sb.KEY], "2025")],
        (SAVINGS[sb.KEY], "2026"): ([sb.row("DOC000000000401", SAVINGS, "2026-01-15")]
                                    if savings_own else [])
        + [sb.row(SHARED, SAVINGS, savings_day, "March Statement")],
        (SAVINGS[sb.KEY], "2025"): [],
    }
    monkeypatch.setattr(sb, "ACCOUNTS", [checking, SAVINGS])
    monkeypatch.setattr(sb, "STATEMENTS", statements)
    combined_list(bank)

    def pdf(row):
        if row.get("docId") == SHARED:
            return testkit.text_pdf(["Bank of America", "Everyday Checking", "Everyday Savings",
                                     "Statement for the period ending March 15, 2026",
                                     "Page 1 of 6"])
        return statement_pdf(row)

    bank.pdf_maker = pdf


def test_a_statement_listed_under_two_accounts_is_one_record_under_the_first(tmp_path, bank,
                                                                            monkeypatch):
    shared_statement(bank, monkeypatch)
    assert run(tmp_path, "--discover") == 0
    known = records(tmp_path, "discovery.json")
    shared = [r for r in known.values() if r["document_id"] == SHARED]
    assert len(shared) == 1, shared
    (one,) = shared
    assert (one["account"], one["account_ref"], one["date"]) == (
        "Everyday Checking", "K-ALPHA-0001", "2026-03-15")
    assert one["summary"] == "Statement - Everyday Checking and Everyday Savings"
    assert len(known) == 5


def test_a_statement_listed_under_two_accounts_is_saved_once_and_skipped_later(tmp_path, bank,
                                                                              monkeypatch, capsys):
    shared_statement(bank, monkeypatch)
    assert run(tmp_path, "--pilot") == 0
    asked = [url for url in bank.pdfs if url.endswith(SHARED)]
    assert len(asked) == 1, bank.pdfs
    done = records(tmp_path)
    shared = [r for r in done.values() if r["document_id"] == SHARED]
    assert len(shared) == 1 and shared[0]["state"] == "Completed" and shared[0]["downloaded_ok"]
    files = sorted(p.name for p in (tmp_path / "out" / "Statements").glob("*.pdf"))
    assert len(files) == 5, files
    assert [f for f in files if "Everyday Checking and Everyday Savings" in f], files
    assert not list((tmp_path / "out").rglob("Manual Review/*.pdf"))
    capsys.readouterr()
    before = len(bank.pdfs)
    assert run(tmp_path, "--pilot") == 0
    assert len(bank.pdfs) == before
    assert "Already downloaded" in capsys.readouterr().out


def test_one_statement_id_listed_with_two_days_stops(tmp_path, bank, monkeypatch):
    shared_statement(bank, monkeypatch, savings_day="2026-03-16")
    assert run(tmp_path, "--discover") == ("exit", 0)
    assert not records(tmp_path, "discovery.json")


def old_history(tmp_path, saved=("Everyday Checking",), days=None):
    """The records a run of 0.74.0 kept of the combined statement, one per
    account, each under its own account's name, and the ones in `saved`
    saved. `days` gives an account's record another day. Their keys, by
    account."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    found, done, keys = {}, {}, {}
    for account, ref in (("Everyday Checking", "K-ALPHA-0001"), ("Everyday Savings", "K-DELTA-0004")):
        doc = app_mod.Document(title="March Statement", category="Statement",
                               summary="Statement - " + account,
                               date=(days or {}).get(account, "2026-03-15"),
                               account=account, document_id=SHARED, account_ref=ref, year="2026")
        keys[account] = doc.key
        found[doc.key] = dict(doc.to_dict(), state="Discovered")
        if account in saved:
            done[doc.key] = dict(found[doc.key], state="Completed", downloaded_ok=True,
                                 pdf_filename="%s Statement - %s.pdf" % (doc.date, account))
    (out / "discovery.json").write_text(json.dumps(found), encoding="utf-8")
    (out / "progress.json").write_text(json.dumps(done), encoding="utf-8")
    return keys


def shared_asks(bank):
    return [url for url in bank.pdfs if url.endswith(SHARED)]


def test_a_history_holding_the_shared_statement_twice_saves_no_second_copy(tmp_path, bank,
                                                                          monkeypatch, capsys):
    """A run of 0.74.0 recorded the combined statement once per account and
    saved it for checking. The savings record left over is never asked for,
    and is recorded as the same statement as the one saved."""
    shared_statement(bank, monkeypatch)
    keys = old_history(tmp_path)
    assert run(tmp_path, "--pilot") == 0
    assert not [url for url in bank.pdfs if url.endswith(SHARED)], bank.pdfs
    left = records(tmp_path)[keys["Everyday Savings"]]
    assert left["state"] == "Completed" and left["downloaded_ok"] and not left["pdf_path"]
    assert "the same statement as one saved under another account" in left["notes"]
    assert "not saved twice" in capsys.readouterr().out


def test_a_history_with_the_savings_copy_saved_asks_for_nothing(tmp_path, bank, monkeypatch):
    """The other way round. The record kept now, checking, was not saved,
    the savings one was. Nothing is asked for, and checking is covered."""
    shared_statement(bank, monkeypatch)
    keys = old_history(tmp_path, saved=("Everyday Savings",))
    assert run(tmp_path, "--pilot") == 0
    assert not shared_asks(bank), bank.pdfs
    kept = records(tmp_path)[keys["Everyday Checking"]]
    assert kept["state"] == "Completed" and kept["downloaded_ok"] and not kept["pdf_path"]


def test_a_history_with_neither_copy_saved_saves_it_once(tmp_path, bank, monkeypatch):
    shared_statement(bank, monkeypatch)
    keys = old_history(tmp_path, saved=())
    assert run(tmp_path, "--pilot") == 0
    assert len(shared_asks(bank)) == 1, bank.pdfs
    done = records(tmp_path)
    assert done[keys["Everyday Checking"]]["downloaded_ok"]
    assert done[keys["Everyday Savings"]]["downloaded_ok"]
    files = [p.name for p in (tmp_path / "out" / "Statements").glob("2026-03-15*.pdf")]
    assert len(files) == 1, files


@pytest.mark.parametrize("saved", [("Everyday Checking",), ("Everyday Checking", "Everyday Savings")])
def test_download_again_on_an_old_history_saves_the_combined_statement_once(tmp_path, bank,
                                                                           monkeypatch, saved):
    """Download again asks for every statement in scope, but the savings
    record a 0.74.0 run left, which no Discover lists now, is the same
    statement, so it is asked for once and filed once (review S1)."""
    shared_statement(bank, monkeypatch)
    old_history(tmp_path, saved=saved)
    assert run(tmp_path, "--pilot", "--redownload") == 0
    assert len(shared_asks(bank)) == 1, bank.pdfs
    files = [p.name for p in (tmp_path / "out" / "Statements").glob("2026-03-15*.pdf")]
    assert len(files) == 1, files


def test_a_saved_record_of_the_same_id_on_another_day_is_no_twin(tmp_path, bank, monkeypatch):
    """Only the same docId on the same day is the same statement. A saved
    record of that id on another day leaves the listed one to be asked."""
    shared_statement(bank, monkeypatch)
    old_history(tmp_path, saved=("Everyday Savings",), days={"Everyday Savings": "2026-03-14"})
    assert run(tmp_path, "--pilot") == 0
    assert len(shared_asks(bank)) == 1, bank.pdfs


def test_an_old_record_of_the_combined_statement_takes_the_combined_name(tmp_path, bank,
                                                                        monkeypatch):
    """The record 0.74.0 kept under checking is named for both accounts when
    it is next listed. Its record changes, no file is renamed (review S3)."""
    shared_statement(bank, monkeypatch)
    keys = old_history(tmp_path, saved=())
    assert run(tmp_path, "--discover") == 0
    kept = records(tmp_path, "discovery.json")[keys["Everyday Checking"]]
    assert kept["summary"] == "Statement - Everyday Checking and Everyday Savings"
    assert kept["shared_with"] == ["Everyday Savings"]


def test_an_account_with_only_combined_statements_takes_its_alias_and_is_listed(
        tmp_path, bank, monkeypatch, capsys):
    """Savings lists only the combined statement. It is still an account
    listed, so its alias is no entry for an unlisted account, and the
    combined statement's name gives savings its alias (review S2)."""
    shared_statement(bank, monkeypatch, savings_own=False)
    assert run(tmp_path, "--discover", account_aliases={"Everyday Savings": "Savings"}) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "has listed" not in out, out
    (one,) = [r for r in records(tmp_path, "discovery.json").values() if r["document_id"] == SHARED]
    assert one["summary"] == "Statement - Everyday Checking and Savings"
    assert all(r["account"] == "Everyday Checking"
               for r in records(tmp_path, "discovery.json").values())


def test_an_account_with_only_combined_statements_matches_its_folder_in_the_map(
        tmp_path, bank, monkeypatch, capsys):
    shared_statement(bank, monkeypatch, savings_own=False)
    docs = tmp_path / "Docs"
    assert run(tmp_path, "--discover", documents_dir=str(docs),
               account_documents_dirs={"Everyday Savings": str(tmp_path / "SavingsDocs")}) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "has listed" not in out, out


def test_a_history_moved_with_minimal_still_saves_the_combined_statement_once(
        tmp_path, bank, monkeypatch):
    """--minimal carries the digest of the bank's id in place of the id. The
    checking copy 0.74.0 saved, moved that way, still covers the savings
    record left over, and no PDF is asked for it."""
    from paperpull_core.storage import document_digest
    shared_statement(bank, monkeypatch)
    keys = old_history(tmp_path)
    path = tmp_path / "out" / "progress.json"
    done = json.loads(path.read_text(encoding="utf-8"))
    moved = done[keys["Everyday Checking"]]
    done[keys["Everyday Checking"]] = {"state": moved["state"], "downloaded_ok": True,
                                       "pdf_path": "", "date": moved["date"],
                                       "document_digest": document_digest(SHARED)}
    path.write_text(json.dumps(done), encoding="utf-8")
    assert run(tmp_path, "--pilot") == 0
    assert not shared_asks(bank), bank.pdfs
    assert records(tmp_path)[keys["Everyday Savings"]]["downloaded_ok"]


def test_resume_download_again_on_an_old_history_asks_for_one_copy(tmp_path, bank, monkeypatch):
    """Resume reads no list, so neither 0.74.0 record is known as left over.
    Under Download again only a twin saved in this run is skipped, so one
    copy is asked for and filed, never none (second review N1)."""
    shared_statement(bank, monkeypatch)
    old_history(tmp_path, saved=("Everyday Checking", "Everyday Savings"))
    assert run(tmp_path, "--discover") == 0
    assert run(tmp_path, "--resume", "--redownload") == 0
    assert len(shared_asks(bank)) == 1, bank.pdfs
    files = [p.name for p in (tmp_path / "out" / "Statements").glob("2026-03-15*.pdf")]
    assert len(files) == 1, files
