"""A provider's session prompt stops the run, and nothing on it is pressed.

A provider that has seen nobody at its page for a while asks whether to
keep the session, with a button such as "Continue session" or "I'm still
here". Pressing it changes nothing in the account, but it answers a dialog
at the provider in the person's name, which PaperPull never does. Nine apps
pressed it. Schwab stopped in #411 and the other eight in #474.

So an app asks stop_if_shown() where it used to press. While the prompt
shows, the run says so and leaves on StillThere, a SystemExit, so no
`except Exception` on the way out takes it for a page that did not open.
What was saved is kept, and Resume carries on after a sign-in.

This is the one place that looks for such a button, and it only looks.
core/tests/test_no_app_keeps_a_session_alive.py holds every app to that.
"""
import re

from .run_reporting import under_panel

# The words such a button has, anywhere in its name, since "Yes, continue
# session" asks the same thing. Nothing is pressed on the strength of
# these, so a name that says more than they do only stops the run.
KEEP_ALIVE_RE = re.compile(
    r"continue (my |your |this )?session|i['’]?m still here|"
    r"(stay|keep me) (signed|logged) in|"
    r"extend (my |your |this )?session|still (there|here)\?", re.I)

# How many buttons of such a name are asked whether they show. A page may
# keep a hidden copy of its prompt ahead of the one it shows.
_LOOKED_AT = 4


class StillThere(SystemExit):
    """The run stops at the provider's session prompt. The panel is told
    that the provider needed the person (run_reporting.stop_reason)."""

    def __init__(self):
        super().__init__(1)


def is_shown(page) -> bool:
    """Whether a button that keeps the session going shows on the page. A
    page that cannot be read shows none, as far as this can tell."""
    try:
        buttons = page.get_by_role("button", name=KEEP_ALIVE_RE)
        return any(buttons.nth(i).is_visible() for i in range(min(buttons.count(), _LOOKED_AT)))
    except Exception:
        return False


def stop_if_shown(page, provider: str) -> None:
    """Stop the run, pressing nothing, while the page of `provider`, its
    name as a person knows it, asks whether anybody is still there."""
    if not is_shown(page):
        return
    print("\n%s is asking whether you are still there, so this run stopped. "
          "PaperPull does not answer that for you." % provider)
    print("Please sign in again in the open browser window. %s then picks up "
          "where it stopped." % ("Continue" if under_panel() else "Resume"), flush=True)
    raise StillThere()
