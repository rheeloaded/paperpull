"""A card year Chase's own list answer says has no statement (#124, #256).

Opening a card makes the page fetch Chase's docref/list for that card and
the year chosen. For a card year with no statement Chase answers status 200
with no document array, and its table draws no row. The walk used to wait
for a row that never came and name the statement rows it could not read, so
every run on such a login stopped, and dertbv's login (#256) has one card
year that is empty for good.

Now such a card year counts as read empty, but only on proof from Chase's
own answer to the page's own request for that card and that year, seen
while the app opened that card. A late answer of another card or year, an
answer to a request sent before the press, two answers in one look, an
answer for a year the picker did not choose, a failed answer, an answer of
an unknown shape, an answer with documents and no row, and an answer that
lands after the wait all leave the list not whole, as before.

A made-up page served to a bundled Chromium, every other address refused.
Chase's answers are served by a route from a table each test fills in.
Every card, id, date and PDF is invented.
"""
import base64
import json
import logging
import sys
from pathlib import Path
from urllib.parse import parse_qs

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import chase_docs as app_mod
import chase_site as site
from paperpull_core import listing
from paperpull_core.testkit import text_pdf


DASHBOARD = "https://secure.chase.com/web/auth/dashboard"
PERSONAL = "#/dashboard/mydocs/documents/statements"
DOCREF = "https://secure.chase.com/svc/rr/documents/secure/idal/v2/docref/list"
CARDS = ("EXAMPLE ONE (...0001)", "EXAMPLE TWO (...0002)")
IDS = ("71000001", "71000002")
YEARS = ("2032", "2031", "2030")
FILTERS = {"2032": "CURRENT_YEAR", "2031": "CURRENT_YEAR_MINUS_1",
           "2030": "CURRENT_YEAR_MINUS_2"}
MONTHS = (1, 2, 3)
PAYEE = 90817263
# The 0.72.0 file's shape of an empty answer, with two invented names for the
# two true or false keys it masked.
EMPTY = {"code": "EXAMPLE_CODE", "payeeId": PAYEE, "paperless": True,
         "exampleCopy": False, "exampleFlag": False}


def with_docs(n, year="2031"):
    return dict(EMPTY, idaldocRefs=[
        {"documentId": f"EXAMPLEDOC{i}", "documentDate": f"{year}0{i + 1}09",
         "documentTypeDesc": "Statement", "pageCount": "3"} for i in range(n)])


def answer(body=EMPTY, status=200, hold=None, content_type="application/json", headers=None):
    """One answer of the route. hold "next" keeps it until the next docref
    request arrives, an (id, filter) until a request for that arrives, and
    "manual" until the test lets it go."""
    return {"body": body, "status": status, "hold": hold,
            "content_type": content_type, "headers": headers or {}}


def every_year_with_rows():
    return {(i, y): len(MONTHS) for i in range(len(CARDS)) for y in YEARS}


def docs_for_every_drawn(rows):
    return {(IDS[i], FILTERS[y]): answer(with_docs(n, y)) for (i, y), n in rows.items() if n}


def pdf_key(i, date):
    return f"{i}:{date}"


