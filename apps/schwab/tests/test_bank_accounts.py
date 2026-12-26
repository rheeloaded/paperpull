"""Bank document gateway fixtures, with invented account ids and document ids."""
import csv
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import schwab_docs as docs
import schwab_site as site


PAGE = SimpleNamespace(url="https://client.schwab.com/retail/accounts/statements/#/")
CHECKING = "1111222233"
SAVINGS = "4444555566"
BROKERAGE = "77778888"


def move_minimal(cfg, out):
    """Move only the history to a fresh install, without discovery or PDFs."""
    app = Path(docs.__file__).parent
    migrate = [sys.executable, app.parents[1] / "tools" / "migrate.py"]
    shutil.copy(app / "storage.py", out)
    archive = out.parent / "history.ppz"
    subprocess.run([*migrate, "--root", out.parent, "--export", archive, "--minimal"], check=True)
    new = out.parent / "new" / out.name
    new.mkdir(parents=True)
    shutil.copy(app / "storage.py", new)
    (new / "progress.json").write_text("{}", encoding="utf-8")
    subprocess.run([*migrate, "--root", new.parent, "--import", archive, "--yes"], check=True)
    config = json.loads(cfg.read_text(encoding="utf-8"))
    config["output_dir"] = str(new)
    cfg.write_text(json.dumps(config), encoding="utf-8")
    return new


def bank_account(account_id, nickname):
    return {
        "id": account_id, "nickName": nickname, "accountName": "",
        "affiliateAccountType": 10, "bankingAccountType": 5,
        "accountType": 0, "accountStatus": 0, "isIncludeInList": True,
    }


def accounts_answer(brokerage=True, savings=True):
    selector = {
        "bankingAccountList": {
            "checkingAccounts": [bank_account(CHECKING, "Checking")],
            "savingAccounts": [bank_account(SAVINGS, "")] if savings else [],
            "oclAccounts": [], "palAccounts": [], "salAccounts": [],
        },
    }
    if brokerage:
        selector["brokerageAccountList"] = {
            "brokerageAccounts": [{"id": BROKERAGE, "nickName": "Trading",
                                    "accountType": "B"}],
            "viewOnlyAccounts": [],
        }
    return {"status": 200, "body": {"accountSelectorData": selector}}


def statement(account_id, banking=True):
    return {
        "documentId": "DOC-" + account_id,
        "documentName": "Bank Statement" if banking else "Brokerage Statement",
        "type": "Statements",
        # A banking list must supply the viewer's BankStatements type to the
        # downloader even when its own row does not name that type.
        "onDemandDocumentType": "Statements",
        "date": "09/30/2026",
        # Schwab formats the display with a hyphen, while the selector and
        # schwab-client-ids header use the unformatted digits.
        "accountDisplayName": account_id[:4] + "-" + account_id[4:],
        "downloadOptions": ["PDF"],
        "insertFormNumbers": [],
    }


def tax_form(account_id):
    return {
        "documentId": "TAX-" + account_id,
        "documentName": "Tax Forms",
        "type": "Tax Forms",
        "onDemandDocumentType": "BankTaxForms",
        "date": "01/15/2025",
        "taxYear": 2024,
        "accountDisplayName": account_id[:4] + "-" + account_id[4:],
        "downloadOptions": ["PDF"],
        "insertFormNumbers": [],
    }


class Gateway:
    def __init__(self, monkeypatch, accounts=None):
        self.accounts = accounts if accounts is not None else accounts_answer()
        self.calls = []
        monkeypatch.setattr(site, "_gateway_call", self.call)

    def call(self, _page, url, headers, post_body=None):
        self.calls.append((url, headers, post_body))
        if url == site.API["accounts"]:
            return self.accounts
        account_id = headers["schwab-client-ids"]
        banking = url.startswith(site.API["banking_documents"] + "?")
        assert banking == (account_id in (CHECKING, SAVINGS))
        documents = [statement(account_id, banking)]
        if account_id == CHECKING:
            documents.append(tax_form(account_id))
        return {"status": 200, "body": {"documents": documents}}


