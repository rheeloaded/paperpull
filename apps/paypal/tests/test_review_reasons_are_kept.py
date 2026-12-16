"""The reason a business statement waits in Manual Review is written into
the failure file whole. These reasons reach the writer through a tuple,
where the census of reasons cannot follow them, and one of them came out
with a word shaped away (review of #305)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import paypal_docs as app_mod  # noqa: E402
from paperpull_core import failure  # noqa: E402


@pytest.mark.parametrize("note", [app_mod.REFUSED_NOTE, app_mod.UNCHECKED_NOTE,
                                  app_mod.TIED_NOTE])
def test_each_review_reason_is_kept_whole(tmp_path, note):
    reason = note[2]
    out = failure.write_failure(tmp_path, "all", "save the document", reason,
                                provider="PayPal")
    assert json.loads(Path(out).read_text(encoding="utf-8"))["reason"] == reason
