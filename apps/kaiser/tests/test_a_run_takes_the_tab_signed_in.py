"""Kaiser takes the tab the person signed in with, not a dead one by its place (#272).

On PaperPull Server the browser brings back the tabs of its last session,
so a dead Kaiser tab showing the sign-in can sit before the tab the person
signed in with. The run handed over the first signed-out Kaiser tab it
found whenever no billing page was open, and said Kaiser had signed them
out. Now a signed-out tab is handed over only when every tab the run could
work in looks signed out. Stand-in tabs, every address invented.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kaiser_docs as connector  # noqa: E402
import kaiser_site as site  # noqa: E402


class Tab:
    def __init__(self, url, signed_out):
        self.url = url
        self.signed_out = signed_out
        self.done = []

    def is_closed(self):
        return False

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def noted(*_a, **_kw):
            self.done.append(name)
        return noted


def waiting(monkeypatch, *pages):
    monkeypatch.setattr(site, "is_session_url", lambda url: url.startswith("https://kaiser.invented/"))
    monkeypatch.setattr(site, "is_history_tab", lambda page: False)
    monkeypatch.setattr(site, "can_lead_to_bill_list", lambda url: False)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: page.signed_out)
    app = SimpleNamespace(_listing_source=None, _recovering_sign_in=False,
                          config={"cdp_url": ""})
    return connector.App._wait_for_bill_tab(app, SimpleNamespace(pages=list(pages)))


def test_a_dead_sign_in_tab_first_is_passed_over_for_the_newer_signed_in_one(monkeypatch):
    dead = Tab("https://kaiser.invented/signin", True)
    live = Tab("https://kaiser.invented/secure/home", False)
    assert waiting(monkeypatch, dead, live) is live
    assert dead.done == [] and live.done == []


def test_with_every_tab_signed_out_the_newest_is_handed_over_for_the_sign_in(monkeypatch):
    older = Tab("https://kaiser.invented/signin", True)
    newer = Tab("https://kaiser.invented/signin?again", True)
    assert waiting(monkeypatch, older, newer) is newer