def test_bank_only_sign_in_and_numeric_account_type(monkeypatch):
    gateway = Gateway(monkeypatch, accounts_answer(brokerage=False))
    accounts = site.list_accounts(PAGE)
    assert [(a["account_id"], a["banking"], a["label"], a["account_type"]) for a in accounts] == [
        (CHECKING, True, "Checking (...2233)", 0),
        (SAVINGS, True, "Savings (...5566)", 0),
    ]
    assert len(site.list_documents(PAGE, accounts)) == 3
    assert len(gateway.calls) == 3
    assert all(url.startswith(site.GATEWAY + "/banking/documents?")
               for url, _, _ in gateway.calls[1:])


def test_mixed_accounts_use_separate_document_routes(monkeypatch):
    gateway = Gateway(monkeypatch)
    documents = site.collect_documents(PAGE)
    assert [(d["account_id"], d["on_demand_type"], d["category"]) for d in documents] == [
        (BROKERAGE, "Statements", "Statement"),
        (CHECKING, "BankStatements", "Statement"),
        (CHECKING, "BankTaxForms", "Tax Document"),
        (SAVINGS, "BankStatements", "Statement"),
    ]
    assert documents[1]["account"] == "Checking (...2233)"
    assert documents[2]["period"] == "2024"
    assert len(gateway.calls) == 4
    url, headers, body = gateway.calls[1]
    assert url.startswith(site.GATEWAY + "/brokerage/documents?")
    assert "documentTypes=TAXFORMS" in url
    assert headers == {"schwab-client-ids": BROKERAGE}
    assert body is None
    for (url, headers, body), account_id in zip(gateway.calls[2:], (CHECKING, SAVINGS)):
        assert url.startswith(site.GATEWAY + "/banking/documents?")
        assert "documentTypes=STATEMENTS&documentTypes=TAXFORMS&timeFrame=Last10Years" in url
        assert "isNonAllianceAccountAvailable" not in url
        assert headers == {"schwab-client-ids": account_id}
        assert body is None


@pytest.mark.parametrize("section", [None, {}, {"brokerageAccounts": [], "viewOnlyAccounts": []}])
def test_empty_brokerage_section_allows_bank_accounts(monkeypatch, section):
    answer = accounts_answer()
    answer["body"]["accountSelectorData"]["brokerageAccountList"] = section
    Gateway(monkeypatch, answer)
    assert [a["account_id"] for a in site.list_accounts(PAGE)] == [CHECKING, SAVINGS]


def test_unrecognized_brokerage_list_stops_even_with_bank_accounts(monkeypatch):
    answer = accounts_answer()
    answer["body"]["accountSelectorData"]["brokerageAccountList"] = {
        "otherAccounts": [{"id": BROKERAGE}],
    }
    Gateway(monkeypatch, answer)
    with pytest.raises(site.ListStopped):
        site.list_accounts(PAGE)


@pytest.mark.parametrize("items", [{"id": CHECKING}, False, "", 0])
def test_a_malformed_bank_list_stops_even_with_brokerage_accounts(monkeypatch, items):
    answer = accounts_answer()
    answer["body"]["accountSelectorData"]["bankingAccountList"]["checkingAccounts"] = items
    Gateway(monkeypatch, answer)
    with pytest.raises(site.ListStopped):
        site.list_accounts(PAGE)


def test_an_account_id_in_both_banking_and_brokerage_is_not_guessed(monkeypatch):
    answer = accounts_answer()
    answer["body"]["accountSelectorData"]["bankingAccountList"]["checkingAccounts"][0]["id"] = BROKERAGE
    Gateway(monkeypatch, answer)
    with pytest.raises(site.ListStopped):
        site.list_accounts(PAGE)


