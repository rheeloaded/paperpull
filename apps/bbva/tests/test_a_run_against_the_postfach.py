"""BBVA's own main against a made-up web Postfach, in a browser.

Each run goes through the app's main as the panel starts it, with its real
stores, index and files and a made-up config and output folder. The page is
Playwright's own Chromium on web.bbva.de, every request answered by the
route below and every name resolved to nowhere, so the app's own page
script runs as it does at the bank, its import of the portal's client
chunk included, and its listing, numbering, resolve_item and
download_document all run. Every PDF carries the name of the document it
is, so a file is known by its bytes and never by its name.

The answers are the shapes the contributor mapped (bbva_site.py and the
PR's own bridge test). Every customer, id, subject and date is invented.
"""
import base64
import io
import json
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import bbva_docs as docs
import bbva_site as site
from paperpull_core import failure
from paperpull_core import storage as core_storage
from paperpull_core.run_reporting import ListNotRead

pw_api = pytest.importorskip("playwright.sync_api")

APP = Path(__file__).resolve().parents[1]
PORTAL = "https://web.bbva.de"
API = "https://de-net.bbva.com"
LIST = "/notifications/v0/virtual-mails"
CUSTOMER = "C0000001"
# The periods a run reads unless a test says otherwise (Home), one retained
# period holding every row of these tests and one past it holding none.
WIDE = [("1900-01-01", "2999-12-31", True), ("1800-01-01", "1900-01-01", False)]
# The app's own periods, kept before Home replaces them, and the most days
# one list request may span, which Home lifts for WIDE.
ARCHIVE_PERIODS = site._archive_periods
LONGEST_DAYS = site._LONGEST_DAYS

# Playwright's own Chromium, never a browser installed on this computer,
# with every name resolved to nowhere so a request the route does not
# answer cannot leave the machine.
ARGS = ["--disable-extensions", "--disable-sync", "--no-first-run",
        "--disable-background-networking", "--disable-component-update",
        "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"]

# The portal's client chunk, as the contributor found it, exporting the
# client as r and its set-up as i.
CLIENT_JS = """
export const i = () => { window.__clientSetUp = (window.__clientSetUp || 0) + 1; };
export const r = {aso: {request: async ({url, method, isDownload}) => {
  const answer = await fetch(url, {method});
  if (answer.status === 204) return {xhr: {status: 204}};
  if (answer.status !== 200) throw {xhr: {status: answer.status}};
  const model = isDownload ? await answer.blob() : await answer.json();
  return {xhr: {status: answer.status}, model};
}}};
"""
OTHER_JS = "export const i = () => {}; export const r = {aso: {request: async () => ({})}};"
RENAMED_JS = "export const init = () => {}; export const client = {};"