def fixture_page(rows, *, stale=False, ignore_picker=False, no_filter=False,
                 open_on_load=None, extra=None, address=None):
    """rows, {(card, year): rows drawn}. extra, {card: [ids]} also fetched
    when that card opens. open_on_load, a card open when the page loads,
    whose fetch the page sends then. address, what opening a card does to
    the address. None leaves it, "own" moves it to the statements route
    ending in the card's id as Chase's newer route does (#256), and
    {card: fragment} moves it to that fragment."""
    pdfs, items = {}, []
    for i, card in enumerate(CARDS):
        tables = []
        for year in YEARS:
            body = ""
            for m in MONTHS[:rows.get((i, year), 0)]:
                date = f"{year}-{m:02d}-09"
                pdfs[pdf_key(i, date)] = base64.b64encode(text_pdf([card, date])).decode("ascii")
                month = ("Jan", "Feb", "Mar")[m - 1]
                body += (f'<tr><td><button type="button" aria-label="{month} 9, {year} Download" '
                         f'data-pdf="{pdf_key(i, date)}"></button></td></tr>')
            hidden = "" if year == YEARS[0] else "hidden"
            tables.append(f'<table data-year="{year}" {hidden}><tbody>{body}</tbody></table>')
        opened = i == open_on_load
        items.append(f'<mds-accordion-item><button type="button" class="card" '
                     f'aria-expanded="{"true" if opened else "false"}">{card}</button>'
                     f'<div class="panel" {"" if opened else "hidden"}>{"".join(tables)}</div>'
                     f'</mds-accordion-item>')
    options = "".join(f'<div role="option">{y}</div>' for y in YEARS)
    cfg = {"ids": list(IDS), "filters": FILTERS, "stale": stale, "ignorePicker": ignore_picker,
           "noFilter": no_filter, "openOnLoad": open_on_load,
           "extra": {str(k): v for k, v in (extra or {}).items()}, "docref": DOCREF,
           "address": ({str(k): v for k, v in address.items()}
                       if isinstance(address, dict) else address)}
    return f"""<!doctype html><main>
      <mds-data-table-action-bar><mds-select>
        <button type="button" aria-haspopup="listbox" aria-expanded="false">{YEARS[0]}</button>
        <div role="listbox" hidden>{options}</div>
      </mds-select></mds-data-table-action-bar>
      {''.join(items)}
    </main><script>
      const cfg = {json.dumps(cfg)};
      const pdfs = {json.dumps(pdfs)};
      window.fetches = 0;
      window.downloads = 0;
      window.pages = 0;
      window.submitted = 0;
      document.addEventListener('submit', e => {{ e.preventDefault(); window.submitted++; }});
      const picker = document.querySelector('mds-select button');
      const menu = picker.nextElementSibling;
      const headers = [...document.querySelectorAll('button.card')];
      function send(id, year) {{
        window.fetches++;
        const filter = cfg.ignorePicker ? 'CURRENT_YEAR' : cfg.filters[year];
        const body = cfg.noFilter ? `accountFilter=${{id}}`
          : `accountFilter=${{id}}&dateFilter.idalDateFilterType=${{filter}}`;
        fetch(cfg.docref, {{method: 'POST', body,
          headers: {{'content-type': 'application/x-www-form-urlencoded'}}}}).catch(() => {{}});
      }}
      function fetchFor(i) {{
        const year = picker.textContent.trim();
        send(cfg.ids[i], year);
        for (const id of cfg.extra[String(i)] || []) send(id, year);
      }}
      function showMenu(open) {{
        picker.setAttribute('aria-expanded', String(open));
        menu.hidden = !open;
      }}
      picker.addEventListener('click', () => showMenu(menu.hidden));
      picker.addEventListener('keydown', e => {{ if (e.key === 'Escape') showMenu(false); }});
      menu.addEventListener('click', e => {{
        const year = e.target.innerText.trim();
        picker.textContent = year;
        for (const table of document.querySelectorAll('table[data-year]'))
          if (!cfg.stale || table.dataset.year === year) table.hidden = table.dataset.year !== year;
        showMenu(false);
        headers.forEach((h, i) => {{ if (h.getAttribute('aria-expanded') === 'true') fetchFor(i); }});
      }});
      headers.forEach((header, i) => {{
        header.addEventListener('click', () => {{
          const open = header.getAttribute('aria-expanded') === 'false';
          header.setAttribute('aria-expanded', String(open));
          header.nextElementSibling.hidden = !open;
          if (open) {{
            if (cfg.address === 'own') location.hash = '/dashboard/mydocs/documents/STATEMENTS/' + cfg.ids[i];
            else if (cfg.address && cfg.address[String(i)] !== undefined) location.hash = cfg.address[String(i)];
            fetchFor(i);
          }}
        }});
      }});
      if (cfg.openOnLoad !== null) fetchFor(cfg.openOnLoad);
      for (const button of document.querySelectorAll('[data-pdf]')) {{
        button.addEventListener('click', () => {{
          window.downloads++;
          const bytes = Uint8Array.from(atob(pdfs[button.dataset.pdf]), c => c.charCodeAt(0));
          const link = document.createElement('a');
          link.href = URL.createObjectURL(new Blob([bytes], {{type: 'application/pdf'}}));
          link.download = 'made-up.pdf';
          link.click();
        }});
      }}
    </script>"""