@pytest.mark.parametrize("body", [
    {},
    {"documents": [statement(SAVINGS)]},
    {"documents": [dict(statement(CHECKING), accountDisplayName=1234)]},
    {"documents": [dict(statement(CHECKING), type="Letters")]},
    {"documents": [dict(statement(CHECKING), documentId="")]},
    {"documents": [dict(statement(CHECKING), documentName=None)]},
    {"documents": [dict(statement(CHECKING), date="not a date")]},
    {"documents": ["not a document"]},
])
def test_bank_list_refuses_an_unreadable_or_wrong_account_answer(monkeypatch, body):
    monkeypatch.setattr(site, "_gateway_call", lambda *_: {"status": 200, "body": body})
    with pytest.raises(site.ListStopped):
        site.list_documents(PAGE, [{"account_id": CHECKING, "charitable": False, "banking": True}])


def test_empty_banking_document_list_is_valid(monkeypatch):
    monkeypatch.setattr(site, "_gateway_call", lambda *_: {"status": 200, "body": {"documents": []}})
    assert site.list_documents(PAGE, [{"account_id": CHECKING, "charitable": False, "banking": True}]) == []


@pytest.mark.parametrize("banking, doc_type, download_type", [
    (True, "Statements", "BankStatements"),
    (True, "Tax Forms", "BankTaxForms"),
    (False, "Statements", "Statements"),
])
def test_download_body_matches_the_viewer(monkeypatch, banking, doc_type, download_type):
    account_id = CHECKING if banking else BROKERAGE
    Gateway(monkeypatch)
    rows = site.list_documents(PAGE, [
        {"account_id": account_id, "charitable": False, "banking": banking},
    ])
    row, = [d for d in rows if d["type"] == doc_type]
    sent = []
    monkeypatch.setattr(site, "_get_token", lambda *_: "test-token")
    monkeypatch.setattr(site.intake, "evaluate", lambda _p, _js, args: sent.append(args) or {"status": 200})
    assert site.fetch_pdf(PAGE, row) == (200, b"")
    expected = {"documentId": row["documentId"], "documentName": row["documentName"],
                "documentType": download_type}
    if not banking:
        expected["downloadFileType"] = "PDF"
    assert sent[0]["body"] == expected
    assert sent[0]["url"] == site.API["download"]


@pytest.mark.parametrize("status", [401, 500])
def test_a_failed_bank_request_leaves_discovery_incomplete(schwab_app, monkeypatch, status):
    cfg, out = schwab_app
    gateway = Gateway(monkeypatch)

    def answer(page, url, headers, post_body=None):
        if url.startswith(site.API["banking_documents"] + "?"):
            return {"status": status, "body": None}
        return gateway.call(page, url, headers, post_body)

    monkeypatch.setattr(site, "_gateway_call", answer)
    with pytest.raises(SystemExit) as stopped:
        docs.main(["--config", str(cfg), "--discover"])
    assert stopped.value.code == 1
    assert any(url.startswith(site.API["brokerage_documents"] + "?") for url, _, _ in gateway.calls)
    assert not json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    assert json.loads((out / "last-listing.json").read_text(encoding="utf-8"))["complete"] is False


@pytest.mark.parametrize("names", [
    ("", ""), ("Joint Checking", "Joint / Checking"), ("A" * 41, "A" * 42),
], ids=["unnamed", "slash", "cut to forty"])
def test_checking_accounts_with_the_same_last_four_keep_separate_history(
        schwab_app, blank_pdf, monkeypatch, names):
    cfg, out = schwab_app
    answer = accounts_answer(brokerage=False, savings=False)
    checking = answer["body"]["accountSelectorData"]["bankingAccountList"]["checkingAccounts"]
    checking[0]["nickName"] = names[0]
    second = "9999222233"
    checking.append(bank_account(second, names[1]))
    listed = {CHECKING}

    def gateway(_page, url, headers):
        if url == site.API["accounts"]:
            return answer
        account_id = headers["schwab-client-ids"]
        rows = [statement(account_id)] if account_id in listed else []
        return {"status": 200, "body": {"documents": rows}}

    taken = []
    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", lambda _p, row: (
        taken.append(row["documentId"]) or (200, blank_pdf)))

    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    assert taken == ["DOC-" + CHECKING]
    listed.clear()
    listed.add(second)
    docs.main(args)
    assert taken == ["DOC-" + CHECKING, "DOC-" + second]
    history = out / "progress.json"
    saved = json.loads(history.read_text(encoding="utf-8"))
    assert len(saved) == len({row["account"] for row in saved.values()}) == 2
    assert all(row["downloaded_ok"] for row in saved.values())
    found = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    assert {row["account_id"]: row["document_id"] for row in found.values()} == {
        CHECKING: "DOC-" + CHECKING, second: "DOC-" + second,
    }

    taken.clear()
    first = checking.pop(0)
    docs.main(args)
    checking.append(first)
    listed.add(CHECKING)
    docs.main(args)
    assert taken == []
    assert json.loads(history.read_text(encoding="utf-8")) == saved
    assert len(list(out.rglob("*.pdf"))) == 2


