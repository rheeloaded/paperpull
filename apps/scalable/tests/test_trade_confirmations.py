"""Trade confirmations from a portfolio's Transaktionen page, through the
app's own main against a made-up page in a browser (#170).

What is held here. With read_trade_confirmations off a run does what it always
did. With it on, the whole list is read against its own total, every
transaction is asked about by its own id, a document is saved only from the
answer for its transaction, at the site's own download path, with no redirect
followed, and only when it prints a day of the transaction and no other
security. What cannot be read is counted and the run ends as not whole. A
later run asks only about what may have changed. Nothing but the two
read-only questions is ever sent and nothing is pressed. Every id, name and
day is invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import scalable_docs as docs
import scalable_site as site
from paperpull_core.run_reporting import ListNotRead
from paperpull_core.testkit import text_pdf
from standin_mailbox import ACCOUNT_ID, ARGS, MAILBOX, ORIGIN, OVERVIEW, SIGN_IN, doc
from standin_trades import (DOWNLOAD, ISIN, OTHER_ISIN, PORTFOLIO, SECOND_PORTFOLIO, TRADES_URL,
                            TradesBox, trade, trade_pdf)
from test_a_mailbox_run import Home, chromium  # noqa: F401  the browser of the other tests

pw_api = pytest.importorskip("playwright.sync_api")

LABEL = "Wertpapierabrechnung"
PAGE = docs.App.page  # the real one, which the stand-in home takes the place of
PRIVATE = [ACCOUNT_ID, PORTFOLIO, "T-000", "D-000", ISIN, "Geheimfonds", "/standin/"]


class TradesHome(Home):
    def listed_whole(self, portfolio=PORTFOLIO) -> bool:
        """Whether the portfolio's own note says its list was read whole."""
        path = self.out / ("last-listing.json." + site.portfolio_ref(portfolio))
        return path.exists() and json.loads(path.read_text(encoding="utf-8"))["complete"]

    def __init__(self, *a):
        super().__init__(*a)
        self.box = TradesBox()
        self.box.hover = False
        self.context.unroute("**/*")
        self.context.route("**/*", self.box.answer)
        self.config["read_trade_confirmations"] = True
        self.write_config()

    def show(self, url=TRADES_URL):
        self.page.goto(url)
        if url.startswith(ORIGIN + "/standin/transactions"):
            self.page.wait_for_function("window.__ready === true", timeout=10000)
        self.clear()

    def clear(self):
        self.box.requests, self.box.asked = [], []

    def failure(self) -> str:
        assert len(self.failure_files()) == 1
        return self.failure_files()[0].read_text(encoding="utf-8")

    def only_reads(self):
        """Nothing was pressed, and nothing but the two questions was sent."""
        for name, _t, query, _h, _i in self.box.asked:
            assert name in ("moreTransactions", "getTransactionDetails")
            assert query.startswith("query ") and "mutation" not in query


@pytest.fixture
def home(chromium, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(site, "LIST_SETTLE_MS", 100)
    monkeypatch.setattr(site, "HOVER_MS", 50)
    home = TradesHome(chromium, tmp_path, monkeypatch, capsys)
    home.box.trades = seven()
    try:
        yield home
    finally:
        home.context.close()


def seven():
    """Over three pages of the list. A cash movement with a document, one
    without, a cancelled order, and a trade with two documents."""
    return [trade("T-0007", "2023-03-07", [("D-0007", LABEL)]),
            trade("T-0006", "2023-03-06", [("D-0006", LABEL), ("D-0066", "Kosteninformation")]),
            trade("T-0005", "2023-03-05", [("D-0005", "Zinsabrechnung")], kind="cash"),
            trade("T-0004", "2023-03-04", [], kind="cash", type=None),
            trade("T-0003", "2023-03-03", [], status="CANCELLED"),
            trade("T-0002", "2022-03-02", [("D-0002", LABEL)]),
            trade("T-0001", "2022-03-01", [("D-0001", LABEL)])]


ALL = ["D-0001", "D-0002", "D-0005", "D-0006", "D-0007", "D-0066"]


# -- off by default ---------------------------------------------------------------

def test_it_is_off_in_the_template_and_the_defaults():
    app = Path(__file__).resolve().parents[1]
    template = json.loads((app / "config.example.json").read_text(encoding="utf-8"))
    assert template["read_trade_confirmations"] is False
    assert storage.SPEC.config_defaults["read_trade_confirmations"] is False


@pytest.mark.parametrize("value", [False, None, "true", 1, "absent"])
def test_with_the_setting_off_a_run_on_transaktionen_reads_the_mailbox_as_before(home, value):
    home.config["read_trade_confirmations"] = value
    if value == "absent":
        del home.config["read_trade_confirmations"]
    home.write_config()
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.box.nav = [("Mailbox", MAILBOX)]
    home.show()
    # The stand-in's page has no menu, so it is given the mailbox's link.
    home.page.evaluate("u => { const a = document.createElement('a'); a.href = u; "
                       "a.textContent = 'Mailbox'; document.body.appendChild(a); }", MAILBOX)
    code, said = home.run_all()
    assert code == 0 and home.filed() == ["M-0003"] and whole(home)
    assert home.box.asked == [] and home.box.downloads() == []
    assert not (home.out / docs.TRANSACTIONS_FILE).exists()
    assert "Transaktionen" not in said and '"part"' not in said


def test_with_the_setting_on_a_tab_elsewhere_still_reads_the_mailbox(home):
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + OVERVIEW)
    code, said = home.run_all()
    assert code == 0 and home.filed() == ["M-0003"] and whole(home)
    assert home.box.asked == []
    assert "open a portfolio's Transaktionen page" in said


def test_only_a_run_over_a_portfolio_says_it_covered_a_part(home):
    """So the panel never calls the account up to date on its word."""
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show()
    assert '"part": 1' in home.run_all()[1]
    home.show(ORIGIN + OVERVIEW)
    assert '"part"' not in home.run_all()[1]


def test_documents_listed_while_it_was_on_are_left_alone_once_it_is_off(home):
    home.show()
    home.run("--discover")
    home.config["read_trade_confirmations"] = False
    home.write_config()
    home.clear()
    code, said = home.run("--resume")
    assert home.box.requests == [] and home.filed() == []


# -- a whole run --------------------------------------------------------------------

