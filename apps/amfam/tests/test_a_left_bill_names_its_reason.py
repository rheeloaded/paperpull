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