def pdf_of(document: str) -> bytes:
    """A PDF that opens, with a page, carrying which document it is."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Subject": "document %s" % document})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue().ljust(4000, b" ")


def whose(body: bytes) -> str:
    return body.split(b"(document ", 1)[1].split(b")", 1)[0].decode()


# The read flag every row carries unless a test says otherwise, so every
# row here is one the bank shows as read (bbva_site.read_state).
READ_FLAG = ("isRead", True)


def flagged(row, flag):
    """The row with `flag`, a (name, value) pair, or with none for None."""
    if flag is not None:
        row[flag[0]] = flag[1]
    return row


def letter(name, subject="Kontoauszug", day="2031-02-02", flag=READ_FLAG):
    """A CORRESPONDENCE row, a document of its own."""
    return flagged({"id": "r-" + name, "origin": "CORRESPONDENCE", "subject": subject,
                    "sendDate": day, "document": {"id": name}}, flag)


def message(name, subject="Information", day="2031-03-02", attachments=None, flag=READ_FLAG):
    """A COMMUNICATION row. `attachments` is the detail's list, None for a
    detail with no attachments key at all."""
    return flagged({"id": name, "origin": "COMMUNICATION", "subject": subject,
                    "sendDate": day, "attachments": attachments}, flag)


def inline(document, name=None):
    return {"name": name if name is not None else document + ".pdf",
            "contentFile": base64.b64encode(pdf_of(document)).decode()}


# A detail whose attachments key the bank sends as null.
NULL = "null"


def linked(message_id, name):
    return {"name": name, "file": "/announcements/V01/%s/pdf/" % message_id}


# How many customers the page's list entries name.
LISTED_CUSTOMERS = ("n => new Set(performance.getEntriesByType('resource')"
                    ".map(entry => new URL(entry.name))"
                    ".filter(url => url.origin === 'https://de-net.bbva.com' && url.pathname === '%s'"
                    " && url.searchParams.has('customerId'))"
                    ".map(url => url.searchParams.get('customerId'))).size" % LIST)


class Bank:
    """What the bank answers. `rows` is the Postfach, newest first, read 20
    at a time. A name in `refuse` answers that status ("list", "detail:<id>",
    or a document's own name), a document in `not_pdf` answers an HTML page
    in place of its PDF, and once the one in `signs_out` is asked for, every
    answer is 401. `paging` changes how a page says what follows."""

    def __init__(self):
        self.rows = []
        self.refuse = {}
        self.not_pdf = set()
        self.signs_out = None
        self.paging = "next"
        self.customers = [CUSTOMER]
        # Customers whose own list fetch starts this many ms after the
        # others have answered, not waited on before __listAsked, so the page
        # holds one customer while the next is still on its way.
        self.late = {}
        # The page clears its timings every 400 ms and fetches its list
        # again 200 ms after each, for as long as it is open, so its customer
        # comes and goes and never holds still.
        self.churn = False
        self.modules = {"/js/icon-grT3st.js": CLIENT_JS}
        # Files of the portal's own fetched before its list request, each a
        # resource timing entry. Over 250 is the portal of 2026-11-19.
        self.filler = 0
        # What the second read of the list, 19 a page, meets (_list).
        self.reread = None
        # The first page of the first read one longer than asked, with a
        # next page after it.
        self.wide_first = False
        # Chunks the portal serves at a path no page of it loads.
        self.unlisted = {}
        self.loads = 0
        self.sizes = []
        # How the bank reads a list request's sent dates. "inclusive" keeps
        # a row sent on either day, "exclusive" leaves out one sent on
        # toSentDate (a date read as its midnight), and None ignores both.
        self.dated = "inclusive"
        # Every list request's (fromSentDate, toSentDate, paginationKey),
        # and every list request's whole query.
        self.archive_queries = []
        self.queries = []
        # A period's fromSentDate whose list request answers 500.
        self.refuse_from = None
        # An empty dated list answered 204 with no body, as MelleD's bank
        # does (#292).
        self.empty_as_no_content = False
        # A list request whose query this says yes to answers 204, whatever
        # it holds.
        self.no_content = None
        # The most days a dated list request may span. A longer one answers
        # 400, as MelleD's bank refused a 184-day half-year (#292).
        self.longest = None
        self.probes = 0
        # Each list request's (fromSentDate, paginationKey, monotonic time).
        self.times = []
        # Changes a next page's query string before it is sent.
        self.next_tamper = None
        self.asked = []
        self.fetched = []
        self.elsewhere = []
        # Every request the page sent, (method, host, path), whatever host
        # it went to, logged before it is answered.
        self.requests = []

    def page_html(self):
        scripts = "".join('<script type="module" src="%s"></script>' % path
                          for path in self.modules)
        def ask(c):
            return 'fetch("%s%s?customerId=%s&paginationKey=000000000-0&pageSize=20")' % (API, LIST, c)
        loads = "".join("await %s;" % ask(c) for c in self.customers if c not in self.late)
        later = "".join("setTimeout(() => %s.catch(() => null), %d);" % (ask(c), ms)
                        for c, ms in self.late.items())
        if self.churn:
            later += ("setInterval(() => { performance.clearResourceTimings();"
                      " setTimeout(() => %s.catch(() => null), 200); }, 400);"
                      % ask(self.customers[0]))
        filler = ("await Promise.all(Array.from({length: %d}, (_, n) => "
                  "fetch('/static/f' + n + '.png').catch(() => null)));" % self.filler)
        return ("<!doctype html><html><head><title>BBVA</title>%s</head><body><h1>Postfach</h1>"
                "<script>(async () => { %s try { %s } catch (e) {} %s window.__listAsked = true; })();"
                "</script></body></html>" % (scripts, filler, loads, later))

    def answer(self, route):
        request = route.request
        url = urlsplit(request.url)
        self.requests.append((request.method, url.hostname, url.path))
        if request.url in self.modules:
            return route.fulfill(status=200, content_type="text/javascript",
                                 body=self.modules[request.url],
                                 headers={"Access-Control-Allow-Origin": PORTAL})
        if url.hostname == "web.bbva.de":
            if url.path == "/login":
                return route.fulfill(status=200, content_type="text/html",
                                     body="<!doctype html><title>BBVA</title><h1>Anmelden</h1>"
                                          "<form><input type='password'></form>")
            if url.path == "/index.html":
                self.loads += 1
                return route.fulfill(status=200, content_type="text/html", body=self.page_html())
            if url.path in self.modules:
                return route.fulfill(status=200, content_type="text/javascript",
                                     body=self.modules[url.path])
            if url.path in self.unlisted:
                return route.fulfill(status=200, content_type="text/javascript",
                                     body=self.unlisted[url.path])
            return route.fulfill(status=404, body="")
        if url.hostname != "de-net.bbva.com":
            self.elsewhere.append(request.url)
            return route.fulfill(status=404, body="")
        assert request.method == "GET"
        if self.signs_out == "all":
            return self._send(route, 401, "text/html", "no")
        if url.path == LIST:
            return self._list(route, parse_qs(url.query))
        parts = url.path.strip("/").split("/")
        if parts[:2] == ["announcements", "V01"] and len(parts) == 3:
            return self._detail(route, parts[2])
        if parts[:2] == ["announcements", "V01"] and parts[3:] == ["pdf"]:
            return self._file(route, "file" + parts[2])
        if parts[:2] == ["bankingVirtualMails", "V02"]:
            return self._file(route, parts[2])
        return self._send(route, 404, "text/plain", "not found")

    def _send(self, route, status, kind, body):
        return route.fulfill(status=status, content_type=kind, body=body,
                             headers={"Access-Control-Allow-Origin": PORTAL})

    def _list(self, route, query):
        self.queries.append(query)
        self.times.append((query.get("fromSentDate", [None])[0], query["paginationKey"][0],
                           time.monotonic()))
        # The run's read of WIDE's older period, which holds no row of these
        # tests, is counted here and not in asked or sizes, so a test counts
        # the reads of the period its rows are in.
        if query.get("fromSentDate") == [WIDE[1][0]] and "list" not in self.refuse:
            self.probes += 1
            return self._send(route, 200, "application/json", json.dumps({"data": []}))
        self.asked.append("list")
        if self.refuse_from and query.get("fromSentDate") == [self.refuse_from]:
            return self._send(route, 500, "text/html", "no")
        if "list" in self.refuse:
            return self._send(route, self.refuse["list"], "text/html", "no")
        key = query["paginationKey"][0]
        size = int(query["pageSize"][0])
        self.sizes.append((size, key))
        start = 0 if key == "000000000-0" else int(key[1:])
        # The second read, 19 a page, and what it meets. A refusal, a bank
        # that pages 20 whatever is asked, a message whose id changed, a
        # new message at the top, a later page longer than asked, and a
        # next page on another host.
        reread = self.reread if size == 19 else None
        if reread in (401, 403, 500):
            return self._send(route, reread, "text/html", "no")
        if reread == "ignore_size":
            size = 20
        rows = self.rows
        if "fromSentDate" in query:
            start_date, = query["fromSentDate"]
            end_date, = query["toSentDate"]
            self.archive_queries.append((start_date, end_date, key))
            if self.longest is not None and (date.fromisoformat(end_date)
                                             - date.fromisoformat(start_date)).days > self.longest:
                return self._send(route, 400, "application/json", '{"error": "range"}')
            if self.dated == "inclusive":
                rows = [row for row in rows if start_date <= row["sendDate"][:10] <= end_date]
            elif self.dated == "exclusive":
                rows = [row for row in rows if start_date <= row["sendDate"][:10] < end_date]
        if self.no_content and self.no_content(query):
            return self._send(route, 204, "application/json", "")
        if self.empty_as_no_content and not rows:
            return self._send(route, 204, "application/json", "")
        if reread == "changed":
            rows = [dict(rows[0], id=rows[0]["id"] + "x")] + rows[1:]
        if reread == "grown":
            rows = [letter("NEW", "Kontoauszug neu")] + rows[:-1]
        if self.paging == "repeat":
            start = 0
        page = [{k: v for k, v in row.items() if k != "attachments"}
                for row in rows[start:start + size]]
        if self.paging == "long":
            page = [{k: v for k, v in row.items() if k != "attachments"} for row in rows]
        if reread == "long2" and start:
            # The second read's second page holds the rest of the list, 21
            # of the very messages the first read held, with no next page,
            # so only the length check can stop it.
            page = [{k: v for k, v in r.items() if k != "attachments"} for r in rows[start:]]
        if self.wide_first and size == 20 and start == 0:
            page = page + [letter("W1", "Kontoauszug w")]
        model = {"data": page}
        follows = start + size < len(rows) and not (reread == "long2" and start)
        if self.paging == "repeat" and len(rows) > size:
            follows = True
        if follows and reread == "foreign":
            model["pagination"] = {"nextPage": "https://example.invalid%s?customerId=%s"
                                   "&paginationKey=K%d&pageSize=%d"
                                   % (LIST, query["customerId"][0], start + size, size)}
        elif follows and self.paging in ("next", "repeat"):
            model["pagination"] = {"nextPage": "%s?customerId=%s&paginationKey=K%d&pageSize=%d"
                                   % (LIST, query["customerId"][0], start + size, size)}
            if self.next_tamper:
                model["pagination"]["nextPage"] = self.next_tamper(model["pagination"]["nextPage"])
        elif follows and self.paging == "foreign":
            model["pagination"] = {"nextPage": "https://example.invalid%s?customerId=%s"
                                   "&paginationKey=K%d&pageSize=%d"
                                   % (LIST, query["customerId"][0], start + size, size)}
        elif follows and self.paging == "renamed":
            model["pagination"] = {"next": "K%d" % (start + size)}
        return self._send(route, 200, "application/json", json.dumps(model))

    def _detail(self, route, ident):
        self.asked.append("detail:" + ident)
        if self.signs_out == "detail:" + ident:
            self.signs_out = "all"
            return self._send(route, 401, "text/html", "no")
        if "detail:" + ident in self.refuse:
            return self._send(route, self.refuse["detail:" + ident], "text/html", "no")
        row = next(r for r in self.rows if r["id"] == ident)
        body = {"id": ident, "subject": row["subject"]}
        if row["attachments"] is not None:
            body["attachments"] = None if row["attachments"] == NULL else row["attachments"]
        return self._send(route, 200, "application/json", json.dumps(body))

    def _file(self, route, name):
        self.fetched.append(name)
        if name in self.refuse:
            return self._send(route, self.refuse[name], "text/html", "no")
        if name == self.signs_out:
            self.signs_out = "all"
            return self._send(route, 200, "text/html", "<html>Anmelden</html>")
        if name in self.not_pdf:
            return self._send(route, 200, "text/html", "<html>Anmelden</html>")
        return route.fulfill(status=200, content_type="application/pdf", body=pdf_of(name),
                             headers={"Access-Control-Allow-Origin": PORTAL})


@pytest.fixture(scope="module")
def chromium():
    with pw_api.sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True, args=ARGS)
        try:
            yield browser
        finally:
            browser.close()


class Home:
    def __init__(self, chromium, tmp_path, monkeypatch, capsys):
        self.bank = Bank()
        self.chromium = chromium
        self.capsys = capsys
        self.out = tmp_path / "out"
        self.config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
        self.config.update({"owner": "Dana Example", "output_dir": str(self.out),
                            "profile_dir": str(tmp_path / "profile"),
                            "cdp_url": "http://127.0.0.1:9", "delay_min_seconds": 0,
                            "delay_max_seconds": 0, "default_start_date": ""})
        self.cfg = tmp_path / "config.json"
        self.cfg.write_text(json.dumps(self.config), encoding="utf-8")
        for name in ("_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
            monkeypatch.setattr(core_storage, name, getattr(core_storage, name))
        self.context = None
        self.open()
        monkeypatch.setattr(docs.App, "page", lambda app: self.page)
        monkeypatch.setattr(docs.App, "_on_its_site", lambda app: self.page)
        monkeypatch.setattr(docs.App, "close", lambda app: None)
        monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
        # One retained period that holds every row here, and one past it
        # that holds none, so the list is read whole in two periods.
        monkeypatch.setattr(site, "_archive_periods", lambda: WIDE)
        monkeypatch.setattr(site, "_LONGEST_DAYS", 10 ** 6)
        # No wait between half-years (one test keeps a wait of its own).
        monkeypatch.setattr(site, "_PERIOD_GAP_MS", (0, 0))
        monkeypatch.setattr(site, "_cache", None)
        monkeypatch.setattr(site, "_summary", {})
        monkeypatch.setattr(site, "_remembered", site._Remembered())
        # No page reloaded before, and a shorter wait for the list to show,
        # so a portal that hides it does not take twelve seconds a run.
        monkeypatch.setattr(site, "_reloaded", [], raising=False)
        monkeypatch.setattr(site, "_READY_MS", 3000, raising=False)
        # A short settle for the customers and its bound, so each list read
        # does not wait the real time (one test keeps the real values).
        monkeypatch.setattr(site, "_SETTLE_MS", 50, raising=False)
        monkeypatch.setattr(site, "_SETTLE_BOUND_MS", 3000, raising=False)

    def open(self):
        """The person's tab on the portal, loaded afresh, so the chunks and
        customers the bank serves now are the ones the page holds. It waits
        for the page to have asked for its list, not for the list to show
        among its timings, which on the portal of 2026-11-19 it does not.
        Elsewhere it waits until the list entries name every customer that is
        not late, since an entry lands only after its answer has drained, a
        moment after the fetch resolves."""
        if self.context is not None:
            self.context.close()
        self.context = self.chromium.new_context()
        self.context.route("**/*", self.bank.answer)
        self.page = self.context.new_page()
        self.page.goto(PORTAL + "/index.html#inbox/messages")
        self.page.wait_for_function("window.__listAsked === true", timeout=10000)
        if self.bank.filler + len(self.bank.modules) < 250:
            self.page.wait_for_function(LISTED_CUSTOMERS + " >= n", arg=len(
                [c for c in self.bank.customers if c not in self.bank.late]), timeout=10000)
        self.bank.asked = []
        self.bank.sizes = []
        # The portal's own list request, not one of the run's.
        self.bank.queries = []
        self.bank.times = []
        self.bank.loads = 1

    def run(self, *flags):
        """The app's main and what it said, each run as a process of its own
        with no listing kept from the run before."""
        self.capsys.readouterr()
        self.bank.fetched = []
        site._cache = None
        site._summary = {}
        site._remembered = site._Remembered()
        self.stopped = None
        try:
            code = docs.main(["--config", str(self.cfg), *flags])
        except SystemExit as stop:
            self.stopped = stop
            raise
        return code, " ".join(self.capsys.readouterr().out.split())

    @property
    def why(self) -> str:
        """Why the list stopped the last run, read from the stop itself. The
        run says it in the stop's own fixed words (failure.list_code)."""
        at = self.stopped
        while at is not None and not isinstance(at, site.ListStopped):
            at = at.__context__
        assert at is not None, "no list stop ended the run"
        return str(at)

    def run_all(self, *flags):
        return self.run("--all", "--yes", *flags)

    def store(self, name: str) -> dict:
        path = self.out / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def on_disk(self) -> list:
        return sorted(whose(p.read_bytes()) for p in self.out.rglob("*.pdf"))

    def held(self) -> dict:
        return {key: whose(Path(rec["pdf_path"]).read_bytes())
                for key, rec in sorted(self.store("progress.json").items())
                if isinstance(rec, dict) and rec.get("downloaded_ok")}

    def states(self) -> dict:
        return {rec["item_id"]: rec["state"] for rec in self.store("progress.json").values()
                if isinstance(rec, dict)}

    def details(self) -> list:
        return [a for a in self.bank.asked if a.startswith("detail:")]

    def listed_whole(self) -> bool:
        return self.store("last-listing.json").get("complete") is True


@pytest.fixture
def home(chromium, tmp_path, monkeypatch, capsys):
    home = Home(chromium, tmp_path, monkeypatch, capsys)
    try:
        yield home
    finally:
        home.context.close()


def discover_stops(home) -> str:
    """Discover stopped with its list not called whole and nothing recorded,
    and what it said."""
    with pytest.raises(SystemExit) as stop:
        home.run("--discover")
    said = " ".join(home.capsys.readouterr().out.split())
    assert stop.value.code == 1
    assert not home.listed_whole()
    assert home.store("discovery.json") == {}
    stopped = home.stopped.__context__
    code = failure.list_code(stopped)
    assert code != "stopped" and "could not be read whole (%s)." % code in said, said
    files = sorted((home.out / "Diagnostics").glob("failure-*.json"))
    assert json.loads(files[-1].read_text(encoding="utf-8"))["extra"]["list_stop"] == code
    return said


# -- a run that reads everything -------------------------------------------------

def test_a_run_saves_letters_and_message_pdfs_each_with_its_own_bytes(home):
    home.bank.rows = [
        letter("D1"),
        message("M1", attachments=[inline("F1"), {"name": "foto.jpg", "contentFile": "/9j/4AAQ"},
                                   linked("M1", "Brief.pdf")]),
        message("T1", attachments=[]),
    ]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["D1", "F1", "fileM1"]
    assert sorted(home.held().values()) == ["D1", "F1", "fileM1"]
    assert "1 message attachment(s) are not PDFs" in said
    assert "1 message(s) have no attachment" in said
    assert home.listed_whole()
    # The portal's own set-up ran, and only GETs were sent (Bank.answer).
    assert home.page.evaluate("window.__clientSetUp") >= 1


def test_a_second_run_asks_for_no_message_it_has_read_and_still_lists_them(home):
    """MAJOR 2. Every list read asked for every message's detail, a GET
    whose effect on read status is unmeasured, on every run."""
    home.bank.rows = [message("M2", attachments=[inline("F2")]),
                      message("M1", attachments=[inline("F1"), inline("G1")]),
                      letter("D1")]
    assert home.run_all()[0] == 0
    # Each listed once, and each inline PDF's own download reads its
    # message again, a document not saved yet.
    assert sorted(home.details()) == ["detail:M1"] * 3 + ["detail:M2"] * 2
    known = len(home.store("discovery.json"))
    home.bank.asked = []
    code, said = home.run_all()
    assert code == 0
    assert home.details() == []
    assert home.bank.fetched == []
    assert len(home.store("discovery.json")) == known == 4
    # A new message is the only one asked for.
    home.bank.rows.insert(0, message("M3", attachments=[inline("F3")]))
    home.bank.asked = []
    assert home.run_all()[0] == 0
    assert home.details() == ["detail:M3", "detail:M3"]
    assert home.on_disk() == ["D1", "F1", "F2", "F3", "G1"]


def test_message_details_are_asked_one_at_a_time_with_a_pause_between(home, monkeypatch):
    paused = []
    monkeypatch.setattr(site, "_pause", lambda config: paused.append(home.details()[:]))
    home.bank.rows = [message("M%d" % n, attachments=[inline("F%d" % n)]) for n in range(3)]
    assert home.run("--discover")[0] == 0
    assert paused == [["detail:M0"], ["detail:M0", "detail:M1"]]


def test_the_pause_is_half_the_wait_between_downloads(monkeypatch):
    waited = []
    monkeypatch.setattr(site.time, "sleep", waited.append)
    for _ in range(50):
        site._pause({"delay_min_seconds": 2.5, "delay_max_seconds": 5.0})
    assert all(1.25 <= w <= 2.5 for w in waited) and len(waited) == 50
    assert min(waited) < 2.0


def test_a_message_with_one_pdf_saved_and_one_failed_saves_the_other_next_run(home):
    home.bank.rows = [message("M1", attachments=[linked("M1", "Brief.pdf"), inline("G1")])]
    home.bank.refuse = {"fileM1": 500}
    code, _said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["G1"]
    home.bank.refuse = {}
    home.bank.asked = []
    code, _said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["G1", "fileM1"]
    # Listed from what was kept, so no detail was asked to list it.
    assert home.details() == []


# -- what a message holds is never left out quietly -------------------------------

def test_a_detail_with_no_attachments_list_fails_loudly_and_is_asked_again(home):
    """MAJOR 3. A detail with no attachments key read as a message with no
    attachment, and its statement was gone from a list called whole."""
    home.bank.rows = [message("M1", attachments=None), letter("D1")]
    code, said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["D1"]
    assert home.states()["message:M1"] == "Failed"
    assert "1 message attachment(s) could not be read" in said
    assert "M1" not in home.store("message-attachments.json")
    home.bank.rows[0]["attachments"] = [inline("F1")]
    home.bank.asked = []
    code, _said = home.run_all()
    # Listed, then read again for its PDF.
    assert home.details() == ["detail:M1", "detail:M1"]
    assert "F1" in home.on_disk()
    # The row that failed is gone from the list, and says so, as any
    # document gone from the list does.
    assert code == 1
    notes = [rec.get("notes", "") for rec in home.store("progress.json").values()]
    assert any("no longer shows this document" in n for n in notes)


def test_a_detail_whose_attachments_are_null_is_a_message_without_one(home):
    home.bank.rows = [message("M1", attachments=NULL), letter("D1")]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["D1"]
    assert "1 message(s) have no attachment" in said
    home.bank.asked = []
    assert home.run_all()[0] == 0
    assert home.details() == []


@pytest.mark.parametrize("attachment,saved,refused", [
    # A PDF by its bytes, whatever its name says.
    (inline("F1", name="Kontoauszug"), ["F1"], 0),
    (inline("F1", name="Kontoauszug.PDF "), ["F1"], 0),
    # A file link with a name that says no kind is taken by its bytes.
    (linked("M1", "Kontoauszug"), ["fileM1"], 0),
    # No name, or named a PDF and its bytes are not one.
    (dict(inline("F1"), name=""), [], 1),
    ({"name": "Brief.pdf", "contentFile": "/9j/4AAQ"}, [], 1),
    ({"name": "Brief", "contentFile": ""}, [], 1),
])
def test_an_attachment_is_a_pdf_by_its_bytes_or_fails_loudly(home, attachment, saved, refused):
    home.bank.rows = [message("M1", attachments=[attachment])]
    code, said = home.run_all()
    assert home.on_disk() == saved
    assert code == (1 if refused else 0)
    assert (("%d message attachment(s) could not be read" % refused) in said) is bool(refused)


def test_a_named_photo_is_counted_and_never_fetched(home):
    home.bank.rows = [message("M1", attachments=[linked("M1", "foto.jpg")])]
    code, said = home.run_all()
    assert code == 0
    assert home.bank.fetched == []
    assert "1 message attachment(s) are not PDFs" in said


# -- the list is whole or it is not called whole --------------------------------

def on_the_day(monkeypatch, today=date(2026, 12, 7)):
    """The app's own periods as a run on `today` reads them, in windows of
    the app's own length."""
    monkeypatch.setattr(site, "_archive_periods", lambda: ARCHIVE_PERIODS(today))
    monkeypatch.setattr(site, "_LONGEST_DAYS", LONGEST_DAYS)


def listed_letters(home) -> list:
    return sorted(row["item_id"] for row in site.collect_documents(home.page, details=False))


def test_archive_keeps_filters_on_page_two_and_reads_past_an_empty_half_year(home, monkeypatch):
    """MelleD's #209. The list without dates held only its newest messages,
    and a later page must keep the period's dates."""
    on_the_day(monkeypatch)
    home.bank.empty_as_no_content = True
    home.bank.rows = [letter("D%02d" % n, day="2026-09-01") for n in range(21)] + [
        letter("OLD", day="2025-09-09")]
    assert len(listed_letters(home)) == 22
    newest = ("2026-07-01", "2026-12-07")
    assert home.bank.archive_queries[:5] == [
        (*newest, "000000000-0"), (*newest, "K20"),
        ("2026-01-01", "2026-07-01", "000000000-0"),
        ("2025-10-01", "2026-01-01", "000000000-0"), ("2025-07-01", "2025-10-01", "000000000-0")]


def marconi(name, subject="Mitteilung", day="2031-02-02", doc=""):
    """A MARCONI row, whose document id may be empty (#292)."""
    return dict(letter(name, subject, day), origin="MARCONI", document={"id": doc})


def test_a_marconi_row_is_reported_for_manual_download(home):
    home.bank.rows = [letter("D1"), marconi("D2")]
    code, said = home.run("--discover")
    assert code == 0
    assert "1 document(s) in the BBVA Postfach are of a kind PaperPull does not download" in said
    assert "2031-02-02 Mitteilung" in said
    assert len(home.store("discovery.json")) == 1
    assert home.bank.fetched == []


def test_a_run_names_each_marconi_row_fetches_none_and_does_not_fail(home):
    """MARCONI rows have no PDF address PaperPull has seen work, so none is
    asked for, even one that carries a document id, and none is guessed.
    Each is named by date and subject, and a run that saved everything else
    ends well."""
    home.bank.rows = [letter("D1", day="2031-03-03"),
                      marconi("MA", "Depotmitteilung", day="2031-02-02", doc="MDOC1"),
                      marconi("MB", "Steuerbescheinigung", day="2030-05-05")]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["D1"]
    assert home.bank.fetched == ["D1"]
    assert home.details() == []
    assert "2 document(s) in the BBVA Postfach are of a kind PaperPull does not download" in said
    assert said.index("2031-02-02 Depotmitteilung") < said.index("2030-05-05 Steuerbescheinigung")
    assert set(home.states()) == {"document:D1"}
    assert home.listed_whole()


def test_the_run_summary_counts_the_marconi_rows_left_for_download_by_hand(home):
    home.bank.rows = [letter("D1", day="2031-03-03"), marconi("MA", day="2031-02-02"),
                      marconi("MB", day="2030-05-05")]
    assert home.run_all()[0] == 0
    summary = (home.out / "run-summary.txt").read_text(encoding="utf-8")
    assert "Left for download by hand: 2" in summary


def test_a_marconi_row_with_no_date_or_no_subject_is_named_and_sorts_last(home):
    """A row with no date this app can read is still named, after every
    dated one, and a row with no subject says so."""
    # The one period of these tests returns every row, an undated one too.
    home.bank.dated = None
    home.bank.rows = [letter("D1", day="2031-03-03"),
                      marconi("MA", "Ohne Datum", day=""),
                      marconi("MB", "", day="2030-05-05"),
                      marconi("MC", "Neu", day="2031-02-02")]
    code, said = home.run("--discover")
    assert code == 0
    assert "3 document(s) in the BBVA Postfach are of a kind PaperPull does not download" in said
    named = said[said.index("yourself."):]
    assert named.index("2031-02-02 Neu") < named.index("2030-05-05 (no subject)") < named.index(
        "(no date) Ohne Datum")


def test_a_marconi_subject_is_printed_without_control_or_bidi_characters(home):
    home.bank.rows = [marconi("MA", "Konto\x1b[2J‮auszug​\nneu", day="2031-02-02")]
    home.capsys.readouterr()
    site._cache = None
    site._summary = {}
    assert docs.main(["--config", str(home.cfg), "--discover"]) == 0
    out = home.capsys.readouterr().out
    assert "\x1b" not in out and "‮" not in out and "​" not in out
    assert "2031-02-02  Konto [2J auszug neu" in out


def test_a_run_for_one_year_names_the_marconi_rows_of_that_year(home):
    home.bank.rows = [letter("D1", day="2031-03-03"), marconi("MA", "Neu", day="2031-02-02"),
                      marconi("MB", "Alt", day="2030-05-05")]
    code, said = home.run("--discover", "--year", "2031")
    assert code == 0
    assert "2031-02-02 Neu" in said and "Alt" not in said


# -- the windows a half-year is read in (#292) ------------------------------------

def test_a_bank_that_refuses_a_half_year_over_181_days_is_read_whole(home, monkeypatch):
    """MelleD's #292. BBVA refused a list request spanning a 184-day second
    half-year, and 0.74.0 stopped with no document listed."""
    on_the_day(monkeypatch)
    home.bank.longest = 181
    home.bank.empty_as_no_content = True
    home.bank.rows = [letter("A", day="2026-11-02"), letter("B", day="2025-11-03"),
                      letter("C", day="2025-08-04"), letter("D", day="2024-02-05"),
                      letter("E", day="2022-09-06")]
    code, said = home.run("--discover")
    assert code == 0, said
    assert len(home.store("discovery.json")) == 5
    assert all((date.fromisoformat(end) - date.fromisoformat(start)).days <= 181
               for start, end, _key in home.bank.archive_queries)
    assert home.listed_whole()


# Every day a window or a half-year meets the next on a run of 2026-12-07,
# and the day either side. A second half-year is read in windows meeting on
# 1 October, a leap first half-year in windows meeting on 1 April.
EDGES = ["2026-07-02", "2026-07-01", "2026-06-30", "2026-01-02", "2026-01-01", "2025-12-31",
         "2025-10-02", "2025-10-01", "2025-09-30", "2025-07-01", "2025-06-30",
         "2024-10-01", "2024-09-30", "2024-07-01", "2024-06-30", "2024-04-02", "2024-04-01",
         "2024-03-31", "2024-01-01", "2023-12-31"]


@pytest.mark.parametrize("dated", ["inclusive", "exclusive"])
def test_a_message_on_any_window_edge_is_listed_once(home, monkeypatch, dated):
    on_the_day(monkeypatch)
    home.bank.longest = 181
    home.bank.dated = dated
    home.bank.rows = [letter("E" + day, day=day) for day in EDGES]
    assert listed_letters(home) == sorted("document:E" + day for day in EDGES)
    windows = sorted({(start, end) for start, end, _key in home.bank.archive_queries},
                     reverse=True)
    # The windows meet end to end, each older one ending on the day the
    # newer one starts, and the second half-years and 2024's first are
    # each read in two.
    assert all(older[1] == newer[0] for newer, older in zip(windows, windows[1:]))
    assert {("2025-10-01", "2026-01-01"), ("2025-07-01", "2025-10-01"),
            ("2024-04-01", "2024-07-01"), ("2024-01-01", "2024-04-01"),
            ("2026-01-01", "2026-07-01")} <= set(windows)


@pytest.mark.parametrize("dated", ["inclusive", "exclusive"])
def test_a_newest_half_year_read_on_31_december_is_read_in_two(home, monkeypatch, dated):
    on_the_day(monkeypatch, today=date(2026, 12, 31))
    home.bank.longest = 181
    home.bank.dated = dated
    # Not today itself, which a bank that ends a window before its last
    # day leaves to the next run (README).
    days = ["2026-12-30", "2026-10-01", "2026-09-30", "2026-09-29", "2026-07-01", "2026-06-30"]
    home.bank.rows = [letter("E" + day, day=day) for day in days]
    assert listed_letters(home) == sorted("document:E" + day for day in days)
    assert home.bank.archive_queries[0] == ("2026-09-30", "2026-12-31", "000000000-0")


def test_a_half_year_past_five_years_with_messages_in_its_older_window_alone_reads_on(
        home, monkeypatch):
    """The newer window of a half-year past the five years is empty and its
    older one is not. The half-year holds messages, so every older one is
    read, and the one after it that holds messages too."""
    on_the_day(monkeypatch, today=date(2027, 6, 15))
    home.bank.longest = 181
    home.bank.rows = [letter("NEW", day="2027-05-05"), letter("OLD", day="2021-08-08"),
                      letter("OLDER", day="2019-08-08")]
    assert listed_letters(home) == ["document:NEW", "document:OLD", "document:OLDER"]
    assert min(start for start, _end, _key in home.bank.archive_queries) == "2002-01-01"


def test_a_half_year_past_five_years_with_messages_in_its_newer_window_alone_reads_on(
        home, monkeypatch):
    """The mirror. A half-year's messages are counted across both its
    windows, so an empty older window after a newer one with messages does
    not call the half-year empty and end the read (review of #292)."""
    on_the_day(monkeypatch, today=date(2027, 6, 15))
    home.bank.longest = 181
    home.bank.rows = [letter("NEW", day="2027-05-05"), letter("OLD", day="2021-11-11"),
                      letter("OLDER", day="2019-08-08")]
    assert listed_letters(home) == ["document:NEW", "document:OLD", "document:OLDER"]


def test_a_message_repeated_by_windows_that_do_not_meet_on_its_day_stops(home, monkeypatch):
    """Two windows of one half-year share 1 October alone, so a message they
    both return from another day is a bank that did not filter by these
    dates."""
    on_the_day(monkeypatch)
    home.bank.longest = 181
    home.bank.rows = [letter("D1", day="2025-11-11")]
    real = home.bank._list

    def leaky(route, query):
        # The older window of 2025's second half also returns D1.
        if query.get("fromSentDate") == ["2025-07-01"]:
            home.bank.dated = None
            try:
                return real(route, query)
            finally:
                home.bank.dated = "inclusive"
        return real(route, query)

    monkeypatch.setattr(home.bank, "_list", leaky)
    said = discover_stops(home)
    assert "repeated a message" in home.why


# -- what an HTTP 204 means (#292) -------------------------------------------------

def test_a_204_on_a_later_page_of_a_window_stops_the_list(home, monkeypatch):
    """A 204 is an empty list only on the first page of a dated window. On a
    later page the list would end partway, unproven."""
    on_the_day(monkeypatch)
    home.bank.longest = 181
    home.bank.rows = [letter("D%02d" % n, day="2026-09-01") for n in range(21)]
    home.bank.no_content = lambda query: query["paginationKey"][0] != "000000000-0"
    said = discover_stops(home)
    assert "did not return the requested data" in home.why


def test_a_204_to_the_undated_list_proving_a_session_stops(home):
    """After a message's detail did not answer, the undated first page
    proves the session. A 204 there is no list."""
    home.bank.rows = [message("M1", attachments=[inline("F1")])]
    home.bank.refuse = {"detail:M1": 500}
    home.bank.no_content = lambda query: "fromSentDate" not in query
    said = discover_stops(home)
    assert "did not return the requested data" in home.why


def test_no_list_request_narrows_the_postfach_by_participant(home, monkeypatch):
    """A participant filter could leave out a co-holder's or an authorized
    person's documents, so a list request carries only its dates."""
    on_the_day(monkeypatch)
    home.bank.rows = [letter("D1", day="2026-11-02"), letter("D2", day="2026-03-03")]
    assert listed_letters(home) == ["document:D1", "document:D2"]
    keys = {key for query in home.bank.queries for key in query}
    assert keys <= {"customerId", "paginationKey", "pageSize", "fromSentDate", "toSentDate"}


def test_a_message_past_five_years_has_every_older_half_year_read(home, monkeypatch):
    """A cap at five years left an older archive out without a word. A
    half-year past the five that holds messages says the bank kept more, so
    every older one is read, a quiet one between too."""
    on_the_day(monkeypatch)
    home.bank.rows = [letter("NEW", day="2026-11-02"), letter("OLD", day="2021-03-03"),
                      letter("OLDER", day="2020-10-10"), letter("GAP", day="2010-10-10")]
    assert listed_letters(home) == ["document:GAP", "document:NEW", "document:OLD",
                                    "document:OLDER"]
    assert min(start for start, _end, _key in home.bank.archive_queries) == "2001-01-01"


def test_the_read_ends_at_the_first_empty_half_year_past_five_years(home, monkeypatch):
    """Every half-year of the five is read, an empty one too, and the first
    one past them that holds nothing ends the read."""
    on_the_day(monkeypatch)
    home.bank.rows = [letter("NEW", day="2026-11-02"), letter("FIVE", day="2021-12-15")]
    assert listed_letters(home) == ["document:FIVE", "document:NEW"]
    starts = [start for start, _end, key in home.bank.archive_queries if key == "000000000-0"]
    assert starts[-1] == "2021-01-01"
    assert all((date.fromisoformat(end) - date.fromisoformat(start)).days <= 181
               for start, end, _ in home.bank.archive_queries)


@pytest.mark.parametrize("today,newest,last_retained", [
    (date(2026, 1, 1), ("2026-01-01", "2026-01-01"), ("2021-01-01", "2021-07-01")),
    (date(2026, 6, 30), ("2026-01-01", "2026-06-30"), ("2021-01-01", "2021-07-01")),
    (date(2026, 7, 1), ("2026-07-01", "2026-07-01"), ("2021-07-01", "2022-01-01")),
    (date(2026, 12, 31), ("2026-07-01", "2026-12-31"), ("2021-07-01", "2022-01-01")),
    (date(2028, 2, 29), ("2028-01-01", "2028-02-29"), ("2023-01-01", "2023-07-01")),
])
def test_the_half_years_meet_end_to_end_from_any_day(today, newest, last_retained):
    periods = ARCHIVE_PERIODS(today)
    assert periods[0] == (*newest, True)
    # Each older half-year ends on the day the newer one starts.
    assert all(older[1] == newer[0] for newer, older in zip(periods, periods[1:]))
    retained = [p[:2] for p in periods if p[2]]
    assert retained[-1] == last_retained
    assert all(p[2] for p in periods[:len(retained)])
    # Five years back from the 1st of today's month, and no further.
    oldest = date(today.year - 5, today.month, 1).isoformat()
    assert retained[-1][0] <= oldest < retained[-1][1]
    assert periods[-1][0] == "%d-01-01" % (today.year - 25)


def test_an_archive_that_reaches_the_oldest_period_read_stops_the_list(home, monkeypatch):
    """Messages in every half-year down to the oldest one the app reads say
    nothing of what is older, so the list is not called whole."""
    on_the_day(monkeypatch)
    home.bank.rows = [letter("D%d%d" % (year, half), day="%d-%s" % (year, ("03-03", "09-09")[half]))
                      for year in range(2026, 2000, -1) for half in (1, 0)]
    said = discover_stops(home)
    assert "goes back further" in home.why


def test_a_message_sent_on_a_periods_last_day_is_listed_when_the_bank_ends_before_it(
        home, monkeypatch):
    """A bank that reads toSentDate as that day's midnight left out every
    message sent on a half-year's last day, on every run."""
    on_the_day(monkeypatch)
    home.bank.dated = "exclusive"
    home.bank.rows = [letter("D1", day="2026-12-01"), letter("D2", day="2026-06-30"),
                      letter("D3", day="2025-12-31"), letter("D4", day="2025-06-30")]
    assert listed_letters(home) == ["document:D1", "document:D2", "document:D3", "document:D4"]


def test_a_message_on_the_day_two_periods_share_is_listed_once(home, monkeypatch):
    on_the_day(monkeypatch)
    home.bank.rows = [letter("D1", day="2026-07-01"),
                      message("M1", day="2026-01-01T09:15:00Z", attachments=[inline("F1")]),
                      letter("D3", day="2025-07-01")]
    code, _said = home.run("--discover")
    assert code == 0
    assert home.listed_whole()
    assert len(home.store("discovery.json")) == 3


def test_a_bank_that_ignores_the_dates_stops_the_list(home, monkeypatch):
    on_the_day(monkeypatch)
    home.bank.dated = None
    home.bank.rows = [letter("D1", day="2026-11-02"), letter("D2", day="2026-03-03")]
    said = discover_stops(home)
    assert "repeated a message" in home.why


@pytest.mark.parametrize("refused", ["2024-01-01", "2021-01-01"])
def test_a_period_that_will_not_load_is_never_read_as_empty(home, monkeypatch, refused):
    """One of the five years, and the first past them, whose emptiness
    would end the read."""
    on_the_day(monkeypatch)
    home.bank.rows = [letter("D1", day="2026-11-02"), letter("D2", day="2024-03-03")]
    home.bank.refuse_from = refused
    said = discover_stops(home)
    assert "could not be read whole" in said


def test_a_list_of_two_pages_is_read_to_its_end(home):
    """The contributor's own shape, 26 documents on two pages."""
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(26)]
    code, _said = home.run("--discover")
    assert code == 0
    assert len(home.store("discovery.json")) == 26
    assert home.bank.asked.count("list") == 2
    # Then the period past it, empty, which ends the read.
    assert home.bank.probes == 1
    assert home.listed_whole()


