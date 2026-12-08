"""A stand-in for Scalable Capital's mailbox, for the tests.

The page answers in the shapes MelleD's recording of 2026-12-02 kept (#170).
Loading the mailbox makes POSTs to a /graphql path on the same host, each a
batch, a JSON list of {operationName, query, variables}, answered by a list
in the same order. One batch holds GetMailbox, whose answer holds
data.documentMailbox.documents and data.account. A document's file is
answered at its fileDownloadPath. Opening a document in the real mailbox
sends a call whose name ends in Read, and this page has a list item that
would send one if anything pressed it, which nothing may.

Playwright's own Chromium, never a browser installed on this computer, with
every name resolved to nowhere, so a request the route does not answer
cannot leave the machine. Every id, path, date and name is invented, and
the address prefix of the mailbox is made up, since the recording kept it
only as a shape.
"""
import json
from urllib.parse import urlsplit

from paperpull_core.testkit import text_pdf

HOST = "de.scalable.capital"
ORIGIN = "https://" + HOST
MAILBOX = "/standin/mailbox"
GRAPHQL = "/standin/graphql"
SIGN_IN = ORIGIN + "/secure-login"
# A signed-in page of the site that is not the mailbox, with the site's
# navigation on it, as every recording's first step pressed a link of.
OVERVIEW = "/standin/overview"
# A signed-in page showing a code prompt, with the same navigation.
CHECK = "/standin/check"
NAV = [("Overview", OVERVIEW), ("Transactions", "/standin/transactions"),
       ("Mailbox", MAILBOX)]
ACCOUNT_ID = "ACCT-7Q2W-9X4Z"
PORTFOLIO = "PF-3K8L-1M5N"
OTHER_PORTFOLIO = "PF-0000-ZZZZ"

ARGS = ["--disable-extensions", "--disable-sync", "--no-first-run",
        "--disable-background-networking", "--disable-component-update",
        "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"]


def german(day: str) -> str:
    y, m, d = day.split("-")
    return "%s.%s.%s" % (d, m, y)


def pdf_for(ident: str, day: str) -> bytes:
    """A PDF carrying its own id and printing its day, day first."""
    return text_pdf(["Scalable Capital Musterbank", "Dokument %s" % ident,
                     "Datum %s" % german(day), "Seite 1 von 1"])


def doc(ident, day="2031-03-04", read=True, name="Wertpapierabrechnung_Kauf.pdf",
        portfolio=PORTFOLIO, path=None):
    row = {"id": ident, "date": day, "aaaaaaName": "Securities", "read": read,
           "aaaaaaa": "Invented", "fileName": name, "fileType": "PDF",
           "fileDownloadPath": path if path is not None else "/standin/download/%s" % ident,
           "portfolioId": portfolio, "__typename": "MailboxDocument"}
    if read == "absent":
        del row["read"]
    return row


PAGE = """<!doctype html>
<title>Mailbox</title>
<h1>Mailbox</h1>
<ul id="docs"></ul>
<script>
(async () => {
  const batch = [
    {operationName: "personIdentity", query: "query personIdentity { x }", variables: {}},
    {operationName: "GetMailbox", query: "query GetMailbox { x }", variables: {}},
    {operationName: "getRetirementProducts", query: "query getRetirementProducts { x }",
     variables: {}}];
  const r = await fetch("%(graphql)s", {method: "POST", credentials: "include",
    headers: {"content-type": "application/json"}, body: JSON.stringify(batch)});
  const answer = await r.json();
  const box = (answer[1] && answer[1].data && answer[1].data.documentMailbox) || {documents: []};
  for (const d of box.documents || []) {
    const li = document.createElement("li");
    li.textContent = d.fileName;
    li.onclick = () => fetch("%(graphql)s", {method: "POST", credentials: "include",
      headers: {"content-type": "application/json"},
      body: JSON.stringify([{operationName: "markDocumentsRead", query: "mutation { x }",
                             variables: {ids: [d.id]}}])});
    document.getElementById("docs").appendChild(li);
  }
  window.__listed = true;
})();
</script>
""" % {"graphql": GRAPHQL}