class Chase:
    """The route's side, the table of answers and what it saw."""

    def __init__(self):
        self.table = {}
        self.seen = []
        self.held = []

    def let_go(self):
        held, self.held = self.held, []
        for route, ans in held:
            self.fulfill(route, ans)

    @staticmethod
    def fulfill(route, ans):
        body = ans["body"]
        try:
            route.fulfill(status=ans["status"], headers=ans["headers"],
                          content_type=ans["content_type"],
                          body=body if isinstance(body, str) else json.dumps(body))
        except Exception:
            pass

    def __call__(self, route):
        form = parse_qs(route.request.post_data or "")
        key = (form.get("accountFilter", [""])[0],
               form.get("dateFilter.idalDateFilterType", [""])[0])
        self.seen.append(key)
        due = [h for h in self.held if h[1]["hold"] in ("next", key)]
        self.held = [h for h in self.held if h not in due]
        for r, a in due:
            self.fulfill(r, a)
        ans = self.table.get(key)
        if isinstance(ans, list):
            ans = ans.pop(0) if len(ans) > 1 else ans[0]
        if ans is None:
            route.abort()
        elif ans["hold"]:
            self.held.append((route, ans))
        else:
            self.fulfill(route, ans)


@pytest.fixture(params=[None, "own"], ids=["address fixed", "address follows the card"])
def open_statements(monkeypatch, request):
    """Every case here runs twice, on a page whose address stays put and on
    one whose address moves to each pressed card's id as Chase's newer
    route does (#256, 2026-12-06)."""
    yield from drive_statements(monkeypatch, request.param)


def drive_statements(monkeypatch, follow):
    pw = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(site, "_PERSONAL_ROWS_TIMEOUT_MS", 300)
    monkeypatch.setattr(site, "_local_day", lambda: (int(YEARS[0]), 6, 15), raising=False)
    asked = []

    def no_request(_self):
        asked.append(1)
        raise AssertionError("the app asked Chase for something itself")
    monkeypatch.setattr(pw.Page, "request", property(no_request))
    monkeypatch.setattr(pw.BrowserContext, "request", property(no_request))
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        except pw.Error as exc:
            pytest.skip(f"no browser to drive: {exc}")
        context = browser.new_context(accept_downloads=True, service_workers="block")
        context.route("**/*", lambda route: route.abort())
        chase = Chase()
        context.route(DOCREF, chase)
        page = context.new_page()
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 25))

        def open_page(rows, answers, at=PERSONAL, **shape):
            shape.setdefault("address", follow)
            chase.table.clear()
            chase.table.update(answers)
            context.unroute(DASHBOARD)
            context.route(DASHBOARD, lambda r: r.fulfill(
                content_type="text/html", body=fixture_page(rows, **shape)))
            page.goto(DASHBOARD + at)
            page.chase = chase
            return page

        open_page.asked = asked
        yield open_page
        chase.let_go()
        browser.close()
    assert not asked


def listed(got, year=None):
    return sorted((d["account"], d["date"]) for d in got if year is None or d["date"][:4] == year)


def drawn(rows, year=None):
    return sorted((CARDS[i], f"{y}-{m:02d}-09") for (i, y), n in rows.items()
                  for m in MONTHS[:n] if year is None or y == year)


def read_only(page):
    """Nothing pressed but headers and the picker, and nothing asked of
    Chase but what the page itself fetched."""
    sent = page.evaluate("window.fetches")
    assert len(page.chase.seen) == sent
    assert page.evaluate("[window.downloads, window.pages, window.submitted]") == [0, 0, 0]


def proven(got):
    return tuple(getattr(got, "proven_empty", ()))


# -- the bug ---------------------------------------------------------------------

def one_card_empty_in_2031(body):
    rows = {(0, "2032"): 3, (0, "2031"): 0, (0, "2030"): 3}
    answers = docs_for_every_drawn(rows)
    answers[(IDS[0], FILTERS["2031"])] = answer(body)
    return rows, answers


@pytest.mark.parametrize("body", [EMPTY, dict(EMPTY, idaldocRefs=[])],
                         ids=["no document key", "an empty document list"])
def test_a_card_year_chase_says_is_empty_is_read_empty(open_statements, body, caplog):
    """Cases 1 and 2. A card year Chase answers with no document is read
    empty, and every other row is listed, with nothing passed over."""
    caplog.set_level(logging.DEBUG)
    rows, answers = one_card_empty_in_2031(body)
    rows.update({(1, y): 3 for y in YEARS})
    answers.update(docs_for_every_drawn({(1, y): 3 for y in YEARS}))
    page = open_statements(rows, answers)
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert proven(got) == ((CARDS[0], "2031"),)
    said = [r.getMessage() for r in caplog.records]
    assert any("2031" in line and "0 document(s)" in line for line in said)
    read_only(page)
    no_secret_in(caplog)


