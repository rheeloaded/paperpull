"""An identifier leaves as its shape whole, never a word of the list in it.

dertbv on #254. A recording's accountId, a GUID, came out as ...-be99-...,
since "be" is a word of the list and the group was shaped word by word.
0.72.0 shaped a hex group and a GUID whole. Any other identifier was still
shaped word by word, so an id with a word of the list inside it kept that
word, X7statementQ9 as a9statementa9, acct-be-99 as it was, and a base64
token kept every long word it happened to spell.

An identifier is now shaped whole, keeping only its separators, wherever a
file a tester posts carries it. Real words in ordinary text pass as before.
Every value here is invented, the shape of an id and nothing of anyone's.
"""
import json
import types
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
REPO = CORE.parent
sys.path.insert(0, str(CORE))

from paperpull_core import api_census, urls  # noqa: E402
from paperpull_core import words as W  # noqa: E402
from paperpull_core.redact import set_private_words  # noqa: E402


@pytest.fixture(autouse=True)
def _no_owner():
    set_private_words([])
    yield
    set_private_words([])


def whole(text):
    return "".join("9" if c.isdigit() else "a" if c.isalpha() else c for c in text)


# Invented identifiers, one of each kind. Each holds a word of the list, or
# is made of them, which is what let a part of it through.
IDS = {
    "mixed, a long word inside": "X7statementQ9",
    "mixed, words at both ends": "ZQ12account34",
    "mixed, short words only": "ON12AT34",
    "a chain of short words and numbers": "ON-12-AT-34",
    "mixed, a word at the end": "Kx9Payment",
    "a long digit run glued to a word": "statement12345678",
    "a chain with a short word": "acct-be-99",
    "a chain joined by underscores": "ref_be_2031",
    "a chain joined by dots": "account.be9.x",
    "a chain with a word glued to a letter": "Zorvex-StatementQ-7",
    "base64 with a digit": "QmFzZVN0cmluZwPaymentAccount",
    "base64 of letters only": "AbCdStatementEfGhPaymentXyZw",
    "base64 joined by plus": "Qm9z+PaymentAccount+Zx7w==",
    "a GUID": "3f2a9c1e-7b4d-be99-a1c3-0d5e8f7a6b21",
}


@pytest.mark.parametrize("kind", sorted(IDS))
def test_an_identifier_is_shaped_whole(kind):
    tok = IDS[kind]
    for got in (W.shape(tok), W.shape_label(tok)):
        assert got == whole(tok), (kind, got)


@pytest.mark.parametrize("kind", sorted(IDS))
def test_an_identifier_in_a_sentence_is_shaped_whole_and_the_sentence_is_not(kind):
    tok = IDS[kind]
    got = W.shape("Statement for account %s is ready" % tok)
    assert got == "Statement for account %s is ready" % whole(tok)


# What an identifier is not. Each of these came out this way before #254
# and still does.
KEPT = {
    "page2": "page9",
    "tab2": "tab9",
    "PDF7": "PDF9",
    "acct123Summary": "acct999Summary",
    "statement_2031-02": "statement_9999-99",
    "Statement 2031-04": "Statement 9999-99",
    "Dec-2031": "Dec-9999",
    "step_2_text": "step_9_text",
    "Page 2 of 5": "Page 9 of 9",
    "Pay $1,204.55 by Dec 3, 2031.": "Pay <amount> by Dec 9, 9999.",
    "Statement 3. Next page": "Statement 9. Next page",
    "after_click_s": "after_click_s",
    "MyAccountOverview": "MyAccountOverview",
    "Don't": "Don't",
    "Timeout 30000ms exceeded": "Timeout 99999ms aaaaaaaa",
    "1099-R-Statement": "9999-a-Statement",
    "eob.v1.summary": "eob.v1.summary",
    "status_2xx": "status_2xx",
    "insertAdjacentHTML": "insertaaaaaaaaHTML",
    "order-control-action-0-select-id": "order-control-action-9-select-id",
}


@pytest.mark.parametrize("text", sorted(KEPT))
def test_words_and_a_number_still_read_as_words(text):
    assert W.shape(text) == KEPT[text]


def test_the_apps_own_word_with_a_digit_still_reads_as_itself():
    words = W.words_for("Golden 1", types.SimpleNamespace(__name__="golden1_site"))
    assert W.shape("golden1", words) == "golden1"
    assert W.shape("golden1.com", words | {"com"}) == "golden1.com"


@pytest.mark.parametrize("kind", sorted(IDS))
def test_shaping_an_identifier_twice_changes_nothing(kind):
    once = W.shape(IDS[kind])
    assert W.shape(once) == once


# -- every way a file a tester posts is shaped ------------------------------------
# The census. Each entry point is handed the identifiers and none may keep a
# letter of one. They all go through words._shape, so this holds the fix to
# the one shared function.

def _q(tok):
    # In a query a + is a space, so the id goes in as a page would send it.
    from urllib.parse import quote
    return quote(tok, safe="")