class Mailbox:
    """What Scalable answers. `docs` is the mailbox. `files` maps an id to
    (status, content type, body, headers) for a file answered otherwise than
    as its PDF. `box_extra` adds keys beside the documents, `answer_override`
    replaces the GetMailbox answer item, and `refuse_list` makes the list
    answer that status. Every request is kept in `requests`."""

    def __init__(self):
        self.docs = []
        self.files = {}
        self.box_extra = {}
        self.answer_override = None
        self.refuse_list = None
        self.account_id = ACCOUNT_ID
        self.portfolios = [PORTFOLIO]
        self.requests = []
        # The links of the site's navigation, each (words, href). The menu
        # may be closed, as in the first recording, so the list is hidden.
        self.nav = list(NAV)
        # What the mailbox's own address answers with in place of the
        # mailbox, a sign-in page say, when set.
        self.mailbox_page = None

    def nav_page(self, body: str = "") -> str:
        links = "".join('<li><a href="%s"><div></div><div>%s</div></a></li>' % (href, words)
                        for words, href in self.nav)
        return ("<!doctype html><meta charset=\"utf-8\"><title>Scalable</title>"
                '<nav aria-label="main"><ul style="display:none">%s</ul></nav>'
                "<h1>Overview</h1>%s" % (links, body))

    def mailbox_item(self):
        if self.answer_override is not None:
            return self.answer_override
        box = {"documents": self.docs, "__typename": "DocumentMailbox"}
        box.update(self.box_extra)
        return {"data": {"documentMailbox": box, "account": {
            "id": self.account_id, "brokerPortfolios": [], "__typename": "Account",
            "wealthPortfolios": [{"id": p, "__typename": "Portfolio"} for p in self.portfolios],
            "savingsAccounts": []}}}

    def answer(self, route):
        request = route.request
        url = urlsplit(request.url)
        ops = []
        if request.method == "POST":
            try:
                body = json.loads(request.post_data or "null")
                items = body if isinstance(body, list) else [body]
                ops = [i.get("operationName") for i in items if isinstance(i, dict)]
            except ValueError:
                ops = ["?"]
        self.requests.append((request.method, url.hostname, url.path, tuple(ops)))
        if url.hostname != HOST:
            return route.fulfill(status=404, body="")
        if url.path == MAILBOX:
            return route.fulfill(status=200, content_type="text/html",
                                 body=self.mailbox_page or PAGE)
        if url.path == OVERVIEW:
            return route.fulfill(status=200, content_type="text/html", body=self.nav_page())
        if url.path == CHECK:
            return route.fulfill(status=200, content_type="text/html", body=self.nav_page(
                "<p>Enter the code we sent to your phone.</p><input type=text>"))
        if url.path == "/secure-login":
            return route.fulfill(status=200, content_type="text/html",
                                 body="<title>Login</title><input type=password>")
        if url.path == GRAPHQL and request.method == "POST":
            if self.refuse_list and "GetMailbox" in ops:
                return route.fulfill(status=self.refuse_list, body="no")
            out = []
            for op in ops:
                if op == "GetMailbox":
                    out.append(self.mailbox_item())
                elif op == "personIdentity":
                    out.append({"data": {"personOverview": {"__typename": "PersonOverview"}}})
                else:
                    out.append({"data": {"productList": {"single": []}}})
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(out))
        if url.path.startswith("/standin/download/"):
            ident = url.path.rsplit("/", 1)[1]
            if ident in self.files:
                status, kind, body, headers = self.files[ident]
                return route.fulfill(status=status, content_type=kind, body=body,
                                     headers=headers or {})
            day = next((d["date"] for d in self.docs if d["id"] == ident), "2031-01-01")
            return route.fulfill(status=200, content_type="application/pdf",
                                 body=pdf_for(ident, day[:10]))
        return route.fulfill(status=404, body="")

    def asked_files(self):
        return [p.rsplit("/", 1)[1] for m, h, p, o in self.requests
                if p.startswith("/standin/download/")]

    def loads(self, path=MAILBOX) -> int:
        """How many times a page was loaded, by its path."""
        return sum(1 for m, h, p, o in self.requests if m == "GET" and p == path)

    def posts(self):
        return [o for m, h, p, o in self.requests if m == "POST"]
