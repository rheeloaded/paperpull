"""When the page's list call names its account in a way this app cannot
read (#248), the stop says which way, in counts and yes or no, in the
failure file and in Diagnose, and never a name or a value. Every value is
invented."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import bofa_docs as app_mod
import bofa_site as site
import standin_bank as sb
from paperpull_core import pressing
from paperpull_core.failure import _step
from paperpull_core.words import shape_tree

KEY = sb.KEY
GOOD_BODY = {KEY: "K-ALPHA-0001", "docCategoryId": "CAT-STMT", "lang": "en", "year": "2026"}
SECRETS = ("K-ALPHA-0001", "K-BRAVO-0002", "ZZ-INVENTED-9", "K-OTHER-7777", "zqxHandle",
           KEY, "Everyday Checking", "Travel Card", "12345678", "Dana")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    site.forget()
    monkeypatch.setattr(pressing, "click", sb.press)
    yield
    site.forget()


def accounts(*selected, **changes):
    found = copy.deepcopy(sb.ACCOUNTS)
    for a, s in zip(found, selected):
        a["selected"] = s
    for i, change in changes.items():
        found[int(i[1:])].update(change)
    return found


def bank(body=None, listed_accounts=None):
    page = sb.Bank()
    if body is not None:
        page.first_body = body
    if listed_accounts is not None:
        page.listed = sb.answer(sb.STATEMENTS[("K-ALPHA-0001", "2026")], listed_accounts)
    return page


def stopped(page):
    with pytest.raises(site.NotLearned) as e:
        site.learn(page)
    return e.value


# The four ways, and the facts each leaves.
WAYS = {
    "no other field": (dict(body={"docCategoryId": "CAT-STMT", "year": "2026", "lang": "en"}),
                       {"other_list_fields": 0, "list_fields_found": 3}),
    "two other fields": (dict(body=dict(GOOD_BODY, zqxHandle="ZZ-INVENTED-9")),
                         {"other_list_fields": 2, "other_fields_also_in_an_account": 1}),
    "a number": (dict(body=dict(GOOD_BODY, **{KEY: 12345678})),
                 {"other_list_fields": 1, "account_field_is_text": False,
                  "accounts_with_the_same_text": 0}),
    "a list": (dict(body=dict(GOOD_BODY, **{KEY: ["K-ALPHA-0001"]})),
               {"account_field_is_text": False}),
    "nothing": (dict(body=dict(GOOD_BODY, **{KEY: None})), {"account_field_is_text": False}),
    "empty": (dict(body=dict(GOOD_BODY, **{KEY: ""})), {"account_field_is_text": False}),
    "none current": (dict(listed_accounts=accounts(False, False)),
                     {"accounts_in_the_list": 2, "accounts_shown_as_current": 0,
                      "account_field_is_text": True, "accounts_with_the_same_text": 1,
                      "current_account_has_the_same_text": False}),
    "two current": (dict(listed_accounts=accounts(True, True)),
                    {"accounts_shown_as_current": 2, "accounts_with_the_same_text": 1,
                     "current_account_has_the_same_text": False}),
    "current as words": (dict(listed_accounts=accounts("true", False)),
                         {"accounts_shown_as_current": 0}),
    "current lacks the field": (dict(listed_accounts=[
        {k: v for k, v in sb.ACCOUNTS[0].items() if k != KEY}, dict(sb.ACCOUNTS[1])]),
        {"accounts_shown_as_current": 1, "accounts_with_that_field": 1,
         "current_account_has_that_field": False, "accounts_with_the_same_text": 0}),
    "current has another": (dict(listed_accounts=accounts(a0={KEY: "K-OTHER-7777"})),
                            {"accounts_shown_as_current": 1, "current_account_has_that_field": True,
                             "current_account_has_the_same_text": False,
                             "accounts_with_the_same_text": 0}),
}


@pytest.mark.parametrize("way", sorted(WAYS))
def test_each_way_the_account_cannot_be_read_says_which_in_counts(way):
    given, expected = WAYS[way]
    e = stopped(bank(**given))
    assert e.reason == "the list gives its account in a form this cannot read"
    for k, v in expected.items():
        assert e.facts[k] == v, (k, e.facts)
    assert all(isinstance(v, (int, bool)) for v in e.facts.values()), e.facts
    # Kept whole by the word list, keys, values and the reason alike.
    assert shape_tree(e.facts) == e.facts
    assert all(shape_tree(k) == k for k in e.facts)
    assert _step(e.reason) == e.reason and shape_tree(e.reason) == e.reason
    text = json.dumps(e.facts) + str(e)
    for value in SECRETS:
        assert value not in text, value


def test_the_ways_are_told_apart():
    facts = {way: stopped(bank(**given)).facts for way, (given, _) in WAYS.items()}
    assert facts["no other field"] != facts["two other fields"]
    assert facts["a number"] != facts["current has another"]
    assert facts["none current"] != facts["two current"]
    assert facts["current lacks the field"] != facts["current has another"]


@pytest.mark.parametrize("body,answer", [
    (None, None), ("str", {}), ([], {"accountList": "abc"}), (7, {"accountList": {"k": 1}}),
    (GOOD_BODY, None), (GOOD_BODY, {"accountList": None}),
    (GOOD_BODY, {"accountList": ["K-ALPHA-0001", 5, None, dict(sb.ACCOUNTS[0])]}),
    ({"a": 1, "b": 2}, {"accountList": [None, {"a": 1}]}),
])
def test_the_facts_never_raise_on_what_a_page_could_send(body, answer):
    facts = site.account_key_facts(body, answer)
    assert isinstance(facts, dict) and shape_tree(facts) == facts


@pytest.mark.parametrize("body,answer,key", [
    (GOOD_BODY, sb.answer([]), KEY),
    (dict(GOOD_BODY, **{KEY: " K-ALPHA-0001"}), sb.answer([]), ""),
    (GOOD_BODY, sb.answer([], accounts("true")), ""),
    (GOOD_BODY, sb.answer([], accounts(False, True)), ""),
    (dict(GOOD_BODY, zqxHandle="x"), sb.answer([]), ""),
    ({"docCategoryId": "C", "year": "2026", "lang": "en"}, sb.answer([]), ""),
    ("body", sb.answer([]), ""),
])
def test_which_account_name_is_read_is_unchanged(body, answer, key):
    assert site.account_key_of(body, answer) == key


def _config(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement"], "default_start_date": "", "min_pdf_bytes": 2000,
        "max_path_length": 240, "delay_min_seconds": 0, "delay_max_seconds": 0,
        "pilot_count": 5}), encoding="utf-8")
    return cfg


def _attach(monkeypatch, page):
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "browser", lambda self: None)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.tabs, "on_its_site", lambda app, *a, **k: page)


def test_a_run_stops_with_the_facts_in_its_failure_file(tmp_path, monkeypatch, capsys):
    page = bank(**WAYS["two other fields"][0])
    _attach(monkeypatch, page)
    try:
        code = app_mod.main(["--pilot", "--config", str(_config(tmp_path))])
    except SystemExit as e:
        code = ("exit", e.code)
    assert code == ("exit", 0)
    out = capsys.readouterr().out
    assert "did not answer the way this app knows" in " ".join(out.split())
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "read the statements list"
    assert report["reason"] == "the list gives its account in a form this cannot read"
    said = report["extra"]["postmortem"]
    assert said["other_list_fields"] == 2 and said["other_fields_also_in_an_account"] == 1
    text = written.read_text(encoding="utf-8")
    for value in SECRETS:
        assert value not in text and value not in out, value
    assert not page.pdfs
    assert not [a for a in page.asked if a[0] in sb.PRESSES or a[0] == "goto"], page.asked


def test_diagnose_says_the_same_facts(tmp_path, monkeypatch, capsys):
    page = bank(**WAYS["current has another"][0])
    _attach(monkeypatch, page)
    app_mod.main(["--diagnose", "--config", str(_config(tmp_path))])
    capsys.readouterr()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    listed = json.loads(written)["survey"]["list"]
    # The stop's class name is masked by the word list, as at base.
    assert "stopped" in listed
    for k, v in WAYS["current has another"][1].items():
        assert listed[k] == v, k
    for value in SECRETS:
        assert value not in written, value


# -- One account whose sent value differs from its listed value (#248) ---------
# The 0.71.0 run of #248. The list named one account, selected, and the
# body's one other field was text on both sides, but not the same text.

SENT = sb.SENT
NEW_FACTS = ("field_text_same_but_for_ends", "field_text_same_but_for_letter_kind",
             "field_text_either_inside_the_other", "field_text_same_number_of_letters", "rows_with_the_account_field",
             "rows_with_the_current_account_text", "rows_with_the_same_text")
SENT_SECRETS = SECRETS + (SENT, "S-OTHER-9999")


def one(carry=SENT, extra=None):
    return sb.sent_another_way(sb.Bank(), carry, extra)


def assert_kept_whole(facts):
    assert all(isinstance(v, (int, bool)) for v in facts.values()), facts
    # A failure file keeps a key of forty characters at most.
    assert all(len(k) <= 40 for k in facts), facts
    assert shape_tree(facts) == facts
    assert all(shape_tree(k) == k for k in facts)
    text = json.dumps(facts)
    for value in SENT_SECRETS:
        assert value not in text, value


def test_one_account_sent_another_way_is_learned():
    page = one()
    call = site.learn(page)
    assert call.account_key == KEY
    assert [a[KEY] for a in call.accounts] == ["K-ALPHA-0001"]


@pytest.mark.parametrize("carry", [SENT, "K-ALPHA-0001", None])
def test_its_statements_are_listed_under_the_listed_value_asked_with_the_sent(carry):
    page = one(carry)
    rows = site.collect_documents(page)
    assert len(rows) == 3
    assert {r["account_ref"] for r in rows} == {"K-ALPHA-0001"}
    assert page.lists and all(c["body"][KEY] == SENT for c in page.lists)


def test_rows_of_either_form_in_one_answer_are_both_taken():
    mixed = dict(sb.STATEMENTS[("K-ALPHA-0001", "2026")][0], docId="DOC000000000109",
                 date="2026-03-15", **{KEY: "K-ALPHA-0001"})
    page = one(SENT, extra={"2026": [mixed]})
    rows = site.collect_documents(page)
    assert len(rows) == 4 and {r["account_ref"] for r in rows} == {"K-ALPHA-0001"}


@pytest.mark.parametrize("stray", ["S-OTHER-9999", "K-BRAVO-0002", SENT + " ", "s-sent-alpha-01",
                                   " " + SENT, "K-ALPHA-0001 ", "k-alpha-0001"])
def test_a_row_under_any_other_value_still_stops_the_list(stray):
    bad = dict(sb.STATEMENTS[("K-ALPHA-0001", "2026")][0], docId="DOC000000000108",
               **{KEY: stray})
    page = one(SENT, extra={"2026": [bad]})
    with pytest.raises(site.ListCut) as e:
        site.collect_documents(page)
    assert "could not be read" in str(e.value)


def test_the_facts_of_the_accepted_way_are_counts():
    page = one()
    call = site.learn(page)
    # Under one name, so a failure file's twenty entries keep the rest (#248).
    assert not [k for k in call.facts if k in NEW_FACTS]
    facts = call.facts["account_field"]
    assert facts["read_with_another_text"] is True
    for k in NEW_FACTS:
        assert k in facts, k
    assert facts["rows_with_the_account_field"] == 3
    assert facts["rows_with_the_current_account_text"] == 0
    assert facts["rows_with_the_same_text"] == 3
    assert facts["field_text_same_but_for_ends"] is False
    assert facts["field_text_same_but_for_letter_kind"] is False
    assert facts["field_text_either_inside_the_other"] is False
    assert facts["field_text_same_number_of_letters"] is (len(SENT) == len("K-ALPHA-0001"))
    assert_kept_whole(facts)
    assert shape_tree(call.facts) == call.facts
    for value in SENT_SECRETS:
        assert value not in json.dumps(call.facts), value


def test_diagnose_says_the_accepted_ways_facts(tmp_path, monkeypatch, capsys):
    page = one()
    _attach(monkeypatch, page)
    app_mod.main(["--diagnose", "--config", str(_config(tmp_path))])
    capsys.readouterr()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    listed = json.loads(written)["survey"]["list"]
    assert "stopped" not in listed and listed["accounts"] == 1
    said = listed["account_field"]
    assert said["read_with_another_text"] is True and said["rows_with_the_same_text"] == 3
    for value in SENT_SECRETS:
        assert value not in written, value


@pytest.mark.parametrize("sent,strip,case,inside,length", [
    ("k-alpha-0001", False, True, False, True),
    ("K-ALPHA-0001 ", True, False, True, False),
    ("XK-ALPHA-0001X", False, False, True, False),
    ("K-ALPHA-0009", False, False, False, True),
])
def test_how_near_the_sent_value_is_said_in_yes_or_no(sent, strip, case, inside, length):
    page = one()
    page.first_body = dict(page.first_body, **{KEY: sent})
    facts = site.learn(page).facts["account_field"]
    assert facts["field_text_same_but_for_ends"] is strip
    assert facts["field_text_same_but_for_letter_kind"] is case
    assert facts["field_text_either_inside_the_other"] is inside
    assert facts["field_text_same_number_of_letters"] is length


@pytest.mark.parametrize("selected", [False, None, "true", 1, "missing"])
def test_one_account_not_shown_as_current_still_stops(selected):
    page = one()
    a = dict(page.listed["accountList"][0])
    if selected == "missing":
        a.pop("selected")
    else:
        a["selected"] = selected
    page.listed["accountList"] = [a]
    e = stopped(page)
    assert e.reason == "the list gives its account in a form this cannot read"
    assert e.facts["accounts_shown_as_current"] == 0
    assert not page.lists
    assert_kept_whole(e.facts)


@pytest.mark.parametrize("value", [12345678, ["x"], None, "", "   ", "\t"])
def test_one_account_and_a_body_value_that_is_not_text_still_stops(value):
    page = one()
    page.first_body = dict(page.first_body, **{KEY: value})
    stopped(page)
    assert not page.lists


@pytest.mark.parametrize("value", ["missing", None, 7, "", "  "])
def test_one_account_whose_field_is_not_text_still_stops(value):
    page = one()
    a = dict(page.listed["accountList"][0])
    if value == "missing":
        a.pop(KEY)
    else:
        a[KEY] = value
    page.listed["accountList"] = [a]
    with pytest.raises(site.NotLearned):
        site.learn(page)
    assert not page.lists


def test_two_accounts_and_a_body_value_of_neither_still_stop():
    page = one()
    page.listed["accountList"] = accounts(True, False)
    e = stopped(page)
    assert e.facts["accounts_in_the_list"] == 2
    for k in NEW_FACTS:
        assert k in e.facts, k
    assert e.facts["rows_with_the_same_text"] == 3
    assert_kept_whole(e.facts)


def test_two_accounts_and_the_body_naming_the_one_not_current_still_stop():
    page = bank(body=dict(GOOD_BODY, **{KEY: "K-BRAVO-0002"}))
    stopped(page)
    assert not page.lists


def test_one_account_and_a_second_body_field_still_stops():
    page = one()
    page.first_body = dict(page.first_body, zqxHandle="ZZ-INVENTED-9")
    e = stopped(page)
    assert e.facts["other_list_fields"] == 2


def test_a_run_on_two_accounts_and_a_mismatch_writes_the_new_counts(tmp_path, monkeypatch, capsys):
    page = one()
    page.listed["accountList"] = accounts(True, False)
    _attach(monkeypatch, page)
    try:
        app_mod.main(["--pilot", "--config", str(_config(tmp_path))])
    except SystemExit:
        pass
    out = capsys.readouterr().out
    (written,) = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["reason"] == "the list gives its account in a form this cannot read"
    said = report["extra"]["postmortem"]
    assert said["rows_with_the_same_text"] == 3 and said["field_text_same_number_of_letters"] is False
    text = written.read_text(encoding="utf-8")
    for value in SENT_SECRETS:
        assert value not in text and value not in out, value


@pytest.mark.parametrize("body,answer", [
    (dict(GOOD_BODY, **{KEY: SENT}), {"accountList": ["K-ALPHA-0001"]}),
    (dict(GOOD_BODY, **{KEY: "x" * 10240}), sb.answer([], [dict(sb.ACCOUNTS[0])])),
    (dict(GOOD_BODY, **{KEY: SENT}), {"accountList": [dict(sb.ACCOUNTS[0])], "documentList": "abc"}),
    (dict(GOOD_BODY, **{KEY: SENT}), {"accountList": [dict(sb.ACCOUNTS[0])],
                                      "documentList": [None, 5, {KEY: 7}]}),
])
def test_the_new_facts_never_raise_either(body, answer):
    facts = site.account_key_facts(body, answer)
    assert isinstance(facts, dict) and shape_tree(facts) == facts


# -- Every account selected and none sent (#276) ------------------------------

ALL_SENT = "ALL-STANDIN"


def combined(body_changes=None, **account_changes):
    body = dict(GOOD_BODY, **{KEY: ALL_SENT})
    body.update(body_changes or {})
    return bank(body=body, listed_accounts=accounts(True, True, **account_changes))


def test_every_account_selected_and_none_sent_is_read_one_by_one():
    call = site.learn(combined())
    assert call.account_key == KEY and call.verify_account_scope is True
    assert not call.sent


def test_one_account_selected_is_never_read_the_combined_way():
    call = site.learn(bank())
    assert call.verify_account_scope is False


@pytest.mark.parametrize("why", ["a second body field", "one value for two accounts",
                                 "the sent value is an account's", "one not selected",
                                 "an account without the field", "the sent value is not text",
                                 "the sent value is blank"])
def test_the_combined_way_is_refused_when_the_field_is_not_sure(why):
    if why == "a second body field":
        page = combined({"zqxHandle": "ZZ-INVENTED-9"})
    elif why == "one value for two accounts":
        page = combined(a1={KEY: "K-ALPHA-0001"})
    elif why == "the sent value is an account's":
        page = combined({KEY: "K-BRAVO-0002"})
    elif why == "one not selected":
        page = combined(a1={"selected": False})
    elif why == "an account without the field":
        page = combined()
        page.listed["accountList"][1].pop(KEY)
    elif why == "the sent value is not text":
        page = combined({KEY: None})
    else:
        page = combined({KEY: "   "})
    with pytest.raises(site.NotLearned):
        site.learn(page)
    assert not page.lists
