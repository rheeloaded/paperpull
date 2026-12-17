"""A stand-in for a portfolio's Transaktionen page, for the tests.

The page asks and is answered in the shapes MelleD's recording of 2026-12-12
kept and the two questions he copied the same day (#170). It is at
/standin/transactions?portfolioId=... and asks /broker/api/data, each
question in a batch. moreTransactions gives a page of rows, a total and the
next cursor, null on the last. The page asks for more as it is scrolled, and
for one transaction's details when the pointer passes over its row. Pressing a
row would send a question of its own that no test may ever see. Every id,
name, address and day is invented, and the query texts are short ones made up
here with the names the real ones have.
"""
import json
from urllib.parse import parse_qs, urlsplit

from paperpull_core.testkit import text_pdf
from standin_mailbox import ACCOUNT_ID, HOST, ORIGIN, Mailbox, german

DATA = "/broker/api/data"
TRADES_PATH = "/standin/transactions"
PORTFOLIO = "PF-3K8L-1M5N"
SECOND_PORTFOLIO = "PF-7H2D-4P6Q"
DOWNLOAD = "/broker/api/download/"
TRADES_URL = ORIGIN + TRADES_PATH + "?portfolioId=" + PORTFOLIO
# Two made-up securities whose check digits are right.
ISIN, OTHER_ISIN = "DE000ZZZ0019", "DE000ZZZ0027"

PAGE = """<!doctype html>
<title>Transactions</title><h1>Transactions</h1><ul id="rows"></ul>
<script>
const portfolioId = new URLSearchParams(location.search).get("portfolioId");
const input = %(input)s, seen = {};
let cursor = null, total = null, busy = false;
async function post(items) {
  const r = await fetch("%(data)s", {method: "POST", credentials: "include",
    headers: {"content-type": "application/json", "x-standin": "page",
      "authorization": "Bearer standin-geheim", "apollographql-client-name": "standin-web"}, body: JSON.stringify(items)});
  return r.json();
}
function ask(name, variables, query) {
  return post([{operationName: name, variables: Object.assign(
    {personId: "%(person)s", portfolioId}, variables), query}]);
}
async function more() {
  if (busy || (total !== null && cursor === null)) return;
  busy = true;
  try {
    const asked = Object.assign({pageSize: %(size)d}, input);
    if (cursor !== null) asked.cursor = cursor;
    const out = await ask("moreTransactions", {input: asked},
      "query moreTransactions($personId: ID!) {\\n  account { id }\\n}\\n\\nfragment F on T {\\n  id\\n}");
    const page = out[0].data.account.brokerPortfolio.moreTransactions;
    cursor = page.cursor; total = page.total;
    for (const t of page.transactions) {
      const li = document.createElement("li");
      li.style.height = "90px"; li.textContent = "row";
      li.onmouseenter = () => {
        if (!%(hover)s || seen[t.id]) return;
        seen[t.id] = true;
        ask("getTransactionDetails", {transactionId: t.id},
            "query getTransactionDetails($personId: ID!) {\\n  account { pageOwn }\\n}");
      };
      li.onclick = () => ask("pressedRow", {}, "mutation pressedRow { x }");
      document.getElementById("rows").appendChild(li);
    }
  } catch (e) {} finally { busy = false; window.__ready = true; }
}
more();
window.addEventListener("scroll", () => {
  if (innerHeight + scrollY >= document.body.scrollHeight - 200) more();
});
</script>
"""


def trade(ident, day="2031-03-04", docs=(), **more):
    """One transaction. `docs` holds (id, label) or (id, label, url)."""
    return dict({"id": ident, "day": day, "docs": list(docs), "pending": False, "kind": "security",
                 "status": "SETTLED", "isin": ISIN, "history": []}, **more)


def trade_pdf(ident, day, isin=ISIN):
    return text_pdf(["Scalable Capital Musterbank", "Dokument %s" % ident,
                     "Handelstag %s" % german(day)] + (["ISIN %s" % isin] if isin else [])
                    + ["Seite 1 von 1"])