@pytest.mark.parametrize("count", [0, 6])
def test_a_short_page_with_no_next_page_is_the_whole_list(home, count):
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(count)]
    code, _said = home.run("--discover")
    assert code == 0
    assert len(home.store("discovery.json")) == count
    assert home.listed_whole()


@pytest.mark.parametrize("paging,count", [
    # MAJOR 4. A full page with no next page was read as the last.
    ("none", 20), ("none", 26), ("renamed", 26),
    # A page longer than asked for with no next page, and the same page again.
    ("long", 26), ("repeat", 26),
    # A next page on another host, never asked for.
    ("foreign", 26),
])
def test_a_list_whose_end_is_not_known_stops(home, paging, count):
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(count)]
    home.bank.paging = paging
    said = discover_stops(home)
    assert "could not be read whole" in said
    assert home.bank.elsewhere == []


@pytest.mark.parametrize("tamper", [
    # Another customer, another date, a key twice and a key of its own.
    lambda url: url.replace("customerId=" + CUSTOMER, "customerId=C0000002"),
    lambda url: url + "&toSentDate=2030-01-01",
    lambda url: url + "&pageSize=20",
    lambda url: url + "&participants.participantType=HOLDER",
], ids=["customer", "date", "repeated_key", "extra_key"])
def test_a_next_page_that_changes_the_query_stops_the_list(home, tamper):
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(26)]
    home.bank.next_tamper = tamper
    said = discover_stops(home)
    assert "unexpected address" in home.why
    # Never asked for.
    assert home.bank.asked.count("list") == 1


