"""List verification stops must never become one document's refusal."""
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest

import ing_site as site


@pytest.mark.parametrize("stage", ["before", "after"])
@pytest.mark.parametrize("stop", [site.ListStopped, site.SessionExpired])
def test_view_stop_is_not_a_document_refusal(tmp_path, stage, stop):
    page = MagicMock()
    row = {"source": "postbox", "tab": ""}
    output = tmp_path / "synthetic.pdf"
    failure = stop("fixture view stopped")
    with ExitStack() as stack:
        stack.enter_context(patch.object(site, "resolve_item", return_value=row))
        stack.enter_context(patch.object(site, "_fresh_href", return_value="fixture"))
        fetch = stack.enter_context(patch.object(site, "_fetch", return_value=b"synthetic"))
        again = stack.enter_context(patch.object(site.refused, "list_again"))
        stack.enter_context(patch.object(site, "_assert_current_get_view",
                                        side_effect=[failure] if stage == "before" else [None, failure]))
        with pytest.raises(stop) as got:
            site.download_document(page, "Statement", "2026-01-15", output,
                                   category="Statement", number_rows=lambda _: [])
        assert got.value is failure
        assert fetch.call_count == (stage == "after")
        again.assert_not_called()
        assert not output.exists()


def test_refused_pdf_still_uses_upstream_list_again(tmp_path, monkeypatch):
    page = MagicMock()
    row = {"source": "postbox", "tab": ""}
    output = tmp_path / "synthetic.pdf"
    monkeypatch.setattr(site, "resolve_item", lambda *a, **k: row)
    monkeypatch.setattr(site, "_fresh_href", lambda *a: "fixture")
    monkeypatch.setattr(site, "_assert_current_get_view", lambda *a: None)
    fetch = MagicMock(side_effect=site.SessionExpired("fixture PDF refused"))
    monkeypatch.setattr(site, "_fetch", fetch)
    read = MagicMock(return_value=[row])
    monkeypatch.setattr(site, "_rows_again", read)
    assert site.download_document(page, "Statement", "2026-01-15", output,
                                  category="Statement", number_rows=lambda _: []) == ""
    fetch.assert_called_once()
    read.assert_called_once()
    assert not output.exists()


@pytest.fixture
def identity_page(monkeypatch):
    page = MagicMock()
    page.url = site.URLS["documents"]
    monkeypatch.setattr(site, "_home", dict(stored=site.tab_digest("Own"), seen="",
                                          salt=site._home["salt"], section=False))
    monkeypatch.setattr(site, "looks_signed_out", lambda _: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda _: None)
    return page


def test_a_known_other_account_can_be_reopened(identity_page, monkeypatch):
    monkeypatch.setattr(site, "account_tabs", lambda _: {"labels": ["Own", "Child"], "selected": 1})
    assert not site._manual_view_matches(identity_page, "", "postbox")
    assert site._manual_view_matches(identity_page, "Child", "postbox")
    with pytest.raises(site.ListStopped):
        site._manual_identity(identity_page, "", "postbox")


def test_unknown_account_identity_stops_instead_of_reopening(identity_page, monkeypatch):
    monkeypatch.setattr(site, "account_tabs", lambda _: {"labels": ["Other", "Child"], "selected": 0})
    with pytest.raises(site.ListStopped):
        site._manual_view_matches(identity_page, "", "postbox")


def test_security_challenge_cannot_be_a_view_mismatch(identity_page, monkeypatch):
    # First observation is normal; the second detects the new challenge.
    monkeypatch.setattr(site, "detect_security_challenge", MagicMock(side_effect=[None, "challenge"]))
    with pytest.raises(site.ListStopped, match="security challenge"):
        site._manual_view_matches(identity_page, "", "postbox")


@pytest.mark.parametrize("stop", [site.ListStopped, site.SessionExpired])
def test_reload_poll_does_not_swallow_explicit_list_stop(monkeypatch, stop):
    page = MagicMock()
    page.url = site.URLS["documents"] + "?fixture"
    identity = ((), None)
    area = {"candidates": [], "rows": []}
    monkeypatch.setattr(site, "_filter_is_max", lambda _: True)
    monkeypatch.setattr(site, "_manual_identity", lambda *a: identity)
    monkeypatch.setattr(site, "_confirmed_get_response", lambda *a: True)
    origin = MagicMock(side_effect=[1, stop("fixture origin stopped")])
    monkeypatch.setattr(site, "_document_origin", origin)
    read = MagicMock()
    monkeypatch.setattr(site, "_read_verified_view", read)
    with pytest.raises(stop, match="fixture origin stopped"):
        site._confirm_manual_get(page, "postbox", "", {}, area, identity)
    read.assert_not_called()
    page.wait_for_timeout.assert_not_called()


@pytest.mark.parametrize("on_ing", [True, False])
def test_failure_diagnostics_only_read_an_ing_tab(tmp_path, monkeypatch, on_ing):
    from ing_docs import App, failure

    app = App.__new__(App)
    app.stats = {}
    app.paths = MagicMock(diagnostics=tmp_path)
    page = MagicMock()
    page.is_closed.return_value = False
    page.url = (site.URLS["documents"] if on_ing
                else "https://elsewhere.example/inbox")
    app._work_page = page
    app._journal = MagicMock()
    write = MagicMock(return_value=None)
    monkeypatch.setattr(failure, "write_failure", write)

    app.write_failure("read the documents list again", "the list stopped partway")

    if on_ing:
        app._journal.checkpoint.assert_called_once_with("when the run gave up", page=page)
    else:
        app._journal.checkpoint.assert_not_called()
    assert write.call_args.kwargs["page"] is (page if on_ing else None)
    # Previously collected diagnostic counts remain available in either case.
    assert write.call_args.kwargs["journal"] is app._journal