class TradesBox(Mailbox):
    """`trades` is the portfolio's list. `total` is what the list says it
    holds, None for the truth. `page_input` is added to the page's own list
    question. `change_list` and `change_details` change an answer item, given
    it and its variables. `details_status` answers one transaction's details,
    by id, with a status, `refuse_once` refuses it the first time, and
    `list_status` answers the whole list with one."""

    def __init__(self):
        super().__init__()
        self.trades = []
        self.size = 3
        self.total = None
        self.hover = True
        self.page_input = {"type": [], "status": [], "searchTerm": "",
                           "includeReinvestmentSubtypes": True}
        self.change_list = self.change_details = None
        self.details_status = {}
        self.refuse_once = []
        self.list_status = None
        self.signed_out = False
        self.asked = []
        self.sent = []
        self.loaded = 0

    def list_item(self, variables):
        start = int(variables["input"].get("cursor") or 0)
        size = variables["input"]["pageSize"]
        rows = []
        for t in self.trades[start:start + size]:
            row = {"id": t["id"], "type": "X", "status": t["status"], "isCancellation": False,
                   "lastEventDateTime": t.get("stamp", t["day"] + "T10:15:00.000Z"),
                   "description": "Geheimfonds", "amount": 1.5}
            row["cashTransactionType" if t["kind"] == "cash" else "securityTransactionType"] = \
                t.get("type", "X")
            rows.append(row)
        more = start + size < len(self.trades)
        item = {"cursor": str(start + size) if more else None, "transactions": rows,
                "total": len(self.trades) if self.total is None else self.total}
        if self.change_list:
            item = self.change_list(item, variables)
        return {"data": {"account": {"id": ACCOUNT_ID, "brokerPortfolio": {
            "id": variables["portfolioId"], "moreTransactions": item}}}}

    def details_item(self, variables):
        t = next(x for x in self.trades if x["id"] == variables["transactionId"])
        found = {"id": t["id"], "isPending": t["pending"], "isCancellation": t["status"] == "CANCELLED",
                 "lastEventDateTime": t.get("stamp", t["day"] + "T10:15:00.000Z"),
                 "security": {"isin": t["isin"]} if t["kind"] != "cash" else None,
                 "securityTransactionHistory": [{"state": "X", "timestamp": h} for h in t["history"]],
                 "documents": [{"id": d[0], "label": d[1], "url": d[2] if len(d) > 2 else
                                "%s%s.pdf?id=%s" % (DOWNLOAD, d[0], d[0])} for d in t["docs"]]}
        item = {"data": {"account": {"id": ACCOUNT_ID, "brokerPortfolio": {
            "id": variables["portfolioId"], "transactionDetails": found}}}}
        return self.change_details(item, variables) if self.change_details else item

    def answer(self, route):
        request, url = route.request, urlsplit(route.request.url)
        if url.hostname != HOST or not (url.path in (DATA, TRADES_PATH)
                                        or url.path.startswith(DOWNLOAD[:-1])):
            return super().answer(route)
        if url.path == DATA:
            items = json.loads(request.post_data)
            self.requests.append(("POST", HOST, DATA, tuple(i["operationName"] for i in items)))
            status, out = 200, []
            self.sent.append(dict(request.headers))
            for i in items:
                v, name = i["variables"], i["operationName"]
                self.asked.append((name, v.get("transactionId"), i["query"],
                                   request.headers.get("x-standin"), v.get("input")))
                if name == "moreTransactions":
                    out.append(self.list_item(v))
                    status = self.list_status or status
                elif name == "getTransactionDetails":
                    status = self.details_status.get(v["transactionId"], status)
                    if v["transactionId"] in self.refuse_once:
                        self.refuse_once.remove(v["transactionId"])
                        status = 401
                    out.append(self.details_item(v))
                else:
                    out.append({"data": {}})
            return route.fulfill(status=401 if self.signed_out else status,
                                 content_type="application/json", body=json.dumps(out))
        self.requests.append((request.method, HOST, url.path, ()))
        if url.path == TRADES_PATH:
            self.loaded += 1
            return route.fulfill(status=200, content_type="text/html", body=PAGE % {
                "data": DATA, "size": self.size, "person": ACCOUNT_ID,
                "input": json.dumps(self.page_input), "hover": json.dumps(self.hover)})
        ident = parse_qs(url.query)["id"][0]
        if ident in self.files:
            status, kind, body, headers = self.files[ident]
            return route.fulfill(status=status, content_type=kind, body=body, headers=headers or {})
        t = next(t for t in self.trades if any(d[0] == ident for d in t["docs"]))
        return route.fulfill(status=200, content_type="application/pdf", body=trade_pdf(
            ident, t["day"], t["isin"] if t["kind"] != "cash" else ""))

    def downloads(self):
        return [p[len(DOWNLOAD):-len(".pdf")] for m, h, p, o in self.requests
                if p.startswith(DOWNLOAD)]

    def details_asked(self):
        """The transactions asked about, in order, by this app, and by the page
        too where `hover` lets it."""
        return [t for name, t, q, h, i in self.asked if name == "getTransactionDetails"]
