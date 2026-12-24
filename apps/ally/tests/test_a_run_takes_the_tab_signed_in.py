"""A run takes the Ally tab the person signed in with, not the oldest (#272).

On PaperPull Server the browser brings back the tabs of its last session
when it starts, so the first tab is an old Ally tab whose session ended,
showing Ally's sign-in. Each Open sign-in window opens another tab after
it, and the person signs in there, in the newest. The app took the oldest
Ally tab, found the password field on it, and said Ally had signed the
person out, every time.

Now of several Ally tabs the run takes one that does not look signed out,
the newest such, then the newest of them all (paperpull_core.tabs.pick),
and a run that stops because every one looks signed out writes a failure
file like the app's other stops.

In a real browser started as a program of its own with a debugging port,
the way login.bat leaves one open, and attached to over CDP as at home.
The made-up Ally and the other site, the session held in the storage of
the tab that signed in, and the stand-in for the press that saves a
statement come from test_resume_with_no_tab_open.py. Every statement,
number, name and address is invented.
"""
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import ally_docs as app_mod  # noqa: E402
import ally_site as site  # noqa: E402
from paperpull_core import browser as browser_launcher  # noqa: E402
from paperpull_core import testkit  # noqa: E402

import test_resume_with_no_tab_open as base  # noqa: E402
# The browser, the made-up sites and the stand-in press, as fixtures.
server = base.server
browser_exe = base.browser_exe
attached = base.attached
fake_ally = base.fake_ally
from test_resume_with_no_tab_open import (  # noqa: E402
    ALLY_HOST, ELSEWHERE_HOST, SITE, STATEMENTS, STATEMENTS_PATH, address,
    bait_followed, downloaded, folded, marked, panel_reads, seeded)

SIGNED_OUT_LINE = "Ally appears to have signed you out."
LIST_LINE = "did not arrive whole"
INVENTED_LOGIN = "dana.invented@example.test"


def tab_id(page):
    """The browser's own id for a tab, the one testkit.open_tab gave."""
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        try:
            session.detach()
        except Exception:
            pass


def signed_in(page) -> bool:
    try:
        return page.evaluate("sessionStorage.getItem('ally-session')") is not None
    except Exception:
        return False


@pytest.fixture(autouse=True)
def told_apart(fake_ally, monkeypatch):
    """Each press notes the tab it was made in. Ally's list answers a tab
    that holds the session and nothing else."""
    pressed = SITE.pressed_in = []
    stand_in = site._download_via_row

    def saved_from(page, *args, **kwargs):
        pressed.append(tab_id(page))
        if not signed_in(page):
            return False
        return stand_in(page, *args, **kwargs)

    monkeypatch.setattr(site, "_download_via_row", saved_from)
    SITE.list_answers = True
    listed_in = SITE.listed_in = []

    def collected(page, labels=None):
        listed_in.append(tab_id(page))
        if not SITE.list_answers or not signed_in(page):
            return None
        return [{"documentId": document_id, "date": date, "title": "Statement",
                 "account": "", "label": "Checking"}
                for date, _shown, document_id in STATEMENTS]

    monkeypatch.setattr(site, "ally_collect_via_api", collected)
    monkeypatch.setattr(site, "ally_collect_tax_via_api", lambda page, **kw: [])
    return SITE


def dead_tab(attached, server):
    """The tab the browser brought back, at Ally's statements page with the
    session gone, so it shows the sign-in."""
    return testkit.open_tab(attached, address(server, ALLY_HOST, STATEMENTS_PATH), "Log In")


def live_tab(attached, server):
    """A tab the person signed in with, on the statements page."""
    return testkit.open_tab(attached, address(server, ALLY_HOST, "/signed-in"),
                            "Statements and Tax Forms")


def run(argv):
    code = "finished"
    try:
        code = app_mod.main(argv)
    except SystemExit as stopped:
        code = stopped.code
    return code


def failure_files(tmp_path):
    return sorted((tmp_path / "out").rglob("failure-*.json"))


def still_open(attached, wanted):
    tabs = {t["id"]: t["url"] for t in testkit.tabs_of(attached)}
    for tab, at in wanted.items():
        assert tabs.get(tab) == at, "tab %s is not open at %s, the tabs are %s" % (tab, at, tabs)