def test_a_minimal_move_keeps_a_bank_label_with_its_account(
        schwab_app, blank_pdf, monkeypatch):
    cfg, out = schwab_app
    answer = accounts_answer(brokerage=False, savings=False)
    checking, = answer["body"]["accountSelectorData"]["bankingAccountList"]["checkingAccounts"]
    taken = []

    def gateway(_page, url, headers):
        if url == site.API["accounts"]:
            return answer
        return {"status": 200, "body": {"documents": [statement(headers["schwab-client-ids"])]}}

    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", lambda _p, row: (
        taken.append(row["documentId"]) or (200, blank_pdf)))
    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    out = move_minimal(cfg, out)
    moved = (out / "progress.json").read_text(encoding="utf-8")
    assert CHECKING not in moved
    checking["id"] = "9999222233"
    docs.main(args)
    docs.main(args)
    assert taken == ["DOC-" + CHECKING, "DOC-" + checking["id"]]


@pytest.mark.parametrize("years", [(2024, 2023), (2024, 2022)],
                         ids=["reordered years", "missing year"])
def test_refreshed_bank_tax_forms_follow_their_tax_year(
        schwab_app, blank_pdf, monkeypatch, caplog, years):
    cfg, out = schwab_app
    original = [dict(tax_form(CHECKING), documentId="OLD-" + str(year), taxYear=year)
                for year in (2023, 2024)]
    refreshed = [dict(tax_form(CHECKING), documentId="NEW-" + str(year), taxYear=str(year))
                 for year in years]

    def gateway(_page, url, _headers):
        if url == site.API["accounts"]:
            return accounts_answer(brokerage=False, savings=False)
        rows = refreshed if "fromDate=01/15/2025" in url else original
        return {"status": 200, "body": {"documents": rows}}

    def fetch(_page, row):
        return (200, blank_pdf) if row["documentId"].startswith("NEW-") else (404, b"")

    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", fetch)
    with caplog.at_level("INFO", logger=site.log.name):
        docs.main(["--config", str(cfg), "--all", "--yes"])

    saved = json.loads((out / "progress.json").read_text(encoding="utf-8"))
    assert {row["period"]: row["document_id"] for row in saved.values() if row["downloaded_ok"]} == {
        str(year): "NEW-" + str(year) for year in (2023, 2024) if year in years
    }
    if 2023 not in years:
        missing, = [row for row in saved.values() if row["period"] == "2023"]
        assert missing["state"] == "Needs Manual Review"
        assert "download answered 404 (0 bytes)" in caplog.text
        assert "Tax Forms" not in caplog.text


@pytest.fixture
def bank_forms(blank_pdf, monkeypatch):
    listed = [dict(tax_form(CHECKING), documentId="OLD-2023", taxYear=2023)]
    taken = []

    def gateway(_page, url, _headers):
        if url == site.API["accounts"]:
            return accounts_answer(brokerage=False, savings=False)
        return {"status": 200, "body": {"documents": listed}}

    def fetch(_page, row):
        taken.append(row["documentId"])
        return 200, blank_pdf

    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", fetch)
    return listed, taken


