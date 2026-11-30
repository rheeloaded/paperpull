"""Which list rows say a message is read, the rule that decides whether a
message may be opened at all (PR #218).

Asking BBVA for a message's detail or its PDF may mark it read, so a
message is opened only when its own list row says the bank already shows
it read. Plain Python, no browser. Every name and value is invented.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bbva_site as site

# The three answers, spelled here so a missing classifier fails each test
# rather than the whole file.
READ, UNREAD, UNKNOWN = "read", "unread", "unknown"


# -- case 1, each recognized name alone ----------------------------------------

@pytest.mark.parametrize("constant,spelled", [
    ("FLAG_READ", "read"), ("FLAG_IS_READ", "isRead"), ("FLAG_READED", "readed"),
    ("FLAG_IS_READED", "isReaded"), ("FLAG_VIEWED", "viewed"), ("FLAG_SEEN", "seen"),
    ("FLAG_OPENED", "opened"),
])
def test_a_name_that_is_true_when_read(constant, spelled):
    constant = getattr(site, constant)
    assert constant == spelled.lower()
    assert constant in site.TRUE_MEANS_READ
    assert site.read_state({spelled: True}) == READ
    assert site.read_state({spelled: False}) == UNREAD


@pytest.mark.parametrize("constant,spelled", [
    ("FLAG_UNREAD", "unread"), ("FLAG_IS_UNREAD", "isUnread"),
])
def test_a_name_that_is_true_when_unread(constant, spelled):
    constant = getattr(site, constant)
    assert constant == spelled.lower()
    assert constant in site.TRUE_MEANS_UNREAD
    assert site.read_state({spelled: True}) == UNREAD
    assert site.read_state({spelled: False}) == READ


def test_the_names_are_exactly_these():
    """A name added or dropped is a decision, so this list changes with it."""
    assert site.TRUE_MEANS_READ == {"read", "isread", "readed", "isreaded", "viewed",
                                    "seen", "opened"}
    assert site.TRUE_MEANS_UNREAD == {"unread", "isunread"}
    assert site.STATUS_FIELDS == {"status", "readstatus"}
    assert site.READ_WORDS == {"read", "opened", "seen", "viewed"}
    assert site.UNREAD_WORDS == {"unread", "new", "unopened", "unseen"}
    assert site.FLAG_NAMES == (site.TRUE_MEANS_READ | site.TRUE_MEANS_UNREAD
                               | site.STATUS_FIELDS)


def test_the_page_script_is_handed_the_same_names():
    """The page passes back the values of these fields only, so its list
    must be Python's own, name for name."""
    import json
    import re
    written = re.search(r"const flagNames = new Set\((\[[^\]]*\])\);", site._API_JS)
    assert written, "the page script lists no flag names"
    assert json.loads(written.group(1)) == sorted(site.FLAG_NAMES)


# -- case 2, whole and in any case ---------------------------------------------

@pytest.mark.parametrize("name", ["ISREAD", "IsRead", "isread", "READ", "Seen"])
def test_a_name_in_any_case_is_the_same_name(name):
    assert site.read_state({name: True}) == READ


@pytest.mark.parametrize("name", ["readDate", "alreadyReadOn", "thread", "spread",
                                  "isReadOnly", "readStatusCode", "unreadCount", "seenBy",
                                  " isRead", "isRead ", "is_read"])
def test_a_name_that_only_holds_a_flag_name_is_no_flag(name):
    assert site.read_state({name: True}) == UNKNOWN
    assert site.read_state({name: False}) == UNKNOWN
    # Beside a real flag it changes nothing.
    assert site.read_state({name: True, "isRead": True}) == READ


def test_a_name_of_other_letters_is_no_flag():
    # A dotted capital I lowercases to two characters, never to "isread".
    assert site.read_state({"İsRead": True}) == UNKNOWN


# -- case 3, a status field with a known word ------------------------------------

@pytest.mark.parametrize("value", ["READ", "read", "Read", "OPENED", "seen", "viewed"])
def test_a_status_of_a_read_word_is_read(value):
    assert site.read_state({"status": value}) == READ
    assert site.read_state({"readStatus": value}) == READ


@pytest.mark.parametrize("value", ["UNREAD", "unread", "NEW", "new", "unopened", "UNSEEN"])
def test_a_status_of_an_unread_word_is_unread(value):
    assert site.read_state({"status": value}) == UNREAD


def test_new_is_an_unread_word():
    assert site.STATUS_NEW == "new" and site.STATUS_NEW in site.UNREAD_WORDS


@pytest.mark.parametrize("value", ["ARCHIVED", "", " read ", "READ_PENDING", "read.",
                                   "gelesen", True, None, 1, ["READ"], {"value": "READ"}])
def test_a_status_of_any_other_value_is_unknown(value):
    assert site.read_state({"status": value}) == UNKNOWN
    # And it makes a row with a read flag beside it unknown too.
    assert site.read_state({"status": value, "isRead": True}) == UNKNOWN


# -- case 4, unknown shapes --------------------------------------------------------

@pytest.mark.parametrize("fields", [
    {"isRead": "true"}, {"isRead": 1}, {"isRead": 0}, {"isRead": None},
    {"isRead": {"value": True}}, {"isRead": [True]}, {"read": "yes"}, {"unread": "false"},
    {"isRead": 1.0}, {"seen": {"shape": "other"}},
])
def test_a_flag_of_another_shape_is_unknown_never_read(fields):
    assert site.read_state(fields) == UNKNOWN


@pytest.mark.parametrize("fields", [None, [], "isRead", 1, {}, {"id": "M1"}, {1: True}])
def test_no_flag_at_all_is_unknown(fields):
    assert site.read_state(fields) == UNKNOWN


# -- case 5, two flags on one row -----------------------------------------------------

@pytest.mark.parametrize("fields", [
    {"read": True, "unread": True},
    {"isRead": True, "status": "UNREAD"},
    {"isRead": False, "seen": True},
    {"isRead": True, "isUnread": True},
])
def test_two_flags_that_disagree_are_unknown(fields):
    assert site.read_state(fields) == UNKNOWN


@pytest.mark.parametrize("fields,state", [
    ({"read": True, "unread": False}, READ),
    ({"isRead": True, "status": "READ"}, READ),
    ({"isRead": False, "status": "NEW"}, UNREAD),
    ({"isRead": True, "IsRead": True}, READ),
])
def test_two_flags_that_agree_say_it(fields, state):
    assert site.read_state(fields) == state


# -- case 18, two reads of one list ----------------------------------------------------

@pytest.mark.parametrize("reads,state", [
    ([{"isRead": True}], READ),
    ([{"isRead": True}, {"isRead": True}], READ),
    ([{"isRead": False}, {"isRead": False}], UNREAD),
    # Opened by the person between the two reads, or marked unread again.
    ([{"isRead": False}, {"isRead": True}], UNKNOWN),
    ([{"isRead": True}, {"isRead": False}], UNKNOWN),
    ([{"isRead": True}, {}], UNKNOWN),
    ([], UNKNOWN), (None, UNKNOWN), ({"isRead": True}, UNKNOWN),
])
def test_every_read_of_the_list_must_agree(reads, state):
    assert site.row_state(reads) == state