def test_the_newer_signed_in_tab_is_used_over_the_restored_dead_one(attached, server, tmp_path,
                                                                     capsys):
    """The reproduction. The oldest tab shows the sign-in and the newer one
    the list. Every statement saves, from the newer tab, and the run never
    says Ally signed the person out."""
    cfg, keys = seeded(tmp_path, attached)
    dead = dead_tab(attached, server)
    live = live_tab(attached, server)
    testkit.keep_only(attached, {dead, live})

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert SIGNED_OUT_LINE not in folded(out), out
    assert code == 0, out
    assert downloaded(tmp_path) == keys, folded(out)
    assert SITE.pressed_in and set(SITE.pressed_in) == {live}, SITE.pressed_in
    at = address(server, ALLY_HOST, STATEMENTS_PATH)
    still_open(attached, {dead: at, live: at})


def test_the_testers_discover_reads_the_list_from_the_newer_tab(attached, server, tmp_path,
                                                                capsys):
    cfg, _keys = seeded(tmp_path, attached)
    (tmp_path / "out" / "discovery.json").unlink()
    dead = dead_tab(attached, server)
    live = live_tab(attached, server)
    testkit.keep_only(attached, {dead, live})

    run(["--discover", "--all", "--yes", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert SIGNED_OUT_LINE not in folded(out), out
    assert SITE.listed_in and set(SITE.listed_in) == {live}, SITE.listed_in
    found = json.loads((tmp_path / "out" / "discovery.json").read_text(encoding="utf-8"))
    ids = sorted(r.get("document_id") for r in found.values())
    assert ids == sorted(document_id for _d, _s, document_id in STATEMENTS), found


def test_another_sites_tab_opened_last_is_never_taken(attached, server, tmp_path, capsys):
    cfg, keys = seeded(tmp_path, attached)
    dead = dead_tab(attached, server)
    live = live_tab(attached, server)
    elsewhere = testkit.open_tab(attached, address(server, ELSEWHERE_HOST, "/inbox"), "Inbox")
    testkit.keep_only(attached, {dead, live, elsewhere})

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert code == 0, out
    assert not bait_followed(), bait_followed()
    assert downloaded(tmp_path) == keys, folded(out)
    assert set(SITE.pressed_in) == {live}, SITE.pressed_in
    assert elsewhere not in SITE.pressed_in and elsewhere not in SITE.listed_in
    at = address(server, ALLY_HOST, STATEMENTS_PATH)
    still_open(attached, {dead: at, live: at,
                          elsewhere: address(server, ELSEWHERE_HOST, "/inbox")})


def test_an_older_signed_in_tab_is_used_over_a_newer_sign_in_left_open(attached, server,
                                                                      tmp_path, capsys):
    cfg, keys = seeded(tmp_path, attached)
    live = live_tab(attached, server)
    dead = dead_tab(attached, server)
    testkit.keep_only(attached, {live, dead})

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert code == 0, out
    assert downloaded(tmp_path) == keys, folded(out)
    assert set(SITE.pressed_in) == {live}, SITE.pressed_in


def test_every_tab_signed_out_stops_and_writes_one_failure_file(attached, server, tmp_path,
                                                                capsys, monkeypatch):
    """Nobody at a console. The run stops with the signed-out words and
    says to press Resume, saves and marks nothing, and writes one failure
    file, which holds none of the page's own words, not even the address
    Ally's sign-in had filled in."""
    prefilled = base.STATEMENTS_PAGE.replace(
        "<input name='username'>", "<input name='username' value='%s'>" % INVENTED_LOGIN)
    assert INVENTED_LOGIN in prefilled
    monkeypatch.setattr(base, "STATEMENTS_PAGE", prefilled)
    cfg, _keys = seeded(tmp_path, attached)
    first = dead_tab(attached, server)
    second = dead_tab(attached, server)
    testkit.keep_only(attached, {first, second})

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out
    said = folded(out)

    assert code == 0, out
    assert SIGNED_OUT_LINE in said and "press Resume" in said, out
    assert LIST_LINE not in said, "the signed-out words and the list's words stay apart"
    assert panel_reads(out)["stopped"] == 1
    assert not marked(tmp_path) and not downloaded(tmp_path)
    files = failure_files(tmp_path)
    assert len(files) == 1, files
    text = files[0].read_text(encoding="utf-8")
    report = json.loads(text)
    assert "signed" in report["reason"].lower(), report["reason"]
    for kept_out in (INVENTED_LOGIN, "dana.invented", "Log In", ALLY_HOST, STATEMENTS_PATH,
                     "Username", "Password"):
        assert kept_out not in text, "%r is in the failure file" % kept_out
    at = address(server, ALLY_HOST, STATEMENTS_PATH)
    still_open(attached, {first: at, second: at})


def test_a_session_is_proven_by_the_list_not_by_a_page_without_a_sign_in(attached, server,
                                                                       tmp_path, capsys):
    """The tab shows no password field and no sign-in address, and Ally's
    list never answers. The run says the list did not arrive whole and
    stops, never the signed-out words."""
    cfg, _keys = seeded(tmp_path, attached)
    (tmp_path / "out" / "discovery.json").unlink()
    live = live_tab(attached, server)
    testkit.keep_only(attached, {live})
    SITE.list_answers = False

    code = run(["--discover", "--config", str(cfg)])
    out = capsys.readouterr().out
    said = folded(out)

    assert code == 0, out
    assert LIST_LINE in said, out
    assert SIGNED_OUT_LINE not in said, "the signed-out words and the list's words stay apart"
    assert not downloaded(tmp_path)


def test_at_a_console_the_run_carries_on_once_the_newest_tab_signs_in(attached, server,
                                                                     tmp_path, capsys,
                                                                     monkeypatch):
    cfg, keys = seeded(tmp_path, attached)
    first = dead_tab(attached, server)
    second = dead_tab(attached, server)
    testkit.keep_only(attached, {first, second})
    asked = []
    real_check = app_mod.App.check_session

    def check_session(self, page):
        asked.append(page)
        return real_check(self, page)

    def answered(_prompt=""):
        # The person signs in, in the tab the run is waiting on, and
        # presses Enter.
        asked[-1].evaluate("sessionStorage.setItem('ally-session', 'signed in')")
        return ""

    monkeypatch.setattr(app_mod.App, "check_session", check_session)
    monkeypatch.setattr(browser_launcher, "ask_or_none", answered)

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert code == 0, out
    assert downloaded(tmp_path) == keys, folded(out)
    assert set(SITE.pressed_in) == {second}, SITE.pressed_in
    assert not failure_files(tmp_path), "no stop happened, so no failure file"


def test_of_three_signed_in_tabs_the_last_opened_is_used(attached, server, tmp_path, capsys):
    """Newest is the browser's own order of opening, as an attach lists it."""
    cfg, keys = seeded(tmp_path, attached)
    opened = [live_tab(attached, server) for _ in range(3)]
    testkit.keep_only(attached, set(opened))

    code = run(["--resume", "--config", str(cfg)])
    out = capsys.readouterr().out

    assert code == 0, out
    assert downloaded(tmp_path) == keys, folded(out)
    assert set(SITE.pressed_in) == {opened[-1]}, (SITE.pressed_in, opened)


def test_login_and_diagnose_report_on_the_newer_tab(attached, server, tmp_path, capsys):
    cfg, _keys = seeded(tmp_path, attached)
    dead = dead_tab(attached, server)
    live = live_tab(attached, server)
    testkit.keep_only(attached, {dead, live})

    run(["--login", "--config", str(cfg)])
    out = capsys.readouterr().out
    assert "Success: connected" in out, out
    assert "signed-out page" not in out, out

    run(["--diagnose", "--config", str(cfg)])
    capsys.readouterr()
    found = sorted((tmp_path / "out").rglob("diagnose-documents.json"))
    assert found, "Diagnose wrote no file"
    info = json.loads(found[0].read_text(encoding="utf-8"))
    assert info["signed_out"] is False, info.get("signed_out")
    at = address(server, ALLY_HOST, STATEMENTS_PATH)
    tabs = {t["id"]: urlsplit(t["url"]).path for t in testkit.tabs_of(attached)}
    assert tabs.get(dead) == urlsplit(at).path and live in tabs, tabs
