"""Bank document gateway fixtures, with invented account ids and document ids."""
import json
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
