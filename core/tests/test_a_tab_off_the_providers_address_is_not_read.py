"""A failure file, a journal checkpoint and Diagnose's detailed file and
screenshot read a tab only while it shows an address the app reads (#453).

Diagnose's survey already asked (#431). The rest read whatever page the tab
showed, a separate sign-on page or another site it had landed on among them:
write_failure its page state and selector counts, a checkpoint its counts,
and each app's Diagnose the address, the title, the controls and a picture
of the whole page. Each now asks the app's own check before the read and
again after it, as the survey does, and says in the file that the tab was
not read and why. Every value here is invented.
"""
import json
from pathlib import Path

import pytest

from paperpull_core import failure, run_reporting, tabs
from paperpull_core.journal import Journal, summarize as journal_said
from paperpull_core.urls import is_safe_url
from paperpull_core.words import words_for, write_shaped

HOME = "https://bank.example/documents"
AWAY = "https://signon.elsewhere.test/login"
WHY = "the tab was not at an address this app reads"
SELECTORS = {"doc_row": "tr.statement"}


def safe(url):
    return is_safe_url(url, ("bank.example",), subdomains=False)


class Tab:
    """A tab that counts what is asked of it, and may leave when asked."""

    def __init__(self, url, leaves_for=""):
        self.url, self.leaves_for, self.asked = url, leaves_for, 0

    def _asked(self):
        self.asked += 1
        self.url = self.leaves_for or self.url

    def evaluate(self, js, arg=None):
        self._asked()
        if "ready" in js and "visible_elements" in js:
            return {"ready": "complete", "visible_elements": 7}
        if isinstance(arg, list) and "__page" in js:
            out = {name: [3, 2] for name, _sel in arg}
            out["__page"] = ["auto", "auto", 900, "complete"]
            return out
        return 0

    def locator(self, sel):
        self._asked()
        return type("L", (), {"count": lambda self: 0})()

    def title(self):
        self._asked()
        return "Sign on"

    def screenshot(self, **how):
        self._asked()
        return b"a picture of the page"


def watched():
    return type("Requests", (), {"_is_safe": staticmethod(safe),
                                 "report": lambda self: {}})()


# -- a failure file ----------------------------------------------------------------

def failed(tmp_path, tab, **given):
    out = failure.write_failure(tmp_path, command="pilot", step="open the list",
                                reason="the list would not open", page=tab,
                                selectors=SELECTORS, provider="Bank",
                                say=lambda *_a: None, **given)
    return json.loads(Path(out).read_text(encoding="utf-8"))


@pytest.mark.parametrize("url", [AWAY, "https://bank.example:8443/documents",
                                 "http://bank.example/documents"])
def test_a_failure_file_reads_nothing_of_a_tab_that_is_somewhere_else(tmp_path, url):
    tab = Tab(url)
    report = failed(tmp_path, tab, requests=watched())
    assert tab.asked == 0
    assert "page" not in report and "selectors" not in report
    assert report["extra"] == {"tab_off_the_providers_site": True, "page_not_read": WHY}
    assert any("was not at an address this app reads" in s for s in failure.summarize(report))


def test_a_failure_file_reads_a_tab_on_the_providers_own_page_as_before(tmp_path):
    tab = Tab(HOME)
    report = failed(tmp_path, tab, requests=watched(), extra={"postmortem": {"tries": 2}})
    assert tab.asked and report["page"]["visible_elements"] == 7
    assert "selectors" in report
    assert list(report["extra"]) == ["postmortem"]
    assert not any("not at an address" in s for s in failure.summarize(report))


def test_a_failure_file_keeps_nothing_of_a_tab_that_leaves_while_it_is_read(tmp_path):
    report = failed(tmp_path, Tab(HOME, leaves_for=AWAY), requests=watched())
    assert "page" not in report and "selectors" not in report
    assert report["extra"]["page_not_read"] == WHY


def test_a_failure_file_reads_no_tab_it_has_no_check_for(tmp_path):
    tab = Tab(HOME)
    report = failed(tmp_path, tab)
    assert tab.asked == 0 and "page" not in report
    assert report["extra"]["tab_off_the_providers_site"] is True