def test_every_page_is_read_and_every_transactions_documents_are_saved(home):
    home.show()
    code, said = home.run_all()
    assert code == 0
    assert home.filed() == ALL and sorted(home.box.downloads()) == ALL
    assert home.listed_whole() and home.failure_files() == []
    # Every row is asked about once, cash movements and the cancelled one too.
    assert home.box.details_asked() == ["T-000%d" % n for n in (7, 6, 5, 4, 3, 2, 1)]
    # Only the cursor changes.
    assert [i.get("cursor") for n, t, q, h, i in home.box.asked if n == "moreTransactions"] == [
        None, "3", "6"]
    home.only_reads()
    home.nothing_private(said, PRIVATE)


def test_the_pages_own_details_question_is_asked_when_a_row_showed_it(home):
    home.box.hover = True
    home.show()
    code, said = home.run_all()
    assert code == 0 and home.filed() == ALL
    asked = [q for n, t, q, h, i in home.box.asked if n == "getTransactionDetails"]
    assert len(asked) == 8 and all("pageOwn" in q for q in asked)
    home.only_reads()


def test_a_filed_document_is_of_its_portfolio_and_keeps_no_address(home):
    home.show()
    home.run("--discover")
    for name in ("discovery.json", docs.TRANSACTIONS_FILE):
        assert DOWNLOAD not in (home.out / name).read_text(encoding="utf-8")
    kept = home.store("discovery.json")
    assert {v["account"] for v in kept.values()} == {"Portfolio 1M5N"}
    assert {v["category"] for v in kept.values()} == {"Securities Document"}
    assert {v["summary"] for v in kept.values()} == {"Wertpapierabrechnung", "Kosteninformation",
                                                     "Wertpapierdokument"}


# -- later runs ---------------------------------------------------------------------

def test_a_second_run_asks_about_no_settled_transaction_and_saves_nothing_again(home):
    home.show()
    home.run_all()
    home.clear()
    code, said = home.run_all()
    assert code == 0 and home.box.details_asked() == [] and home.box.downloads() == []
    assert home.listed_whole()


def test_a_recent_or_changed_transaction_is_asked_about_again(home):
    today = docs.date.today().isoformat()
    home.box.trades = [trade("T-0009", today)] + seven()
    home.show()
    home.run_all()
    home.box.trades[0]["docs"] = [("D-0009", LABEL)]
    home.box.trades[3]["status"] = "CORRECTED"
    home.clear()
    code, said = home.run_all()
    assert home.box.details_asked() == ["T-0009", "T-0005"]
    assert home.box.downloads() == ["D-0009"]


def test_three_unread_in_a_row_end_the_asking_and_the_next_run_leaves_them_for_last(home):
    for n in (4, 3, 2):
        home.box.details_status["T-000%d" % n] = 500
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and not home.listed_whole()
    assert "so no more were asked about in this run" in said
    assert home.filed() == ["D-0005", "D-0006", "D-0007", "D-0066"]
    home.box.details_status = {}
    home.clear()
    code, said = home.run_all()
    assert home.box.details_asked() == ["T-0001", "T-0004", "T-0003", "T-0002"]
    assert code == 0 and home.filed() == ALL and home.listed_whole()


def test_a_run_stopped_by_a_sign_out_goes_on_where_it_stopped(home):
    home.box.details_status["T-0004"] = 401
    real = home.box.list_item

    def signed_out(variables):
        home.box.signed_out = "T-0004" in home.box.details_asked()
        return real(variables)
    home.box.list_item = signed_out
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert "session has most likely ended" in said and home.filed() == []
    home.box.signed_out, home.box.details_status = False, {}
    home.box.list_item = real
    home.clear()
    code, said = home.run_all()
    assert home.box.details_asked()[:4] == ["T-0004", "T-0003", "T-0002", "T-0001"]
    assert code == 0 and home.filed() == ALL and home.listed_whole()


def test_a_pilot_asks_about_the_newest_only_and_a_resume_says_the_rest_is_unread(home):
    home.config["pilot_count"] = 2
    home.write_config()
    home.show()
    code, said = home.run("--pilot")
    assert code == 0 and home.box.details_asked() == ["T-0007", "T-0006"]
    assert len(home.filed()) == 2 and not home.listed_whole()
    assert "asks about the newest transactions only" in said
    home.clear()
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead)
    # Its own address is asked for again, never taken from the earlier run.
    assert home.box.details_asked() == ["T-0006"] and len(home.filed()) == 3


def test_a_resume_takes_the_address_the_site_gives_now(home):
    home.config["pilot_count"] = 1
    home.write_config()
    home.show()
    home.run("--discover")
    home.box.trades[0]["docs"] = [("D-0007", LABEL, DOWNLOAD + "renamed.pdf?id=D-0007")]
    home.clear()
    home.run("--resume")
    assert "renamed" in home.box.downloads()


def test_only_the_dates_asked_for_are_asked_about(home):
    home.show()
    code, said = home.run_all("--start-date", "2022-03-02", "--end-date", "2023-03-05")
    assert home.box.details_asked() == ["T-0005", "T-0004", "T-0003", "T-0002"]
    assert home.filed() == ["D-0002", "D-0005"]
    assert "Skipped as out of scope: 3 transaction(s)" in said
    home.clear()
    home.run_all("--year", "2022")
    assert home.box.details_asked() == ["T-0001"]


def test_a_resume_says_what_waits_on_another_page(home):
    home.show()
    home.run("--discover")
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + MAILBOX)
    home.run("--discover")
    home.clear()
    code, said = home.run("--resume")
    assert code == 0 and home.filed() == ["M-0003"] and home.box.downloads() == []
    assert "6 document(s) are listed elsewhere" in said


def whole(home, portfolio=None):
    """What the mailbox's note says, or a portfolio's own, None for none."""
    name = "last-listing.json" + ("." + site.portfolio_ref(portfolio) if portfolio else "")
    path = home.out / name
    return json.loads(path.read_text(encoding="utf-8"))["complete"] if path.exists() else None


def test_neither_list_says_the_other_was_read_or_was_not(home):
    home.config["pilot_count"] = 1
    home.write_config()
    home.show()
    home.run("--pilot")
    assert whole(home) is None and whole(home, PORTFOLIO) is False
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + MAILBOX)
    assert home.run_all()[0] == 0
    assert whole(home) is True and whole(home, PORTFOLIO) is False
    kept = home.store("last-listing.json")["whole_at"]
    home.show()
    home.run("--pilot")
    assert whole(home) is True and home.store("last-listing.json")["whole_at"] == kept
    home.run_all()
    assert whole(home) is True and whole(home, PORTFOLIO) is True