ENTRY_POINTS = {
    "shape": lambda t: W.shape(t),
    "shape_label": lambda t: W.shape_label(t),
    "shape_name": lambda t: W.shape_name(t + ".pdf"),
    "shape_query": lambda t: W.shape_query("https://x.example/a?accountId=" + _q(t)),
    "shape_url": lambda t: W.shape_url("https://x.example/accounts/%s/documents#/%s" % (t, t)),
    "shape_tree": lambda t: json.dumps(W.shape_tree({"accountId": t, "steps": [{"text": t}],
                                                    "url": "https://x.example/" + t})),
    "shape_tree, full list": lambda t: json.dumps(W.shape_tree({"accountId": t}, full_list=True)),
    "api_census.mask_token": lambda t: api_census.mask_token(t),
    "api_census.path_shape": lambda t: api_census.path_shape("https://x.example/a/%s/b" % t),
    "api_census.query_keys": lambda t: json.dumps(api_census.query_keys("https://x.example/a?%s=1" % _q(t))),
}


@pytest.mark.parametrize("entry", sorted(ENTRY_POINTS))
def test_every_way_a_posted_file_is_shaped_keeps_no_part_of_an_identifier(entry):
    shaper = ENTRY_POINTS[entry]
    for kind, tok in IDS.items():
        out = shaper(tok)
        assert whole(tok) in out, (entry, kind, out)


def test_write_shaped_keeps_no_part_of_an_identifier(tmp_path):
    path = tmp_path / "diagnose-x.json"
    W.write_shaped(path, {"accountId": IDS["mixed, a long word inside"],
                          "rows": list(IDS.values())})
    text = path.read_text(encoding="utf-8")
    for kind, tok in IDS.items():
        assert whole(tok) in text, (kind, text)


def test_a_host_label_that_is_a_long_hex_id_leaves_as_its_shape():
    """A UUID's or a hash's part is eight hex characters or more. A short
    label with a digit, db2, ec2, fe80, a1, is a service's name."""
    said = urls.where_it_leads("https://be99.3f2a9c1e.cdn.example/x")
    assert said == "https://be99.9a9a9a9a.cdn.example", said
    assert urls.where_it_leads("https://x-0d5e8f7a6b21.example/x") == "https://a-9a9a9a9a9a99.example"
    for host in ("db2.example.com", "ec2.amazonaws.com", "fe80.example", "a1.example",
                 "secure2.golden1.com"):
        assert urls.where_it_leads("https://%s/x" % host) == "https://" + host


# -- no second word list ---------------------------------------------------------
# A file's text is shaped in one place, paperpull_core.words. The few places
# that write a shape by hand shape a value whole, letter for letter, and keep
# no word of any list. A new one is a second list in waiting, so it is named
# here or moved onto words.

_BY_HAND = __import__("re").compile(
    r"""["']9["'] if \w+\.isdigit\(\)|re\.sub\(r["']\[A-Za-z\]["'], ["']a["']"""
    r"""|re\.sub\(r["']\[0-9\]["'], ["']9["']|re\.sub\(r["']\\d["'], ["']9["']""")

SHAPED_WHOLE_BY_HAND = {
    "core/paperpull_core/words.py",     # the list itself
    "core/paperpull_core/urls.py",      # a host label, whole or kept as a host
    "apps/ibkr/ibkr_docs.py",           # an account-like match, whole
    "apps/irs/irs_site.py",             # a tax period's digits, whole
    "apps/ziply/ziply_site.py",         # a file name, whole
    "core/paperpull_core/recorder.py",  # a key's name or a search word, whole
}


def test_no_file_shapes_a_pages_words_by_a_list_of_its_own():
    found = set()
    for root in ("core/paperpull_core", "apps", "gui", "tools"):
        for path in (REPO / root).rglob("*.py"):
            rel = path.relative_to(REPO).as_posix()
            if "/tests/" in rel or "/.venv/" in rel or "/build/" in rel or "/dist/" in rel:
                continue
            if _BY_HAND.search(path.read_text(encoding="utf-8", errors="replace")):
                found.add(rel)
    assert found == SHAPED_WHOLE_BY_HAND, (
        "A new place writes a shape by hand. Shape through paperpull_core.words, "
        "or name it here when it shapes a value whole: %s"
        % sorted(found ^ SHAPED_WHOLE_BY_HAND))


# -- measured ----------------------------------------------------------------------
# Twenty thousand invented ids of each kind. Before #254 was widened, 4 of
# the ids of capitals and digits, 10 of small letters and digits, 909 of the
# ids joined by - and 87 of the base64 ones kept some letters.

@pytest.mark.parametrize("alphabet, lo, hi, sep", [
    ("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", 13, 13, ""),
    ("abcdefghijklmnopqrstuvwxyz0123456789", 8, 20, ""),
    ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", 2, 6, "-"),
    ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+", 24, 24, ""),
], ids=["capitals", "small", "joined", "base64"])
def test_random_identifiers_keep_no_letter(alphabet, lo, hi, sep):
    import random
    rng = random.Random(254)
    for _ in range(20000):
        parts = ["".join(rng.choice(alphabet) for _ in range(rng.randint(lo, hi)))
                 for _ in range(3 if sep else 1)]
        tok = sep.join(parts)
        if any(c.isdigit() for c in tok):
            assert set(W.shape(tok)) <= set("a9+" + sep), tok