def test_a_failure_files_own_check_is_asked_before_the_one_its_requests_hold(tmp_path):
    """Poppins and UKG read their own sign-in pages, which their list of
    addresses to ask for leaves out, so they hand over a wider check."""
    narrow = type("Requests", (), {"_is_safe": staticmethod(lambda url: False),
                                   "report": lambda self: {}})()
    assert "page" in failed(tmp_path, Tab(HOME), requests=narrow, is_safe_url=safe)
    assert "page" not in failed(tmp_path / "b", Tab(HOME), requests=watched(),
                                is_safe_url=lambda url: False)


def test_the_survey_says_why_in_the_same_words(tmp_path):
    out = failure.write_survey(tmp_path, page=Tab(AWAY), selectors=SELECTORS, provider="Bank",
                               requests=watched(), say=lambda *_a: None)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["extra"] == {"tab_off_the_providers_site": True, "page_not_read": WHY}


# -- a journal checkpoint ----------------------------------------------------------

def test_a_checkpoint_reads_nothing_of_a_tab_that_is_somewhere_else():
    tab = Tab(HOME)
    journal = Journal(tab, SELECTORS, is_safe_url=safe)
    journal.checkpoint("the list is open")
    tab.url = AWAY
    entry = journal.checkpoint("after the press")
    assert tab.asked == 1, "only the first checkpoint asked the page anything"
    assert entry["not_read"] == WHY and "watching" not in entry and "ready" not in entry
    # How the address changed is still said, and never the address.
    assert entry["route_change"] == "host"
    assert "elsewhere" not in json.dumps(journal.report())
    assert any("\"after the press\" the tab was not at an address" in s
               for s in journal_said(journal.report()))


def test_a_checkpoint_reads_a_tab_on_the_providers_own_page_as_before():
    tab = Tab(HOME)
    entry = Journal(tab, SELECTORS, is_safe_url=safe).checkpoint("the list is open")
    assert tab.asked == 1 and "not_read" not in entry
    assert entry["watching"] == {"doc_row": {"matched": 3, "visible": 2}}
    assert entry["ready"] == "complete"


def test_a_checkpoint_keeps_nothing_of_a_tab_that_leaves_while_it_is_read():
    entry = Journal(Tab(HOME, leaves_for=AWAY), SELECTORS, is_safe_url=safe).checkpoint("open")
    assert entry["not_read"] == WHY and "watching" not in entry


def test_a_checkpoint_of_another_tab_is_held_to_the_same_check():
    journal = Journal(Tab(HOME), SELECTORS, is_safe_url=safe)
    other = Tab(AWAY)
    assert journal.checkpoint("the document tab", other)["not_read"] == WHY
    assert other.asked == 0


def test_a_journal_made_with_no_check_reads_no_tab():
    tab = Tab(HOME)
    entry = Journal(tab, SELECTORS).checkpoint("the list is open")
    assert tab.asked == 0 and entry["not_read"] == WHY


def test_a_journal_with_no_tab_writes_its_checkpoint_as_before():
    entry = Journal(None, SELECTORS, is_safe_url=safe).checkpoint("before the browser")
    assert "not_read" not in entry and entry["route_change"] == "unknown"


def test_a_checkpoint_that_was_not_read_goes_into_the_failure_file(tmp_path):
    tab = Tab(AWAY)
    journal = Journal(tab, SELECTORS, is_safe_url=safe)
    journal.checkpoint("when the run gave up")
    report = failed(tmp_path, tab, requests=watched(), journal=journal)
    assert tab.asked == 0
    assert report["journal"]["entries"][0]["not_read"] == WHY


# -- Diagnose's detailed file and screenshot ---------------------------------------

def test_the_check_ends_a_look_at_a_tab_that_is_somewhere_else():
    tab = Tab(AWAY)
    reads = tabs.TabReads(tab, safe)
    with pytest.raises(tabs.TabNotRead):
        reads.sure()
    assert reads.skipped and not reads.reads() and tab.asked == 0
    # The exception is one every Diagnose's own handler catches.
    assert issubclass(tabs.TabNotRead, Exception) and not issubclass(tabs.TabNotRead, SystemExit)


def test_the_check_lets_a_look_read_the_providers_own_page():
    reads = tabs.TabReads(Tab(HOME), safe)
    reads.sure()
    assert reads.reads() and not reads.skipped