def test_a_list_that_stops_during_downloads_is_not_made_whole_by_a_mailbox_run(home):
    home.show()
    home.box.files["D-0007"] = (403, "text/html", "no", {})
    real = home.box.list_item

    def later(variables):
        home.box.list_status = 500 if home.box.downloads() else None
        return real(variables)
    home.box.list_item = later
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and whole(home, PORTFOLIO) is False
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + MAILBOX)
    home.run_all()
    home.box.list_item, home.box.list_status = real, None
    home.box.files = {}
    home.show()
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead) and "before it read" in said


def test_a_trade_pilot_never_blocks_the_mailboxs_resume_once_the_setting_is_off(home):
    home.config["pilot_count"] = 1
    home.write_config()
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + MAILBOX)
    home.run_all()
    home.show()
    home.run("--pilot")
    home.config["read_trade_confirmations"] = False
    home.write_config()
    code, said = home.run("--resume")
    assert code == 0 and "everything in scope is complete" in said


def test_a_resume_of_a_list_never_read_says_so(home):
    home.show()
    home.run("--discover")
    home.show(ORIGIN + MAILBOX)
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead) and "No run has read the whole list of the mailbox yet" in said
    assert home.box.downloads() == []


def note(home) -> bytes:
    path = home.out / "last-listing.json"
    return path.read_bytes() if path.exists() else b""


@pytest.mark.parametrize("gone", ["no browser", "another site"])
def test_a_run_that_cannot_tell_the_open_list_changes_no_note(home, monkeypatch, gone):
    home.box.docs = [doc("M-0003", "2031-03-03")]
    home.show(ORIGIN + MAILBOX)
    home.run_all()
    before = note(home)
    if gone == "no browser":
        def none(self):
            raise SystemExit("no browser")
        monkeypatch.setattr(docs.App, "page", none)
    else:
        home.page.goto("about:blank")
    for flag in ("--discover", "--pilot", "--resume"):
        home.stops(flag)
        assert note(home) == before


def test_a_trade_run_leaves_the_mailboxs_note_as_it_is_byte_for_byte(home):
    """A scoped mailbox listing that stopped after a whole one among them."""
    home.out.mkdir(exist_ok=True)
    kept = b'{"complete": false, "at": "2026-01-02T03:04:05", "before": true, "scoped": true}'
    (home.out / "last-listing.json").write_bytes(kept)
    home.show()
    assert home.run_all()[0] == 0 and home.listed_whole()
    assert note(home) == kept


def test_a_resume_with_nothing_listed_goes_by_the_open_lists_own_note(home):
    home.box.docs = [doc("M-0003", "2031-03-03", read=False)]
    home.show(ORIGIN + MAILBOX)
    home.run_all()
    home.show()
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead)
    assert "No run has read the whole list of this portfolio's transactions yet" in " ".join(said.split())


def test_a_resume_of_the_mailbox_does_not_go_by_an_empty_portfolios_note(home):
    home.box.trades = [trade("T-0004", "2023-03-04", [], kind="cash")]
    home.show()
    home.run_all()
    home.show(ORIGIN + MAILBOX)
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead) and "No run has read the whole list of the mailbox yet" in said


def test_max_docs_counts_the_open_portfolios_documents_only(home):
    mine = home.box.trades
    home.show()
    home.run("--discover")
    home.box.trades = [trade("T-0011", "2024-03-07", [("D-0011", LABEL)])]
    home.show(TRADES_URL.replace(PORTFOLIO, SECOND_PORTFOLIO))
    home.run("--discover")
    home.box.trades = mine
    home.show()
    home.run("--resume", "--max-docs", "1")
    assert home.filed() == ["D-0007"]


@pytest.mark.parametrize("mailbox", [False, True])
def test_a_resume_after_a_first_run_limited_by_dates_takes_what_it_listed(home, mailbox):
    home.box.docs = [doc("M-0003", "2023-03-03")]
    home.show(ORIGIN + MAILBOX if mailbox else TRADES_URL)
    home.run("--discover", "--year", "2023")
    stop, said = home.stops("--resume", "--year", "2023")
    assert home.filed() == (["M-0003"] if mailbox else ["D-0005", "D-0006", "D-0007", "D-0066"])
    assert isinstance(stop, ListNotRead) and "No run has read the whole list" in said


def handed_over(home, monkeypatch, used):
    """The tab the app's own page() picks from a mailbox tab and a portfolio's,
    with the browser saying they were last used in the order `used`."""
    import io
    from paperpull_core import browser as core_browser
    other = home.context.new_page()
    other.goto(ORIGIN + MAILBOX)
    both = {"portfolio": home.page, "mailbox": other}

    def ident(tab):
        session = home.context.new_cdp_session(tab)
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    listed = [{"type": "page", "id": ident(both[name])} for name in used]

    def open_local(url, timeout=0):
        if not used:
            raise OSError("no list")
        return io.BytesIO(json.dumps(listed).encode())
    monkeypatch.setattr(core_browser, "open_local", open_local)
    app = docs.App(docs.build_parser().parse_args(["--config", str(home.cfg), "--discover"]))
    app._cdp_mode = True
    got = PAGE(app)
    return next(name for name, tab in both.items() if tab is got)


@pytest.mark.parametrize("used", [("mailbox", "portfolio"), ("portfolio", "mailbox")])
def test_of_two_lists_open_the_one_used_last_is_read(home, monkeypatch, used):
    home.show()
    assert handed_over(home, monkeypatch, used) == used[0]


def test_two_lists_open_and_no_word_of_the_last_used_stops_the_run(home, monkeypatch):
    home.show()
    home.capsys.readouterr()
    with pytest.raises(SystemExit):
        handed_over(home, monkeypatch, ())
    assert "Leave only the one you want open" in home.capsys.readouterr().out


def test_with_the_setting_off_the_mailbox_tab_is_taken_without_asking(home, monkeypatch):
    home.config["read_trade_confirmations"] = False
    home.write_config()
    home.show()
    assert handed_over(home, monkeypatch, ()) == "mailbox"


# -- what is pending, and what cannot be read -----------------------------------------

def test_a_pending_transaction_is_left_for_a_later_run(home):
    home.box.trades[0]["pending"] = True
    home.show()
    code, said = home.run_all()
    assert code == 0 and "D-0007" not in home.filed() and home.listed_whole()
    assert "Still pending, so left for a later run: 1 transaction(s)" in said
    home.box.trades[0]["pending"] = False
    home.clear()
    home.run_all()
    assert home.box.details_asked() == ["T-0007"] and home.filed() == ALL


def test_an_unread_transaction_is_counted_and_the_run_is_not_whole(home):
    home.box.details_status["T-0006"] = 500
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead)
    assert home.filed() == ["D-0001", "D-0002", "D-0005", "D-0007"]
    assert "Not every transaction of this portfolio could be read" in said
    assert "Not read: 1 transaction(s)" in said and not home.listed_whole()
    assert '"unread": 1' in home.failure() and '"other_status": 1' in home.failure()
    home.nothing_private(said, PRIVATE)


