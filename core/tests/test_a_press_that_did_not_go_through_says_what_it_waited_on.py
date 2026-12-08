"""A press that did not go through says, in one word of ours, what
Playwright was waiting on when its time ran out.

Sparkasse Pforzheim Calw's failure file and Diagnose survey for #175 both
stopped at a page turn whose press did not go through, with the error kind
timeout and nothing more. Playwright's own account of such a press says
what it waited on, a control not showing, one still moving, one turned off,
something over it, and each wants a different fix. The kind alone cannot
tell them apart, so the stop now carries that one word under "why", a key
whose words on the fixed list stay in a shaped file. The account quotes the
page's own element, and nothing of it leaves but the word. Every class and
word of a page here is made up.
"""
import pytest

from paperpull_core import pressing
from paperpull_core.words import shape_tree


class _Page:
    """A page whose loading cannot be stopped, which _press shrugs off."""

    class context:  # noqa: N801
        @staticmethod
        def new_cdp_session(_page):
            raise RuntimeError("no session here")


ELEMENT = '<input type="submit" class="zorvex-pager" value="13" title="Quillan Brandt"/>'


def account(*lines: str) -> str:
    return ("Locator.click: Timeout 30000ms exceeded.\nCall log:\n"
            '  - waiting for locator("form.postfach .bpager input[value=\\"13\\"]")\n'
            "    - locator resolved to %s\n  - attempting click action\n" % ELEMENT
            + "".join("    %s\n" % line for line in lines))


def stopped(error) -> pressing.Stop:
    def action():
        raise error
    with pytest.raises(pressing.NotPressed) as stop:
        pressing._press(_Page(), action, "the page 13 button", "turn a page")
    return stop.value


@pytest.mark.parametrize("lines, word", [
    (["2 × waiting for element to be visible, enabled and stable",
      "  - element is not stable", "- retrying click action", "  - waiting 20ms"], "not still"),
    (["- waiting for element to be visible, enabled and stable",
      "  - element is not visible", "- retrying click action"], "not visible"),
    (["- waiting for element to be visible, enabled and stable",
      "  - element is outside of the viewport", "- retrying click action"], "off screen"),
    (["- waiting for element to be visible, enabled and stable",
      "- element is visible, enabled and stable", "- scrolling into view if needed",
      "- done scrolling", "- <div class=\"zorvex-veil\">Quillan Brandt</div> intercepts pointer events",
      "- retrying click action", "  - waiting 100ms"], "covered"),
    (["- element was detached from the DOM, retrying"], "detached"),
    (["- element is visible, enabled and stable", "- performing click action"], "unsure"),
])
def test_the_stop_names_what_playwright_waited_on(lines, word):
    stop = stopped(TimeoutError(account(*lines)))
    assert stop.reason == "the press did not go through"
    assert stop.facts == {"error": "timeout", "why": word}


def test_a_control_never_found_says_not_found():
    text = ('Locator.click: Timeout 30000ms exceeded.\nCall log:\n'
            '  - waiting for locator("form.postfach .bpager input[value=\\"13\\"]")\n')
    assert stopped(TimeoutError(text)).facts["why"] == "not found"


def test_an_account_in_words_not_known_here_says_unknown():
    text = account("- the zorvex pager hummed quietly")
    assert stopped(TimeoutError(text)).facts["why"] == "unknown"


def test_no_call_log_says_so():
    assert stopped(TimeoutError("Timeout 30000ms exceeded.")).facts["why"] == "no call log"


def test_a_page_line_that_quotes_a_state_is_still_only_the_page():
    # The page's own words inside a quoted element are not a line of the
    # account, so a page cannot pick the word.
    text = account('- <div title="element is not visible">Quillan</div> intercepts pointer events')
    assert stopped(TimeoutError(text)).facts["why"] == "covered"


@pytest.mark.parametrize("lines", [
    ["  - element is not stable"],
    ['- <div class="zorvex-veil">Quillan Brandt</div> intercepts pointer events'],
])
def test_nothing_of_the_page_leaves_and_the_word_survives_shaping(lines):
    facts = stopped(TimeoutError(account(*lines))).facts
    flat = repr(facts).lower()
    for made_up in ("zorvex", "quillan", "brandt", "13", "postfach", "veil"):
        assert made_up not in flat
    assert shape_tree({"stopped": {"facts": facts}}) == {"stopped": {"facts": facts}}


def test_a_line_not_known_here_after_a_state_reads_unsure():
    # The review's probe of #175. A later Playwright that renamed its line
    # for the press it makes must not let an older state choose the word,
    # since an app presses again only for a state.
    text = account("  - element is not stable", "- retrying click action", "  - waiting 20ms",
                   "- dispatching click", "- clicked")
    assert pressing.waited_on(TimeoutError(text)) == "unsure"
    assert pressing.playwrights_word(TimeoutError(text)) == "unsure"


def test_a_press_begun_after_a_state_reads_unsure():
    text = account("  - element is not stable", "- retrying click action",
                   "- element is visible, enabled and stable", "- performing click action")
    assert pressing.waited_on(TimeoutError(text)) == "unsure"


def test_only_playwrights_own_waits_may_follow_the_state():
    text = account("  - element is not visible", "- retrying click action", "  - waiting 500ms",
                   "- waiting for element to be visible, enabled and stable")
    assert pressing.waited_on(TimeoutError(text)) == "not visible"