@pytest.mark.parametrize("move", [False, True], ids=["local", "minimal move"])
def test_rediscovery_keeps_the_saved_tax_year_when_a_new_year_is_listed_first(
        schwab_app, bank_forms, move):
    cfg, out = schwab_app
    listed, taken = bank_forms
    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    history = out / "progress.json"
    old_key, = json.loads(history.read_text(encoding="utf-8"))
    if move:
        out = move_minimal(cfg, out)
        history = out / "progress.json"
        assert "OLD-2023" not in history.read_text(encoding="utf-8")

    listed[:] = [dict(tax_form(CHECKING), documentId=f"NEW-{year}", taxYear=year)
                 for year in (2024, 2023)]
    docs.main(args)
    assert taken == ["OLD-2023", "NEW-2024"]
    found = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    assert found[old_key]["document_id"] == "NEW-2023"
    assert {row["period"]: row["document_id"] for row in found.values()} == {
        "2023": "NEW-2023", "2024": "NEW-2024",
    }
    assert len(list(out.rglob("*.pdf"))) == (1 if move else 2)

    listed[:] = [dict(tax_form(CHECKING), documentId="NEW-2022", taxYear=2022)]
    docs.main(args)
    assert taken == ["OLD-2023", "NEW-2024", "NEW-2022"]
    saved = json.loads(history.read_text(encoding="utf-8"))
    assert {row["period"] for row in saved.values()} == {"2022", "2023", "2024"}


@pytest.mark.parametrize("first, second", [(None, 2023), (2023, None)])
def test_a_tax_form_keeps_its_key_and_year_when_one_list_omits_the_year(
        schwab_app, bank_forms, first, second):
    cfg, out = schwab_app
    listed, taken = bank_forms
    form, = listed
    form["taxYear"] = first
    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    key, = json.loads((out / "progress.json").read_text(encoding="utf-8"))
    form["taxYear"] = second
    docs.main(args)
    assert taken == [form["documentId"]]
    for name in ("discovery.json", "progress.json"):
        records = json.loads((out / name).read_text(encoding="utf-8"))
        assert list(records) == [key]
        assert records[key]["period"] == "2023"
    # A change of ids can no longer put another year in its place.
    form.update(taxYear=2023, documentId="NEW-2023")
    listed.insert(0, dict(form, taxYear=2024, documentId="OLD-2023"))
    docs.main(args)
    assert taken == ["OLD-2023", "OLD-2023"]
    saved = json.loads((out / "progress.json").read_text(encoding="utf-8"))
    assert {r["period"] for r in saved.values()} == {"2023", "2024"}


def test_a_move_without_the_tax_year_leaves_two_possible_years_for_review(
        schwab_app, bank_forms):
    cfg, out = schwab_app
    forms, taken = bank_forms
    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    # An older minimal export carried neither the year nor the id.
    history = out / "progress.json"
    key, = json.loads(history.read_text(encoding="utf-8"))
    history.write_text(json.dumps({key: {"downloaded_ok": True}}), encoding="utf-8")
    (out / "discovery.json").unlink()
    forms[:] = [dict(tax_form(CHECKING), documentId=f"NEW-{year}", taxYear=year)
                for year in (2024, 2023)]
    docs.main(args)
    docs.main(args)
    docs.main(["--config", str(cfg), "--resume"])
    assert taken == ["OLD-2023"]
    saved = json.loads(history.read_text(encoding="utf-8"))
    assert saved[key]["downloaded_ok"]
    assert any(row.get("state") == "Needs Manual Review" for row in saved.values())


def test_one_year_keeping_its_id_says_nothing_about_another_year(
        schwab_app, bank_forms):
    cfg, out = schwab_app
    forms, taken = bank_forms
    forms.append(dict(tax_form(CHECKING), documentId="OLD-2022", taxYear=2022))
    args = ["--config", str(cfg), "--all", "--yes"]
    docs.main(args)
    forms[0]["documentId"] = "NEW-2023"
    forms.append(dict(tax_form(CHECKING), documentId="NEW", taxYear=None))
    docs.main(args)
    assert taken == ["OLD-2023", "OLD-2022"]
    saved = json.loads((out / "progress.json").read_text(encoding="utf-8"))
    assert any(row["state"] == "Needs Manual Review" for row in saved.values())