@pytest.mark.parametrize("given", [{}, {"requests": None}])
def test_a_look_with_no_check_reads_no_tab(given):
    assert not tabs.TabReads(Tab(HOME), **given).reads()


def test_a_look_takes_its_check_from_the_requests_when_it_is_given_none():
    assert tabs.TabReads(Tab(HOME), requests=watched()).reads()
    assert not tabs.TabReads(Tab(AWAY), requests=watched()).reads()


def test_no_picture_is_taken_of_a_tab_that_is_somewhere_else(tmp_path):
    tab = Tab(AWAY)
    with pytest.raises(tabs.TabNotRead):
        tabs.TabReads(tab, safe).screenshot(tmp_path / "diagnose-documents.png")
    assert tab.asked == 0 and not list(tmp_path.iterdir())


def test_no_picture_is_kept_of_a_tab_that_leaves_while_it_is_taken(tmp_path):
    reads = tabs.TabReads(Tab(HOME, leaves_for=AWAY), safe)
    with pytest.raises(tabs.TabNotRead):
        reads.screenshot(tmp_path / "diagnose-documents.png")
    assert reads.skipped and not list(tmp_path.iterdir())


def test_a_picture_of_the_providers_own_page_is_kept_as_before(tmp_path):
    asked = []

    class Shown(Tab):
        def screenshot(self, **how):
            asked.append(how)
            return super().screenshot(**how)

    tabs.TabReads(Shown(HOME), safe).screenshot(tmp_path / "diagnose-documents.png")
    assert (tmp_path / "diagnose-documents.png").read_bytes() == b"a picture of the page"
    assert asked == [{"full_page": True}]


def test_a_look_that_kept_a_picture_does_not_say_it_took_none(tmp_path):
    """The picture is taken on the provider's page and the tab leaves
    during what is read after it. The picture is still beside the file, so
    the look says that, and not that none was taken (review of #453)."""
    tab, said = Tab(HOME), []
    reads = tabs.TabReads(tab, safe, say=said.append)
    assert not reads.shot
    reads.screenshot(tmp_path / "diagnose-documents.png")
    assert reads.shot
    tab.url = AWAY
    info = reads.keep({"timestamp": "now", "title": "Statements"})
    said = " ".join(" ".join(said).split())
    assert info == {"timestamp": "now", "tab_not_read": True, "why": WHY}
    assert (tmp_path / "diagnose-documents.png").exists()
    assert "did not read the open tab" in said and "not at an address this app reads" in said
    assert "took no screenshot" not in said
    assert "screenshot beside it was taken while the tab still was" in said


def test_a_look_that_kept_no_picture_says_it_took_none(tmp_path):
    for tab in (Tab(AWAY), Tab(HOME, leaves_for=AWAY)):
        said = []
        reads = tabs.TabReads(tab, safe, say=said.append)
        with pytest.raises(tabs.TabNotRead):
            reads.screenshot(tmp_path / "diagnose-documents.png")
        reads.keep({"timestamp": "now"})
        assert not reads.shot and not list(tmp_path.iterdir())
        assert "took no screenshot of it" in " ".join(" ".join(said).split())


def test_what_a_look_read_of_the_providers_own_page_is_kept_as_it_is():
    reads = tabs.TabReads(Tab(HOME), safe)
    reads.sure()
    info = {"timestamp": "now", "title": "Statements", "controls": [{"text": "Download"}]}
    assert reads.keep(info) is info and "tab_not_read" not in info


def look(tab, read):
    """A Diagnose's look, as every app writes one: gather, check, read,
    and its own handler for whatever went wrong."""
    said = []
    reads = tabs.TabReads(tab, safe, say=said.append)
    info = {"timestamp": "now", "documents_page_found": False}
    try:
        reads.sure()
        read(info)
    except Exception as e:
        info["error"] = str(e)
    reads.keep(info)
    return info, " ".join(" ".join(said).split())


def test_a_look_at_a_tab_that_is_somewhere_else_says_only_that():
    tab = Tab(AWAY)
    info, said = look(tab, lambda info: info.update(title=tab.title()))
    assert tab.asked == 0
    # What was gathered before the check is nothing of the tab, and stays.
    assert info == {"timestamp": "now", "documents_page_found": False,
                    "tab_not_read": True, "why": WHY}
    assert "did not read the open tab" in said and "not at an address this app reads" in said


