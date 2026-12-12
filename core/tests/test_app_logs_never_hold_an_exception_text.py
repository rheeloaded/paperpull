"""The app sources follow the core's exception census (#308)."""
import ast
import sys
from collections import defaultdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_core_logs_never_hold_an_exception_text import _census  # noqa: E402

APPS = Path(__file__).resolve().parents[2] / "apps"

# This list may only shrink. Drop an app as soon as the census is clear.
APPS_STILL_LOGGING_EXCEPTIONS = {
    "aafmaa",
    "adp",
    "aliexpress",
    "ally",
    "alpaca",
    "amazon",
    "amazonvisa",
    "amex",
    "amfam",
    "anthem",
    "apple",
    "applecard",
    "att",
    "bbva",
    "bestbuy",
    "bilt",
    "bwbank",
    "capitalone",
    "cetera",
    "chasebusiness",
    "citi",
    "cloudflare",
    "coinbase",
    "comdirect",
    "consorsbank",
    "costco",
    "direkt1822",
    "dkb",
    "dominion",
    "ebay",
    "etrade",
    "ezpassva",
    "fairfaxwater",
    "fedex",
    "fidelity",
    "firsthorizon",
    "gap",
    "github",
    "golden1",
    "hanseatic",
    "homedepot",
    "ibkr",
    "ing",
    "invest529",
    "irs",
    "kaiser",
    "kroger",
    "lowes",
    "marcus",
    "marinwater",
    "mbna",
    "meijer",
    "mercury",
    "mtb",
    "myecp",
    "mypay",
    "navyfederal",
    "nelnet",
    "netbenefits",
    "newrez",
    "nwnatural",
    "optum",
    "paylocity",
    "paypal",
    "pge",
    "poppins",
    "portlandgeneral",
    "raisin",
    "redcard",
    "renaultbank",
    "republicservices",
    "robinhood",
    "sba",
    "scalable",
    "schwab",
    "sdge",
    "shelbycounty",
    "simmons",
    "simplisafe",
    "smud",
    "sonic",
    "sparkassepc",
    "spectrum",
    "starlink",
    "statefarm",
    "strike",
    "stripe",
    "target",
    "tmobile",
    "treasurydirect",
    "tsp",
    "tualatin",
    "uber",
    "ubiquiti",
    "united",
    "ups",
    "usaa",
    "usbank",
    "vanguard",
    "venmo",
    "verizon",
    "verizonmobile",
    "walmart",
    "wealthfront",
    "ziply",
}


@pytest.fixture(scope="module")
def app_offenders():
    found = defaultdict(set)
    # Read only the app's own modules. Tests and their stand-ins live below tests/.
    for path in sorted(APPS.glob("*/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _census(tree):
            found[path.parent.name].add(f"{path.relative_to(APPS)}:{call.lineno}")
    return found


def test_apps_outside_the_list_keep_exception_text_out(app_offenders):
    unexpected = app_offenders.keys() - APPS_STILL_LOGGING_EXCEPTIONS
    lines = sorted(line for app in unexpected for line in app_offenders[app])
    assert not lines, "Use the exception kind on these lines:\n" + "\n".join(lines)


def test_every_app_on_the_list_still_has_an_offending_line(app_offenders):
    stale = sorted(APPS_STILL_LOGGING_EXCEPTIONS - app_offenders.keys())
    assert not stale, "Drop these apps from the list: " + ", ".join(stale)