def test_a_next_page_that_names_the_same_dates_is_read(home):
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(26)]
    home.bank.next_tamper = lambda url: url + "&fromSentDate=%s&toSentDate=%s" % WIDE[0][:2]
    assert home.run("--discover")[0] == 0
    assert len(home.store("discovery.json")) == 26
    # The second page carries the half-year's dates once each.
    second = [q for q in home.bank.queries if q["paginationKey"] == ["K20"]]
    assert [(q["fromSentDate"], q["toSentDate"]) for q in second] == [
        ([WIDE[0][0]], [WIDE[0][1]])]


def test_half_years_are_asked_apart_and_pages_of_one_together(home, monkeypatch):
    """No burst of list requests, a wait before each half-year after the
    first and none between the pages of one."""
    monkeypatch.setattr(site, "_PERIOD_GAP_MS", (600, 600))
    home.bank.rows = [letter("D%02d" % n, "Kontoauszug %d" % n) for n in range(26)]
    assert len(listed_letters(home)) == 26
    times = home.bank.times
    assert [(start, key) for start, key, _t in times] == [
        (WIDE[0][0], "000000000-0"), (WIDE[0][0], "K20"), (WIDE[1][0], "000000000-0")]
    assert times[1][2] - times[0][2] < 0.5
    assert times[2][2] - times[1][2] >= 0.55


def test_a_message_listed_twice_stops_the_list(home):
    home.bank.rows = [letter("D%02d" % n) for n in range(25)]
    home.bank.rows[22] = dict(home.bank.rows[3])
    discover_stops(home)


def test_more_than_one_customer_stops_the_list(home):
    """One sign-in may hold several customers, and only the first was read."""
    home.bank.customers = [CUSTOMER, "C0000002"]
    home.bank.rows = [letter("D1")]
    home.open()
    said = discover_stops(home)
    assert "more than one customer" in home.why


@pytest.mark.parametrize("modules", [
    {"/js/icon-grT3st.js": CLIENT_JS, "/js/icon-grOth3r.js": OTHER_JS},
    {"/js/icon-grT3st.js": RENAMED_JS},
])
def test_a_client_chunk_that_is_not_the_one_mapped_stops_the_list(home, modules):
    home.bank.modules = modules
    home.bank.rows = [letter("D1")]
    home.open()
    said = discover_stops(home)
    assert "client is unavailable" in home.why
    assert "list" not in home.bank.asked


def test_a_list_that_answers_500_stops_the_listing(home):
    home.bank.rows = [message("M1", attachments=[inline("F1")]), letter("D1")]
    home.bank.refuse = {"list": 500}
    discover_stops(home)


def test_a_list_that_stops_while_documents_download_stops_the_run_once(home):
    home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    home.run("--discover")
    assert home.listed_whole()
    home.bank.refuse = {"list": 500}
    with pytest.raises(ListNotRead):
        home.run("--resume")
    assert home.bank.fetched == []
    assert home.store("progress.json") == {}


# -- one document that will not download ----------------------------------------

@pytest.mark.parametrize("how", ["http_500", "not_a_pdf"])
def test_one_document_without_a_pdf_fails_alone_and_the_run_goes_on(home, how):
    home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    if how == "http_500":
        home.bank.refuse = {"D2": 500}
    else:
        home.bank.not_pdf = {"D2"}
    code, said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["D1"]
    assert home.states() == {"document:D2": "Failed", "document:D1": "Completed"}
    assert "Nothing was saved, and the next run tries it again" in said
    home.bank.refuse, home.bank.not_pdf = {}, set()
    assert home.run_all()[0] == 0
    assert home.on_disk() == ["D1", "D2"]


def test_a_signed_out_answer_stops_the_run_with_nothing_recorded_against_it(home):
    home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    home.run("--discover")
    home.bank.signs_out = "all"
    with pytest.raises(SystemExit) as stop:
        home.run("--resume")
    assert stop.value.code == 0
    assert home.bank.fetched == []
    assert home.on_disk() == []
    assert "Completed" not in home.states().values()