def swapped(ident):
    def change(item, variables):
        if variables["transactionId"] == "T-0006":
            inner = item["data"]["account"]["brokerPortfolio"]
            if ident == "account":
                item["data"]["account"]["id"] = "ACCT-OTHER"
            elif ident == "portfolio":
                inner["id"] = SECOND_PORTFOLIO
            elif ident == "pending":
                inner["transactionDetails"]["isPending"] = None
            elif ident == "errors":
                item["errors"] = [{"message": "Geheimfonds"}]
            else:
                inner["transactionDetails"]["id"] = "T-0001"
        return item
    return change


@pytest.mark.parametrize("ident", ["account", "portfolio", "transaction", "pending", "errors"])
def test_an_answer_not_bound_to_what_was_asked_saves_nothing_of_it(home, ident):
    home.box.change_details = swapped(ident)
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert home.filed() == ["D-0001", "D-0002", "D-0005", "D-0007"]
    assert isinstance(stop, ListNotRead)
    home.nothing_private(said, PRIVATE)


@pytest.mark.parametrize("url, word", [
    ("https://evil.example/broker/api/download/x.pdf?id=D-0007", "address_other_host"),
    ("https://secure.scalable.capital/broker/api/download/x.pdf?id=D-0007", "address_other_host"),
    ("http://de.scalable.capital/broker/api/download/x.pdf?id=D-0007", "address_other_host"),
    ("/broker/api/orders/x.pdf?id=D-0007", "address_other_path"),
    ("/broker/api/download/%2e%2e/orders?id=D-0007", "address_other_path"),
    ("../broker/api/download", "address_without_id"),
    ("../broker/api/download?id=", "address_without_id"),
    ("", "address_missing")])
def test_an_address_off_the_download_path_is_never_asked_for(home, url, word):
    home.box.trades[0]["docs"] = [("D-0007", LABEL, url)]
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert "D-0007" not in home.filed() and len(home.filed()) == 5
    assert isinstance(stop, ListNotRead) and '"%s": 1' % word in home.failure()
    assert all("orders" not in p and h == "de.scalable.capital" for m, h, p, o in home.box.requests)


@pytest.mark.parametrize("tab", ["/broker/transactions?portfolioId=x", "/broker/transactions/"])
def test_the_address_melled_read_is_taken(tab):
    here = "https://de.scalable.capital" + tab
    assert site.download_path("./api/download?id=u1uXXXX", here) == (
        "/broker/api/download?id=u1uXXXX", "")
    assert site.download_path("../api/download/a.pdf?id=1", "https://de.scalable.capital/broker/transactions/") == (
        "/broker/api/download/a.pdf?id=1", "")
    assert site.download_path("./api/downloads?id=1", here) == ("", "other_path")
    if not tab.endswith("/"):
        assert site.download_path("../api/download?id=1", here) == ("", "other_path")


def test_documents_with_no_file_name_in_their_address_are_saved(home):
    for t in home.box.trades:
        t["docs"] = [(d[0], d[1], "../broker/api/download?id=%s" % d[0]) for d in t["docs"]]
    home.show()
    assert home.run_all()[0] == 0 and home.filed() == ALL


def test_a_file_name_with_a_space_or_an_umlaut_in_its_address_is_taken():
    here = TRADES_URL
    assert site.download_path(DOWNLOAD + "Kauf%20%C3%BC.pdf?id=1", here)[0]
    assert site.download_path("https://de.scalable.capital" + DOWNLOAD + "a.pdf?id=1", here)[0]


def test_a_request_to_slow_down_stops_at_the_first(home):
    home.box.details_status["T-0006"] = 429
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert home.box.details_asked() == ["T-0007", "T-0006"]
    assert "asked for fewer requests" in said


# -- the list ---------------------------------------------------------------------------

@pytest.mark.parametrize("total", [6, 8])
def test_a_list_that_does_not_number_its_total_is_not_whole(home, total):
    home.box.total = total
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and home.filed() == ALL
    assert not home.listed_whole() and "The list itself was not whole" in said


def test_a_total_of_each_page_alone_is_whole_too(home):
    """MelleD's list says 50 for each page of 50 and fewer on the last."""
    home.box.change_list = lambda item, v: dict(item, total=len(item["transactions"]))
    home.show()
    assert home.run_all()[0] == 0 and home.filed() == ALL
    assert home.listed_whole()


def test_a_page_that_is_short_of_its_own_total_is_not_whole(home):
    def short(item, v):
        total = len(item["transactions"])
        if v["input"].get("cursor") == "3":
            item["transactions"] = item["transactions"][:-1]
        return dict(item, total=total)
    home.box.change_list = short
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and not home.listed_whole()


@pytest.mark.parametrize("how", ["one row", "the whole page"])
def test_a_row_on_two_pages_leaves_such_a_list_not_whole(home, how):
    """It may have pushed another row off its page, which nothing counts."""
    def shifted(item, v):
        if how == "the whole page" and v["input"].get("cursor"):
            return dict(item, transactions=last, total=3, cursor=None)
        if v["input"].get("cursor") == "3":
            item["transactions"][0] = last[0]
        last[:] = item["transactions"][0 if how == "the whole page" else -1:]
        return dict(item, total=len(item["transactions"]))
    last = []
    home.box.change_list = shifted
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and not home.listed_whole()


def test_an_address_of_another_path_gives_its_folders_and_nothing_of_the_file(home):
    home.box.trades[0]["docs"] = [("D-0007", LABEL, "/broker/api/files/Kauf-Geheimfonds.pdf?id=D-0007")]
    home.show()
    home.stops("--all", "--yes")
    said = home.failure()
    folders = json.loads(said)["extra"]["details"]["address_path"]
    assert folders == ["other", "api", "files", "other"]
    home.nothing_private(said, ["Geheimfonds", "D-0007", "Kauf"])


@pytest.mark.parametrize("asked", [{"type": ["BUY"]}, {"status": ["SETTLED"]}, {"searchTerm": "x"},
                                   {"fromDate": "2023-01-01"},
                                   {"includeReinvestmentSubtypes": False}])
def test_a_filtered_list_stops_and_says_to_clear_the_filter(home, asked):
    home.box.page_input.update(asked)
    home.show()
    stop, said = home.stops("--discover")
    assert "Clear every filter" in said and not home.listed_whole()
    assert home.box.details_asked() == [] and "filter" in home.failure()