def dertbv_shape():
    """Case 3. Two cards, card TWO empty for good in 2031, card ONE with rows
    in every year."""
    rows = every_year_with_rows()
    rows[(1, "2031")] = 0
    answers = docs_for_every_drawn(rows)
    answers[(IDS[1], FILTERS["2031"])] = answer(EMPTY)
    return rows, answers


def test_two_cards_with_one_card_year_empty_for_good(open_statements, caplog):
    caplog.set_level(logging.DEBUG)
    rows, answers = dertbv_shape()
    page = open_statements(rows, answers)
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    for i, card in enumerate(CARDS):
        assert sorted(d["date"] for d in got if d["account"] == card) == \
            sorted(date for c, date in drawn(rows) if c == card)
    # Case 14. The proven card year is the one marked empty, by card and year.
    assert proven(got) == ((CARDS[1], "2031"),)
    read_only(page)
    no_secret_in(caplog)


# -- Discover, Run All and Resume through the app ---------------------------------

@pytest.fixture
def make_app(tmp_path, monkeypatch):
    def build(page, *argv):
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({
            "owner": "Test Person", "output_dir": str(tmp_path / "out"),
            "profile_dir": str(tmp_path / "profile"), "cdp_url": "",
            "document_types": ["Statement"], "default_start_date": "",
            "min_pdf_bytes": 200, "max_path_length": 240,
            "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 50}),
            encoding="utf-8")
        args = app_mod.build_parser().parse_args(["--config", str(cfg), "--yes", *argv])
        app = app_mod.App(args)
        monkeypatch.setattr(app, "page", lambda: page)
        monkeypatch.setattr(app, "_on_its_site", lambda: page)
        monkeypatch.setattr(app, "check_session", lambda *_a, **_kw: None)
        return app
    return build


def failures(tmp_path):
    return list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))


def test_discover_of_a_list_with_a_card_year_chase_says_is_empty_is_whole(
        open_statements, make_app, tmp_path, capsys):
    """Case 4."""
    page = open_statements(*dertbv_shape())
    app = make_app(page, "--discover")
    app.cmd_discover()
    assert listing.last(app) == listing.COMPLETE
    assert not failures(tmp_path)
    out = " ".join(capsys.readouterr().out.split())
    assert "not read whole" not in out
    assert len(app.discovery.data) == len(drawn(dertbv_shape()[0]))
    read_only(page)


def test_run_all_takes_every_row_once_and_resume_carries_on(
        open_statements, make_app, tmp_path, capsys):
    """Case 5, the #124 path since 0.59.2."""
    rows, answers = dertbv_shape()
    page = open_statements(rows, answers)
    app = make_app(page, "--all")
    app.cmd_run("all")
    assert listing.last(app) == listing.COMPLETE
    assert not failures(tmp_path)
    assert page.evaluate("window.downloads") == len(drawn(rows))
    saved = sorted(p.name for p in (tmp_path / "out").rglob("*.pdf"))
    assert len(saved) == len(drawn(rows))
    capsys.readouterr()
    make_app(page, "--resume").cmd_resume()
    assert page.evaluate("window.downloads") == len(drawn(rows))
    assert "Nothing to resume" in capsys.readouterr().out


def test_the_failure_file_of_a_late_answer_holds_no_secret(
        open_statements, make_app, tmp_path, caplog):
    """Case 30, case 6's page through Discover."""
    caplog.set_level(logging.DEBUG)
    page = open_statements(*late_answer_of_the_card_before())
    with pytest.raises(SystemExit):
        make_app(page, "--discover", "--year", "2031").cmd_discover()
    [path] = failures(tmp_path)
    text = path.read_text(encoding="utf-8")
    report = json.loads(text)
    assert (report["step"], report["reason"]) == ("read the statement list",
                                                  "some of the list could not be chosen")
    for secret in SECRETS:
        assert secret not in text, secret
    no_secret_in(caplog)


# -- tying an answer to the card and year ------------------------------------------

