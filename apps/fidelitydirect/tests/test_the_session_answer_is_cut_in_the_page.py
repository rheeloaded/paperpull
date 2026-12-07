"""The session answer is cut down to each account's id and type in the page.

/api/auth/validate answers with the whole session profile. Only accountId
and accountType of each account may reach Python, so the snippet that asks
for it keeps those two inside the page. This runs that snippet, with the
intake reader in front of it as intake.evaluate puts it, in a real
browser, against made-up hosts routed inside the browser. Every other name
fails to resolve, so nothing leaves this machine, and every value is
invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import fidelitydirect_site as site
from paperpull_core import intake

sync_api = pytest.importorskip("playwright.sync_api")

PORTAL = "https://portal.example.test"
API = "https://api.example.test"
PROFILE = {
    "firstName": "Dana", "lastName": "Example", "email": "dana@example.test",
    "token": "TOKEN-THAT-MUST-STAY-IN-THE-PAGE",
    "accounts": [
        {"accountId": "A100", "accountType": "PASSIV", "iban": "XX00 0000 0000 0000",
         "holder": "Dana Example"},
        None,
        "not an account",
        {"accountId": "A200", "accountType": "AKTIV", "balance": 1234.5},
    ],
}
CORS = {"Access-Control-Allow-Origin": PORTAL, "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Headers": "Accept, Content-Type, Pragma",
        "Access-Control-Allow-Methods": "GET"}


@pytest.fixture(scope="module")
def page():
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True,
                                        args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        context = browser.new_context()

        def portal(route):
            route.fulfill(status=200, content_type="text/html", body="<p>Postfach</p>")

        def api(route):
            if route.request.method == "OPTIONS":
                route.fulfill(status=204, headers=CORS)
            else:
                route.fulfill(status=200, headers={**CORS, "Content-Type": "application/json"},
                              body=json.dumps(PROFILE))
        context.route(PORTAL + "/**", portal)
        context.route(API + "/**", api)
        tab = context.new_page()
        tab.goto(PORTAL + "/secure/postfach")
        yield tab
        browser.close()


def test_only_each_accounts_id_and_type_leave_the_page(page):
    got = intake.evaluate(page, site._GET_JSON,
                          {"url": API + "/api/auth/validate", "origin": PORTAL,
                           "accountsOnly": True})
    assert got["status"] == 200
    # Only what is not an account is dropped, in the page.
    assert got["json"] == {"accounts": [{"accountId": "A100", "accountType": "PASSIV"},
                                        {"accountId": "A200", "accountType": "AKTIV"}]}
    said = json.dumps(got)
    for private in ("Dana", "dana@", "TOKEN", "XX00", "1234"):
        assert private not in said


def test_any_other_answer_comes_back_whole(page):
    got = intake.evaluate(page, site._GET_JSON,
                          {"url": API + "/api/account-mailbox/search", "origin": PORTAL,
                           "accountsOnly": False})
    assert got["json"]["firstName"] == "Dana"


def test_the_page_says_whether_a_paging_header_came(page):
    """Only yes or no for Link and X-Total-Count, read where the API lets
    the page see them, never their values."""
    def headed(route):
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=CORS)
        else:
            route.fulfill(status=200, headers={
                **CORS, "Content-Type": "application/json", "Link": '</x?page=2>; rel="next"',
                "X-Total-Count": "500", "Access-Control-Expose-Headers": "Link, X-Total-Count"},
                body=json.dumps({"documents": []}))
    page.context.route(API + "/headed", headed)
    got = intake.evaluate(page, site._GET_JSON, {"url": API + "/headed", "origin": PORTAL,
                                                 "accountsOnly": False})
    assert got["paging"] == {"link": True, "total": True}
    plain = intake.evaluate(page, site._GET_JSON, {"url": API + "/api/x", "origin": PORTAL,
                                                   "accountsOnly": False})
    assert plain["paging"] == {"link": False, "total": False}