def test_an_unknown_empty_field_of_the_question_is_no_filter(home):
    home.box.page_input["fromDate"] = None
    home.show()
    assert home.run_all()[0] == 0 and home.filed() == ALL


def test_a_list_that_goes_round_stops(home):
    home.box.change_list = lambda item, v: dict(item, cursor="3")
    home.show()
    stop, said = home.stops("--discover")
    assert "went round" in said and not home.listed_whole()


def test_rows_with_no_day_this_app_reads_are_counted_and_never_asked_about(home):
    home.box.trades[1]["stamp"] = "1672185600000"
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and "T-0006" not in home.box.details_asked()
    assert '"without_id_or_date": 1' in home.failure()
    assert '"date_is_a_number": 1' in home.failure()


def test_a_discover_that_is_not_whole_stops_with_its_own_file(home):
    home.box.details_status["T-0006"] = 400
    home.show()
    stop, said = home.stops("--discover")
    assert isinstance(stop, ListNotRead) and not home.listed_whole()
    assert '"last_status": 400' in home.failure() and home.box.downloads() == []


# -- sessions, refusals and redirects ------------------------------------------------------

def test_a_sign_in_page_or_a_refused_list_stops_as_signed_out(home):
    home.show()
    home.box.signed_out = True
    stop, said = home.stops("--discover")
    assert "session has most likely ended" in said and home.store("discovery.json") == {}


def test_questions_refused_once_are_asked_again_after_the_list_is_heard_again(home):
    home.show()
    home.box.refuse_once = ["T-0006"]
    first = home.box.loaded
    code, said = home.run_all()
    assert home.box.loaded == first + 2 and home.filed() == ALL and code == 0


def test_a_tab_taken_elsewhere_stops_and_is_never_taken_back(home, monkeypatch):
    home.show()
    real = site.read_details

    def leave(*a):
        home.page.goto(ORIGIN + OVERVIEW)
        return real(*a)
    monkeypatch.setattr(site, "read_details", leave)
    stop, said = home.stops("--all", "--yes")
    assert "the tab left the portfolio's Transaktionen page" in said
    assert home.page.url == ORIGIN + OVERVIEW


def test_a_document_refused_fails_alone_and_three_stop_the_run(home):
    home.box.files["D-0007"] = (403, "text/html", "no", {})
    home.show()
    code, said = home.run_all()
    assert code == 1 and home.filed() == [d for d in ALL if d != "D-0007"]
    for d in ALL:
        home.box.files[d] = (403, "text/html", "no", {})
    home.clear()
    stop, said = home.stops("--all", "--yes", "--redownload")
    assert "Three trade confirmations in a row were refused" in said
    assert len(home.box.downloads()) == 3


@pytest.mark.parametrize("status", [500, 200])
def test_a_list_not_read_after_a_refusal_stops_the_run_and_is_no_session_check(home, status):
    """A question refused, then a list that answers 500, or 200 with no list
    in it. Neither shows a session, and neither is one transaction's failure."""
    home.box.details_status["T-0006"] = 403
    real = home.box.list_item

    def later(variables):
        again = "T-0006" in home.box.details_asked()
        home.box.list_status = status if again else None
        return {"data": {"account": None}} if again else real(variables)
    home.box.list_item = later
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert home.box.details_asked() == ["T-0007", "T-0006"]
    assert home.filed() == [] and not home.listed_whole()
    assert "could not be read to their end" in said


def test_a_file_refused_while_the_list_is_not_read_again_stops_the_run(home):
    home.box.files["D-0007"] = (403, "text/html", "no", {})
    real = home.box.list_item

    def later(variables):
        home.box.list_status = 500 if home.box.downloads() else None
        return real(variables)
    home.box.list_item = later
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead) and home.box.downloads() == ["D-0007"]
    assert not home.listed_whole() and home.store("progress.json") == {}


def test_a_file_answered_with_slow_down_stops_at_the_first_and_is_taken_later(home):
    home.box.files["D-0066"] = (429, "text/html", "no", {})
    home.show()
    stop, said = home.stops("--all", "--yes")
    asked = home.box.downloads()
    assert asked[-1] == "D-0066" and len(asked) < 6
    assert "asked for fewer requests" in said and '"too_many_requests": 1' in home.failure()
    assert home.listed_whole()
    home.box.files = {}
    home.clear()
    code, said = home.run("--resume")
    assert code == 0 and home.filed() == ALL


def test_slow_down_heard_while_a_refused_file_is_on_its_way_loads_nothing_again(home, monkeypatch):
    home.box.files["D-0007"] = (403, "text/html", "no", {})
    real = site._ask_file

    def slowed(*a, **k):
        site._heard["slow_down"] = True
        return real(*a, **k)

    monkeypatch.setattr(site, "_ask_file", slowed)
    home.show()
    first = home.box.loaded
    stop, said = home.stops("--all", "--yes")
    assert "asked for fewer requests" in said and home.box.downloads() == ["D-0007"]
    assert home.box.loaded == first + 1


def test_a_list_answered_with_slow_down_stops_and_says_so(home):
    home.show()
    home.box.list_status = 429
    stop, said = home.stops("--discover")
    assert "asked for fewer requests" in said and home.box.details_asked() == []


def test_slow_down_in_answer_to_the_pages_own_hover_stops_the_run(home):
    home.box.hover = True
    for n in range(1, 8):
        home.box.details_status["T-000%d" % n] = 429
    home.show()
    home.box.sent = []
    stop, said = home.stops("--all", "--yes")
    assert "asked for fewer requests" in said
    assert home.box.sent and all("x-standin" in h for h in home.box.sent)


def test_the_pointer_stops_at_the_first_slow_down(home, monkeypatch):
    monkeypatch.setattr(site, "HOVER_MS", 300)
    home.box.hover = True
    for n in range(1, 8):
        home.box.details_status["T-000%d" % n] = 429
    home.box.size = 7
    home.show()
    home.stops("--discover")
    assert len(home.box.details_asked()) == 1


def test_slow_down_heard_before_the_first_hover_moves_no_pointer(home, monkeypatch):
    real = site._carried
    monkeypatch.setattr(site, "_carried", lambda h: site._heard.update(slow_down=True) or real(h))
    home.box.hover = True
    home.show()
    stop, said = home.stops("--discover")
    assert "asked for fewer requests" in said and home.box.details_asked() == []


def test_only_the_named_headers_are_held_once_the_list_is_heard(home, monkeypatch):
    home.show()
    held = []
    real = site._filters
    monkeypatch.setattr(site, "_filters", lambda item: held.append(
        sys._getframe(1).f_locals.get("lists")) or real(item))
    site.forget()
    site.hear_trades(home.page)
    lists = next(x for x in held if x)
    assert all(set(h) <= set(site._CARRIED_HEADERS) for _item, _answer, _url, h in lists)