def late_answer_of_the_card_before():
    rows = {(0, "2031"): 0, (1, "2031"): 0}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY, hold=(IDS[1], FILTERS["2031"])),
               (IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    return rows, answers


def in_2031(page):
    return site.chase_collect_via_api(page, keep=lambda year: year == "2031")


def test_a_late_answer_of_the_card_before_is_not_proof(open_statements, caplog):
    """Case 6."""
    caplog.set_level(logging.DEBUG)
    page = open_statements(*late_answer_of_the_card_before())
    got = in_2031(page)
    assert list(got) == [] and got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)
    no_secret_in(caplog)


def test_a_late_answer_of_the_year_before_is_not_proof(open_statements):
    """Case 7. Card ONE's empty 2032 answer lands after 2031 is chosen, and
    2031 gets no answer at all."""
    rows = {(0, "2032"): 0, (0, "2031"): 0}
    answers = {(IDS[0], FILTERS["2032"]): answer(EMPTY, hold=(IDS[0], FILTERS["2031"])),
               (IDS[1], FILTERS["2032"]): answer(EMPTY), (IDS[1], FILTERS["2031"]): answer(EMPTY)}
    page = open_statements(rows, answers)
    got = site.chase_collect_via_api(page, keep=lambda year: year in ("2032", "2031"))
    assert got.passed_over == ("statement rows",)
    assert (CARDS[0], "2031") not in proven(got) and (CARDS[0], "2032") not in proven(got)
    read_only(page)


def test_an_answer_to_a_request_sent_before_the_press_is_not_proof(open_statements):
    """Case 8. Card ONE is open on load, the page's load fetch answers empty
    late, and the card's own request answers with documents and no row."""
    rows = {(0, "2032"): 0, (1, "2032"): 3}
    answers = {(IDS[0], FILTERS["2032"]): [answer(EMPTY, hold="next"), answer(with_docs(2))],
               (IDS[1], FILTERS["2032"]): answer(with_docs(3, "2032"))}
    page = open_statements(rows, answers, open_on_load=0)
    got = site.chase_collect_via_api(page, keep=lambda year: year == "2032")
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    assert listed(got) == drawn(rows)
    read_only(page)


@pytest.mark.parametrize("second", [with_docs(2), EMPTY], ids=["one with documents", "both empty"])
def test_two_answers_in_one_cards_look_are_not_proof(open_statements, second):
    """Case 9, two answers for one id and filter in one look."""
    rows = {(0, "2031"): 0}
    answers = {(IDS[0], FILTERS["2031"]): [answer(EMPTY), answer(second)]}
    page = open_statements(rows, answers, extra={0: [IDS[0]]})
    got = in_2031(page)
    assert "statement rows" in got.passed_over
    assert (CARDS[0], "2031") not in proven(got)
    read_only(page)


def test_answers_for_two_ids_in_one_look_are_not_proof(open_statements):
    """Case 10, the page fetched for another card too, both empty."""
    rows = {(0, "2031"): 0, (1, "2031"): 0}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY),
               (IDS[1], FILTERS["2031"]): answer(EMPTY)}
    page = open_statements(rows, answers, extra={0: [IDS[1]], 1: [IDS[0]]})
    got = in_2031(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)


@pytest.mark.parametrize("shape", [{"ignore_picker": True}, {"no_filter": True}],
                         ids=["the page ignored the picker", "no readable year"])
def test_an_answer_for_another_year_or_none_is_not_proof(open_statements, shape):
    """Case 11."""
    rows = {(0, "2031"): 0}
    answers = {(IDS[0], "CURRENT_YEAR"): answer(EMPTY), (IDS[0], ""): answer(EMPTY)}
    page = open_statements(rows, answers, **shape)
    got = in_2031(page)
    assert "statement rows" in got.passed_over
    assert (CARDS[0], "2031") not in proven(got)
    read_only(page)


def two_years(page):
    return site.chase_collect_via_api(page, keep=lambda year: year in ("2032", "2031"))


def test_proof_of_one_walk_is_not_carried_into_the_next(open_statements):
    """Case 12."""
    rows = {(0, "2032"): 3, (0, "2031"): 0, (1, "2032"): 3, (1, "2031"): 3}
    answers = docs_for_every_drawn(rows)
    answers[(IDS[0], FILTERS["2031"])] = answer(EMPTY)
    page = open_statements(rows, answers)
    first = two_years(page)
    assert first.passed_over == () and proven(first) == ((CARDS[0], "2031"),)
    del page.chase.table[(IDS[0], FILTERS["2031"])]
    second = two_years(page)
    assert second.passed_over == ("statement rows",)
    assert proven(second) == ()
    read_only(page)


