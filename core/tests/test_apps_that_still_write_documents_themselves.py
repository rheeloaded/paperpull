"""The apps that still put a document at its name themselves (#362).

The core's own saves go through one placement that never replaces a file
(shared_folder.place_new). An app that holds the bytes and calls write_bytes,
or moves a file of its own into place, still writes over a file that came
under that name after the name was chosen. Those are counted here, per app,
so the list can only get shorter. To move one over, hand the bytes to
shared_folder.write_new, or delivery.place, and the file to
shared_folder.move_in, see that a refused save ends as a failed document the
next run asks for again, and lower the app's number.

The count is of calls, so a few write a staged name of the app's own rather
than the document's. An app not on the list writes nothing itself.
"""
import ast
import re
from collections import Counter
from pathlib import Path

APPS = Path(__file__).resolve().parents[2] / "apps"

# Never raise a number here, and never add an app.
STILL_DIRECT = {
    "aafmaa": 2, "adp": 1, "aliexpress": 1, "ally": 1, "amazon": 2, "amazonvisa": 1, "amex": 1,
    "amexbanking": 1, "amfam": 4, "anthem": 3, "applecard": 4, "att": 2, "bbva": 1, "bilt": 1,
    "bwbank": 2, "capitalone": 1, "cetera": 1, "chase": 1, "citi": 1, "cloudflare": 1,
    "coinbase": 2, "consorsbank": 1, "direkt1822": 1, "discoverbank": 1, "discovercard": 1,
    "dkb": 1, "dominion": 1, "etrade": 3, "ezpassva": 1, "fedex": 1, "fidelity": 1,
    "fidelitydirect": 1, "github": 1, "golden1": 3, "ing": 1, "invest529": 1, "irs": 1,
    "kaiser": 2, "marinwater": 1, "meijer": 4, "mercury": 1, "mtb": 1,
    "municipalonlinepayments": 1, "myecp": 1, "mypay": 1, "navyfederal": 1, "nelnet": 2,
    "netbenefits": 1, "newrez": 3, "nwnatural": 1, "optum": 1, "paylocity": 1, "paypal": 1,
    "pge": 4, "poppins": 1, "portlandgeneral": 1, "renaultbank": 1, "robinhood": 4, "sba": 3,
    "schwab": 1, "sdge": 1, "shelbycounty": 1, "simmons": 1, "simplisafe": 1, "smud": 3,
    "sonic": 1, "sparkassepc": 1, "spectrum": 2, "starlink": 1, "statefarm": 4, "strike": 4,
    "stripe": 1, "target": 2, "tualatin": 1, "ubiquiti": 1, "ukg": 1, "united": 1, "ups": 1,
    "usaa": 2, "usbank": 1, "verizonmobile": 1, "wealthfront": 1, "welcomelink": 1,
    "wellsfargo": 3, "ziply": 1,
}

# A call by its last name, and how a path's own move is told from a string's
# replace, which takes two arguments.
WRITES = {"write_bytes", "write_whole", "save_as"}
MOVES = {"shared_folder.move", "os.replace", "os.rename", "shutil.move", "shutil.copy",
         "shutil.copy2", "shutil.copyfile"}

CORE_SAVES = re.compile(
    r"\b_?(?:core_)?(?:take_new_pdf|take_download|take_new_tab|take_same_tab|ask_again|"
    r"save_download|save_download_as|print_page_to_pdf|print_html_to_pdf|"
    r"print_html_inert_to_pdf|print_frame_to_pdf|render_url_headless|move_in|write_new)\("
    r"|\bdelivery\.(?:deliver|place|render)\(")


def _modules():
    for app in sorted(p for p in APPS.iterdir() if p.is_dir()):
        for path in sorted(app.glob("*.py")):
            yield app.name, path.read_text(encoding="utf-8-sig")


def direct_writes(source: str) -> int:
    n = 0
    for call in (c for c in ast.walk(ast.parse(source)) if isinstance(c, ast.Call)):
        name = ast.unparse(call.func)
        last = name.rsplit(".", 1)[-1]
        n += (last in WRITES or name in MOVES
              or (last in ("replace", "rename") and "." in name and name not in MOVES
                  and len(call.args) == 1 and not call.keywords))
    return n


def test_no_more_documents_are_written_past_the_core_than_were():
    found = Counter()
    for app, source in _modules():
        found[app] += direct_writes(source)
    found = {app: n for app, n in found.items() if n}
    more = {a: n for a, n in found.items() if n > STILL_DIRECT.get(a, 0)}
    assert not more, ("save these through shared_folder.write_new, move_in or delivery, which "
                      "never replace a file that came meanwhile: %s" % more)
    fewer = {a: found.get(a, 0) for a, n in STILL_DIRECT.items() if found.get(a, 0) < n}
    assert not fewer, "lower these numbers to what is left, or take out a 0: %s" % fewer


def test_the_count_sees_each_way_a_file_is_written():
    assert direct_writes("shared_folder.write_bytes(out_path, data)\nout.write_bytes(data)\n"
                         "shared_folder.write_whole(out, data)\ndl.save_as(out)\n"
                         "shared_folder.move(a, b)\nos.replace(a, b)\npart.replace(out)") == 7
    assert direct_writes("shared_folder.write_new(out, data)\nshared_folder.move_in(a, out)\n"
                         "text.replace('a', 'b')\nreplace(doc, tab=tab)") == 0


def test_an_app_the_core_can_refuse_a_name_deletes_through_the_core():
    """An app deletes what a failed save left at the document's name. After a
    save the core refused, the file there is somebody else's, which
    shared_folder.remove_unkept knows and Path.unlink does not."""
    uses = {app for app, source in _modules() if CORE_SAVES.search(source)}
    assert len(uses) > 50, "the search no longer finds the apps that save through the core"
    bare = [app for app, source in _modules()
            if app in uses and re.search(r"\bout_path\)?\.unlink\(", source)]
    assert not bare, "delete with remove_unkept in %s" % bare