def test_bank_account_name_is_kept_out_of_the_index(schwab_app, blank_pdf, monkeypatch):
    cfg, out = schwab_app
    answer = accounts_answer(brokerage=False, savings=False)
    checking, = answer["body"]["accountSelectorData"]["bankingAccountList"]["checkingAccounts"]
    checking.update(nickName="", accountName="Example Customer " + CHECKING)
    Gateway(monkeypatch, answer)
    monkeypatch.setattr(site, "fetch_pdf", lambda *_: (200, blank_pdf))
    docs.main(["--config", str(cfg), "--all", "--yes"])

    index = out / "Charles Schwab Document Index.csv"
    with index.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 2
    assert all(row["Account"] == "Checking (...2233)" for row in rows)
    assert all(row["Document Summary"].endswith(" - Checking (...2233)") for row in rows)
    assert "Example Customer" not in index.read_text(encoding="utf-8")
    assert CHECKING not in index.read_text(encoding="utf-8")


@pytest.mark.parametrize("accounts", [True, False], ids=["accounts", "documents"])
def test_non_json_gateway_errors_log_only_status_and_size(monkeypatch, caplog, accounts):
    private_text = "Example Customer " + CHECKING + " $12.34"
    monkeypatch.setattr(site, "_gateway_call", lambda *_: {
        "status": 500, "body": None, "text": private_text, "size": len(private_text),
    })
    with caplog.at_level("INFO", logger=site.log.name), pytest.raises(site.ListStopped):
        if accounts:
            site.list_accounts(PAGE)
        else:
            site.list_documents(PAGE, [{"account_id": CHECKING, "charitable": False, "banking": True}])

    assert private_text not in caplog.text
    assert f"answered 500 ({len(private_text)} characters)" in caplog.text


@pytest.mark.parametrize("type_flag", [True, False], ids=["type flag", "configured types"])
def test_a_letter_run_does_not_ask_the_bank_for_documents(
        schwab_app, blank_pdf, monkeypatch, type_flag):
    cfg, out = schwab_app
    bank_calls = []
    args = ["--config", str(cfg), "--all", "--yes"]
    if type_flag:
        args += ["--type", "Letter"]
    else:
        config = json.loads(cfg.read_text(encoding="utf-8"))
        config["document_types"] = ["Letter"]
        cfg.write_text(json.dumps(config), encoding="utf-8")

    def gateway(_page, url, _headers):
        if url == site.API["accounts"]:
            return accounts_answer()
        if url.startswith(site.API["banking_documents"] + "?"):
            bank_calls.append(url)
            return {"status": 500, "body": None}
        letter = dict(statement(BROKERAGE, banking=False), type="Letters",
                      documentName="Account Letter", onDemandDocumentType="Letters")
        return {"status": 200, "body": {"documents": [letter]}}

    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", lambda *_: (200, blank_pdf))
    docs.main(args)

    assert bank_calls == []
    saved, = json.loads((out / "progress.json").read_text(encoding="utf-8")).values()
    assert saved["category"] == "Letter" and saved["downloaded_ok"]
    note = out / "last-listing.json"
    if type_flag:
        assert json.loads(note.read_text(encoding="utf-8"))["complete"] is False
    else:
        assert json.loads(note.read_text(encoding="utf-8"))["complete"] is True