def test_proof_for_one_card_never_makes_another_card_empty(open_statements):
    """Case 13. Card TWO is proven empty in 2031, card ONE gets no answer."""
    rows = {(0, "2032"): 3, (0, "2031"): 0, (1, "2032"): 3, (1, "2031"): 0}
    answers = docs_for_every_drawn(rows)
    answers[(IDS[1], FILTERS["2031"])] = answer(EMPTY)
    page = open_statements(rows, answers)
    got = two_years(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ((CARDS[1], "2031"),)
    read_only(page)


def test_an_empty_answer_for_an_id_never_shown_to_be_the_cards_is_not_proof(open_statements):
    """Review of G2, nit 2. Card ONE's press makes the page fetch card
    TWO's id alone, which answers empty, and card TWO never ties that id
    anywhere in the walk. An id merely not seen for another card is not
    shown to be card ONE's, so nothing is proven."""
    rows = {(0, "2031"): 0, (1, "2031"): 0}
    answers = {(IDS[1], FILTERS["2031"]): answer(EMPTY)}
    page = open_statements(rows, answers)
    page.evaluate(f"cfg.ids[0] = '{IDS[1]}'; cfg.ids[1] = 'none'")
    got = in_2031(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)


def test_an_empty_answer_is_proof_only_once_a_year_with_rows_shows_the_id(open_statements):
    """The same card's year with rows, whose one answer holds as many
    documents as its rows, shows the id to be the card's. Without that
    year in the walk the empty year stays not read."""
    rows = {(0, "2032"): 3, (0, "2031"): 0, (1, "2032"): 3, (1, "2031"): 3}
    answers = docs_for_every_drawn(rows)
    answers[(IDS[0], FILTERS["2031"])] = answer(EMPTY)
    page = open_statements(rows, answers)
    alone = in_2031(page)
    assert alone.passed_over == ("statement rows",) and proven(alone) == ()
    both = two_years(page)
    assert both.passed_over == () and proven(both) == ((CARDS[0], "2031"),)
    read_only(page)


def test_an_answer_whose_count_is_not_the_rows_shows_no_id(open_statements):
    """Card ONE's 2032 answer holds 2 documents while 3 rows draw, so its id
    is not shown to be the card's, and its empty 2031 is not proof."""
    rows = {(0, "2032"): 3, (0, "2031"): 0, (1, "2032"): 3, (1, "2031"): 3}
    answers = docs_for_every_drawn(rows)
    answers[(IDS[0], FILTERS["2032"])] = answer(with_docs(2, "2032"))
    answers[(IDS[0], FILTERS["2031"])] = answer(EMPTY)
    page = open_statements(rows, answers)
    got = two_years(page)
    assert got.passed_over == ("statement rows",) and proven(got) == ()
    read_only(page)


@pytest.mark.parametrize("today", [(2032, 12, 31), (2032, 1, 1), (2033, 6, 15)],
                         ids=["the last day of the year", "the first day of the year",
                              "the picker's newest year is not this computer's"])
def test_no_proof_near_new_year_or_on_another_clocks_year(open_statements, monkeypatch, today):
    """Review of G2, finding 1. The picker's labels and Chase's filter may
    follow different clocks around New Year, and an answer for the next
    year could stand for the year chosen."""
    monkeypatch.setattr(site, "_local_day", lambda: today)
    rows, answers = dertbv_shape()
    page = open_statements(rows, answers)
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)


def test_a_card_seen_with_another_cards_id_is_not_proof(open_statements):
    """Case 13 continued. Both cards fetch the same id, so neither is tied,
    the first card's look included."""
    rows = {(0, "2031"): 0, (1, "2031"): 0}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY)}
    page = open_statements(rows, answers)
    page.evaluate(f"cfg.ids[1] = '{IDS[0]}'")
    got = in_2031(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)


# -- answers that are not proof ---------------------------------------------------