def test_slow_down_to_one_of_two_first_lists_stops_the_run(home):
    home.page.add_init_script("""addEventListener("DOMContentLoaded", () => fetch("/broker/api/data",
      {method: "POST", body: JSON.stringify([{operationName: "moreTransactions",
        query: "query moreTransactions { account { id } }", variables: {personId: "x",
        portfolioId: new URLSearchParams(location.search).get("portfolioId"),
        input: {pageSize: 99}}}])}))""")
    real = home.box.list_item

    def one_slow(variables):
        home.box.list_status = 429 if variables["input"]["pageSize"] == 99 else None
        return real(variables)
    home.box.list_item = one_slow
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert "asked for fewer requests" in said and home.box.details_asked() == []


def test_only_the_named_headers_go_with_a_question_and_none_is_written(home):
    home.show()
    home.box.sent = []
    home.box.details_status["T-0006"] = 500
    stop, said = home.stops("--all", "--yes")
    ours = [h for h in home.box.sent if "x-standin" not in h]
    # Two more pages of the list and seven transactions.
    assert len(home.box.sent) == 10 and len(ours) == 9
    for h in ours:
        assert h["authorization"] == "Bearer standin-geheim"
        assert h["apollographql-client-name"] == "standin-web"
    told = json.loads(home.failure())["extra"]["headers"]
    assert told == {"accept": True, "authorization": True, "client_name": True,
                    "client_version": False, "content_type": True, "others": 1}
    written = [p for p in home.out.rglob("*") if p.is_file() and p.suffix != ".pdf"]
    assert written and all(b"standin-geheim" not in p.read_bytes()
                           and b"standin-web" not in p.read_bytes() for p in written)
    assert "geheim" not in said


def test_a_question_or_a_file_that_never_ends_is_unread_after_its_deadline(home, monkeypatch):
    monkeypatch.setattr(site, "ASK_MS", 400, raising=False)
    monkeypatch.setattr(site, "FILE_MS", 400, raising=False)
    home.page.set_default_timeout(5000)
    home.show()
    # The page's own fetch is kept for its own question, and never answers
    # for one transaction and one file.
    home.page.add_init_script("""{
      const real = window.fetch;
      window.fetch = (u, o) => {
        const stuck = String(o && o.body).includes("T-0006") || String(u).includes("D-0005");
        if (!stuck) return real(u, o);
        return new Promise((yes, no) => {
          if (o.signal) o.signal.addEventListener("abort", () => no(o.signal.reason));
          else setTimeout(() => no(new Error("never")), 4000);
        });
      };
    }""")
    stop, said = home.stops("--all", "--yes")
    assert isinstance(stop, ListNotRead)
    assert home.filed() == ["D-0001", "D-0002", "D-0007"]
    assert json.loads(home.failure())["extra"]["details"]["timeout"] == 1
    assert json.loads(home.failure())["extra"]["files"]["timeout"] == 1


ANSWER_KEYS = ("last_status", "type_", "body_", "error_")


def answers_of(home) -> dict:
    """The failure file as it was written and read back, and its answers."""
    report = json.loads(home.failure())
    return {k: v for k, v in report["extra"]["answers"].items()}


def no_private_in(home, *words):
    text = home.failure().lower()
    for word in ("secret", "example.test", "d-0007", "t-0007") + words:
        assert word not in text, word


@pytest.mark.parametrize("answer, counted", [
    ((404, "application/json", '{"url": "https://example.test/secret-id"}', {}),
     {"last_status": 404, "type_json": 1}),
    ((500, "text/html; charset=utf-8", "<html>secret-body</html>", {}),
     {"last_status": 500, "type_html": 1}),
    ((410, "", "", {}), {"last_status": 410, "type_none": 1}),
    ((200, "application/octet-stream", "", {}),
     {"last_status": 200, "type_other": 1, "body_empty": 1}),
    ((200, "application/json", '{"signed": "secret-body"}', {}),
     {"last_status": 200, "type_json": 1}),
    # A refusal while the list still reads, and a redirect.
    ((403, "text/html", "secret-body", {}), {"last_status": 403, "type_html": 1}),
    ((401, "application/json", "secret-body", {}), {"last_status": 401, "type_json": 1}),
])
def test_a_file_that_failed_says_how_in_fixed_words_and_never_what_it_held(home, answer, counted):
    home.box.files["D-0007"] = answer
    home.show()
    code, said = home.run_all()
    assert home.filed() == [d for d in ALL if d != "D-0007"]
    assert answers_of(home) == counted
    no_private_in(home)


def test_a_file_answered_with_slow_down_says_its_status_and_kind(home):
    home.box.files["D-0066"] = (429, "text/html", "secret-body", {})
    home.show()
    stop, said = home.stops("--all", "--yes")
    assert answers_of(home) == {"last_status": 429, "type_html": 1}
    assert json.loads(home.failure())["extra"]["files"]["too_many_requests"] == 1
    no_private_in(home)


def test_a_file_that_failed_and_then_a_slow_down_that_stopped_the_run_leave_the_one_file_of_the_first(home):
    """One file per run. The first failure wrote it, so a stop that follows
    leaves it as it is, with the answers it had counted by then."""
    home.box.files["D-0007"] = (404, "application/json", "secret-body", {})
    home.box.files["D-0066"] = (429, "text/html", "secret-body", {})
    home.show()
    stop, said = home.stops("--all", "--yes")
    asked = home.box.downloads()
    assert asked.index("D-0007") < asked.index("D-0066") and asked[-1] == "D-0066"
    assert len(home.failure_files()) == 1
    assert json.loads(home.failure())["extra"]["answers"] == {"last_status": 404, "type_json": 1}
    no_private_in(home)


def test_a_file_whose_body_never_ends_says_what_the_tab_saw_of_its_answer(home, monkeypatch):
    home.show()
    real = site._ask_file

    def stalled(page, url, *a, **k):
        real(page, url, *a, **k)        # the tab sees the 200 and its type
        return {"status": 0, "timeout": True, "redirected": False, "ct": "", "b64": ""}
    monkeypatch.setattr(site, "_ask_file", stalled)
    code, said = home.run_all()
    assert answers_of(home) == {"last_status": 200, "type_pdf": 1}
    assert json.loads(home.failure())["extra"]["files"]["timeout"] >= 1
    no_private_in(home)