def test_a_look_at_a_tab_that_leaves_while_it_is_read_keeps_nothing_it_read():
    tab = Tab(HOME, leaves_for=AWAY)

    def read(info):
        info["title"] = tab.title()
        info["stopped"] = {"step": "open the list", "reason": "a dialog is shown"}
    info, said = look(tab, read)
    # The title may be the other page's, so only the time and the stop stay.
    assert info == {"timestamp": "now", "tab_not_read": True, "why": WHY,
                    "stopped": {"step": "open the list", "reason": "a dialog is shown"}}
    assert "did not read the open tab" in said


def test_a_look_that_a_handler_let_go_on_is_still_not_written():
    """A check that failed is remembered, whatever was read after it."""
    tab = Tab(AWAY)
    reads = tabs.TabReads(tab, safe, say=lambda *_a: None)
    info = {"timestamp": "now"}
    try:
        reads.sure()
    except Exception:
        pass
    tab.url = HOME
    info["title"] = "read after the tab came back"
    assert reads.keep(info)["tab_not_read"] is True


def test_a_diagnose_with_no_tab_at_all_writes_what_it_gathered():
    info = {"timestamp": "now", "stopped": {"step": "find the tab", "reason": "two tabs"}}
    assert tabs.TabReads(None, safe).keep(info) is info and "tab_not_read" not in info


def test_one_tabs_part_of_a_file_made_from_two_says_it_was_not_read():
    reads = tabs.TabReads(Tab(AWAY), safe, say=lambda *_a: None)
    assert not reads.reads()
    assert reads.keep({"signed_in": False, "orders": 0}) == {
        "signed_in": False, "orders": 0, "tab_not_read": True, "why": WHY}


def test_what_the_file_says_is_written_as_it_is(tmp_path):
    info, _ = look(Tab(AWAY), lambda info: None)
    out = tmp_path / "diagnose-documents.json"
    write_shaped(out, info, words_for("Bank"))
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "timestamp": "now", "documents_page_found": False, "tab_not_read": True, "why": WHY}


def test_a_diagnose_that_read_no_tab_ends_as_nothing_read(tmp_path):
    """The panel says Nothing was read, never Support report saved."""
    tab = Tab(AWAY)
    info, _ = look(tab, lambda info: None)
    write_shaped(tmp_path / "diagnose-documents.json", info, words_for("Bank"))
    with pytest.raises(SystemExit) as ended:
        failure.write_survey(tmp_path, page=tab, selectors=SELECTORS, provider="Bank",
                             requests=watched(), say=lambda *_a: None)
    assert ended.value.code == run_reporting.NOTHING_READ
    assert tab.asked == 0 and list(tmp_path.glob("survey-*.json"))


def test_a_diagnose_that_read_its_tab_ends_as_a_report_saved(tmp_path):
    tab = Tab(HOME)
    info, _ = look(tab, lambda info: info.update(signed_out=False, collected=3))
    write_shaped(tmp_path / "diagnose-documents.json", info, words_for("Bank"))
    assert failure.write_survey(tmp_path, page=tab, selectors=SELECTORS, provider="Bank",
                                requests=watched(), say=lambda *_a: None)


def two_tabs(tmp_path, **parts):
    """A file made of one part a tab, as Apple's and Uber's is."""
    from paperpull_core.words import read_nothing_in
    info = {"timestamp": "now", "signed_out": False}
    info.update(parts)
    write_shaped(tmp_path / "diagnose-both.json", info, words_for("Bank"))
    return read_nothing_in(tmp_path)


def test_a_file_made_of_two_tabs_ends_as_nothing_read_when_neither_was_read(tmp_path):
    reads = tabs.TabReads(Tab(AWAY), safe, say=lambda *_a: None)
    assert not reads.reads()
    assert two_tabs(tmp_path, one=reads.keep({"signed_in": True}),
                    other=reads.keep({"signed_in": False}))


def test_a_file_made_of_two_tabs_is_a_report_when_one_of_them_was_read(tmp_path):
    reads = tabs.TabReads(Tab(AWAY), safe, say=lambda *_a: None)
    assert not reads.reads()
    assert not two_tabs(tmp_path, one=reads.keep({"signed_in": False}),
                        other={"signed_in": True, "orders": 3})