def one_card(page_answer, **shape):
    rows = {(0, "2031"): 0, (1, "2031"): 3}
    answers = {(IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    if page_answer is not None:
        answers[(IDS[0], FILTERS["2031"])] = page_answer
    return rows, answers


def not_proof(open_statements, page_answer, **shape):
    page = open_statements(*one_card(page_answer), **shape)
    got = in_2031(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    assert listed(got) == drawn({(1, "2031"): 3})
    read_only(page)
    return page, got


def test_no_answer_at_all_is_not_proof(open_statements):
    """Case 15."""
    not_proof(open_statements, None)


@pytest.mark.parametrize("status, headers", [
    (500, {}), (401, {}), (403, {}),
    (302, {"location": "https://secure.chase.com/web/auth/logon"}),
], ids=["500", "401", "403", "302 to the logon"])
def test_a_failed_answer_is_not_proof(open_statements, status, headers):
    """Case 16."""
    not_proof(open_statements, answer(EMPTY, status=status, headers=headers))


ODD = {
    "html": ("<html><body>Signed out</body></html>", "text/html"),
    "does not parse": ("{\"code\": ", "application/json"),
    "a list": ([EMPTY], "application/json"),
    "no code": ({k: v for k, v in EMPTY.items() if k != "code"}, "application/json"),
    "code not text": (dict(EMPTY, code=7), "application/json"),
    "documents null": (dict(EMPTY, idaldocRefs=None), "application/json"),
    "documents an object": (dict(EMPTY, idaldocRefs={}), "application/json"),
    "documents text": (dict(EMPTY, idaldocRefs=""), "application/json"),
    "an extra key": (dict(EMPTY, exampleMore="x"), "application/json"),
    "a third flag": (dict(EMPTY, exampleMore=True), "application/json"),
    "no payee": ({k: v for k, v in EMPTY.items() if k != "payeeId"}, "application/json"),
}


@pytest.mark.parametrize("odd", sorted(ODD))
def test_an_answer_of_an_unknown_shape_is_not_proof(open_statements, odd, caplog):
    """Case 17."""
    caplog.set_level(logging.DEBUG)
    body, content_type = ODD[odd]
    not_proof(open_statements, answer(body, content_type=content_type))
    no_secret_in(caplog)


def test_an_answer_with_documents_and_no_row_is_not_whole(open_statements):
    """Case 18."""
    not_proof(open_statements, answer(with_docs(2)))


def test_a_proven_year_with_the_old_years_rows_on_screen_is_not_whole(open_statements):
    """Case 19, the old year's rows stay when 2031 is chosen."""
    rows = {(0, "2032"): 3, (0, "2031"): 0, (1, "2031"): 3}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY),
               (IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    page = open_statements(rows, answers, stale=True)
    got = in_2031(page)
    assert listed(got, "2031") == drawn({(1, "2031"): 3})
    assert got.passed_over == ("statement rows",)
    read_only(page)


def test_a_proven_year_whose_row_draws_is_listed(open_statements):
    """Case 20, the rows win over the answer."""
    rows = {(0, "2031"): 2, (1, "2031"): 3}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY),
               (IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    page = open_statements(rows, answers)
    got = in_2031(page)
    assert listed(got) == drawn(rows)
    assert got.passed_over == ()
    read_only(page)


@pytest.mark.parametrize("how", ["hash", "reload", "close"])
def test_a_page_that_leaves_during_the_wait_is_not_proof(open_statements, monkeypatch, how):
    """Case 21, the page goes elsewhere, loads again or closes while the
    walk waits for card ONE's rows. No raise comes out of the walk."""
    rows = {(0, "2031"): 0, (1, "2031"): 3}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY),
               (IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    page = open_statements(rows, answers)
    real_wait = site._wait_for_personal_card_rows
    done = []

    def leave(pg, account, year, **kw):
        if not done:
            done.append(1)
            pg.wait_for_timeout(50)
            if how == "hash":
                pg.evaluate("location.hash = '#/dashboard/overview'")
            elif how == "reload":
                pg.reload()
            else:
                pg.close()
        return real_wait(pg, account, year, **kw)
    monkeypatch.setattr(site, "_wait_for_personal_card_rows", leave)
    got = in_2031(page)
    assert (CARDS[0], "2031") not in proven(got)
    assert "statement rows" in got.passed_over


def test_an_empty_answer_after_the_wait_gave_up_is_not_proof(open_statements, monkeypatch):
    """Case 22. Card ONE's answer is let go only once its wait has ended."""
    rows = {(0, "2031"): 0, (1, "2031"): 3}
    answers = {(IDS[0], FILTERS["2031"]): answer(EMPTY, hold="manual"),
               (IDS[1], FILTERS["2031"]): answer(with_docs(3))}
    page = open_statements(rows, answers)
    real_read = site.read_card_rows

    def then_let_go(pg, label, **kw):
        got = real_read(pg, label, **kw)
        if label == CARDS[0]:
            page.chase.let_go()
            pg.wait_for_timeout(50)
        return got
    monkeypatch.setattr(site, "read_card_rows", then_let_go)
    got = in_2031(page)
    assert got.passed_over == ("statement rows",)
    assert proven(got) == ()
    read_only(page)


# -- a scope that holds only the proven empty year ---------------------------------

def both_cards_empty_in_2030():
    rows = every_year_with_rows()
    rows[(0, "2030")] = rows[(1, "2030")] = 0
    answers = docs_for_every_drawn(rows)
    answers[(IDS[0], FILTERS["2030"])] = answer(EMPTY)
    answers[(IDS[1], FILTERS["2030"])] = answer(EMPTY)
    return rows, answers


def test_a_scope_of_only_an_empty_year_is_not_called_whole(
        open_statements, make_app, tmp_path):
    """Case 25, first line, decided with the coordinator. A scope that
    holds only the empty year shows no card's id, so nothing is proven, and
    Discover stops as before, with what the page text reading adds."""
    page = open_statements(*both_cards_empty_in_2030())
    got = site.chase_collect_via_api(page, keep=lambda year: year == "2030")
    assert list(got) == [] and got.passed_over == ("statement rows",)
    assert proven(got) == ()
    app = make_app(page, "--discover", "--year", "2030")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert listing.last(app) == listing.STOPPED
    assert len(failures(tmp_path)) == 1
    read_only(page)


def test_a_scope_with_the_empty_year_and_a_year_with_rows_is_whole(
        open_statements, make_app, tmp_path):
    """Case 25, second line. With 2031 in the scope each card's id is shown,
    so both cards' 2030 is proven empty and the scoped list is whole."""
    rows, answers = both_cards_empty_in_2030()
    page = open_statements(rows, answers)
    app = make_app(page, "--discover", "--start-date", "2030-01-01", "--end-date", "2031-12-31")
    app.cmd_discover()
    # A scoped list read whole puts back what the note said before it, and
    # there was none, where a list read in part is noted as one that stopped.
    assert listing.last(app) == ""
    assert not failures(tmp_path)
    assert len(app.discovery.data) == len(drawn(rows, "2031"))
    read_only(page)


# -- read-only, the listeners, Diagnose --------------------------------------------

def listeners(page):
    impl = page._impl_obj
    return sum(len(impl.listeners(e)) for e in ("request", "response", "domcontentloaded",
                                                 "close", "requestfinished"))


def test_the_listeners_are_taken_off_after_every_walk(open_statements, monkeypatch):
    """Case 28, after a walk, a second walk, and one that raised midway."""
    page = open_statements(*dertbv_shape())
    before = listeners(page)
    in_2031(page)
    assert listeners(page) == before
    in_2031(page)
    assert listeners(page) == before

    def broken(*_a, **_kw):
        raise RuntimeError("synthetic break")
    monkeypatch.setattr(site, "_wait_for_personal_card_rows", broken)
    with pytest.raises(RuntimeError):
        in_2031(page)
    assert listeners(page) == before


def test_diagnose_still_counts_the_answers_and_the_rows(open_statements):
    """Case 32."""
    rows = {(0, "2032"): 3, (1, "2032"): 2}
    page = open_statements(rows, docs_for_every_drawn(rows))
    report = site.probe_statements_api(page)
    assert report["api_records"] == 5
    assert report["rows_shown"] == 5


# -- privacy ------------------------------------------------------------------------

SECRETS = ("EXAMPLE", "0001", "0002", IDS[0], IDS[1], str(PAYEE), "CURRENT_YEAR",
           "20310109", "2031-01-09", "2032-01-09")


def no_secret_in(caplog):
    """Case 29."""
    said = "\n".join(r.getMessage() for r in caplog.records)
    for secret in SECRETS:
        assert secret not in said, secret
