"""Discover lists every bill again after AT&T moved its history call (#287).

The tester's diagnose of 0.73.0 listed no bill at all, so the newest was
never saved. The history page was drawn with its eight bill buttons, and
the page still asked for its bills, but at a path with one more segment
before the version than the one round three read in September. The
pattern that listened for the answer could not match it, so no answer was
caught, and the fallback read the bill buttons by their accessible name,
which round three had already found these buttons do not carry. So the
list came back empty.

These pages have that shape. Every path word, date and amount here is
invented.
"""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds AT&T's AppSpec
import att_site as site

# The moved path, with words of the same shape as the tester's (five
# letters, "acct", twelve letters). The words themselves are made up.
MOVED_API = "https://www.att.com/qwxyz/acct/lmnopqrstuvw/v1/billandpaymenthistory"
OLD_API = "https://www.att.com/msapi/webbillexpms/v1/billandpaymenthistory"
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
        "Nov", "Dec"]


def _newest_now() -> date:
    """The newest bill ending on the 11th for a run on the real today, as
    the app dates the buttons from the real today."""
    today = date.today()
    if today.day >= 12:
        return date(today.year, today.month, 11)
    return date(today.year, today.month - 1, 11) if today.month > 1 else date(today.year - 1, 12, 11)


def _bills(n: int) -> list:
    newest = _newest_now()
    out, y, m = [], newest.year, newest.month
    for _ in range(n):
        py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
        out.append({"end": date(y, m, 11), "start": date(py, pm, 12),
                    "text": f"{_MON[pm - 1]} 12 - {_MON[m - 1]} 11"})
        y, m = py, pm
    return out


def _answer(bills: list) -> dict:
    """The history answer, in the shape the tester's survey recorded."""
    rows = []
    for i, b in enumerate(bills):
        rows.append({"type": "Bill", "displayAmount": "$1.00",
                     "displayDate": b["end"].strftime("%b %d, %Y"),
                     "cycleStartDate": b["start"].strftime("%m/%d/%Y"),
                     "cycleEndDate": b["end"].strftime("%m/%d/%Y"),
                     "totalAmountDue": 1.0, "currentBilledAmount": 1.0,
                     "statementId": f"ST{i:04d}", "invoiceIndex": str(i)})
    return {"content": {"accountNumber": "000000000000", "billFound": True,
                        "historyList": rows}}


def _page_html(bills: list, api: str, label: str = "") -> str:
    """The history page. It asks `api` for its bills by POST, as the real
    one does, then draws the first eight. `label`, when given, is each bill
    button's aria-label, which reads nothing like the button's face."""
    aria = f' aria-label="{label}"' if label else ""
    shown = "".join(f'<button class="bill"{aria}>Bill<br>{b["text"]}<br>$1.00</button>'
                    for b in bills[:8])
    ask = ""
    if api:
        ask = (f"fetch({json.dumps(api)}, {{method: 'POST', headers: {{'content-type': "
               "'application/json'}, body: JSON.stringify({accountNumber: 'x', type: 'bill'})});")
    return f"""<body>
      <header><button>Shop</button><button>Support</button>
        <button>Account<br>Wireless</button></header>
      <a role="button" tabindex="0">Date range</a>
      <div id="list">{shown}<div class="pager"><button>Prev</button><button>Next</button></div></div>
      <h3>Quick actions</h3><button>Make a payment</button><button>Check my usage</button>
      <script>{ask}</script></body>"""


@pytest.fixture()
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        driver = pw.sync_playwright().start()
        chromium = driver.chromium.launch(headless=True)
    except Exception as e:
        pytest.skip("no browser to drive: %s" % e)
    ctx = chromium.new_context()
    served = {"html": "<h1>history</h1>", "answer": {}, "asked": []}

    def fulfill(route):
        url = route.request.url
        if "/v1/billandpaymenthistory" in url:
            served["asked"].append(url)
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(served["answer"]))
        elif "billandpaymenthistory" in url:
            route.fulfill(status=200, content_type="text/html", body=served["html"])
        else:
            route.fulfill(status=200, content_type="text/html", body="<h1>billing</h1>")

    ctx.route("https://www.att.com/**", fulfill)
    yield ctx.new_page(), served
    chromium.close()
    driver.stop()


def test_the_moved_history_call_is_heard_and_the_old_one_still_is():
    for url in (MOVED_API, MOVED_API + "?x=1", MOVED_API + "#top", MOVED_API + "/",
                MOVED_API + ";v=1", OLD_API, OLD_API.upper().replace("HTTPS://WWW.ATT.COM", "https://www.att.com")):
        assert site.is_history_answer(url), url
    # Not a longer name, not a call under it, and not the page's own address.
    for url in (MOVED_API + "graph", MOVED_API + "/summary", MOVED_API + ".json",
                MOVED_API.replace("/v1/", "/v2/"), site.HISTORY_URL):
        assert not site.is_history_answer(url), url


