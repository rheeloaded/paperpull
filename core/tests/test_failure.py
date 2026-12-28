"""The failure diagnostic, measured against the bugs that caused it.

Costco went from a scaffold to a working provider through eight bugs,
and the estimate was nine to twelve tester rounds to fix them remotely
because each one hides the next. The claim this module makes is that a
census of the app's own selectors, taken at the moment of failure,
states most of them outright in one file.

The tests below are those eight bugs, replayed. Each one builds the page
state that bug produced and asks whether the file would have said so.

What may leave the file at all is held by test_failure_canary.py, which
runs a real browser over a page carrying a fake secret in every channel
and asserts that none of them comes out.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import api_census, failure, identity, storage
from paperpull_core.words import Fixed


def reads_it(url):
    """The address check a journal or a failure file is made with (#453).
    Every page here is made up and at its provider's own address."""
    return True


class FakePage:
    """A page that answers the three questions this module asks."""

    url = "https://bank.example/list"

    def __init__(self, nodes=None, state=None, errors=0, bad_selectors=(),
                 kept=None):
        self.nodes = nodes or {}
        self._state = state or {}
        self._errors = errors
        self._bad = set(bad_selectors)
        self._kept = kept
        self.asked = []
        self.located = []

    def evaluate(self, script, arg=None):
        self.asked.append(script[:50])
        if "__ppErrorCount = 0" in script:
            return "installed"
        if "__ppErrorCount" in script or "__ppRejectCount" in script:
            return self._errors
        if "for (const [name, sel] of selectors)" in script:
            return [self._one(name, sel) for name, sel in arg]
        if "largest_visible" in script:
            base = {"ready": "complete", "html_overflow": "auto",
                    "body_overflow": "auto", "body_scroll_height": 2000,
                    "body_text_len": 3000, "visible_elements": 120,
                    "counts": {"buttons": 12, "links": 40, "dialogs": 0,
                               "iframes": 0, "inputs": 3, "passwords": 0},
                    "largest_visible": {"tag": "main", "class": "content",
                                        "text_len": 3000}}
            base.update(self._state)
            return base
        if "scroll_height" in script:
            return self._kept
        return None

    def locator(self, sel):
        """Playwright understands its own dialect, so a selector the page
        cannot parse is counted through this instead of skipped."""
        self.located.append(sel)
        found = self.nodes.get(sel, [])

        class _L:
            def count(self_):
                return len(found)

            def nth(self_, i):
                class _N:
                    def is_visible(self__):
                        return bool(found[i].get("on_screen"))
                return _N()
        return _L()

    def _one(self, name, sel):
        if sel in self._bad:
            return {"name": name, "evaluation": "invalid_css_selector"}
        found = self.nodes.get(sel, [])
        return {"name": name, "matched": len(found),
                "visible": sum(1 for n in found if n.get("on_screen")),
                "nodes": found[:5]}


def node(on_screen=True, **kw):
    n = {"tag": "div", "class": "", "has_id": False, "has_testid": False,
         "role": "", "box": [600, 400], "display": "block",
         "visibility": "visible", "position": "static", "text_len": 500,
         "on_screen": on_screen}
    n.update(kw)
    return n


# -- bug one, a selector the browser cannot parse ------------------------------

def test_a_playwright_selector_is_counted_through_the_locator():
    """It cannot be asked inside the page, and Playwright speaks that
    dialect, so it is counted rather than skipped.

    The first failure file a tester sent had exactly one selector in this
    state and it was the one that fetches the document, so the census was
    silent about the thing that had just failed (#33)."""
    page = FakePage(nodes={"button:has-text('View')": [
        node(on_screen=True), node(on_screen=False)]})
    out = failure.census(page, {"receipt_button": "button:has-text('View')"})
    assert out[0]["evaluation"] == "counted_by_playwright"
    assert out[0]["syntax"] == ":has-text("
    assert out[0]["matched"] == 2 and out[0]["visible"] == 1
    assert page.asked == [], "it is never handed to the page, which cannot parse it"
    assert page.located == ["button:has-text('View')"]


def test_counting_one_never_brings_back_anything_but_numbers():
    page = FakePage(nodes={"button:has-text('View')": [node(on_screen=True)]})
    out = failure.census(page, {"receipt_button": "button:has-text('View')"})
    assert set(out[0]) <= {"name", "declared_engine", "evaluation", "syntax",
                           "note", "matched", "visible", "counted"}
    assert "nodes" not in out[0], "a locator brings back no description of an element"


def test_a_page_that_cannot_be_counted_says_so_rather_than_nought():
    class _NoLocator(FakePage):
        def locator(self, sel):
            raise RuntimeError("execution context was destroyed")
    out = failure.census(_NoLocator(), {"receipt_button": "button:has-text('View')"})
    assert out[0]["evaluation"] == "detached"
    assert "matched" not in out[0], "nought matches would read as a page that has not drawn"


def test_every_playwright_only_form_is_caught():
    for sel in ("a:has(span)", "div:text('x')", "li:nth-match(a, 2)",
                "text=Save", "div >> a", "*:visible", "xpath=//a"):
        assert failure.playwright_only(sel), sel


def test_plain_css_is_left_alone():
    for sel in ("[role=dialog]", "a[href*='order' i]", "button.primary",
                "tbody tr:first-child", "#main > .row"):
        assert not failure.playwright_only(sel), sel


def test_a_selector_the_browser_rejects_keeps_its_category():
    """Rather than becoming nought matches, which reads as a page that
    has not drawn."""
    page = FakePage(bad_selectors={".a[["})
    out = failure.census(page, {"row": ".a[["})
    assert out[0]["evaluation"] == "invalid_css_selector"
    assert "matched" not in out[0]


def test_the_summary_says_a_selector_is_the_wrong_dialect_and_what_it_found():
    said = " ".join(failure.summarize({"selectors": failure.census(
        FakePage(nodes={"button:has-text('View')": [node(on_screen=False)]}),
        {"receipt_button": "button:has-text('View')"})}))
    assert "Playwright's dialect" in said
    assert "counted through the locator" in said
    assert "matched 1" in said and "0 of those were on screen" in said


# -- bug four, the hidden copy a framework leaves in the markup ----------------

def test_a_match_that_is_not_on_screen_is_reported_as_such():
    """Bootstrap leaves an empty modal in the markup with role=dialog on
    it from page load, nought by nought. Every piece of code looking for
    the receipt found that one, and the PDF came out at 989 bytes."""
    page = FakePage(nodes={"[role=dialog]": [
        node(on_screen=False, **{"class": "modal fade"}),
    ]})
    out = failure.census(page, {"receipt_area": "[role=dialog]"})
    assert out[0]["matched"] == 1
    assert out[0]["visible"] == 0
    assert out[0]["nodes"][0]["signal_classes"] == ["fade", "modal"]


def test_the_summary_names_the_hidden_copy_problem():
    page = FakePage(nodes={"[role=dialog]": [
        node(on_screen=False, box=[0, 0], display="none",
             **{"class": "modal fade"})]})
    said = " ".join(failure.summarize({
        "selectors": failure.census(page, {"receipt_area": "[role=dialog]"}),
        "page": failure.page_state(page)}))
    assert "none of them were on screen" in said
    assert "hidden copy of a dialog" in said
    assert "fade.modal" in said


def test_something_hidden_that_is_not_a_dialog_is_not_called_one():
    """An input of type hidden matching nothing visible is an input of
    type hidden. Saying otherwise every time is how a file stops being
    read."""
    page = FakePage(nodes={"input[type=hidden]": [node(on_screen=False,
                                                       tag="input")]})
    said = " ".join(failure.summarize({"selectors": failure.census(
        page, {"hidden_input": "input[type=hidden]"})}))
    assert "none of them were on screen" in said
    assert "hidden copy of a dialog" not in said


# -- bug two, the rows had not been drawn yet ---------------------------------

def test_nothing_matched_is_reported_as_the_two_things_it_could_be():
    page = FakePage(nodes={})
    said = " ".join(failure.summarize({
        "selectors": failure.census(page, {"order_row": ".row"}),
        "page": failure.page_state(page)}))
    assert "matched nothing" in said
    assert "had not drawn yet" in said


# -- bug six, the page was hidden and never put back --------------------------

def test_a_page_with_nothing_visible_says_what_that_means():
    """Saving a receipt sets display none on everything except the
    receipt, and nothing puts it back, so the first document of a run
    worked and every one after it failed."""
    page = FakePage(
        nodes={".row": [node(on_screen=False), node(on_screen=False)],
               "[role=tab]": [node(on_screen=False)]},
        state={"largest_visible": None, "visible_elements": 0})
    said = " ".join(failure.summarize({
        "selectors": failure.census(page, {"order_row": ".row",
                                           "tab": "[role=tab]"}),
        "page": failure.page_state(page)}))
    assert "Nothing on the page was visible at all" in said
    assert "did not put it back" in said
    assert "the one before it" in said


# -- bug five, the open dialog locked the page --------------------------------

def test_a_locked_page_is_called_out_as_the_reason_a_render_is_blank():
    page = FakePage(state={"body_overflow": "hidden"})
    said = " ".join(failure.summarize({"page": failure.page_state(page),
                                       "selectors": []}))
    assert "Scrolling is locked" in said
    assert "one blank screen" in said


# -- the postmortem, for a document that rendered to nothing ------------------

def test_a_block_of_no_size_is_stated_outright():
    page = FakePage(kept={"tag": "div", "class": "modal fade", "box": [0, 0],
                          "scroll_height": 0, "display": "none",
                          "position": "fixed", "text_len": 281})
    pm = failure.postmortem(page, "[role=dialog]", saved_bytes=989,
                            expected_bytes=3000)
    assert pm["saved_bytes"] == 989
    assert pm["kept"]["box"] == [0, 0]
    assert pm["kept"]["signal_classes"] == ["fade", "modal"]
    said = " ".join(failure.summarize({"extra": {"postmortem": pm}}))
    assert "nought by nought" in said


def test_a_postmortem_without_a_selector_still_reports_the_size():
    pm = failure.postmortem(FakePage(), "", saved_bytes=989)
    assert pm["saved_bytes"] == 989
    assert "kept" not in pm


def test_a_postmortem_refuses_a_playwright_selector_too():
    page = FakePage()
    failure.postmortem(page, "div:has-text('Total')", saved_bytes=989)
    assert page.asked == []


# -- bug eight, the parser's own assumption ------------------------------------

def test_the_parser_says_why_nothing_was_accepted():
    """A till prints line items with no currency sign, which the parser
    assumed there would be. Counting what was thrown away and why says
    that, and says it without a single line of the receipt."""
    counts = failure.parser_counts(candidates=12, accepted=0,
                                   rejected={"missing currency symbol": 12})
    said = " ".join(failure.summarize({"extra": {"parser": counts}}))
    assert "12 line(s) looked like items and none were accepted" in said
    assert "missing currency symbol" in said


def test_a_parser_that_worked_says_nothing():
    counts = failure.parser_counts(candidates=12, accepted=12)
    assert failure.summarize({"extra": {"parser": counts}}) == []


def test_parser_counts_are_bounded_and_never_text():
    counts = failure.parser_counts(candidates="lots", accepted=-5,
                                   rejected={"a reason": "many"})
    assert counts["candidates"] == 0
    assert counts["accepted"] == 0
    assert counts["rejected"]["a reason"] == 0


# -- the session ended ---------------------------------------------------------

def test_a_password_field_says_the_session_probably_ended():
    page = FakePage(state={"counts": {"passwords": 1, "buttons": 2}})
    said = " ".join(failure.summarize({"page": failure.page_state(page),
                                       "selectors": []}))
    assert "session" in said


@pytest.mark.parametrize("name", ["Page", "Title", "Url", "Bill", "Status", "Number"])
def test_an_owner_word_is_shaped_in_report_text_and_kept_in_field_names(tmp_path, name):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": name + " Turner"}), encoding="utf-8")
    storage.load_config(config)
    page = FakePage(state={"counts": {"passwords": 1}})
    requests = api_census.Requests(page)
    requests._on_response(SimpleNamespace(
        url="https://example.com/", status=200, headers={"content-type": "application/json"},
        request=SimpleNamespace(method="get"), json=lambda: {name.lower(): 1}))
    out = failure.write_failure(
        tmp_path, "run", "open the list", page=page, requests=requests,
        extra={name.lower(): name, name.lower() + " turner": 1}, say=lambda *_: None, is_safe_url=reads_it)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert any("password field" in line and "session probably ended" in line
               for line in failure.summarize(report))
    shaped = "a" * len(name)
    assert report["extra"] == {name.lower(): shaped, name.lower() + "_aaaaaa": 1}
    assert report["requests"]["seen"][0]["status"] == 200
    assert report["requests"]["seen"][0]["shape"] == {shaped: "number"}


def test_failure_extra_keeps_its_field_names_and_masks_the_owner_in_values(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Address Smith"}', encoding="utf-8")
    storage.load_config(config)
    out = failure.write_failure(
        tmp_path, "run", "open the list", say=lambda *_: None,
        extra={"has address": True, Fixed("address written otherwise"): True,
               "shape": [{Fixed("id length"): 8, "label": "Address Smith"}]})
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["extra"] == {
        "has_address": True, "address_written_otherwise": True,
        "shape": [{"id_length": 8, "label": "aaaaaaa aaaaa"}],
    }


def test_a_json_response_keeps_its_kind_when_the_owner_is_named_json(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Json Smith"}', encoding="utf-8")
    storage.load_config(config)
    requests = api_census.Requests(FakePage())
    requests._on_response(SimpleNamespace(
        url="https://example.com/", status=200, headers={"content-type": "application/json"},
        request=SimpleNamespace(method="get"), json=lambda: {"json": 1}))
    out = failure.write_failure(tmp_path, "run", "open the list", requests=requests,
                                say=lambda *_: None)
    entry = json.loads(Path(out).read_text(encoding="utf-8"))["requests"]["seen"][0]
    assert entry["kind"] == "json"
    assert entry["shape"] == {"aaaa": "number"}


def test_an_identity_verdict_stays_readable_when_the_owner_is_named_refused(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Refused Smith"}', encoding="utf-8")
    storage.load_config(config)
    out = failure.write_failure(tmp_path, "run", "verify the file",
                                identity=identity.Verdict(identity.REFUSED),
                                say=lambda *_: None)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["identity"]["outcome"] == "refused"


def test_an_identity_date_refusal_keeps_the_checked_field_name(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Morgan Date"}', encoding="utf-8")
    storage.load_config(config)
    verdict = identity.verify(None, identity.Identity(date="2031-02-04"),
                              text="Monthly statement for the account. " * 10)
    assert verdict.outcome == identity.REFUSED

    out = failure.write_failure(tmp_path, "run", "verify the file",
                                identity=verdict, say=lambda *_: None)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["identity"]["checked"] == ["date"]
    assert any("none of the date" in line for line in failure.summarize(report))


def test_a_refusal_in_failure_extra_keeps_its_outcome(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Refused Smith"}', encoding="utf-8")
    storage.load_config(config)
    check = identity.Verdict(identity.REFUSED).report()

    out = failure.write_failure(tmp_path, "run", "check the saved statement",
                                extra={"check": check}, say=lambda *_: None)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["extra"]["check"]["outcome"] == "refused"


def test_a_postmortem_keeps_its_visibility_in_failure_extra(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Hidden Smith"}', encoding="utf-8")
    storage.load_config(config)
    page = FakePage(kept=node(on_screen=False, visibility="hidden"))

    out = failure.write_failure(
        tmp_path, "run", "read the document",
        extra={"postmortem": failure.postmortem(page, ".document")}, say=lambda *_: None)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["extra"]["postmortem"]["kept"]["visibility"] == "hidden"


def test_a_modal_class_keeps_the_hidden_dialog_diagnosis(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Modal Smith"}', encoding="utf-8")
    storage.load_config(config)
    page = FakePage(nodes={".modal": [node(on_screen=False, **{"class": "modal Smith"})]})

    out = failure.write_failure(tmp_path, "run", "open the document", page=page,
                                selectors={"document": ".modal"}, say=lambda *_: None, is_safe_url=reads_it)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["selectors"][0]["nodes"][0]["signal_classes"] == ["modal"]
    assert any("hidden copy of a dialog" in line for line in failure.summarize(report))


def test_a_selector_count_stays_readable_when_the_owner_is_named_counted(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Counted Smith"}', encoding="utf-8")
    storage.load_config(config)
    selector = "button:has-text('View')"
    out = failure.write_failure(
        tmp_path, "run", "open the list", page=FakePage(nodes={selector: [node()]}),
        selectors={"receipt_button": selector}, say=lambda *_: None, is_safe_url=reads_it)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["selectors"][0]["evaluation"] == "counted_by_playwright"


@pytest.mark.parametrize("owner, value, shaped", [
    ("Mayfield Turner", "mayfield", "aaaaaaaa"),
    ("Mayfield Turner", "MayField2", "aaaaaaaa9"),
    ("D’Re Turner", "D’Re", "a’aa"),
])
def test_a_report_value_masks_an_owner_word_that_the_shaper_could_keep(
        tmp_path, owner, value, shaped):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": owner}), encoding="utf-8")
    storage.load_config(config)
    out = failure.write_failure(tmp_path, "run", "open the list", page=FakePage(),
                                selectors={value: ".row"}, say=lambda *_: None, is_safe_url=reads_it)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["selectors"][0]["name"] == shaped


def test_a_locked_page_is_called_out_when_the_owner_is_named_hidden(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": "Hidden Turner"}), encoding="utf-8")
    storage.load_config(config)
    page = FakePage(state={"body_overflow": "hidden"})
    out = failure.write_failure(tmp_path, "run", "open the list", page=page,
                                extra={"status": "hidden"}, say=lambda *_: None, is_safe_url=reads_it)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert any("Scrolling is locked" in line for line in failure.summarize(report))
    assert report["page"]["body_overflow"] == "hidden"
    assert report["extra"]["status"] == "aaaaaa"


# -- what may leave at all -----------------------------------------------------

def test_a_tag_nobody_has_heard_of_becomes_other():
    """A custom element can be named after anything, a company or a
    person included."""
    page = FakePage(nodes={".x": [node(tag="acme-customer-panel")]})
    out = failure.census(page, {"x": ".x"})
    assert out[0]["nodes"][0]["tag"] == "other"


def test_a_class_that_is_not_a_layout_word_does_not_come_out():
    """Whole tokens only. A compound class does not get to contribute
    one of its halves."""
    page = FakePage(nodes={".x": [node(**{"class": "customer-4821-panel"})]})
    out = failure.census(page, {"x": ".x"})
    assert out[0]["nodes"][0]["signal_classes"] == []


def test_an_id_becomes_a_yes_or_no():
    page = FakePage(nodes={".x": [node(has_id=True)]})
    out = failure.census(page, {"x": ".x"})
    assert out[0]["nodes"][0]["has_id"] is True
    assert "id" not in out[0]["nodes"][0]


def test_a_role_outside_the_aria_vocabulary_becomes_other():
    page = FakePage(nodes={".x": [node(role="customer-row")]})
    out = failure.census(page, {"x": ".x"})
    assert out[0]["nodes"][0]["role"] == "other"


def test_an_exception_becomes_one_word():
    for err, word in (
            (RuntimeError("Timeout 30000ms exceeded waiting for x"), "timeout"),
            (RuntimeError("net::ERR_ABORTED at https://bank/x?t=secret"), "navigation"),
            (RuntimeError("Execution context was destroyed"), "detached"),
            (RuntimeError("'.a[[' is not a valid selector"), "selector"),
            (RuntimeError("something nobody planned for"), "unknown")):
        assert failure.error_kind(err) == word, err


def test_a_step_built_from_a_page_is_refused():
    """A step is written in the source. Anything that looks like it came
    from a page does not get to be one."""
    assert failure._step("open the receipt") == "open the receipt"
    assert failure._step("open https://bank.example/x?t=1") == "unnamed step"
    assert failure._step("Receipt for Alex Morgan") == "unnamed step"
    assert failure._step("open the saved PDF") == "unnamed step"
    assert failure._step("") == "unnamed step"


# -- the file ------------------------------------------------------------------

def test_the_file_is_written_where_everything_else_is(tmp_path):
    page = FakePage(nodes={"[role=dialog]": [node(on_screen=False)]})
    out = failure.write_failure(
        tmp_path, command="pilot", step="save the receipt",
        reason="the document would not render", page=page,
        selectors={"receipt_area": "[role=dialog]"},
        provider="Testco", version="0.30.2", say=lambda *a: None, is_safe_url=reads_it)
    got = json.loads(Path(out).read_text(encoding="utf-8"))
    assert got["kind"] == "paperpull-failure"
    assert got["schema"] == 2
    assert got["provider"] == "Testco"
    assert got["step"] == "save the receipt"
    assert got["selectors"][0]["visible"] == 0
    assert "no text from the page" in got["note"]


@pytest.mark.parametrize("kind", ["failure", "survey"])
def test_a_report_announcement_masks_the_owner_in_its_path(tmp_path, kind):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "June Price"}', encoding="utf-8")
    storage.load_config(config)
    folder = tmp_path / "June Price" / "Diagnostics"
    lines = []

    if kind == "failure":
        out = failure.write_failure(folder, "run", "open the list", say=lines.append)
    else:
        out = failure.write_survey(folder, say=lines.append)

    path = Path(out)
    assert path.parent == folder and path.is_file()
    shown = tmp_path / "[name] [name]" / "Diagnostics" / path.name
    assert f"    {shown}" in lines
    assert all("June" not in line and "Price" not in line for line in lines)


def test_the_filename_says_which_command_and_when(tmp_path):
    out = failure.write_failure(tmp_path, command="pilot", step="x",
                                reason="y", say=lambda *a: None)
    assert Path(out).name.startswith("failure-pilot-")
    assert Path(out).name.endswith(".json")


def test_two_failures_in_one_run_do_not_overwrite_each_other(tmp_path):
    import time as _t
    a = failure.write_failure(tmp_path, command="pilot", step="one",
                              reason="r", say=lambda *a: None)
    _t.sleep(1.05)
    b = failure.write_failure(tmp_path, command="pilot", step="two",
                              reason="r", say=lambda *a: None)
    assert a != b
    assert len(list(Path(tmp_path).glob("failure-*.json"))) == 2


# -- it may never make things worse -------------------------------------------

def test_a_page_that_raises_on_everything_still_writes_a_file(tmp_path):
    """It runs when something has already gone wrong. A diagnostic that
    fails in the middle of a failure costs the round it was meant to
    save."""
    class Hostile:
        url = "https://bank.example/list"

        def evaluate(self, *a, **k):
            raise RuntimeError("execution context destroyed")

    out = failure.write_failure(tmp_path, command="pilot", step="x",
                                reason="r", page=Hostile(),
                                selectors={"a": ".x"}, say=lambda *a: None, is_safe_url=reads_it)
    assert out, "it gave up rather than writing what it could"
    got = json.loads(Path(out).read_text(encoding="utf-8"))
    assert got["page"]["evaluation"] == "detached"
    assert got["selectors"][0]["evaluation"] == "detached"


def test_a_directory_that_cannot_be_written_returns_none_rather_than_raising():
    assert failure.write_failure("\x00 not a path", command="p", step="s",
                                 reason="r", say=lambda *a: None) is None


def test_selectors_that_are_not_a_dictionary_are_ignored():
    assert failure.census(FakePage(), None) == []
    assert failure.census(FakePage(), []) == []
    assert failure.census(FakePage(), {}) == []


def test_watching_for_page_errors_never_raises():
    class Hostile:
        def evaluate(self, *a, **k):
            raise RuntimeError("no")
    failure.watch_errors(Hostile())


def test_summarizing_something_that_is_not_a_report_is_empty():
    assert failure.summarize(None) == []
    assert failure.summarize("nonsense") == []
    assert failure.summarize({}) == []


# -- a file read back after a person or a disk changed it ----------------------

# Which part of the summary says what, and the fields of the report it reads.
SAYS = {
    "selectors": ("is not a selector the browser accepts", {"selectors", "page"}),
    "page": ("password field", {"page"}),
    "kept": ("nought by nought", {"extra"}),
    "identity": ("held no text", {"identity"}),
    "requests": ("answered 404", {"requests"}),
    "journal": ("only the part after the # changed", {"journal"}),
    "parser": ("looked like items", {"extra"}),
}


def a_report_every_part_speaks_about():
    from paperpull_core import identity
    return {
        "selectors": [{"name": "rows", "evaluation": "invalid_css_selector",
                       "matched": 2, "visible": 0,
                       "nodes": [{"signal_classes": ["modal"],
                                  "role": "dialog"}]}],
        "page": {"counts": {"passwords": 1}, "body_overflow": "hidden"},
        "extra": {"postmortem": {"kept": {"box": [0, 0]}},
                  "parser": {"candidates": 3, "accepted": 0,
                             "rejected": {"no_price": 3}}},
        "identity": {"outcome": identity.UNREADABLE},
        "requests": {"counts": {"provider": 1},
                     "seen": [{"kind": "json", "status": 404, "path": "/y",
                               "method": "get"}]},
        "journal": {"entries": [{"kind": "checkpoint", "name": "one",
                                 "route_change": "hash"}]},
    }


def places(value, here=()):
    yield here
    if isinstance(value, dict):
        for k, v in value.items():
            yield from places(v, here + (k,))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from places(v, here + (i,))


def test_every_part_of_the_summary_speaks_about_the_report_below():
    """So a part found silent in the next test was silenced by the field
    broken there, not by a report it had nothing to say about."""
    said = " ".join(failure.summarize(a_report_every_part_speaks_about()))
    for part, (sentence, _) in SAYS.items():
        assert sentence in said, part


def test_a_field_of_the_wrong_type_never_takes_the_rest_of_the_summary():
    """Every field of a report in turn, holding each wrong type a JSON
    file can carry. The apps read their failure file back and print this
    summary, so a raise anywhere in it cost every sentence, and a
    selector, a page count, an identity, a request or a journal entry of
    the wrong type raised. Now the part reading that field says nothing
    and every other part still speaks."""
    wrong = (None, "x", "404", 404.5, True, -1, 10 ** 30, [], {}, [1, "a"],
             {"a": [1]})
    for where in list(places(a_report_every_part_speaks_about())):
        for value in wrong:
            report = a_report_every_part_speaks_about()
            if not where:
                report = value
            else:
                holder = report
                for step in where[:-1]:
                    holder = holder[step]
                holder[where[-1]] = value
            said = failure.summarize(report)
            assert isinstance(said, list), (where, value)
            assert all(isinstance(s, str) for s in said), (where, value)
            if not where:
                continue
            joined = " ".join(said)
            for part, (sentence, reads) in SAYS.items():
                if where[0] not in reads:
                    assert sentence in joined, (part, where, value)


def test_a_census_of_four_hundred_selectors_is_cut():
    big = {"sel%d" % i: ".c%d" % i for i in range(400)}
    assert len(failure.census(FakePage(), big)) <= 40


def test_a_census_that_goes_wrong_reports_a_category_not_a_crash():
    class Broken(FakePage):
        def _one(self, name, sel):
            raise RuntimeError("Execution context was destroyed")

    out = failure.census(Broken(), {"x": ".x"})
    assert out[0]["evaluation"] == "detached"


# -- the promises this module makes -------------------------------------------

def _names_in(path: Path) -> set:
    import io
    import tokenize
    out = set()
    with io.open(path, "rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type == tokenize.NAME:
                out.add(tok.string)
    return out


def test_it_reads_no_cookie_and_no_storage():
    names = _names_in(Path(failure.__file__))
    for never in ("cookies", "storage_state", "add_cookies", "all_headers",
                  "localStorage", "sessionStorage"):
        assert never not in names, never


def test_it_takes_no_screenshot():
    """A picture cannot be read or edited by the person sending it, and
    the whole point is that they can."""
    assert "screenshot" not in _names_in(Path(failure.__file__))


def test_it_does_not_redact_because_it_does_not_collect():
    """The first version scrubbed what it gathered and eleven canaries
    came out of it. Nothing here is scrubbed, because nothing that would
    need scrubbing is taken."""
    assert "redact" not in _names_in(Path(failure.__file__))


def test_no_page_script_uses_a_playwright_selector():
    """This module of all modules."""
    for name in ("_CENSUS_JS", "_PAGE_STATE_JS", "_COUNT_ERRORS_JS"):
        code = "\n".join(ln.split("//")[0]
                         for ln in getattr(failure, name).splitlines())
        for bad in failure.PLAYWRIGHT_ONLY:
            assert bad not in code, "%s carries %s" % (name, bad)


# -- which build wrote the file (the first real one said nothing) ------------

def test_the_file_says_which_build_wrote_it(tmp_path, monkeypatch):
    """The first failure file a tester sent had an empty version in it,
    because it was a parameter no app passed. It is worked out now."""
    monkeypatch.setenv("PAPERPULL_VERSION", "0.32.0")
    path = failure.write_failure(tmp_path, command="pilot", step="capture the document",
                                 reason="the document would not render", say=lambda *a: None)
    assert path
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    assert report["version"] == "0.32.0"


def test_a_version_the_app_passes_still_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("PAPERPULL_VERSION", "0.32.0")
    path = failure.write_failure(tmp_path, command="pilot", step="open the page",
                                 version="9.9.9", say=lambda *a: None)
    assert json.loads(Path(path).read_text(encoding="utf-8"))["version"] == "9.9.9"


def test_anything_that_is_not_a_version_is_not_written_down(monkeypatch):
    """It goes in a file people post in public, so it has to look like a
    version or it does not go in at all."""
    for junk in ("", "   ", "not a version", "<script>alert(1)</script>",
                 "0.32.0 and some words", "../../etc/passwd", "0" * 80):
        monkeypatch.setenv("PAPERPULL_VERSION", junk)
        got = failure.app_version()
        assert got != junk.strip() or got == "", junk
        assert len(got) <= 20
        assert not got or failure._VERSION_RE.match(got), got


def test_a_checkout_with_no_panel_still_knows(monkeypatch):
    monkeypatch.delenv("PAPERPULL_VERSION", raising=False)
    got = failure.app_version()
    assert failure._VERSION_RE.match(got), got


def _journal_summary(owner):
    from paperpull_core import journal, redact
    from paperpull_core.words import _fixed_fields, shape_tree, words_for

    class Page:
        url = "https://example.com/x"

        def __init__(self):
            self.n = 0

        def evaluate(self, js, arg=None):
            self.n += 1
            return {"row": [3, 3] if self.n == 1 else [3, 0],
                    "__page": ["hidden", "hidden", 100, "complete"]}

    class NotReady:
        ready, winner, elapsed_ms, attempts = False, "", 10, []

    page = Page()
    j = journal.Journal(page, {"row": ".row"}, is_safe_url=reads_it)
    j.op("load", "open the receipt", 1)
    j.chose("receipt button", "rows", 3, 5, "visible")
    j.checkpoint("first", page)
    page.url = "https://example.com/x#y"
    j.checkpoint("second", page)
    j.waited("list", NotReady())
    redact.set_private_words([owner] if owner else [])
    shaped = shape_tree(_fixed_fields(journal=j.report()), words_for("pge"), full_list=True)
    return journal.summarize(shaped["journal"])


@pytest.mark.parametrize("owner", ["Hidden", "Hash", "Chose", "Waited"])
def test_an_owner_named_like_a_journal_word_keeps_every_journal_line(owner):
    """The journal's kinds and states are the code's own words, read back
    by name, so an account holder of that name loses no line."""
    assert _journal_summary(owner) == _journal_summary(None)


@pytest.mark.parametrize("owner", ["Parser", "Postmortem"])
def test_an_owner_named_like_an_extra_key_keeps_its_summary_line(owner, tmp_path):
    from paperpull_core import redact
    page = FakePage(nodes={".row": [node()]},
                    kept={"tag": "div", "class": "", "text_len": 0, "box": [0, 0],
                          "display": "block", "visibility": "visible",
                          "position": "static", "scroll_height": 0})
    extra = {"postmortem": failure.postmortem(page, ".row", 5, 100),
             "parser": failure.parser_counts(12, 0, {"no currency sign": 12})}

    def summary(name, folder):
        redact.set_private_words([name] if name else [])
        out = failure.write_failure(folder, "run", "open the list", page=page,
                                    selectors={"row": ".row"}, extra=extra,
                                    say=lambda *_: None, is_safe_url=reads_it)
        return failure.summarize(json.loads(Path(out).read_text()))

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert summary(owner + " Smith", tmp_path / "a") == summary(None, tmp_path / "b")