def test_a_redirect_not_followed_says_the_status_and_type_the_tab_saw_as_written(tmp_path):
    """The page's own request gets no status and no type from a redirect it
    was told not to follow, and the tab's listener saw both."""
    import glob
    from paperpull_core import failure
    site._heard.pop("tally", None)
    opaque = {"status": 0, "redirected": True, "ct": "", "b64": ""}
    site._count_answer(site._as_seen(opaque, {"status": 302, "ct": "text/html; charset=utf-8"}))
    failure.write_failure(str(tmp_path), "run", "take the document", "refused",
                          provider="Scalable Capital", extra=site.trade_counts(),
                          say=lambda *a: None)
    (path,) = glob.glob(str(tmp_path / "*.json"))
    text = open(path, encoding="utf-8").read()
    assert json.loads(text)["extra"]["answers"] == {"last_status": 302, "type_html": 1}
    assert "charset" not in text


def test_a_file_whose_body_cannot_be_decoded_says_so_in_a_word_of_ours(home, monkeypatch):
    home.show()
    real = site._ask_file

    def broken(page, url, *a, **k):
        got = real(page, url, *a, **k)
        return dict(got, b64="!") if "D-0007" in url else got
    monkeypatch.setattr(site, "_ask_file", broken)
    code, said = home.run_all()
    assert answers_of(home) == {"last_status": 200, "type_pdf": 1, "body_invalid": 1}
    no_private_in(home)


@pytest.mark.parametrize("error, word", [
    (ValueError("secret-body at https://example.test/x?id=D-0007"), "value"),
    (TimeoutError("secret-body"), "timeout"),
    (ConnectionResetError("secret-body"), "network"),
    (LookupError("secret-body"), "other")])
def test_a_file_whose_fetch_throws_names_a_kind_of_error_of_ours_only(home, monkeypatch, error, word):
    home.show()

    def throws(*a, **k):
        raise error
    monkeypatch.setattr(site, "_ask_file", throws)
    code, said = home.run_all()
    report = json.loads(home.failure())["extra"]
    assert report["files"]["failed"] >= 1 and report["answers"]["error_" + word] >= 1
    assert all(k.startswith("error_") for k in report["answers"])
    no_private_in(home, type(error).__name__.lower())


# -- a day that changes ---------------------------------------------------------------

def test_a_document_not_saved_yet_takes_its_transactions_new_day(home):
    home.show()
    home.run("--discover")
    home.box.trades[1]["day"] = "2024-01-02"
    code, said = home.run_all("--start-date", "2024-01-01")
    assert code == 0 and home.filed() == ["D-0006", "D-0066"]
    kept = home.store("progress.json")
    assert {v["date"] for v in kept.values()} == {"2024-01-02"}
    assert all(v["pdf_filename"].startswith("2024-01-02") for v in kept.values())


def test_a_day_moved_out_of_the_dates_asked_for_is_not_filed_by_the_old_one(home):
    home.show()
    home.run("--discover")
    home.box.trades[1]["day"] = "2024-01-02"
    home.run_all("--start-date", "2023-03-06", "--end-date", "2023-12-31")
    assert home.filed() == ["D-0007"]


def test_a_resume_files_by_the_day_the_transaction_has_now(home):
    home.show()
    home.run("--discover")
    home.box.trades[0]["day"] = "2024-01-02"
    code, said = home.run("--resume")
    assert code == 0 and home.filed() == ALL
    kept = home.store("progress.json")["id:tx:T-0007:D-0007"]
    assert kept["date"] == "2024-01-02" and kept["pdf_filename"].startswith("2024-01-02")
    assert home.store("discovery.json")["id:tx:T-0007:D-0007"]["date"] == "2024-01-02"


def test_a_resume_weighs_the_dates_asked_for_by_the_day_it_has_now(home):
    home.show()
    home.run("--discover")
    home.box.trades[0]["day"] = "2024-01-02"
    code, said = home.run("--resume", "--start-date", "2023-03-06", "--end-date", "2023-12-31")
    assert code == 0 and home.filed() == ["D-0006", "D-0066"]
    assert "D-0007" not in home.box.downloads() and "outside the dates asked for" in said


def test_a_saved_document_keeps_its_day_and_its_file(home):
    home.show()
    home.run_all()
    before, files = home.store("discovery.json"), sorted(home.out.rglob("*.pdf"))
    home.box.trades[1]["day"] = "2024-01-02"
    home.clear()
    assert home.run_all()[0] == 0
    assert home.store("discovery.json") == before and home.box.downloads() == []
    assert sorted(home.out.rglob("*.pdf")) == files


def test_deleting_the_transactions_file_asks_about_everything_again(home):
    home.show()
    home.run_all()
    (home.out / docs.TRANSACTIONS_FILE).unlink()
    home.box.trades[5]["docs"] = [("D-0022", LABEL)]
    home.clear()
    assert home.run_all()[0] == 0
    assert len(home.box.details_asked()) == 7 and home.box.downloads() == ["D-0022"]


# -- the document is its own ------------------------------------------------------------

def test_a_pdf_naming_another_security_is_never_filed(home):
    home.box.files["D-0007"] = (200, "application/pdf",
                                trade_pdf("D-0007", "2023-03-07", OTHER_ISIN), {})
    home.show()
    code, said = home.run_all()
    assert code == 1 and "D-0007" not in home.filed() and len(home.in_review()) == 1
    assert "names another security than its transaction" in said
    home.nothing_private(said, PRIVATE)


def test_a_pdf_naming_another_security_is_asked_for_again_until_it_is_right(home):
    wrong = (200, "application/pdf", trade_pdf("D-0007", "2023-03-07", OTHER_ISIN), {})
    home.box.files["D-0007"] = wrong
    home.show()
    home.run_all()
    for _ in range(2):
        home.clear()
        code, said = home.run_all()
        assert code == 1 and home.box.downloads() == ["D-0007"]
        assert len(home.in_review()) == 1
    home.box.files = {}
    home.clear()
    assert home.run_all()[0] == 0 and home.filed() == ALL
    kept = home.store("progress.json")["id:tx:T-0007:D-0007"]
    assert kept["state"] == "Completed" and "Manual Review" not in kept["pdf_path"]
    home.clear()
    assert home.run_all()[0] == 0 and home.box.downloads() == []


@pytest.mark.parametrize("url", ["", "https://evil.example/x.pdf?id=D-0007"])
def test_a_known_document_with_no_address_to_use_is_not_read_and_never_gone(home, url):
    home.show()
    home.run("--discover")
    assert home.listed_whole()
    home.box.trades[0]["docs"] = [("D-0007", LABEL, url)]
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead) and not home.listed_whole()
    assert "no longer names this document" not in said
    assert '"not_read": 1' in home.failure()
    assert home.filed() == [d for d in ALL if d != "D-0007"]