def test_the_name_in_a_query_value_or_a_fragment_is_not_the_call():
    """Only the address's path is read, so another att.com request that
    carries the words in its query or its fragment is never taken."""
    for url in ("https://www.att.com/x?next=/v1/billandpaymenthistory",
                "https://www.att.com/x?a=1&next=%2Fv1%2Fbillandpaymenthistory",
                "https://www.att.com/x#/v1/billandpaymenthistory"):
        assert not site.is_history_answer(url), url


def test_the_call_on_another_host_is_not_heard():
    path = "/qwxyz/acct/lmnopqrstuvw/v1/billandpaymenthistory"
    for host in ("https://evilatt.com", "https://www.att.com.evil.io", "http://www.att.com",
                 "https://www.att.com@evil.io"):
        assert not site.is_history_answer(host + path), host


def test_every_bill_in_the_moved_answer_is_listed_newest_first(browser):
    """Sixteen bills in the answer, eight drawn. 0.73.0 listed none."""
    page, served = browser
    bills = _bills(16)
    served["answer"] = _answer(bills)
    served["html"] = _page_html(bills, MOVED_API)
    docs = site.collect_download_docs(page)
    assert served["asked"], "the page asked for its bills"
    assert [d.date_text for d in docs] == [b["end"].isoformat() for b in bills]
    assert docs[0].date_text == _newest_now().isoformat()
    assert [d.href for d in docs][:2] == ["ST0000|0", "ST0001|1"]
    assert {d.kind for d in docs} == {"statement"}
    # The account is the switcher's, as before.
    assert {d.account for d in docs} == {"Wireless"}


def test_bill_buttons_whose_label_reads_unlike_their_face_are_still_listed(browser):
    """No history answer was heard, and each bill button carries an
    aria-label that does not start with "Bill". The buttons are read by
    the words on them, and dated exactly as download_bill dates them."""
    page, served = browser
    bills = _bills(16)
    served["html"] = _page_html(bills, "", label="View the details of this statement")
    docs = site.collect_download_docs(page)
    assert [d.date_text for d in docs] == [b["end"].isoformat() for b in bills[:8]]
    assert [d.href for d in docs] == [""] * 8
    assert {d.account for d in docs} == {"Wireless"}
    # The same dates download_bill finds the buttons under.
    dated = site._dated_buttons(page, date.today())
    assert [iso for _, _, iso in dated] == [d.date_text for d in docs]


def test_a_payment_only_answer_at_the_moved_path_gives_no_bill(browser):
    """An answer of payments alone lists no bill from the answer. The
    buttons showing are read instead, as when no answer was heard."""
    page, served = browser
    bills = _bills(16)
    answer = _answer(bills)
    for row in answer["content"]["historyList"]:
        row["type"] = "Payment"
    served["answer"] = answer
    served["html"] = _page_html(bills, MOVED_API)
    docs = site.collect_download_docs(page)
    assert served["asked"]
    assert [d.date_text for d in docs] == [b["end"].isoformat() for b in bills[:8]]
    assert [d.href for d in docs] == [""] * 8


def test_bill_rows_whose_dates_do_not_read_are_counted_in_the_log(caplog):
    """A bill row with no date it can read is left out, and the log says
    how many, so a moved service that writes its dates another way does
    not fall quietly to the eight buttons showing."""
    answer = _answer(_bills(3))
    rows = answer["content"]["historyList"]
    for row in rows[1:]:
        row["cycleEndDate"] = "20261111"
        row["displayDate"] = "soon"
    rows.append({"type": "Payment", "displayDate": "", "cycleEndDate": ""})
    with caplog.at_level("WARNING", logger="att_docs.site"):
        got = site._history_from_api(answer)
    assert [b["date"] for b in got] == [rows[0]["cycleEndDate"][6:] + "-" + rows[0]["cycleEndDate"][:2]
                                        + "-" + rows[0]["cycleEndDate"][3:5]]
    said = [r.getMessage() for r in caplog.records]
    assert any("2 of 3 bill rows" in m for m in said), said
    # Counts only, never a row's words.
    assert not any("soon" in m or "ST000" in m for m in said)


def test_a_page_with_no_answer_and_no_bill_buttons_lists_nothing(browser):
    page, served = browser
    served["html"] = "<body><h1>Bill and payment history</h1><button>Make a payment</button></body>"
    assert site.collect_download_docs(page) == []