def test_a_letter_run_leaves_a_stopped_full_listing_incomplete(
        schwab_app, blank_pdf, monkeypatch):
    cfg, out = schwab_app

    def gateway(_page, url, _headers):
        if url == site.API["accounts"]:
            return accounts_answer()
        if url.startswith(site.API["banking_documents"] + "?"):
            return {"status": 500, "body": None}
        letter = dict(statement(BROKERAGE, banking=False), type="Letters",
                      documentName="Account Letter", onDemandDocumentType="Letters")
        return {"status": 200, "body": {"documents": [letter]}}

    monkeypatch.setattr(site, "_gateway_call", gateway)
    monkeypatch.setattr(site, "fetch_pdf", lambda *_: (200, blank_pdf))
    args = ["--config", str(cfg)]
    with pytest.raises(SystemExit) as stopped:
        docs.main(args + ["--discover"])
    assert stopped.value.code == 1
    docs.main(args + ["--all", "--yes", "--type", "Letter"])
    assert json.loads((out / "last-listing.json").read_text(encoding="utf-8"))["complete"] is False
    with pytest.raises(docs.listing.ListNotRead):
        docs.main(args + ["--resume"])


def test_an_account_run_only_requests_documents_for_the_selected_account(
        schwab_app, monkeypatch):
    cfg, out = schwab_app
    gateway = Gateway(monkeypatch)
    calls = []

    def answer(page, url, headers, post_body=None):
        if url != site.API["accounts"]:
            calls.append((url.split("?")[0], headers["schwab-client-ids"]))
        if url.startswith(site.API["banking_documents"] + "?"):
            return {"status": 500, "body": None}
        return gateway.call(page, url, headers, post_body)

    monkeypatch.setattr(site, "_gateway_call", answer)
    docs.main(["--config", str(cfg), "--discover", "--account", "8888"])
    assert calls == [(site.API["brokerage_documents"], BROKERAGE)]
    found, = json.loads((out / "discovery.json").read_text(encoding="utf-8")).values()
    assert found["account_id"] == BROKERAGE
    assert json.loads((out / "last-listing.json").read_text(encoding="utf-8"))["complete"] is False


@pytest.mark.parametrize("scope", [["--account", "8888"], ["--type", "Letter"]])
def test_a_first_filtered_listing_only_finishes_resume_for_its_scope(
        schwab_app, blank_pdf, monkeypatch, scope, capsys):
    cfg, out = schwab_app
    gateway = Gateway(monkeypatch)
    letter = dict(statement(BROKERAGE, banking=False), type="Letters",
                  documentName="Account Letter", onDemandDocumentType="Letters")

    def answer(page, url, headers):
        if url.startswith(site.API["brokerage_documents"] + "?"):
            return {"status": 200, "body": {"documents": [letter]}}
        return gateway.call(page, url, headers)

    monkeypatch.setattr(site, "_gateway_call", answer)
    monkeypatch.setattr(site, "fetch_pdf", lambda *_: (200, blank_pdf))
    args = ["--config", str(cfg)]
    docs.main(args + ["--all", "--yes"] + scope)
    docs.main(args + ["--resume"] + scope)
    capsys.readouterr()
    for other in ([], ["--account", "2233"]):
        with pytest.raises(docs.listing.ListNotRead):
            docs.main(args + ["--resume"] + other)
        assert "everything in scope is complete" not in capsys.readouterr().out
    docs.main(args + ["--all", "--yes"])
    docs.main(args + ["--discover"] + scope)
    docs.main(args + ["--resume"])
    assert "everything in scope is complete" in capsys.readouterr().out


def test_the_gateway_fetch_has_a_deadline_for_reading_the_body(monkeypatch):
    from playwright.sync_api import Error as PlaywrightError

    snippets = []

    def evaluate(js, _args):
        snippets.append(js)
        raise PlaywrightError("TimeoutError reading the response body")

    page = SimpleNamespace(evaluate=evaluate, wait_for_timeout=lambda _ms: None)
    monkeypatch.setattr(site, "_get_token", lambda *_: "test-token")
    with pytest.raises(site.ListStopped, match="^the gateway answer could not be read$"):
        site.list_documents(page, [{"account_id": CHECKING, "charitable": False, "banking": True}])

    js, retry = snippets
    assert retry == js
    # A timeout on fetch's signal also stops a body that stalls after headers.
    deadline = re.search(r"signal:\s*AbortSignal\.timeout\((\d+)\)", js)
    assert deadline and 0 < int(deadline[1]) <= 30_000
    assert "await fetch(url, opts)" in js and "await r.text()" in js