def test_a_download_again_that_is_wrong_is_kept_beside_the_right_one(home):
    wrong = (200, "application/pdf", trade_pdf("D-0007", "2023-03-07", OTHER_ISIN), {})
    home.box.files["D-0007"] = wrong
    home.show()
    home.run_all()
    home.box.files = {}
    home.run_all()
    kept = home.store("progress.json")["id:tx:T-0007:D-0007"]
    home.box.files["D-0007"] = wrong
    home.run_all("--redownload")
    assert len(home.in_review()) == 2
    assert home.store("progress.json")["id:tx:T-0007:D-0007"]["pdf_path"] == kept["pdf_path"]


def test_a_document_beside_one_that_cannot_be_read_is_saved_and_the_list_is_not_whole(home):
    home.show()
    home.run("--discover")
    assert home.listed_whole()
    home.box.trades[0]["docs"] = [("D-0007", LABEL), ("D-0077", LABEL, "")]
    stop, said = home.stops("--resume")
    assert isinstance(stop, ListNotRead) and home.filed() == ALL and not home.listed_whole()


def test_a_partly_read_answer_on_a_resume_is_asked_for_again_by_the_next_run(home):
    home.show()
    home.run("--discover")
    home.box.trades[0]["docs"] = [("D-0007", LABEL), ("D-0077", LABEL, "")]
    home.stops("--resume")
    home.box.trades[0]["docs"] = [("D-0007", LABEL), ("D-0077", LABEL)]
    home.clear()
    assert home.run_all()[0] == 0
    assert home.box.details_asked()[0] == "T-0007" and home.box.downloads() == ["D-0077"]
    assert home.listed_whole()


@pytest.mark.parametrize("strict", [False, True])
def test_a_retry_whose_text_cannot_be_read_is_asked_for_again(home, strict):
    home.config["refuse_wrong_documents"] = strict
    home.write_config()
    home.box.files["D-0007"] = (200, "application/pdf", trade_pdf("D-0007", "2023-01-01"), {})
    home.show()
    home.run_all()
    home.box.files["D-0007"] = (200, "application/pdf", text_pdf(["x"]), {})
    for _ in range(2):
        home.clear()
        code, said = home.run_all()
        assert code == 1 and home.box.downloads() == ["D-0007"]
        assert "could not be read to check its day" in said and len(home.in_review()) == 1
    home.box.files = {}
    home.clear()
    assert home.run_all()[0] == 0 and home.filed() == ALL
    home.clear()
    assert home.run_all()[0] == 0 and home.box.downloads() == []


def test_a_pdf_kept_for_its_day_is_asked_for_again_until_it_fits(home):
    home.box.files["D-0007"] = (200, "application/pdf", trade_pdf("D-0007", "2023-01-01"), {})
    home.show()
    home.run_all()
    for _ in range(2):
        home.clear()
        assert home.run_all()[0] == 1 and home.box.downloads() == ["D-0007"]
        assert len(home.in_review()) == 1
    # The same PDF, once the transaction's history says its day.
    home.box.trades[0]["history"] = ["2023-01-01T09:00:00Z"]
    home.clear()
    assert home.run_all()[0] == 0 and home.filed() == ALL
    home.clear()
    assert home.run_all()[0] == 0 and home.box.downloads() == []


def test_a_confirmation_that_could_not_be_kept_for_review_is_a_failed_one(home):
    """One cut short is in no folder, so it counts as failed and is asked for
    again, and is filed once it comes whole (#333)."""
    home.box.files["D-0007"] = (200, "application/pdf", trade_pdf("D-0007", "2023-01-01")[:60], {})
    home.show()
    code, said = home.run_all()
    assert code == 1 and "cut short" in said
    assert "D-0007" not in home.filed() and home.in_review() == []
    assert [r["state"] for r in home.store("progress.json").values()].count("Failed") == 1
    home.box.files = {}
    home.clear()
    assert home.run_all()[0] == 0 and home.filed() == ALL


def test_a_document_its_transaction_no_longer_names_is_gone(home):
    home.show()
    home.run("--discover")
    home.box.trades[0]["docs"] = []
    code, said = home.run("--resume")
    assert code == 0 and "no longer names this document" in said and home.listed_whole()


def test_a_pdf_may_print_any_day_of_its_transactions_history(home):
    home.box.trades[0]["history"] = ["2023-03-03T09:00:00Z"]
    home.box.files["D-0007"] = (200, "application/pdf", trade_pdf("D-0007", "2023-03-03"), {})
    home.box.files["D-0002"] = (200, "application/pdf", trade_pdf("D-0002", "2022-02-02"), {})
    home.show()
    code, said = home.run_all()
    assert code == 1 and home.filed() == [d for d in ALL if d != "D-0002"]
    assert "does not print a day of its transaction" in said


@pytest.mark.parametrize("text, name", [
    ("mutation moreTransactions { x }", "moreTransactions"),
    ("query moreTransactions { x } mutation b { y }", "moreTransactions"),
    ("query other { x }", "moreTransactions"), ("query placeOrder { x }", "placeOrder"),
    ("query moreTransactions($a: B = {c: 1}) { account(id: $a) { id } person { name } }",
     "moreTransactions"),
    ("query moreTransactions { account { id } ...More }", "moreTransactions"),
    (None, "moreTransactions")])
def test_nothing_but_the_two_questions_can_be_sent(text, name):
    assert not site.is_read_question(text, name)


def test_a_question_about_the_account_alone_is_one():
    assert site.is_read_question("query moreTransactions($a: B = {c: 1}) {\n  account(id: $a) "
                                 "{ id }\n  __typename\n}\nfragment F on T { person }",
                                 "moreTransactions")


def test_the_apps_own_question_is_one():
    assert site.is_read_question(site.DETAILS_QUESTION, "getTransactionDetails")


def test_login_and_diagnose_on_transaktionen_ask_nothing(home):
    home.show()
    code, said = home.run("--login")
    assert "reads that portfolio's trade confirmations" in said and home.box.asked == []
    home.run("--diagnose")
    assert home.box.details_asked() == [] and home.box.downloads() == []
    told = home.store("Diagnostics/diagnose-documents.json")["transactions"]
    assert told["list"]["rows"] == 3 and told["list"]["total"] == 7
    # The survey keeps the words of the page's own path, as it always has.
    home.nothing_private("", [w for w in PRIVATE if w != "/standin/"])


def test_a_tab_on_the_sign_in_page_is_not_read(home):
    home.page.goto(SIGN_IN)
    with pytest.raises(site.SessionExpired):
        site.hear_trades(home.page)