# -- the review's repairs ------------------------------------------------------------

def test_a_numeric_character_that_is_no_digit_is_shaped_as_a_letter():
    """A Roman numeral or a fraction is part of a run of letters and digits
    and is no 9. It leaves as a, as every letter does."""
    assert W.shape(chr(0x216b) + "1") == "a9"
    assert set(W.shape("Smith" + chr(0x216b) + "1")) <= {"a", "9"}
    assert set(W.shape(chr(0x00bd) + "9a")) <= {"a", "9"}


# A key of ours, words of the list and a number of two digits at most, with a
# unit (s, ms, x, of) or none, keeps its words.
KEYS_KEPT = {
    "after_click_2s": "after_click_9s",
    "wait_5s": "wait_9s",
    "timeout_30s": "timeout_99s",
    "page2of5": "page9of9",
    "documentId2": "documentId9",
    "row2Id": "row9Id",
    "ERR_HTTP2_PROTOCOL_ERROR": "aaa_HTTP9_aaaaaaaa_ERROR",
}


@pytest.mark.parametrize("key", sorted(KEYS_KEPT))
def test_a_key_of_ours_with_a_short_number_keeps_its_words(key):
    assert W.shape(key) == KEYS_KEPT[key]
    assert W.shape(KEYS_KEPT[key]) == KEYS_KEPT[key]


# And an identifier made the same way is still shaped whole. Short words and
# short numbers alone, a hex word against a number, a number too long.
KEY_LIKE_IDS = ("ON12AT34", "ON-12-AT-34", "on2s", "be12Payment", "statementBE99",
                "acct-be-99", "be-2s", "page123of5x", "documentQZ2", "Id2By3",
                "X7statementQ9", "wait_5s_QZ4X")


@pytest.mark.parametrize("tok", KEY_LIKE_IDS)
def test_an_identifier_shaped_like_a_key_is_still_shaped_whole(tok):
    assert W.shape(tok) == whole(tok), W.shape(tok)


def test_a_long_string_is_shaped_in_time():
    """The email pattern tried every start in a run with no @, 5 s for 40,000
    characters. A file's string is cut to its cap before it is shaped too."""
    import time
    long = ("abc.def-" * 5000)[:40000]
    start = time.perf_counter()
    W.shape(long + "x")
    assert time.perf_counter() - start < 1.5
    start = time.perf_counter()
    out = W.shape_tree({"note": long + "y"})
    assert time.perf_counter() - start < 1.5
    assert out["note"] == W.shape(long + "y")[:500]
    assert len(out["note"]) == 500


def test_an_email_is_still_found_inside_a_run():
    assert W.shape("Statement for pay.bills+x@bank.example now") == "Statement for <email> now"
    assert W.shape("a.b-c_d@x.example") == "<email>"


# -- the second review's repairs ------------------------------------------------------

@pytest.mark.parametrize("text", [
    "x@y.com..billing.support@bank.example",
    "x@y.com+billing@bank.example",
    "x@y.com.+billing@bank.example",
    "a@b.example+c@d.example+e@f.example",
])
def test_addresses_glued_together_are_each_an_address(text):
    assert W.shape(text) == "<email>" * text.count("@")


def test_the_address_pattern_finds_what_the_old_one_found():
    """The pattern's own sub tried it from every character of a run. _emails
    finds the same addresses, on random strings of an address's characters,
    short and long, with few and many @."""
    import random
    import re
    old = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    rng = random.Random(7)
    for alphabet, lo, hi in (("ab.+-_@ ", 3, 16), ("ab.+-_@ ", 16, 60), ("ab.@", 1, 12),
                             ("abc.+@ x-", 20, 80), ("a.@", 1, 9)):
        for _ in range(5000):
            s = "".join(rng.choice(alphabet) for _ in range(rng.randint(lo, hi)))
            assert W._emails(s) == old.sub(W.EMAIL, s), s


@pytest.mark.parametrize("text, tail", [
    ("\n" * 1998 + "be12x", "aa99a"),
    (" " * 1990 + "Statement-ZQ12XK7", "aaaaaaaaa-aa99aa9"),
    (" " * 1993 + "account_number_9QF7", "aaaaaaa_aaaaaa_9aa9"),
], ids=["newlines then be12x", "spaces then a chain", "spaces then a key and an id"])
def test_a_string_cut_before_shaping_never_splits_an_identifier(text, tail):
    """A string is cut to a bound before it is shaped. A token the cut
    would split is read whole, so no word of the list is kept from its
    front, as the be of be12x or the Statement of Statement-ZQ12XK7."""
    out = W.shape_tree({"note": text}, full_list=True)["note"]
    assert out == W.shape(text)[:500]
    assert out.endswith(tail), out