def test_a_forced_token_refresh_uses_the_list_request_deadline(monkeypatch):
    from playwright.sync_api import Error as PlaywrightError

    snippets = []

    def evaluate(js, args):
        snippets.append(js)
        if args == site.API["token"]:
            raise PlaywrightError("TimeoutError reading the response body")
        return {"status": 401, "body": None}

    page = SimpleNamespace(evaluate=evaluate)
    monkeypatch.setitem(site._token_cache, id(page), ("test-token", site._time.time()))
    with pytest.raises(site.ListStopped, match="^the gateway answer could not be read$"):
        site.list_documents(page, [{"account_id": CHECKING, "charitable": False, "banking": True}])

    request, refresh = snippets
    deadline = re.search(r"signal:\s*AbortSignal\.timeout\((\d+)\)", request)
    refreshed = re.search(r"const signal = AbortSignal\.timeout\((\d+)\)", refresh)
    assert deadline and refreshed and deadline[1] == refreshed[1]
    assert re.search(r"await fetch\(p, \{[^}]*, signal,", refresh)
    assert refresh.index("await r.json()") < refresh.index("signal.throwIfAborted()")


def test_resume_uses_the_banking_list_and_keeps_brokerage_history(schwab_app, blank_pdf, monkeypatch):
    cfg, out = schwab_app
    previous_accounts = accounts_answer(savings=False)
    previous_accounts["body"]["accountSelectorData"].pop("bankingAccountList")
    gateway = Gateway(monkeypatch, previous_accounts)
    taken = []

    def fetch(_page, row):
        taken.append((row["documentId"], row["onDemandDocumentType"]))
        return 200, blank_pdf

    monkeypatch.setattr(site, "fetch_pdf", fetch)
    # First save the brokerage document as a previous version would.
    docs.main(["--config", str(cfg), "--all", "--yes"])
    assert taken == [("DOC-" + BROKERAGE, "Statements")]
    history = out / "progress.json"
    previous = json.loads(history.read_text(encoding="utf-8"))
    assert len(previous) == 1
    assert "banking" not in next(iter(previous.values()))
    discovery = out / "discovery.json"
    previous_discovery = json.loads(discovery.read_text(encoding="utf-8"))
    assert len(previous_discovery) == 1
    assert "banking" not in next(iter(previous_discovery.values()))
    # Then discover both accounts and resume from disk, saving only the new
    # bank documents. Their stored on-demand types tell Resume which list to ask.
    taken.clear()
    gateway.calls.clear()
    gateway.accounts = accounts_answer(savings=False)
    docs.main(["--config", str(cfg), "--discover"])
    assert not taken
    docs.main(["--config", str(cfg), "--resume"])
    assert taken == [("DOC-" + CHECKING, "BankStatements"), ("TAX-" + CHECKING, "BankTaxForms")]
    bank_calls = [url for url, _, _ in gateway.calls if url.startswith(site.API["banking_documents"] + "?")]
    assert len(bank_calls) == 3
    assert "fromDate=09/30/2026&toDate=09/30/2026" in bank_calls[1]
    assert "fromDate=01/15/2025&toDate=01/15/2025" in bank_calls[2]
    saved = json.loads(history.read_text(encoding="utf-8"))
    assert len(saved) == 3
    assert all(saved[key] == row for key, row in previous.items())
    assert {row["on_demand_type"] for row in saved.values() if row["account_id"] == CHECKING} == {
        "BankStatements", "BankTaxForms",
    }
    assert all("banking" not in row for row in saved.values())
    assert all(row["downloaded_ok"] for row in saved.values())
    taken.clear()
    docs.main(["--config", str(cfg), "--all", "--yes"])
    assert taken == []
    assert len(list(out.rglob("*.pdf"))) == 3
