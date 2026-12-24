"""A bill left alone is named in the failure file by the site layer's own
reason, and the file keeps it as written.

The failure file keeps a reason only when it is plain lowercase words of
sixty letters or fewer that the word list knows, and anything else became
"unnamed step", which told a tester's file nothing (#305). The reason here
is chosen at run time from the site layer's constants, so the census of
reasons cannot follow it, and this checks each of them, and a long one cut
at a word, through the real writer.
"""
import json
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import amfam_docs  # noqa: E402
import amfam_site as site  # noqa: E402
from paperpull_core import failure  # noqa: E402

# Every reason the site layer can put on the list of bills left alone.
REASONS = [site.REFUSED_BUTTON, site.NO_ACCOUNT, site.NOT_LOADED, site.NOT_FOUND,
           site.LINK_REFUSED, site.UNREAD_BUTTON, site.WRONG_PLACE, site.CHANGED,
           site.UNREAD, site.PRESS_FAILED, site.NEW_TAB, site.ADDRESS_REFUSED,
           site.NOTHING_SHOWN, site.NEVER_SETTLED, site.LEFT_THE_VIEW,
           site.BESIDE_ANOTHER, site.ANOTHER_ACCOUNT]


def _written(tmp_path, reason):
    out = failure.write_failure(tmp_path, "all", "open each bill", reason,
                                provider="American Family Insurance")
    return json.loads(Path(out).read_text(encoding="utf-8"))["reason"]


@pytest.mark.parametrize("reason", REASONS)
def test_each_reason_for_a_bill_left_alone_is_kept_whole(tmp_path, reason):
    chosen = amfam_docs.first_reason([reason, site.NO_ACCOUNT])
    assert chosen == reason
    assert _written(tmp_path, chosen) == reason


def test_a_reason_past_sixty_letters_is_cut_at_a_word_and_kept(tmp_path):
    long = site.NEVER_SETTLED + " and " + site.LEFT_THE_VIEW + " again"
    assert len(long) > 60
    chosen = amfam_docs.first_reason([long])
    assert len(chosen) <= 60 and long.startswith(chosen) and not chosen.endswith(" ")
    assert _written(tmp_path, chosen) == chosen


@pytest.mark.parametrize("mode", ["discover", "pilot", "all"])
@pytest.mark.parametrize("reason", [site.PRESS_FAILED, site.NEVER_SETTLED])
def test_discovery_stops_with_a_partial_list(tmp_path, monkeypatch, mode, reason):
    from paperpull_core import listing, testkit

    bills = [site.Bill(object(), True, "1111", "account", "1111"),
             site.Bill(object(), True, "2222", "account", "2222")]

    def open_bill(page, account, report):
        if account == "2222":
            report["refused"] = reason
            return None, None
        return "/billing", bills[0]

    def read_bill(page, account, seen, docs, *args):
        docs.append(site.RawDoc(title="Monthly Statement", account=account,
                                date_text="2025-06-30", kind="statement"))

    app = testkit.receipt_app(amfam_docs, tmp_path, default_start_date="")
    app.page = object
    app.check_session = lambda page: None
    app.write_failure = lambda *args, **kwargs: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "_bills", lambda page: bills)
    monkeypatch.setattr(site, "_open_bill", open_bill)
    monkeypatch.setattr(site, "_documents_shown", read_bill)

    testkit.check_partial_listing(app, mode)
    assert len(app.discovery.data) == 1
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("reason", [site.NOTHING_SHOWN, site.NO_ACCOUNT])
def test_a_bill_without_statements_finishes_whole(tmp_path, monkeypatch, reason):
    from unittest.mock import Mock
    from paperpull_core import listing, testkit

    app = testkit.receipt_app(amfam_docs, tmp_path, default_start_date="")
    app.page = object
    app.check_session = lambda page: None
    app.write_failure = Mock()
    monkeypatch.setattr(site, "goto_documents", lambda page: True)

    def read(page, refused):
        refused.append(reason)
        return []

    monkeypatch.setattr(site, "collect_download_docs", read)
    app.cmd_discover(quiet=True)
    assert app.write_failure.call_args_list[0].kwargs["postmortem"]["refused"] == [reason]
    assert listing.last(app) == listing.COMPLETE