def test_a_sign_in_page_in_place_of_a_pdf_stops_the_run_when_the_list_answers_signed_out(home):
    home.bank.rows = [letter("D3", "Kontoauszug 3", "2031-04-02"),
                      letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    home.run("--discover")
    home.bank.signs_out = "D3"
    with pytest.raises(SystemExit) as stop:
        home.run("--resume")
    assert stop.value.code == 0
    said = " ".join(home.capsys.readouterr().out.split())
    assert "Your session has expired" in said
    assert home.bank.fetched == ["D3"]
    assert home.on_disk() == []
    assert set(home.states().values()) <= {"Discovered"}


# -- each document's own bytes ----------------------------------------------------

def test_two_statements_alike_keep_their_own_bytes_when_the_list_turns_round(home):
    """Two accounts' statements of one day carry one subject, and the
    Postfach names no account, so they are told apart by their ids."""
    home.bank.rows = [letter("K1"), letter("K2")]
    home.bank.not_pdf = {"K2"}
    home.run_all()
    assert home.on_disk() == ["K1"]
    home.bank.not_pdf = set()
    home.bank.rows.reverse()
    home.run_all()
    assert home.on_disk() == ["K1", "K2"]
    assert sorted(home.held().values()) == ["K1", "K2"]
    assert len({p.name for p in home.out.rglob("*.pdf")}) == 2


def test_a_held_message_beside_a_new_look_alike_keeps_its_number(home):
    """F1 of the plan. A remembered message is still listed, so a new one
    alike takes the next number, never the saved one's."""
    home.bank.rows = [message("M1", attachments=[inline("F1", "Brief.pdf")])]
    home.run_all()
    home.bank.rows.insert(0, message("M2", attachments=[inline("F2", "Brief.pdf")]))
    code, _said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["F1", "F2"]
    assert sorted(home.held().values()) == ["F1", "F2"]


# -- dates --------------------------------------------------------------------------

def test_a_message_sent_after_midnight_in_berlin_is_filed_under_that_day(home):
    home.bank.rows = [message("M1", day="2031-02-28T23:30:00Z", attachments=[inline("F1")])]
    home.run_all()
    dates = {rec["date"] for rec in home.store("discovery.json").values()}
    assert dates == {"2031-03-01"}
    assert [p.name[:10] for p in home.out.rglob("*.pdf")] == ["2031-03-01"]


# -- the sign-in -----------------------------------------------------------------

@pytest.mark.parametrize("status,claims", [(200, True), (401, False), (500, False)])
def test_login_says_success_only_when_the_list_answers(home, status, claims):
    home.bank.rows = [letter("D1"), message("M1", attachments=[inline("F1")])]
    if status != 200:
        home.bank.refuse = {"list": status}
    code, said = home.run("--login")
    assert code == 0
    assert ("Success" in said) is claims
    # The list alone proves the session, so no message is asked for.
    assert home.details() == []


# -- the review of 37423136 (review-218-final.md), its probes as tests -------------

@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_pdf_fails_alone_when_the_list_still_answers(home, status):
    """F1, probe P1. A 401 or 403 on one PDF stopped every run as signed
    out, and runs go newest first, so nothing older was ever saved."""
    home.bank.rows = [letter("D3", "Kontoauszug 3", "2031-04-02"),
                      letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    home.bank.refuse = {"D3": status}
    code, said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["D1", "D2"]
    assert home.states()["document:D3"] == "Failed"
    assert "Your session has expired" not in said


def test_a_refused_inline_pdf_fails_alone_when_the_list_still_answers(home):
    """F1. The download of an inline PDF reads its message again, and a 403
    there is that document's refusal."""
    home.bank.rows = [message("M1", attachments=[inline("F1")]), letter("D1")]
    assert home.run("--discover")[0] == 0
    home.bank.refuse = {"detail:M1": 403}
    code, _said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["D1"]
    assert home.states()["message:M1:0"] == "Failed"


@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_a_detail_that_will_not_answer_is_that_messages_row_and_the_rest_goes_on(home, status):
    """F1 and F5, probes P4 and P5. One detail answering anything but 200
    stopped the whole listing on every run, a 401 or 403 as signed out."""
    home.bank.rows = [message("M1", attachments=[inline("F1")]), letter("D1")]
    home.bank.refuse = {"detail:M1": status}
    code, said = home.run_all()
    assert code == 1
    assert home.on_disk() == ["D1"]
    assert home.states()["message:M1"] == "Failed"
    assert "1 message attachment(s) could not be read" in said
    assert home.listed_whole()
    assert "M1" not in home.store("message-attachments.json")
    # It answers again, and the next run asks for it and saves its PDF.
    home.bank.refuse = {}
    home.bank.asked = []
    home.run_all()
    assert "detail:M1" in home.details()
    assert "F1" in home.on_disk()


def test_a_detail_refused_because_the_session_ended_stops_as_signed_out(home):
    """F1. After a detail is refused the list is read again, and a list
    that answers signed out stops the run, with nothing recorded."""
    home.bank.rows = [message("M1", attachments=[inline("F1")]), letter("D1")]
    home.bank.signs_out = "detail:M1"
    with pytest.raises(SystemExit) as stop:
        home.run_all()
    assert stop.value.code == 0
    said = " ".join(home.capsys.readouterr().out.split())
    assert "signed out" in said
    assert home.on_disk() == []
    assert home.store("discovery.json") == {}


def test_a_remembered_link_that_moved_is_asked_for_again_after_it_fails(home):
    """F2, probe P2. What was kept of a message was never refreshed, so a
    link the bank moved failed that document on every run."""
    home.bank.rows = [message("M1", attachments=[linked("M1", "Brief.pdf")]),
                      message("M2", attachments=[linked("M2", "Zinsen.pdf")]), letter("D1")]
    assert home.run("--discover")[0] == 0
    home.bank.rows[0]["attachments"] = [linked("M1new", "Brief.pdf")]
    home.bank.refuse = {"fileM1": 404}
    home.bank.asked = []
    code, _said = home.run_all()
    assert code == 1
    # Forgotten when it failed, so the next list read asked for it again
    # and kept what the bank names now.
    assert "detail:M1" in home.details()
    kept = home.store("message-attachments.json")
    assert kept["M1"]["attachments"][0]["file"] == "/announcements/V01/M1new/pdf/"
    # Everything else stays remembered, never asked again.
    assert "M2" in kept and "detail:M2" not in home.details()
    code, _said = home.run_all()
    assert code == 0
    assert "fileM1new" in home.on_disk()


def test_a_remembered_attachment_renamed_is_asked_for_again_after_it_fails(home):
    """F2, probe P7."""
    home.bank.rows = [message("M1", attachments=[inline("F1", "Brief.pdf")])]
    assert home.run("--discover")[0] == 0
    home.bank.rows[0]["attachments"] = [inline("F1", "Brief_2031.pdf")]
    code, _said = home.run_all()
    assert code == 1
    assert home.on_disk() == []
    code, _said = home.run_all()
    assert home.on_disk() == ["F1"]


@pytest.mark.parametrize("damaged", [
    "/elsewhere/M1/pdf/",
    # r1, a trailing newline passed Python's $ and stopped every list in
    # the page.
    "/announcements/V01/M1/pdf/\n",
    # Not the one canonical path this app keeps, so read again.
    "https://de-net.bbva.com/announcements/V01/M1/pdf/",
])
def test_a_remembered_link_of_another_shape_is_asked_for_again(home, damaged):
    """N6. A kept link that is not a message PDF's shape (a hand edit, a
    damaged file) stopped every list. It is asked for again instead."""
    home.bank.rows = [message("M1", attachments=[linked("M1", "Brief.pdf")])]
    assert home.run("--discover")[0] == 0
    path = home.out / "message-attachments.json"
    kept = json.loads(path.read_text(encoding="utf-8"))
    kept["M1"]["attachments"][0]["file"] = damaged
    path.write_text(json.dumps(kept), encoding="utf-8")
    home.bank.asked = []
    code, _said = home.run_all()
    assert code == 0
    assert home.details() == ["detail:M1"]
    assert home.on_disk() == ["fileM1"]


def _five_years(home):
    home.bank.rows = [message("M%d" % n, day="20%02d-03-02" % (24 - n),
                              attachments=[inline("F%d" % n)]) for n in range(5)]


def _pilot_of(home, count):
    home.config["pilot_count"] = count
    home.cfg.write_text(json.dumps(home.config), encoding="utf-8")


def test_a_pilot_of_one_year_opens_only_that_years_messages(home):
    """F3, probe P6. A Pilot of one document for 2024 opened all five
    messages of 2020 to 2024."""
    _five_years(home)
    _pilot_of(home, 1)
    home.run("--pilot", "--year", "2023")
    assert sorted(set(home.details())) == ["detail:M1"]
    assert home.on_disk() == ["F1"]


def test_a_pilot_opens_only_the_messages_its_newest_documents_need(home):
    _five_years(home)
    _pilot_of(home, 2)
    home.run("--pilot")
    assert sorted(set(home.details())) == ["detail:M0", "detail:M1"]
    assert home.on_disk() == ["F0", "F1"]
    # Not listed whole, so a full run lists the rest and saves them.
    assert not home.listed_whole()
    home.bank.asked = []
    assert home.run_all()[0] == 0
    assert sorted(set(home.details())) == ["detail:M2", "detail:M3", "detail:M4"]
    assert home.on_disk() == ["F0", "F1", "F2", "F3", "F4"]
    assert home.listed_whole()


def test_a_pilot_whose_letters_are_newer_opens_no_message(home):
    home.bank.rows = [letter("D1", day="2031-05-02")] + [
        message("M%d" % n, day="2030-0%d-02" % (n + 1), attachments=[inline("F%d" % n)])
        for n in range(3)]
    _pilot_of(home, 1)
    home.run("--pilot")
    assert home.details() == []
    assert home.on_disk() == ["D1"]


def test_diagnose_opens_no_message(home):
    """F3. Diagnose read every message's detail and wrote what it named."""
    _five_years(home)
    home.bank.rows.append(letter("D1"))
    home.run("--diagnose")
    assert home.details() == []
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    assert report["messages_not_opened"] == 5
    assert report["collected"] == 1


# -- the review of the repairs (review-218-repairs.md) ------------------------------

def _lists(home):
    return sum(1 for a in home.bank.asked if a == "list")


def _many_remembered(home, count=25):
    """Messages on as many days, two list pages, each read once by a
    Discover so every later list read needs no detail."""
    home.bank.rows = [message("M%02d" % n, day="2031-%02d-%02d" % (12 - n // 28, 28 - n % 28),
                              attachments=[linked("M%02d" % n, "Brief.pdf")])
                      for n in range(count)]
    assert home.run("--discover")[0] == 0
    home.bank.asked = []


def test_a_failed_download_reads_the_list_again_once_not_once_a_document(home):
    """M1. A read for one day left every other day unasked, so after one
    failed download each later document read the whole list again (51 list
    requests where 4 do)."""
    _many_remembered(home)
    home.bank.refuse = {"fileM00": 500}
    code, _said = home.run_all()
    assert code == 1
    assert len(home.on_disk()) == 24
    # Two pages to list, the first page to prove the session after the
    # failure, and two pages read again once.
    assert _lists(home) <= 5


def test_a_listing_past_two_minutes_is_read_again_once(home, monkeypatch):
    """M1. The same once the listing ages past 120 seconds, as a long run
    does."""
    _many_remembered(home)
    clock = [1000.0]
    real = site.download_document

    def aging(*a, **kw):
        if clock[0] == 1000.0:
            clock[0] += 130
        return real(*a, **kw)

    monkeypatch.setattr(site.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(site, "download_document", aging)
    assert home.run_all()[0] == 0
    assert len(home.on_disk()) == 25
    assert _lists(home) <= 4


def test_a_detail_refused_as_signed_out_stops_before_any_other_detail(home):
    """M2. The list was proved only after every other detail was asked."""
    home.bank.rows = [message("M%d" % n, day="2031-03-%02d" % (20 - n),
                              attachments=[inline("F%d" % n)]) for n in range(10)]
    home.bank.signs_out = "detail:M0"
    # Every request the page sends, since the bank answers 401 to all of
    # them once signed out, before it notes what was asked.
    sent = []
    home.page.on("request", lambda r: sent.append(r.url))
    with pytest.raises(SystemExit):
        home.run_all()
    assert [u for u in sent if "/announcements/V01/" in u] == [API + "/announcements/V01/M0/"]
    assert home.on_disk() == []


def test_a_pilot_with_an_end_date_counts_only_what_it_would_take(home):
    """m3, probe C. A newer message past the end date was counted, the one
    in scope never opened, and the Pilot took nothing."""
    home.bank.rows = [message("Mnew", day="2030-09-02", attachments=[inline("Fnew")]),
                      message("Mold", day="2030-03-02", attachments=[inline("Fold")])]
    _pilot_of(home, 1)
    code, said = home.run("--pilot", "--end-date", "2030-06-30")
    assert home.on_disk() == ["Fold"]
    assert "No documents in scope to pilot" not in said


def test_a_pilot_counts_no_letter_outside_its_years(home):
    """m3, MU5. A newer letter outside --year counted toward the Pilot."""
    home.bank.rows = [letter("D1", day="2031-05-02"),
                      message("M1", day="2030-03-02", attachments=[inline("F1")])]
    _pilot_of(home, 1)
    home.run("--pilot", "--year", "2030")
    assert home.on_disk() == ["F1"]


def test_a_pilot_counts_no_kind_the_config_leaves_out(home):
    """m3, MU8. A newer PDF of a kind the config does not keep counted."""
    home.config["document_types"] = ["Statement"]
    home.bank.rows = [message("M2", subject="Information", day="2031-05-02",
                              attachments=[inline("F2", "Hinweis.pdf")]),
                      message("M1", subject="Kontoauszug", day="2030-03-02",
                              attachments=[inline("F1", "Kontoauszug.pdf")])]
    _pilot_of(home, 1)
    home.run("--pilot")
    assert home.on_disk() == ["F1"]


def test_a_pilot_of_one_type_takes_one_of_that_type(home):
    """m3, MU7. A Pilot with --type counts only that type."""
    home.bank.rows = [message("M2", subject="Kontoauszug", day="2031-05-02",
                              attachments=[inline("F2", "Kontoauszug.pdf")]),
                      message("M1", subject="Steuerbescheinigung", day="2030-03-02",
                              attachments=[inline("F1", "Steuerbescheinigung.pdf")])]
    _pilot_of(home, 1)
    home.run("--pilot", "--type", "Tax Document")
    assert home.on_disk() == ["F1"]


def test_a_pilot_counts_no_title_the_rules_skip(home, monkeypatch):
    """m3. A title the rules skip is never recorded, so it is not counted."""
    real = docs.doc_types.should_skip
    monkeypatch.setattr(docs.doc_types, "should_skip",
                        lambda title, rules: "Werbung" in title or real(title, rules))
    home.bank.rows = [message("M2", subject="Werbung", day="2031-05-02",
                              attachments=[inline("F2", "Angebot.pdf")]),
                      message("M1", subject="Kontoauszug", day="2030-03-02",
                              attachments=[inline("F1", "Kontoauszug.pdf")])]
    _pilot_of(home, 1)
    home.run("--pilot")
    assert home.on_disk() == ["F1"]


def test_a_pilot_opens_its_last_day_whole(home):
    """MU3. Two messages of the Pilot's one day are both opened, so a day
    is never listed half."""
    home.bank.rows = [message("M2", day="2031-05-02", attachments=[inline("F2")]),
                      message("M1", day="2031-05-02", attachments=[inline("F1")]),
                      message("M0", day="2030-05-02", attachments=[inline("F0")])]
    _pilot_of(home, 1)
    home.run("--pilot")
    # Both listed by the Pilot's own Discover, the older day not at all.
    listed = sorted(rec["item_id"] for rec in home.store("discovery.json").values())
    assert listed == ["message:M1:0", "message:M2:0"]


def test_a_message_not_kept_is_read_again_for_its_own_day_on_resume(home):
    """MU1. A message with one attachment that cannot be read is not kept,
    so a later read for another day leaves its day unread, and its PDF is
    found by reading the list again for its own day."""
    home.bank.rows = [letter("D1", day="2031-06-02"),
                      message("M2", day="2031-05-02",
                              attachments=[inline("F2"), dict(inline("X"), name="")])]
    assert home.run("--discover")[0] == 0
    home.run("--resume")
    assert home.on_disk() == ["D1", "F2"]


def test_a_list_out_of_order_is_opened_newest_first(home):
    """m5, MU4. The bank listing oldest first."""
    home.bank.rows = [message("M%d" % n, day="20%02d-03-02" % (26 + n),
                              attachments=[inline("F%d" % n)]) for n in range(4)]
    _pilot_of(home, 1)
    home.run("--pilot")
    assert sorted(set(home.details())) == ["detail:M3"]
    assert home.on_disk() == ["F3"]


@pytest.mark.parametrize("file,stops", [
    ("/announcements/V01/M1/pdf/", False),
    ("https://de-net.bbva.com/announcements/V01/M1/pdf/", False),
    # r2, spellings of the very same address, the reviewer's four.
    ("//de-net.bbva.com/announcements/V01/M1/pdf/", False),
    ("https://de-net.bbva.com:443/announcements/V01/M1/pdf/", False),
    ("https://DE-NET.bbva.com/announcements/V01/M1/pdf/", False),
    ("announcements/V01/M1/pdf/", False),
    ("../announcements/V01/M1/pdf/", False),
    # Another host, another path, another scheme, a port, a query.
    ("https://evil.example/announcements/V01/M1/pdf/", True),
    ("/announcements/V01/M1/other/", True),
    ("http://de-net.bbva.com/announcements/V01/M1/pdf/", True),
    ("https://de-net.bbva.com:8443/announcements/V01/M1/pdf/", True),
    ("/announcements/V01/M1/pdf/?x=1", True),
])
def test_the_page_and_python_take_the_same_links(home, file, stops):
    """m4 and r2. The page resolves the link, checks it, and keeps one
    canonical path, which Python's canonical_file agrees with, so what is
    kept is never asked for again, and any other address stops the list."""
    assert (site.canonical_file(file) is None) is stops
    home.bank.rows = [message("M1", attachments=[{"name": "Brief.pdf", "file": file}])]
    if stops:
        discover_stops(home)
        assert "M1" not in home.store("message-attachments.json")
        return
    assert home.run_all()[0] == 0
    kept = home.store("message-attachments.json")["M1"]["attachments"][0]["file"]
    assert kept == site.canonical_file(file) == "/announcements/V01/M1/pdf/"
    assert home.on_disk() == ["fileM1"]
    home.bank.asked = []
    assert home.run_all()[0] == 0
    assert home.details() == []


def test_a_pilot_reads_a_title_as_its_record_does(home):
    """r3. The record read the listed title, the Pilot's count read it
    tidied, so "Credit  Card" was two kinds and the Pilot took nothing."""
    home.bank.rows = [message("M2", subject="Credit  Card", day="2031-05-02",
                              attachments=[inline("F2", "Brief.pdf")]),
                      message("M1", subject="Kreditkarte", day="2030-03-02",
                              attachments=[inline("F1", "Abrechnung.pdf")])]
    _pilot_of(home, 1)
    code, said = home.run("--pilot", "--type", "Credit Card Statement")
    assert home.on_disk() == ["F1"]
    assert "No documents in scope to pilot" not in said


def test_a_sign_out_at_a_later_detail_stops_before_the_next(home):
    """N2. The session ends at the third of ten details, and no fourth is
    asked."""
    home.bank.rows = [message("M%d" % n, day="2031-03-%02d" % (20 - n),
                              attachments=[inline("F%d" % n)]) for n in range(10)]
    home.bank.signs_out = "detail:M2"
    sent = []
    home.page.on("request", lambda r: sent.append(r.url))
    with pytest.raises(SystemExit):
        home.run_all()
    assert [u for u in sent if "/announcements/V01/" in u] == [
        API + "/announcements/V01/M%d/" % n for n in range(3)]
    assert home.on_disk() == []


def test_a_download_refused_as_signed_out_forgets_nothing(home):
    """N6, probe E. The record was dropped before the sign-out was known."""
    home.bank.rows = [message("M1", attachments=[linked("M1", "Brief.pdf")])]
    assert home.run("--discover")[0] == 0
    home.bank.signs_out = "fileM1"
    with pytest.raises(SystemExit):
        home.run_all()
    assert "M1" in home.store("message-attachments.json")


# -- the portal of 2026-11-19 (21080352, round five) -------------------------------
#
# The contributor found the portal changed. Its client chunk is
# /js/icon-<hash>.js, no longer icon-gr, its r is the client itself and is
# filled only when i() runs, and it loads more than the browser's 250
# resource timings before its list request.

CURRENT_JS = """
export let r;
export const i = () => {
  window.__clientSetUp = (window.__clientSetUp || 0) + 1;
  r = {request: async ({url, method, isDownload}) => {
    const answer = await fetch(url, {method});
    if (answer.status !== 200) throw {xhr: {status: answer.status}};
    const model = isDownload ? await answer.blob() : await answer.json();
    return {xhr: {status: answer.status}, model};
  }};
};
"""
# Other icon chunks, short minified names as a build gives them.
MENU_JS = "export const i = () => { window.__menuSetUp = (window.__menuSetUp || 0) + 1; };"
ARROW_JS = "export const a = 1;"
TWIN_JS = """
export let r;
export const i = () => {
  window.__twinSetUp = (window.__twinSetUp || 0) + 1;
  r = {request: async () => ({xhr: {status: 200}, model: {data: []}})};
};
"""
TODAY = {"/js/icon-Qx9.js": CURRENT_JS, "/js/icon-menu.js": MENU_JS,
         "/js/icon-arrow.js": ARROW_JS}


def todays_portal(home, filler=260):
    home.bank.modules = dict(TODAY)
    home.bank.filler = filler
    home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-03"),
                      message("M1", attachments=[inline("F1")]), letter("D1")]
    home.open()


def test_todays_portal_is_read_after_one_reload_of_its_tab(home):
    """The fail-before fixture. fb82cbfa found no icon-gr chunk, and its
    list request was past the 250 timings, so it stopped before any
    request with "Could not reach the BBVA Postfach"."""
    todays_portal(home)
    # The fixture is the portal of 2026-11-19, the list request is not
    # among the page's timings.
    assert not home.page.evaluate(site._MAILBOX_READY)
    code, said = home.run_all()
    assert code == 0, said
    assert home.on_disk() == ["D1", "D2", "F1"]
    assert home.listed_whole()
    # One reload, of this tab, and only the client chunk's set-up ran.
    assert home.bank.loads == 2
    assert home.page.evaluate("window.__clientSetUp") >= 1
    assert home.page.evaluate("window.__menuSetUp") is None
    assert home.bank.elsewhere == []


def test_a_portal_whose_list_shows_is_never_reloaded(home):
    home.bank.modules = dict(TODAY)
    home.bank.rows = [letter("D1")]
    home.open()
    assert home.run("--login")[0] == 0
    assert home.run("--discover")[0] == 0
    assert home.run("--pilot")[0] == 0
    assert home.bank.loads == 1


@pytest.mark.parametrize("modules", [
    # Two chunks that could each be the client, neither is called.
    {"/js/icon-Qx9.js": CURRENT_JS, "/js/icon-Tw1n.js": TWIN_JS},
    # i that is not a function, r renamed, i renamed.
    {"/js/icon-Qx9.js": "export let r; export const i = {};"},
    {"/js/icon-Qx9.js": "export let client; export const i = () => {};"},
    {"/js/icon-Qx9.js": "export let r = {request: async () => ({})}; export const init = () => {};"},
    # After i() there is no request, or an aso without one beside a request.
    {"/js/icon-Qx9.js": "export let r; export const i = () => { r = {}; };"},
    {"/js/icon-Qx9.js": "export let r; export const i = () => { r = {aso: {}, "
                        "request: async () => ({xhr: {status: 200}, model: {data: []}})}; };"},
    # A set-up that throws.
    {"/js/icon-Qx9.js": "export let r; export const i = () => { throw new Error('no'); };"},
    # Not a chunk of the client's name.
    {"/js/sub/icon-Qx9.js": CURRENT_JS},
    {"/js/icon-Qx9.mjs": CURRENT_JS},
    {"/js/iconQx9.js": CURRENT_JS},
])
def test_a_current_client_chunk_not_the_one_mapped_stops_before_any_request(home, modules):
    home.bank.modules = modules
    home.bank.rows = [letter("D1")]
    home.open()
    said = discover_stops(home)
    assert "client is unavailable" in home.why
    assert "list" not in home.bank.asked
    assert home.page.evaluate("window.__twinSetUp") is None
    assert home.page.evaluate("window.__clientSetUp") is None


def test_the_one_client_chunk_among_other_icon_chunks_is_used(home):
    home.bank.modules = dict(TODAY)
    home.bank.rows = [letter("D1")]
    home.open()
    assert home.run("--discover")[0] == 0
    assert home.page.evaluate("[window.__clientSetUp, window.__menuSetUp]") == [1, None]


def test_the_buffer_script_acts_on_the_portal_alone(home):
    """The init script stays on the tab while the run is connected, so a
    page of another site in it keeps the browser's own buffer of 250."""
    todays_portal(home)
    assert site.goto_documents(home.page)
    assert home.bank.loads == 2

    def other(route):
        path = urlsplit(route.request.url).path
        if path == "/":
            return route.fulfill(status=200, content_type="text/html", body=(
                "<script>Promise.all(Array.from({length: 300}, (_, n) => fetch('/r' + n)"
                ".catch(() => null))).then(() => { window.__done = true; });</script>"))
        return route.fulfill(status=404, body="")
    home.context.route("https://other.test/**", other)
    home.page.goto("https://other.test/")
    home.page.wait_for_function("window.__done === true", timeout=10000)
    assert home.page.evaluate('performance.getEntriesByType("resource").length') == 250
    # Back on the portal the buffer is raised again, with no second reload.
    home.page.goto(PORTAL + "/index.html#inbox/messages")
    home.page.wait_for_function(site._MAILBOX_READY, timeout=10000)
    assert site.goto_documents(home.page)


# -- the reload, as the contributor's tests had it (test_postfach.py) -----------------

def _tab(monkeypatch, url="https://web.bbva.de/index.html#inbox/messages", signed_out=False):
    from unittest.mock import Mock
    page = Mock(url=url)
    monkeypatch.setattr(site, "looks_signed_out", lambda _: signed_out)
    monkeypatch.setattr(site, "detect_security_challenge", lambda _: None)
    monkeypatch.setattr(site, "_reloaded", [], raising=False)
    return page


def test_reloads_portal_once_with_larger_resource_timing_buffer(monkeypatch):
    page = _tab(monkeypatch)
    page.wait_for_function.side_effect = [TimeoutError(), None]
    assert site.goto_documents(page)
    page.add_init_script.assert_called_once_with(site._BUFFER_JS)
    page.reload.assert_called_once_with(wait_until="domcontentloaded", timeout=15000)
    assert page.wait_for_function.call_count == 2
    # The script is in place before the reload loads the page.
    names = [c[0] for c in page.mock_calls]
    assert names.index("add_init_script") < names.index("reload")
    assert "setResourceTimingBufferSize(5000)" in site._BUFFER_JS
    assert 'location.origin === "https://web.bbva.de"' in site._BUFFER_JS


def test_does_not_reload_if_tab_left_portal(monkeypatch):
    page = _tab(monkeypatch)

    def left_portal(*args, **kwargs):
        page.url = "https://example.invalid/"
        raise TimeoutError()
    page.wait_for_function.side_effect = left_portal
    assert not site.goto_documents(page)
    page.reload.assert_not_called()
    page.add_init_script.assert_not_called()


def test_does_not_reload_a_signed_out_portal(monkeypatch):
    page = _tab(monkeypatch)
    signed_out = iter([False, True])
    monkeypatch.setattr(site, "looks_signed_out", lambda _: next(signed_out))
    page.wait_for_function.side_effect = TimeoutError()
    assert not site.goto_documents(page)
    page.reload.assert_not_called()
    page.add_init_script.assert_not_called()


def test_a_portal_whose_list_never_shows_is_reloaded_once_however_often_asked(monkeypatch):
    page = _tab(monkeypatch)
    page.wait_for_function.side_effect = TimeoutError()
    assert not any(site.goto_documents(page) for _ in range(3))
    assert page.reload.call_count == 1
    assert page.add_init_script.call_count == 1
    # Another page of the same process may still be reloaded once.
    from unittest.mock import Mock
    second = Mock(url=page.url)
    second.wait_for_function.side_effect = [TimeoutError(), None]
    assert site.goto_documents(second)
    assert second.reload.call_count == 1


def test_a_reload_that_fails_is_not_tried_again(monkeypatch):
    page = _tab(monkeypatch)
    page.wait_for_function.side_effect = TimeoutError()
    page.reload.side_effect = TimeoutError()
    assert not site.goto_documents(page)
    assert not site.goto_documents(page)
    assert page.reload.call_count == 1


def test_a_list_that_shows_at_once_reloads_nothing(monkeypatch):
    page = _tab(monkeypatch)
    page.wait_for_function.return_value = None
    assert site.goto_documents(page)
    page.reload.assert_not_called()
    page.add_init_script.assert_not_called()


# -- a last page of exactly 20 (bbva-218-1119.md, section 2) -----------------------

def _letters(home, count):
    home.bank.rows = [letter("D%03d" % n, "Kontoauszug %d" % n) for n in range(count)]


@pytest.mark.parametrize("count", [20, 40, 60])
def test_a_list_of_exactly_full_pages_reads_whole_after_one_read_at_19(home, count):
    _letters(home, count)
    code, said = home.run("--discover")
    assert code == 0, said
    assert len(home.store("discovery.json")) == count
    assert home.listed_whole()
    sizes = [size for size, _key in home.bank.sizes]
    assert sizes == [20] * (count // 20) + [19] * (count // 19 + 1)
    # The second read starts from the start.
    assert home.bank.sizes[count // 20] == (19, "000000000-0")


@pytest.mark.parametrize("count", [0, 6, 26])
def test_a_list_ending_on_a_short_page_is_read_once(home, count):
    _letters(home, count)
    assert home.run("--discover")[0] == 0
    assert home.listed_whole()
    assert all(size == 20 for size, _key in home.bank.sizes)


@pytest.mark.parametrize("count,reread", [
    # A multiple of 380 ends both reads on a full page.
    (380, None),
    # A bank that pages 20 whatever is asked.
    (20, "ignore_size"), (40, "ignore_size"),
    # A later page of the second read longer than asked.
    (40, "long2"),
    # A message whose id is not the same, and a new message at the top.
    (20, "changed"), (40, "grown"),
    # The second read's next page on another host, never asked.
    (40, "foreign"),
    # The second read refused with a 500.
    (20, 500),
])
def test_a_second_read_that_does_not_end_the_list_stops(home, count, reread):
    _letters(home, count)
    home.bank.reread = reread
    said = discover_stops(home)
    assert "could not be read whole" in said
    assert home.bank.elsewhere == []


def test_a_renamed_next_field_on_a_full_page_still_stops(home):
    """26 messages with the next page under another name, so the first page
    of 20 ends the first read and the first page of 19 the second."""
    _letters(home, 26)
    home.bank.paging = "renamed"
    said = discover_stops(home)
    assert "could not be read whole" in said
    assert [s for s, _k in home.bank.sizes] == [20, 19]


@pytest.mark.parametrize("status", [401, 403])
def test_a_second_read_refused_as_signed_out_stops_as_signed_out(home, status):
    _letters(home, 20)
    home.bank.reread = status
    with pytest.raises(SystemExit):
        home.run("--discover")
    said = " ".join(home.capsys.readouterr().out.split())
    assert "answered the list as signed out" in said
    assert not home.listed_whole()
    assert home.store("discovery.json") == {}


def test_the_second_read_opens_no_message(home):
    home.bank.rows = [message("M%02d" % n, day="2031-03-%02d" % (n + 1),
                              attachments=[inline("F%02d" % n)]) for n in range(20)]
    assert home.run("--discover")[0] == 0
    assert sorted(home.details()) == sorted("detail:M%02d" % n for n in range(20))
    home.bank.asked = []
    home.run("--diagnose")
    assert home.details() == []
    assert home.bank.asked.count("list") == 3


# -- the review of d46f20f0 (review-218-1119.md) -----------------------------------

def test_a_portal_showing_a_prompt_is_not_reloaded(monkeypatch):
    """R5. A code prompt or throttling on the portal page, with no password
    field, was reloaded like any other."""
    page = _tab(monkeypatch)
    monkeypatch.setattr(site, "detect_security_challenge",
                        lambda _: "Security challenge detected: 'code eingeben'")
    page.wait_for_function.side_effect = TimeoutError()
    assert not site.goto_documents(page)
    page.reload.assert_not_called()
    page.add_init_script.assert_not_called()


def test_diagnose_on_todays_portal_says_what_reloads_the_tab(home):
    """R1. Diagnose never reloads, so on today's portal it listed nothing
    and blamed the Postfach."""
    todays_portal(home)
    code, said = home.run("--diagnose")
    assert code == 0
    assert home.bank.loads == 1
    assert "list" not in home.bank.asked
    assert "Run Login or Discover first" in said
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    assert report["list_in_view"] is False
    # After a Discover reloaded the tab, Diagnose reads the list.
    assert home.run("--discover")[0] == 0
    assert home.bank.loads == 2
    code, said = home.run("--diagnose")
    assert "Run Login or Discover first" not in said
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    assert report["list_in_view"] is True
    assert report["collected"] == 3


def test_a_tab_of_another_site_is_never_read_for_its_list(monkeypatch):
    from unittest.mock import Mock
    page = Mock(url="https://example.invalid/index.html")
    assert site.list_in_view(page) is False
    page.evaluate.assert_not_called()


def test_a_first_read_page_longer_than_asked_stops(home):
    """R3. The length check of every page, not the last alone."""
    _letters(home, 26)
    home.bank.wide_first = True
    said = discover_stops(home)
    assert "could not be read whole" in said


@pytest.mark.parametrize("loaded", [
    PORTAL + "/js/icon-Qx9.js?v=1",
    "https://cdn.bbva.test/js/icon-Qx9.js",
])
def test_a_chunk_loaded_with_a_query_or_from_another_origin_is_never_imported(home, loaded):
    """R4. The page imports a chunk by its path on the portal, so one the
    page loaded with a query or from another origin would bring in whatever
    the portal serves at that path, a file the page never ran."""
    home.bank.modules = {loaded: CURRENT_JS}
    home.bank.unlisted = {"/js/icon-Qx9.js": CURRENT_JS}
    home.bank.rows = [letter("D1")]
    home.open()
    said = discover_stops(home)
    assert "client is unavailable" in home.why
    assert "list" not in home.bank.asked
    assert home.page.evaluate("window.__clientSetUp") is None


def test_diagnose_on_a_signed_out_tab_does_not_blame_the_timings(home, monkeypatch):
    """R1-a. A signed-out tab has no list in view either, and the cause
    there is the sign-in, which Diagnose's own fields say."""
    todays_portal(home)
    monkeypatch.setattr(site, "looks_signed_out", lambda _page: True)
    # A Diagnose that read nothing ends as one (run_reporting.NOTHING_READ).
    with pytest.raises(SystemExit):
        home.run("--diagnose")
    said = " ".join(home.capsys.readouterr().out.split())
    assert "Rows collected" in said
    assert "Run Login or Discover first" not in said
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    assert report["signed_out"] is True
    assert report["list_in_view"] is False


# -- a customer whose list answer lands late (#218, CI run 46551987177) -------------
#
# A resource timing entry lands only after its answer has drained, a moment
# after the fetch resolves, so the app could read one customer while the page
# was still fetching the second, list the first alone and call it whole. The
# customers are now read only once they have held still for a settle time.

SECOND = "C0000002"
# The settle time the test asks for when the second customer lands late, and
# the real one the app keeps (read before any test shortens it).
LATE_MS = 500
LATE_SETTLE_MS = 1000
REAL_SETTLE_MS = getattr(site, "_SETTLE_MS", None)
REAL_SETTLE_BOUND_MS = getattr(site, "_SETTLE_BOUND_MS", None)
REAL_EXECUTE = site._execute


def late_second(home, monkeypatch, ms=LATE_MS):
    """A sign-in of two customers whose second list fetch starts `ms` after
    the first has answered, the tab opened as soon as the first shows."""
    monkeypatch.setattr(site, "_SETTLE_MS", LATE_SETTLE_MS, raising=False)
    home.bank.customers = [CUSTOMER, SECOND]
    home.bank.late = {SECOND: ms}
    home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-03"), letter("D1")]
    home.open()


def stopped(home, *flags):
    """A run's exit code and what it said, a run that raised included."""
    try:
        return home.run(*flags)
    except SystemExit as stop:
        return stop.code, " ".join(home.capsys.readouterr().out.split())
    except ListNotRead:
        return 1, " ".join(home.capsys.readouterr().out.split())


def holds_no_id(home):
    """No file written under the output folder names a customer or a row."""
    for path in home.out.rglob("*"):
        if path.is_file():
            text = path.read_bytes().decode("utf-8", "replace")
            for word in (CUSTOMER, SECOND, "r-D1", "r-D2"):
                assert word not in text, (path.name, word)


def nothing_recorded(home):
    assert home.on_disk() == []
    assert home.held() == {}
    assert home.bank.fetched == []
    assert home.details() == []
    assert not home.listed_whole()


def test_a_second_customer_whose_list_lands_late_still_stops_the_list(home, monkeypatch):
    """R1. Before, Discover listed D1 and D2 under the first customer alone
    and called the list whole (DID NOT RAISE SystemExit)."""
    late_second(home, monkeypatch)
    said = discover_stops(home)
    assert "more than one customer" in home.why
    nothing_recorded(home)
    holds_no_id(home)


@pytest.mark.parametrize("flags", [("--pilot",), ("--all", "--yes"), ("--resume",)])
def test_a_late_second_customer_stops_every_run_that_lists(home, monkeypatch, flags):
    """R2."""
    if flags == ("--resume",):
        # A Resume reads the list again, so after a Discover of one
        # customer, the tab opened afresh with a second one landing late.
        home.bank.rows = [letter("D2", "Kontoauszug 2", "2031-03-03"), letter("D1")]
        assert home.run("--discover")[0] == 0
    late_second(home, monkeypatch)
    code, said = stopped(home, *flags)
    if flags == ("--resume",):
        # Resume's own stop, the list not read again whole (run_reporting).
        assert '"list_not_read": 1' in said, said
    else:
        assert code == 1, said
    assert "more than one customer" in home.why
    assert home.on_disk() == []
    assert home.held() == {}
    assert home.bank.fetched == []
    assert home.details() == []
    assert "Completed" not in home.states().values()
    if flags != ("--resume",):
        assert not home.listed_whole()


def test_diagnose_with_a_late_second_customer_collects_nothing(home, monkeypatch):
    """R3. Before, Diagnose counted the first customer's rows. Diagnose
    looks at the page for two seconds (site.survey) before it lists, so
    the second customer lands later here, and the settle and its bound are
    longer to match."""
    late_second(home, monkeypatch, ms=3000)
    monkeypatch.setattr(site, "_SETTLE_MS", 2000, raising=False)
    monkeypatch.setattr(site, "_SETTLE_BOUND_MS", 10000, raising=False)
    stopped(home, "--diagnose")
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    # Diagnose writes a stop's words as their shapes (paperpull_core.words),
    # so the stop shows by its kind and by the count.
    assert report.get("collect_error", "").startswith("ListStopped: The sign-in ")
    assert report.get("collected", 0) == 0
    assert home.details() == []
    holds_no_id(home)


def test_login_with_a_late_second_customer_never_says_success(home, monkeypatch):
    """R4."""
    late_second(home, monkeypatch)
    code, said = stopped(home, "--login")
    assert "Success" not in said
    assert home.details() == []


def test_a_late_second_customer_after_the_apps_own_reload_stops(home, monkeypatch):
    """R5. The portal of 2026-11-19, reloaded once for its timings, whose
    second customer lands late on the page the reload loads."""
    monkeypatch.setattr(site, "_SETTLE_MS", LATE_SETTLE_MS, raising=False)
    home.bank.customers = [CUSTOMER, SECOND]
    home.bank.late = {SECOND: LATE_MS}
    todays_portal(home)
    code, said = stopped(home, "--all", "--yes")
    assert code == 1, said
    assert "more than one customer" in home.why
    assert home.bank.loads == 2
    nothing_recorded(home)


def test_a_customer_set_that_never_settles_stops_the_list(home, monkeypatch):
    """R6, P1. The page clears its timings every 400 ms and asks its list
    again 200 ms after, so the one customer comes and goes."""
    import time
    monkeypatch.setattr(site, "_SETTLE_MS", LATE_SETTLE_MS, raising=False)
    home.bank.churn = True
    home.bank.rows = [letter("D1")]
    home.open()
    began = time.monotonic()
    said = discover_stops(home)
    took = time.monotonic() - began
    assert "did not hold still" in home.why
    assert "more than one customer" not in home.why
    # The bridge's own words, not its catch-all.
    assert "request failed" not in home.why
    assert took < site._SETTLE_BOUND_MS / 1000 + 5
    nothing_recorded(home)
    holds_no_id(home)


def test_the_settle_wait_is_named_and_bounded():
    """R7. A customer landing after the bound is not this rule's case, so
    the bound is longer than the settle time, both named."""
    assert REAL_SETTLE_MS == 1500
    assert isinstance(REAL_SETTLE_BOUND_MS, int)
    assert REAL_SETTLE_BOUND_MS > REAL_SETTLE_MS


def during_the_settle(monkeypatch, script):
    """The page runs `script` 300 ms into the first list read's settle
    wait of 1500 ms, set off just as the app starts that read, so it always
    lands inside the wait. What that read raised is kept."""
    monkeypatch.setattr(site, "_SETTLE_MS", 1500, raising=False)
    real = site._execute
    seen = []

    def execute(page, operation, *args, **values):
        if operation != "collect" or seen:
            return real(page, operation, *args, **values)
        page.evaluate("() => setTimeout(() => { %s }, 300)" % script)
        try:
            result = real(page, operation, *args, **values)
        except Exception as e:
            seen.append(type(e).__name__)
            raise
        seen.append("listed")
        return result
    monkeypatch.setattr(site, "_execute", execute)
    return seen


def test_the_tab_signing_out_while_the_customers_settle_records_nothing(home, monkeypatch):
    """A1. The tab goes to the sign-in page during the settle wait."""
    home.bank.rows = [letter("D1")]
    home.open()
    seen = during_the_settle(monkeypatch, "location.href = 'https://web.bbva.de/login';")
    stopped(home, "--discover")
    # The read that was settling stopped, and nothing was listed.
    assert seen == ["ListStopped"]
    # The tab is on the sign-in page (its own location, read in it).
    assert home.page.evaluate("location.pathname") == "/login"
    nothing_recorded(home)
    assert home.store("discovery.json") == {}
    # A following run on a tab opened afresh lists D1 whole.
    monkeypatch.setattr(site, "_execute", REAL_EXECUTE)
    monkeypatch.setattr(site, "_SETTLE_MS", 50, raising=False)
    home.open()
    assert home.run("--discover")[0] == 0
    assert home.listed_whole()


def test_the_page_reloading_itself_while_the_customers_settle_records_nothing(home, monkeypatch):
    """A2. The page's own reload, and no second one by the app."""
    home.bank.rows = [letter("D1")]
    home.open()
    seen = during_the_settle(monkeypatch, "location.reload();")
    stopped(home, "--discover")
    assert seen == ["ListStopped"]
    nothing_recorded(home)
    assert home.store("discovery.json") == {}
    assert home.bank.loads == 2


def test_an_empty_customer_beside_one_is_never_listed(home):
    """A4. An entry whose customerId is empty."""
    home.bank.customers = [CUSTOMER, ""]
    home.bank.rows = [letter("D1")]
    home.open()
    discover_stops(home)
    assert "list" not in home.bank.asked
    nothing_recorded(home)


def test_no_list_entry_at_all_still_says_the_postfach_could_not_be_reached(home):
    """L1. No customer at all is not a list that did not settle."""
    home.bank.customers = []
    home.open()
    code, said = stopped(home, "--discover")
    assert "Could not reach the BBVA Postfach" in said
    assert "did not hold still" not in said
    assert home.bank.loads == 2
    nothing_recorded(home)


def test_one_settled_customer_with_an_empty_postfach_is_listed_whole(home):
    """L2."""
    home.bank.rows = []
    assert home.run("--discover")[0] == 0
    assert home.listed_whole()


def test_the_settle_wait_sends_no_request(home):
    """N1, N2. The list pages are the only requests to the API, as before,
    the period's one page and the empty period past it."""
    home.bank.rows = [letter("D3", "Kontoauszug 3", "2031-04-02"),
                      letter("D2", "Kontoauszug 2", "2031-03-02"), letter("D1")]
    home.bank.requests = []
    assert home.run("--discover")[0] == 0
    assert home.bank.sizes == [(20, "000000000-0")]
    assert [path for method, host, path in home.bank.requests
            if host == "de-net.bbva.com"] == [LIST, LIST]
    assert home.bank.probes == 1
    assert {method for method, host, path in home.bank.requests} == {"GET"}
    assert home.bank.elsewhere == []


def test_the_settle_wait_holds_a_real_portal_for_its_full_time(home, monkeypatch):
    """K2. With the real settle time a one-customer Discover still lists
    whole, after waiting at least that long."""
    import time
    monkeypatch.setattr(site, "_SETTLE_MS", REAL_SETTLE_MS, raising=False)
    monkeypatch.setattr(site, "_SETTLE_BOUND_MS", REAL_SETTLE_BOUND_MS, raising=False)
    home.bank.rows = [letter("D1")]
    began = time.monotonic()
    assert home.run("--discover")[0] == 0
    assert time.monotonic() - began >= 1.5
    assert home.listed_whole()


# -- a full timing buffer (review of J1, finding 1) ----------------------------------
#
# The browser keeps 250 resource timings until the app raises its buffer.
# With 248 files before the list, the client chunk, the filler and the first
# customer's list fill those 250, and the second customer's entry is dropped,
# so the set held still on one customer and was listed whole.

def entries(home) -> int:
    return home.page.evaluate("performance.getEntriesByType('resource').length")


def two_customers_behind(home, filler):
    home.bank.customers = [CUSTOMER, SECOND]
    home.bank.late = {SECOND: 0}
    home.bank.filler = filler
    home.bank.rows = [letter("D1")]
    home.open()
    home.page.wait_for_timeout(500)


@pytest.mark.parametrize("filler", [246, 247, 248, 249])
def test_two_customers_near_a_full_buffer_are_never_listed_as_one(home, filler):
    """The reviewer's scratch test (j1/test_j1_buffer.py). 248 listed one
    customer whole before this fix."""
    two_customers_behind(home, filler)
    seen = home.page.evaluate(LISTED_CUSTOMERS, 0)
    stopped(home, "--discover")
    assert not (seen == 1 and home.listed_whole()), "listed one customer while a second exists"
    nothing_recorded(home)


def test_a_full_buffer_is_reloaded_once_and_its_second_customer_stops_the_list(home):
    """Finding 1. 250 entries with one customer seen, the second dropped."""
    two_customers_behind(home, 248)
    assert entries(home) == 250
    assert home.page.evaluate(LISTED_CUSTOMERS, 0) == 1
    said = discover_stops(home)
    assert "more than one customer" in home.why
    # The app's one reload, after which the raised buffer holds both.
    assert home.bank.loads == 2
    nothing_recorded(home)


def test_a_page_short_of_a_full_buffer_lists_without_a_reload(home):
    """247 files, one customer, 249 entries. Not full, so listed as before."""
    home.bank.filler = 247
    home.bank.rows = [letter("D1")]
    home.open()
    assert entries(home) == 249
    assert home.run("--discover")[0] == 0
    assert home.listed_whole()
    assert home.bank.loads == 1


def test_diagnose_on_a_full_buffer_lists_nothing_and_says_what_reloads_the_tab(home):
    """Diagnose never reloads, so on a full page it reads no list and says
    Login or Discover reloads the tab."""
    two_customers_behind(home, 248)
    code, said = stopped(home, "--diagnose")
    assert home.bank.loads == 1
    assert "Run Login or Discover first" in said
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json")
                        .read_text(encoding="utf-8"))
    assert report["list_in_view"] is False
    assert report.get("collected", 0) == 0
    assert report.get("collect_error", "").startswith("ListStopped: ")
    assert "list" not in home.bank.asked
    holds_no_id(home)


def test_a_raised_buffer_still_full_after_the_reload_stops(home, monkeypatch):
    """After the one reload, a page that fills the raised buffer too stops
    rather than list. The raised size is 300 here, so 298 files, the chunk
    and the list fill it exactly."""
    monkeypatch.setattr(site, "_RAISED_BUFFER", 300, raising=False)
    monkeypatch.setattr(site, "_BUFFER_JS", site._BUFFER_JS.replace("5000", "300"))
    home.bank.filler = 298
    home.bank.rows = [letter("D1")]
    home.open()
    said = discover_stops(home)
    assert "too many loaded files" in home.why
    assert "request failed" not in home.why
    assert home.bank.loads == 2
    assert entries(home) == 300
    # The reloaded page's own list request, and none by the app.
    assert home.bank.asked.count("list") == 1
    nothing_recorded(home)


@pytest.mark.parametrize("filler", [233, 236])
def test_the_runs_own_requests_never_fill_the_buffer(home, filler):
    """The recheck of round 2, finding 1 (j1/test_j1_own_fill.py). A page
    a little short of 250 timings was filled by the run's own list, detail
    and PDF requests, so at 233 the run stopped as too full after 13 files,
    and at 236 it reloaded the person's tab mid-run. Its buffer is now
    raised once its customers are proven, which sends nothing."""
    home.bank.filler = filler
    home.bank.rows = [letter("D%02d" % i, "Kontoauszug %d" % i, "2031-%02d-02" % (1 + i % 12))
                      for i in range(15, 0, -1)]
    home.bank.refuse = {"D01": 500}
    home.open()
    assert entries(home) < 250
    code, said = stopped(home, "--all", "--yes")
    assert "too many" not in said
    assert home.bank.loads == 1
    assert len(home.on_disk()) == 14
    assert home.states()["document:D01"] == "Failed"
    assert sorted(set(home.states().values())) == ["Completed", "Failed"]
    # The run's own requests went past the browser's 250, none dropped.
    assert entries(home) > 250
    # The raise is not the app's one reload, so a portal of 2026-11-19 in
    # this run would still get its reload.
    assert home.page not in site._reloaded
