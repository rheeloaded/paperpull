"""Each card's statements are saved as that card's, read from the PDFs
themselves, in a real browser attached the way it is at home.

American Express writes the card on show in its switcher and draws the list
of that card a moment later, in place, with the address never changing. So a
run that reads the list as soon as the switcher moves reads the old card's
list as the new card's. A monthly statement of the wrong card is then only
not found, but a year-end summary carries nothing but its year, the same on
every card, so the two cards' summaries come out swapped, with both marked
Completed.

Every Download is on the page twice, a copy for a wide window and a hidden
copy for a narrow one, and either copy can come first in the page, so these
runs are made at both widths with both orders.

The browser is started as a program of its own with a debugging port and the
app attaches over CDP and runs its own Run All. American Express is a made-up
host name the browser is told to find on this machine, and every other name
fails to resolve. Its page replaces eval as American Express does, so
page.evaluate fails on it as it fails there. Each PDF the made-up site hands
over says the card of the list on show when its Download was pressed, so a
run is judged by the bytes it kept and not by the names it gave them. Every
name, number and date is invented.
"""
import csv
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import amex_docs as app_mod
import amex_site as site
from paperpull_core import browser as browser_launcher
from paperpull_core import pressing, run_reporting, testkit
from paperpull_core.models import State
from paperpull_core.receipt_pdf import pdf_text

AMEX_HOST = "global.americanexpress.test"
HOSTS = ("--host-resolver-rules=MAP %s 127.0.0.1, MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"
         % AMEX_HOST)
TITLE = "Statements and Year End Summaries"
WIDE, NARROW = 1200, 620

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>%(title)s</title>
<script>
window.eval = function () { throw new Error('eval is disabled'); };
window.CFG = %(cfg)s;
function said(what) { navigator.sendBeacon('/pressed/' + what); }
</script>
<style>
[hidden] { display: none !important; }
html, body { margin: 0; font: 16px sans-serif; }
.row { height: 56px; border-top: 1px solid #ccc; line-height: 56px; padding-left: 16px; }
.row button { margin-left: 16px; width: 110px; height: 34px; }
.row button.mobile, .swc.mobile { display: none; }
.swc.gone { display: none !important; }
@media (max-width: 700px) {
  .row button.desk, .swc.desk { display: none; }
  .row button.mobile { display: inline-block; }
  .swc.mobile { display: block; }
}
#table-area.ye-closed .row.ye { display: none; }
#lb { border: 1px solid #333; width: 300px; }
#lb [role=option] { display: block; height: 40px; width: 300px; }
.dialog { position: fixed; left: 40px; top: 60px; width: 380px; background: #fff; z-index: 5;
          padding: 16px; border: 1px solid #333; }
.backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.3); z-index: 4; }
</style></head><body>
<main>
<h1>%(title)s</h1>
<div id="sw"></div>
%(ye_head)s
<section id="table-area"></section>
</main>
<div class="backdrop" id="backdrop" hidden></div>
<div class="dialog" id="filetype" role="dialog" aria-modal="true" aria-label="Select File Type" hidden>
  <h3>Select File Type</h3>
  <div><input type="radio" id="ft-pdf" name="ft" value="statement_pdf">
    <label for="ft-pdf">Billing Statement (PDF)</label></div>
  <div><input type="radio" id="ft-csv" name="ft" value="csv">
    <label for="ft-csv">Spreadsheet (CSV)</label></div>
  <div><button type="button" id="ft-cancel">Cancel</button>
  <a href="#" role="button" id="myca-activity-download-footer-download-confirm-anchor"
     data-test-id="myca-activity-download-footer-download-confirm-anchor">&#x2913;</a></div>
</div>
<script>
const C = CFG.cards;
let shownCard = CFG.start;   // what the switcher says
let current = null;
let currentCard = null;
let switches = 0;
const P = 'myca-activity-statements/common/Table/';
function button(kind, testid, digits) {
  return '<button class="dl ' + kind + '" data-card="' + digits + '" data-testid="' + testid +
    '">Download</button>';
}
function row(kind, when, digits) {
  const t = P + (kind === 'ye' ? 'year-end-summary/' : 'recent-statements/') + when +
            '/download-button';
  const copies = [button('desk', t, digits), button('mobile', t, digits)];
  if (CFG.narrow_copy_first) copies.reverse();
  return '<div class="row ' + kind + '">' + (kind === 'ye' ? 'Year End Summary ' : 'Statement closing ') +
    when + copies.join('') + '</div>';
}
function listHtml(c) {
  if (!c.dates.length && !c.years.length) return '<p class="msg">No statements available</p>';
  return c.dates.map(d => row('st', d, c.digits)).join('') +
    c.years.map(y => row('ye', y, c.digits)).join('');
}
const area = document.getElementById('table-area');
// A Year End Summary section that the next card's list draws closed, its
// rows hidden until its heading is pressed.
const head = document.getElementById('ye-head');
let drawn = 0;
if (head) head.addEventListener('click', () => {
  const open = head.getAttribute('aria-expanded') === 'true';
  head.setAttribute('aria-expanded', open ? 'false' : 'true');
  area.classList.toggle('ye-closed', open);
});
function drawList(i) {
  if (head && drawn++ > 0) {
    head.setAttribute('aria-expanded', 'false');
    area.classList.add('ye-closed');
  }
  const next = document.createElement('div');
  next.innerHTML = listHtml(C[i]);
  const kept = [...area.querySelectorAll('.row')];
  const fresh = [...next.querySelectorAll('.row')];
  if (CFG.keyed) {
    // As a list that keys its rows by test id draws them. A row whose test
    // id the next card's list has too is kept, node, test ids, PDF and all,
    // when it is a year-end row, or any row when CFG.keyed is 'all'. Every
    // other row of the next card is drawn anew and the rest go.
    const idOf = (r) => r.querySelector('.dl').dataset.testid;
    const old = new Map(kept.map(r => [idOf(r), r]));
    area.replaceChildren(...fresh.map(r => {
      const same = old.get(idOf(r));
      return same && (CFG.keyed === 'all' || r.classList.contains('ye')) ? same : r;
    }));
    return;
  }
  if (!(CFG.reuse_rows || CFG.stage_ms) || kept.length !== fresh.length) {
    area.innerHTML = listHtml(C[i]);
    return;
  }
  // Row by row. Reused rows keep their nodes and take the next card's test
  // ids and PDFs, the year-end rows alone when CFG.reuse_rows is 'ye', and
  // any other row is replaced.
  const redraw = (n) => {
    if (!CFG.reuse_rows || (CFG.reuse_rows === 'ye' && !kept[n].classList.contains('ye'))) {
      kept[n].replaceWith(fresh[n]);
      return;
    }
    const from = fresh[n].querySelectorAll('.dl');
    kept[n].querySelectorAll('.dl').forEach((b, k) => {
      b.setAttribute('data-testid', from[k].getAttribute('data-testid'));
      b.dataset.card = from[k].dataset.card;
    });
  };
  kept.forEach((r, n) => {
    if (!r.classList.contains('ye')) redraw(n);
    else if (CFG.stage_ms) setTimeout(() => redraw(n), CFG.stage_ms);
    else redraw(n);
  });
}
function card(i) {
  return '<span data-testid="simple_switcher_display_name">' + C[i].name + '</span>' +
         '<span data-testid="simple_switcher_display_number">••••' + C[i].digits + '</span>';
}
function firstCopyShows() {
  const b = document.querySelector('[data-testid$="/download-button"]');
  return b ? getComputedStyle(b).display !== 'none' : null;
}
function drawSwitcher() {
  const sw = document.getElementById('sw');
  if (CFG.switcher === 'none') return;
  if (CFG.switcher === 'off') {
    sw.innerHTML = '<button disabled role="combobox" aria-expanded="false" ' +
      'data-testid="simple_switcher_combobox"><div data-testid="simple_switcher_selected_option_display">' +
      card(shownCard) + '</div></button>';
    return;
  }
  const copy = (kind) => '<div class="swc ' + kind + (CFG.switcher_gone ? ' gone' : '') + '">' +
    '<div role="combobox" tabindex="0" aria-expanded="false" style="cursor:pointer; width:300px" ' +
    'data-testid="simple_switcher_combobox"><div data-testid="simple_switcher_selected_option_display">' +
    card(shownCard) + '</div></div></div>';
  const copies = CFG.switcher_copies ? ['desk', 'mobile'] : ['only'];
  if (CFG.narrow_copy_first) copies.reverse();
  sw.innerHTML = copies.map(copy).join('') + '<div role="listbox" id="lb" hidden></div>';
  const lb = document.getElementById('lb');
  if (CFG.switcher !== 'no_options') {
    lb.innerHTML = C.map((c, i) => (c.off
      ? '<button disabled role="option" data-testid="simple_switcher_product_option_' + i + '">'
      : '<div role="option" data-testid="simple_switcher_product_option_' + i + '">') + card(i) +
      (c.off ? '</button>' : '</div>')).join('');
  }
  const copyOf = document.querySelectorAll('[data-testid="simple_switcher_combobox"]');
  for (const cb of copyOf) cb.addEventListener('click', () => {
    said('switcher/first-copy-shows/' + (getComputedStyle(copyOf[0].parentNode).display !== 'none'));
    if (CFG.first_list_after_open) {
      setTimeout(() => drawList(CFG.start), CFG.first_list_after_open);
      CFG.first_list_after_open = 0;
    }
    if (CFG.switcher === 'no_options') return;
    const open = cb.getAttribute('aria-expanded') === 'true';
    cb.setAttribute('aria-expanded', open ? 'false' : 'true');
    lb.hidden = open;
    if (!open && CFG.numbers_late_ms) {
      // American Express draws each option's name first and its number part
      // a moment later, every time the switcher opens.
      const whole = lb.innerHTML;
      lb.querySelectorAll('[data-testid="simple_switcher_display_number"]').forEach((n) => n.remove());
      setTimeout(() => { lb.innerHTML = whole; }, CFG.numbers_late_ms);
    }
  });
  lb.addEventListener('click', (e) => {
    const o = e.target.closest('[role=option]');
    if (!o || o.disabled) return;
    const i = Number(o.dataset.testid.split('_').pop());
    said('option/' + i + '/first-copy-shows/' + firstCopyShows());
    for (const cb of copyOf) cb.setAttribute('aria-expanded', 'false');
    lb.hidden = true;
    if (CFG.address_moves_first) history.pushState({}, '', '/activity/statements?account_key=KEY' + i);
    setTimeout(() => {
      shownCard = i;
      for (const d of document.querySelectorAll('[data-testid="simple_switcher_selected_option_display"]'))
        d.innerHTML = card(i);
    }, CFG.switch_ms);
    if (CFG.old_list_on_press) drawList(CFG.start);
    const late = CFG.list_ms_of[++switches] ?? CFG.list_ms;
    if (late >= 0) setTimeout(() => drawList(i), late);
  });
}
drawSwitcher();
if (CFG.option_copies) {
  const copies = document.getElementById('lb').cloneNode(true);
  copies.removeAttribute('id');
  copies.hidden = false;
  const hidden = document.createElement('div');
  hidden.style.display = 'none';
  hidden.appendChild(copies);
  document.getElementById('sw')[CFG.option_copies](hidden);
}
if (CFG.hidden_options.length) {
  const group = document.createElement('div');
  group.style.display = 'none';
  group.innerHTML = CFG.hidden_options.map((c, i) => '<div role="option" ' +
    'data-testid="simple_switcher_product_option_hidden' + i + '">' +
    '<span data-testid="simple_switcher_display_name">' + c.name + '</span>' +
    '<span data-testid="simple_switcher_display_number">••••' + c.digits + '</span></div>').join('');
  document.getElementById('lb').appendChild(group);
}
if (CFG.tip_over_switcher) {
  const box = document.getElementById('sw');
  box.style.position = 'relative';
  box.insertAdjacentHTML('beforeend', '<div style="position:absolute;left:0;top:0;width:100%%;' +
    'height:100%%;background:#ffc;z-index:3">Tip</div>');
}
if (!CFG.list_never) drawList(CFG.start);
const dialog = document.getElementById('filetype');
const backdrop = document.getElementById('backdrop');
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-testid$="/download-button"]');
  if (!b) return;
  const parts = b.dataset.testid.split('/');
  current = (parts.includes('year-end-summary') ? 'ye-' : 'st-') + parts[parts.length - 2];
  currentCard = b.dataset.card;
  for (const r of document.querySelectorAll('input[name=ft]')) r.checked = false;
  backdrop.hidden = false; dialog.hidden = false;
});
document.getElementById('ft-cancel').addEventListener('click', () => {
  dialog.hidden = true; backdrop.hidden = true;
});
document.querySelector('[data-test-id$="download-footer-download-confirm-anchor"]')
  .addEventListener('click', (e) => {
    e.preventDefault();
    const kind = document.getElementById('ft-pdf').checked ? 'pdf' : 'csv';
    location.href = '/download/' + currentCard + '/' + current + '.' + kind;
  });
if (CFG.dialog_left_open) { backdrop.hidden = false; dialog.hidden = false; }
</script>
</body></html>"""

A = dict(name="Alpha Card", digits="11111", dates=["2030-11-11"], years=["2030"])
B = dict(name="Bravo Card", digits="22222", dates=["2030-11-22"], years=["2030"])
EMPTY_ONE = dict(name="Empty One", digits="33333", dates=[], years=[])
EMPTY_TWO = dict(name="Empty Two", digits="44444", dates=[], years=[])
SOLO = dict(name="Solo Card", digits="77777", dates=["2030-11-07"], years=["2030"])
CANCELED = dict(name="Canceled Card", digits="55555", dates=["2029-05-05"], years=["2029"], off=True)


class FakeAmex:
    """One made-up American Express, of a test's own. The switcher moves
    `switch_ms` after a card is pressed and the card's list comes `list_ms`
    after, the old list showing until then. `list_ms_of` gives the nth switch
    a time of its own, and a time below nought means its list never comes.
    `stage_ms` redraws the year-end rows that long after the monthly rows,
    `reuse_rows` keeps every row's nodes and changes their test ids and PDFs
    ('ye' for the year-end rows alone), and `keyed` keeps the rows the next
    card shares by test id just as they are, the year-end rows ('ye') or any
    ('all'), whatever the length of either list. `ye_section` puts the
    year-end rows under a Year End Summary heading that each switch closes.
    `numbers_late_ms` draws the options' number parts that long after the
    switcher opens, the names at once, as American Express does.
    Each Download's PDF is of the card whose rows it was drawn for, so a row
    kept from the card before brings that card's PDF."""

    def __init__(self, **cfg):
        self.cfg = dict(cards=[A, B], start=0, switch_ms=100, list_ms=1500, switcher="normal",
                        narrow_copy_first=False, address_moves_first=False,
                        switcher_copies=False, switcher_gone=False, list_ms_of={},
                        tip_over_switcher=False, dialog_left_open=False, option_copies="",
                        hidden_options=[], reuse_rows=False, stage_ms=0, keyed="",
                        ye_section=False, numbers_late_ms=0)
        self.cfg.update(cfg)
        self.pressed = []
        self.downloads = []

    def page(self):
        head = ('<button type="button" id="ye-head" aria-expanded="true">Year End Summary</button>'
                if self.cfg["ye_section"] else "")
        return PAGE % {"title": TITLE, "cfg": json.dumps(self.cfg), "ye_head": head}


def _handler(fake):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, data, kind, extra=()):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            path = urlsplit(self.path).path
            if host != AMEX_HOST:
                self.send_error(404)
            elif path == "/activity/statements":
                self._send(fake.page().encode("utf-8"), "text/html; charset=utf-8")
            elif path.startswith("/download/"):
                _, _, digits, name = path.split("/")
                fake.downloads.append(digits + "/" + name)
                body = testkit.text_pdf(["American Express", "LIST OF CARD %s" % digits,
                                         name.rsplit(".", 1)[0]])
                self._send(body, "application/pdf",
                           [("Content-Disposition", 'attachment; filename="statement-%s"' % name)])
            else:
                self.send_error(404)

        def do_POST(self):
            path = urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if path.startswith("/pressed/"):
                fake.pressed.append(path[len("/pressed/"):])
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture()
def serve():
    """Start a made-up American Express for a test, on a port of its own."""
    servers = []

    def start(**cfg):
        fake = FakeAmex(**cfg)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
        httpd.block_on_close = False
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        fake.port = httpd.server_address[1]
        servers.append(httpd)
        return fake

    yield start
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture(scope="module")
def browser_exe():
    pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    return found[0][1]


@pytest.fixture(scope="module")
def attached(browser_exe, tmp_path_factory):
    try:
        with testkit.drawn_browser(browser_exe, lambda: tmp_path_factory.mktemp("attached-profile"),
                                   args=(HOSTS,)) as url:
            yield url
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


@pytest.fixture(autouse=True)
def on_the_made_up_site(monkeypatch):
    """American Express is the made-up site. Opening the statements page
    waits for the first copy of a Download to show, which in a window where
    that copy is hidden is the whole of this wait for every document, so it
    is cut to fit a test."""
    monkeypatch.setattr(site, "is_safe_url",
                        lambda url: urlsplit(url or "").hostname == AMEX_HOST)
    monkeypatch.setattr(site, "LIST_WAIT_MS", 2000)


def their_tab(attached, amex, width=WIDE):
    """The person's American Express tab, open on the statements page, the
    only tab in the browser, in a window `width` pixels wide."""
    from playwright.sync_api import sync_playwright
    at = "http://%s:%d/activity/statements" % (AMEX_HOST, amex.port)
    tab = testkit.open_tab(attached, at, TITLE)
    testkit.keep_only(attached, {tab})
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(attached)
        page = [t for t in browser.contexts[0].pages if AMEX_HOST in (t.url or "")][0]
        cdp = page.context.new_cdp_session(page)
        window = cdp.send("Browser.getWindowForTarget")["windowId"]
        cdp.send("Browser.setWindowBounds",
                 {"windowId": window, "bounds": {"width": width, "height": 900}})
        cdp.detach()
        browser.close()


def config(tmp_path, cdp_url, types=("Statement", "Year-End Summary")):
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(out),
        "profile_dir": str(tmp_path / "launched-profile"), "cdp_url": cdp_url,
        "document_types": list(types), "default_start_date": "",
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    return cfg


def run_all(cfg, capsys, *flags):
    """A run as the panel starts it, Run All unless told, and what it said
    and how it ended."""
    code = "finished"
    try:
        code = app_mod.main(list(flags or ("--all", "--yes")) + ["--config", str(cfg)])
    except SystemExit as stopped:
        code = stopped.code
    return code, capsys.readouterr().out


def folded(out):
    return " ".join(out.split())


def panel_reads(out):
    for line in out.splitlines():
        if line.startswith(run_reporting.PREFIX):
            return json.loads(line[len(run_reporting.PREFIX):])
    raise AssertionError("no result line for the panel in\n" + out)


def records(tmp_path, name):
    path = tmp_path / "out" / name
    got = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {k: v for k, v in got.items() if isinstance(v, dict) and "category" in v}


def noted_whole(tmp_path):
    return json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))["complete"]


def saved(tmp_path):
    """Each record the run finished, with the card its PDF's own bytes say
    it came from, by the record's key."""
    out = {}
    for key, rec in records(tmp_path, "progress.json").items():
        path = Path(rec.get("pdf_path") or "")
        words = pdf_text(path).split() if path.is_file() else []
        out[key] = {"state": rec.get("state"), "account": rec.get("account"), "name": path.name,
                    "date": rec.get("date"), "category": rec.get("category"),
                    "card": words[words.index("CARD") + 1] if "CARD" in words else ""}
    return out


def digits_of(account):
    return account.rsplit("(", 1)[1].rstrip(")")


def test_the_made_up_page_refuses_evaluate_as_american_express_does(attached, serve):
    """Not vacuous. On this page page.evaluate and locator.evaluate fail as
    they fail on American Express, and a locator still reads it, so what the
    app does here is what it can do there."""
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    their_tab(attached, serve())
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(attached)
        page = [t for t in browser.contexts[0].pages if AMEX_HOST in (t.url or "")][0]
        with pytest.raises(PlaywrightError, match="eval is disabled"):
            page.evaluate("1 + 1")
        with pytest.raises(PlaywrightError, match="eval is disabled"):
            page.locator("h1").evaluate("e => e.tagName")
        assert page.locator("[data-testid$='/download-button']").count() == 4
        browser.close()


@pytest.mark.parametrize("width,narrow_copy_first,first_copy_shows", [
    (WIDE, False, True), (NARROW, False, False), (WIDE, True, False), (NARROW, True, True)],
    ids=["wide", "narrow", "wide-narrow-copy-first", "narrow-narrow-copy-first"])
def test_each_cards_statements_and_summary_are_its_own(attached, serve, tmp_path, capsys, width,
                                                       narrow_copy_first, first_copy_shows):
    """The switcher moves at once and the list a second and a half later.
    Every record of a card holds that card's own dates, and every PDF, the
    two year-end summaries with the one date above all, came from that
    card's own list."""
    amex = serve(narrow_copy_first=narrow_copy_first)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)

    # Not vacuous. The window is the one the test says, so in two of these
    # the first copy of a Download is the hidden one.
    pressed = [p for p in amex.pressed if p.startswith("option/1/")]
    assert pressed and pressed[0].endswith("first-copy-shows/%s" % str(first_copy_shows).lower()), \
        amex.pressed
    holds_each_cards_own(tmp_path, out)


@pytest.mark.parametrize("width,narrow_copy_first", [(WIDE, True), (NARROW, False)],
                         ids=["wide", "narrow"])
def test_a_hidden_first_copy_of_the_switcher_costs_no_card(attached, serve, tmp_path, capsys, width,
                                                           narrow_copy_first):
    """The switcher is on the page twice like every other control, and the
    first copy is the hidden one at this width. Both cards are read and each
    keeps its own. Going by the first copy read as no switcher at all, so two
    cards went as one with the list noted whole and nothing said."""
    amex = serve(switcher_copies=True, narrow_copy_first=narrow_copy_first)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)

    assert "switcher/first-copy-shows/false" in amex.pressed, amex.pressed
    holds_each_cards_own(tmp_path, out)


def holds_each_cards_own(tmp_path, out):
    """Each card's records hold its own dates, and each PDF came from its own
    card's list, read from the PDF. The list is noted whole."""
    said = folded(out)
    listed = records(tmp_path, "discovery.json")
    for rec in listed.values():
        card = A if digits_of(rec["account"]) == A["digits"] else B
        assert rec["date"] in card["dates"] + ["%s-12-31" % y for y in card["years"]], \
            "%s was listed under %s\n%s" % (rec["date"], rec["account"], said)
    assert len(listed) == 4, sorted(listed)

    kept = saved(tmp_path)
    assert len(kept) == 4, (kept, said)
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value, (rec, said)
        assert rec["card"] == digits_of(rec["account"]), \
            "%s saved as %s came from the list of %s" % (rec["name"], rec["account"], rec["card"])
    summaries = {r["account"]: r["card"] for r in kept.values() if r["category"] == "Year-End Summary"}
    assert summaries == {"Alpha Card (11111)": "11111", "Bravo Card (22222)": "22222"}
    assert not any(source_urls(tmp_path))
    assert noted_whole(tmp_path) is True
    assert panel_reads(out)["stopped"] == 0


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
def test_a_first_list_drawn_late_is_read_as_its_own_cards(attached, serve, tmp_path, capsys, width):
    """The first card's list comes after the wait on opening the page has run
    out, while the switcher's cards are read, and the switch waits for it, so
    it is held like any other."""
    amex = serve(list_never=True, first_list_after_open=1000)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)
    holds_each_cards_own(tmp_path, out)


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
def test_card_numbers_drawn_after_the_options_are_waited_for(attached, serve, tmp_path, capsys,
                                                             width):
    """The options show with their names and draw their number parts a
    moment later, each time the switcher opens. Read at once, every card read
    as one without a number and none was read. Both cards are read, each
    keeps its own, and none is passed over."""
    amex = serve(numbers_late_ms=400)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)
    assert "Cards skipped without a number: 0" in (
        tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")
    holds_each_cards_own(tmp_path, out)


def test_a_first_list_that_comes_after_the_press_is_never_taken_for_the_next_card(
        attached, serve, tmp_path, capsys):
    """With nothing drawn there is nothing to hold, so a list drawing after
    the press would pass as the next card's, and its year-end summary be
    saved under that card's name for good. No card is pressed."""
    amex = serve(list_never=True, old_list_on_press=True, list_ms=-1)
    their_tab(attached, amex, WIDE)
    code, out = run_all(config(tmp_path, attached), capsys)

    assert panel_reads(out)["stopped"] == 1, folded(out)
    assert "the card was not switched" in folded(out)
    assert not [p for p in amex.pressed if p.startswith("option/")]
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {}
    assert noted_whole(tmp_path) is False


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
def test_a_pdf_of_another_card_is_never_called_done(attached, serve, tmp_path, capsys, width):
    """The press draws the old list again as new rows before the next card's
    comes. What was held has gone and a list shows, so the waits are met by
    the wrong one, and two cards' year-end summaries share their date. The
    PDF says whose it is, so it goes to review and nothing is called done
    under the wrong card."""
    amex = serve(old_list_on_press=True, list_ms=1500)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)

    kept = saved(tmp_path)
    done = [r for r in kept.values() if r["state"] == State.COMPLETED.value]
    assert done and all(r["card"] == digits_of(r["account"]) for r in done), kept
    held = [r for r in kept.values() if r["state"] == State.NEEDS_MANUAL_REVIEW.value]
    assert held and all(r["card"] != digits_of(r["account"]) for r in held), kept
    assert "so it may be another card's" in folded(out)
    assert list((tmp_path / "out").rglob("Manual Review/*.pdf"))


def test_a_list_that_never_goes_stops_the_run_in_a_narrow_window(attached, serve, tmp_path, capsys):
    """The list comes after the wait for the old one has run out, in the
    window where the first copy is the hidden one. The run stops with the
    switch unread, and nothing is listed under the second card."""
    amex = serve(list_ms=8000)
    their_tab(attached, amex, NARROW)
    code, out = run_all(config(tmp_path, attached), capsys)

    assert panel_reads(out)["stopped"] == 1, folded(out)
    assert "the card's statements did not open" in folded(out)
    assert not [r for r in records(tmp_path, "discovery.json").values()
                if digits_of(r["account"]) == B["digits"]]
    assert saved(tmp_path) == {}
    assert noted_whole(tmp_path) is False


def test_a_turned_off_card_costs_nothing_but_itself(attached, serve, tmp_path, capsys, monkeypatch):
    """Three cards with the middle one's option turned off. Both other cards'
    PDFs are saved, each its own. The turned off card is said by name, in
    what the run says first and in what it says last, and counted, and it is
    in the failure file without its name. The list is not noted as whole, so
    the Resume after it says so and stops."""
    monkeypatch.setattr(pressing, "PRESS_MS", 1000)
    amex = serve(cards=[A, CANCELED, B], list_ms=500)
    their_tab(attached, amex)
    cfg = config(tmp_path, attached)
    code, out = run_all(cfg, capsys)
    said = folded(out)

    kept = saved(tmp_path)
    assert sorted(r["card"] for r in kept.values()) == ["11111", "11111", "22222", "22222"], (kept, said)
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value and rec["card"] == digits_of(rec["account"]), rec
    assert not [r for r in records(tmp_path, "discovery.json").values()
                if r["account"] == "Canceled Card (55555)"]
    assert not [p for p in amex.pressed if p.startswith("option/1")], amex.pressed

    first = "Canceled Card (55555) is turned off in the card switcher"
    assert first in said
    assert out.rstrip().splitlines()[-1].startswith(run_reporting.PREFIX)
    assert "!! Not read: Canceled Card (55555)" in out[out.rindex("[4/4]"):]
    assert "Discovery complete" not in said
    result = panel_reads(out)
    assert (result["manual_review"], result["stopped"], result["new_files"]) == (1, 0, 4), result
    assert noted_whole(tmp_path) is False

    failures = sorted((tmp_path / "out").rglob("failure-*.json"))
    assert len(failures) == 1
    written = failures[0].read_text(encoding="utf-8")
    assert "a card option is turned off" in written
    assert "Canceled" not in written and "55555" not in written

    code, out = run_all(cfg, capsys, "--resume")
    assert "stopped before it read the whole list" in folded(out)
    assert panel_reads(out)["list_not_read"] == 1


@pytest.mark.parametrize("numbered,missing", [([A, B], 1), ([A, B], 2), ([], 2)],
                         ids=["one-line-of-credit", "same-name", "only-same-name"])
def test_a_card_without_a_number_costs_nothing_but_itself(tmp_path, capsys, caplog,
                                                       monkeypatch, numbered, missing):
    credit = dict(A, name="Line of Credit", digits="")
    entries = numbered + [credit] * missing
    cards = [dict(index=i, tid=f"option-{i}", name=c["name"], digits=c["digits"],
                  label=f"{c['name']} ({c['digits']})" if c["digits"] else c["name"])
             for i, c in enumerate(entries)]
    options = SimpleNamespace(count=lambda: len(cards), nth=lambda i: i)
    page = SimpleNamespace(url="https://global.americanexpress.com/activity/statements",
                           locator=lambda css: options, wait_for_timeout=lambda ms: None)
    switcher = SimpleNamespace(get_attribute=lambda name: "true")
    monkeypatch.setattr(site, "_wait_to_show", lambda page, css: switcher)
    monkeypatch.setattr(site, "_close_switcher", lambda page, cb: None)
    monkeypatch.setattr(site, "_option_card", lambda option, i: cards[option])
    monkeypatch.setattr(site, "_shows", lambda option: True)
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda page, quiet=False: None)
    monkeypatch.setattr(site, "kept_on_show", lambda page: set())
    monkeypatch.setattr(site, "has_no_statements", lambda page: False)
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: page)
    monkeypatch.setattr(app_mod.App, "check_session", lambda self, page: None)

    selected = credit

    def select(page, card):
        nonlocal selected
        assert card["digits"], "a card without a number was chosen"
        selected = entries[card["index"]]
        return True

    def collect(page, account=""):
        date = selected["dates"][0]
        return [site.RawDoc(title=f"Monthly Statement - {date}", date_text=date,
                            kind="statement", account=account)]

    def download(page, category, date, path):
        assert selected["digits"] and date in selected["dates"]
        path.write_bytes(testkit.text_pdf([f"LIST OF CARD {selected['digits']}"]))
        return True

    monkeypatch.setattr(site, "select_card", select)
    monkeypatch.setattr(site, "_current_card_digits", lambda page: selected["digits"])
    monkeypatch.setattr(site, "collect_download_docs", collect)
    monkeypatch.setattr(site, "download_document", download)

    cfg = config(tmp_path, "")
    expected = {(f"{c['name']} ({c['digits']})", c["dates"][0]) for c in numbered}
    with caplog.at_level("INFO", logger="amex_docs"):
        for flags in [("--discover",), ("--all", "--yes")]:
            caplog.clear()
            _, out = run_all(cfg, capsys, *flags)
            listed = records(tmp_path, "discovery.json")
            assert {(r["account"], r["date"]) for r in listed.values()} == expected
            assert len(listed) == len(numbered)
            assert out.count("!! Not read: a card without a number.") >= missing
            assert "Line of Credit" not in out and "Line of Credit" not in caplog.text
            assert caplog.messages.count("a card without a number was passed over") == missing
            result = panel_reads(out)
            assert (result["stopped"], result["manual_review"]) == (0, missing)
            assert noted_whole(tmp_path) is False

    kept = saved(tmp_path)
    assert kept.keys() == listed.keys()
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value
        assert rec["card"] == digits_of(rec["account"]) and rec["account"] in rec["name"]
    assert f"Cards skipped without a number: {missing}" in (
        tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")


class Nodes(list):
    count = list.__len__
    nth = list.__getitem__

    @property
    def first(self):
        return self[0]

    def inner_text(self):
        return self.first.inner_text()


@pytest.fixture
def switcher_run(tmp_path, capsys, monkeypatch):
    """Drive Run All and Resume with local switcher reads and PDF captures."""
    def run(cards, *, plain=False, untagged=False, stalled=False, redraw_old=False,
            hidden_list=False, resume=False, overview=False, command=(), settings=None):
        def node(text="", *, tid="", fields=None):
            return SimpleNamespace(
                inner_text=lambda: text, is_visible=lambda: True,
                get_attribute=lambda attr: tid if attr == "data-testid" else None,
                locator=lambda css: (fields or {}).get(css, Nodes()))

        def display(card, *, plain=False, untagged=False, tid=""):
            if untagged and "untagged_display" in card:
                return node(card["untagged_display"], tid=tid)
            name, digits = card["name"], card["digits"]
            number = "••••" + digits if digits else ""
            fields = {}
            if not plain:
                fields[site._SWITCHER_NAME_SEL] = Nodes([node(name)])
            if number and not untagged:
                fields[site._SWITCHER_NUM_SEL] = Nodes([node(number)])
            return node(f"{name} {number}".strip(), tid=tid, fields=fields)

        def rows(card):
            buttons = Nodes(node(tid=f"myca/common/Table/recent-statements/{date}/download-button")
                            for date in card["dates"])
            for button in buttons:
                button.element_handle = lambda button=button: button
            return buttons

        selected = listed = 0
        buttons = rows(cards[0])
        opened = False
        pressed = []
        captures = []
        activity = SimpleNamespace(get_attribute=lambda attr, timeout: "/activity/statements")
        switcher = node()
        switcher.get_attribute = lambda attr: str(opened).lower()
        options = Nodes(display(c, tid=f"simple_switcher_product_option_{i}")
                        for i, c in enumerate(cards))
        for card, option in zip(cards, options):
            if card.get("hidden"):
                option.is_visible = lambda: False

        def find(css):
            if css == site._SWITCHER_COMBOBOX_SEL:
                return Nodes([switcher])
            if css == site._SWITCHER_OPTION_SEL:
                return options if opened else Nodes()
            if css == site._SWITCHER_SELECTED_DISPLAY_SEL:
                return Nodes([display(cards[selected], plain=plain and selected == 0,
                                      untagged=untagged and selected != 0)])
            if css == site._DOWNLOAD_BUTTONS:
                return buttons
            return Nodes(o for o in options if opened and
                         css == site._by_test_id("=", o.get_attribute("data-testid")))

        def press(page, control, **kwargs):
            nonlocal opened, selected, listed, buttons
            if control is switcher:
                opened = not opened
                return
            if control is activity:
                page.url = "https://global.americanexpress.com/activity/statements"
                return
            assert opened
            chosen = options.index(control)
            pressed.append(chosen)
            opened = False
            if "/overview" in page.url and cards[chosen]["digits"]:
                page.url = "https://global.americanexpress.com/dashboard"
            if not stalled:
                selected = chosen
                listed = 0 if redraw_old else chosen
                for button in buttons:
                    button.is_visible = lambda: False
                buttons = rows(cards[listed])
                if hidden_list:
                    for button in buttons:
                        button.is_visible = lambda: False

        def download(page, category, date, path):
            card = cards[listed]
            assert date in card["dates"]
            captures.append(listed)
            text = card.get("pdf", f"Account Ending 1-{card['digits']}")
            path.write_bytes(testkit.text_pdf(text.splitlines()))
            return True

        page = SimpleNamespace(
            url="https://global.americanexpress.com" + ("/overview" if overview else "/activity/statements"),
            locator=find, wait_for_timeout=lambda ms: None,
            wait_for_selector=lambda css, timeout: None)
        monkeypatch.setattr(pressing, "click", press)
        if overview:
            monkeypatch.setattr(site, "_english_link",
                                lambda page: activity if "/dashboard" in page.url else None)
        else:
            monkeypatch.setattr(site, "goto_documents", lambda page: True)
        monkeypatch.setattr(site, "expand_sections", lambda page: None)
        monkeypatch.setattr(site, "close_file_type_dialog", lambda page, quiet=False: None)
        monkeypatch.setattr(site, "download_document", download)
        monkeypatch.setattr(app_mod.App, "page", lambda self: page)
        monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: page)
        monkeypatch.setattr(app_mod.App, "check_session", lambda self, page: None)
        cfg = config(tmp_path, "")
        if settings:
            cfg.write_text(json.dumps(dict(json.loads(cfg.read_text(encoding="utf-8")),
                                           **settings)), encoding="utf-8")
        if resume:
            card = cards[1]
            docs = [app_mod.Document(title="Monthly Statement", category="Statement",
                                     date=date, account=f"{card['name']} ({card['digits']})")
                    for date in card["dates"]]
            (tmp_path / "out" / "discovery.json").write_text(json.dumps({
                doc.key: dict(doc.to_dict(), state=State.DISCOVERED.value) for doc in docs}),
                encoding="utf-8")
        try:
            _, out = run_all(cfg, capsys, *(command or (("--resume",) if resume else ())))
        finally:
            getattr(site, "_NUMBERLESS_SWITCHERS", {}).pop(id(page), None)
            getattr(site, "_SHARED_ENDINGS", {}).pop(id(page), None)
        return out, pressed, captures

    return run


@pytest.mark.parametrize("hidden", [False, True], ids=["shown", "hidden-option"])
def test_cards_with_distinct_names_and_the_same_ending_stop_discover(switcher_run, tmp_path,
                                                                      hidden):
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([A, dict(B, digits=A["digits"], hidden=hidden), credit])
    assert panel_reads(out)["stopped"] == 1, out
    assert "share the same account ending" in out
    assert not pressed and not captures
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {}


def test_resume_checks_for_duplicate_endings_even_when_the_selected_digits_match(switcher_run,
                                                                                tmp_path):
    bravo = dict(B, digits=A["digits"], dates=A["dates"])
    out, pressed, captures = switcher_run([bravo, A], resume=True)
    assert "share the same account ending" in out
    assert panel_reads(out)["stopped"] == 1, out
    assert not pressed and not captures
    assert saved(tmp_path) == {}


def test_a_hidden_card_with_the_same_label_but_its_own_id_stops_discover(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([A, dict(A, hidden=True)])
    assert "share the same label" in out
    assert panel_reads(out)["stopped"] == 1, out
    assert not pressed and not captures
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {}


def test_a_numberless_account_alone_with_statements_is_counted_and_skipped(switcher_run, tmp_path):
    credit = dict(A, name="Line of Credit", digits="")
    out, pressed, captures = switcher_run([credit])
    assert "!! Not read: a card without a number." in out
    result = panel_reads(out)
    assert (result["stopped"], result["manual_review"], result["new_files"]) == (0, 1, 0)
    assert not pressed and not captures
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {}
    assert "Cards skipped without a number: 1" in (
        tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")


def test_overview_opens_a_numbered_card_past_the_line_of_credit(switcher_run):
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([credit, B], overview=True)
    assert pressed == [1] and captures == [1], out
    result = panel_reads(out)
    assert (result["stopped"], result["manual_review"], result["new_files"]) == (0, 1, 1)


def test_overview_counts_and_skips_its_only_numberless_account(switcher_run, tmp_path):
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([credit], overview=True)
    result = panel_reads(out)
    assert (result["stopped"], result["manual_review"], result["new_files"]) == (0, 1, 0), out
    assert not pressed and not captures
    assert "Cards skipped without a number: 1" in (
        tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")
    assert noted_whole(tmp_path) is False


def test_resume_leaves_an_unnamed_statement_pending_on_a_line_of_credit(switcher_run, tmp_path):
    switcher_run([A], command=("--discover",))
    key, = records(tmp_path, "discovery.json")
    credit = dict(A, name="Line of Credit", digits="", pdf="Line of Credit Statement")
    switcher_run([credit], command=("--discover",))

    out, pressed, captures = switcher_run([credit], command=("--resume",))
    assert not pressed and not captures, out
    assert panel_reads(out)["new_files"] == 0
    rec = records(tmp_path, "progress.json")[key]
    assert rec["state"] == State.NEEDS_MANUAL_REVIEW.value
    assert not rec["downloaded_ok"] and not rec["pdf_path"]

    out, pressed, captures = switcher_run([A], command=("--resume",))
    assert not pressed and captures == [0], out
    assert records(tmp_path, "progress.json")[key]["downloaded_ok"]


def test_a_grouped_card_number_is_compared_at_its_end(switcher_run):
    alpha = dict(A, digits="23456", pdf="Card Number 1234 567890 23456")
    bravo = dict(B, digits="1234", dates=alpha["dates"])
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([alpha, bravo, credit], redraw_old=True, resume=True)
    assert pressed == [1] and captures == [0], out
    result = panel_reads(out)
    assert (result["manual_review"], result["new_files"]) == (1, 0), out
    for number in ("1234 567890 23456", "1234-567890-23456", "1234 567890-23456",
                   "1234\u00a0567890\u00a023456"):
        for labeled in (True, False):
            assert site.names_card(f"Card Number {number}", "Alpha Card (23456)", labeled)
            assert not site.names_card(f"Card Number {number}", "Bravo Card (1234)", labeled)


def test_a_card_number_split_over_lines_does_not_match_its_first_group(switcher_run):
    text = "Card Number 1234\n567890 23456"
    alpha = dict(A, digits="23456", pdf=text)
    bravo = dict(B, digits="1234", dates=alpha["dates"])
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([alpha, bravo, credit], redraw_old=True, resume=True)
    assert pressed == [1] and captures == [0], out
    result = panel_reads(out)
    assert (result["manual_review"], result["new_files"]) == (1, 0), out
    for labeled in (True, False):
        assert site.names_card(text, "Alpha Card (23456)", labeled)
        assert not site.names_card(text, "Bravo Card (1234)", labeled)


@pytest.mark.parametrize("amount", ["78.90", "78,90", "78 USD"],
                         ids=["decimal-point", "decimal-comma", "currency"])
def test_an_amount_on_the_next_line_is_not_part_of_a_card_number(switcher_run, amount):
    text = f"Card Number 23456\n{amount}"
    alpha = dict(A, digits="23456", pdf=text)
    bravo = dict(B, digits="45678", dates=alpha["dates"])
    out, pressed, captures = switcher_run([alpha, bravo], redraw_old=True, resume=True)
    assert pressed == [1] and captures == [0], out
    result = panel_reads(out)
    assert (result["manual_review"], result["new_files"]) == (1, 0), out
    for labeled in (True, False):
        assert site.names_card(text, "Alpha Card (23456)", labeled)
        assert not site.names_card(text, "Bravo Card (45678)", labeled)


def test_a_labeled_ending_for_another_card_cannot_match_its_shorter_suffix(switcher_run, tmp_path):
    alpha = dict(A, digits="12345")
    bravo = dict(B, digits="2345", dates=alpha["dates"])
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([alpha, bravo, credit], redraw_old=True, resume=True)
    assert pressed == [1] and captures == [0], out
    result = panel_reads(out)
    assert (result["manual_review"], result["new_files"]) == (1, 0), out
    assert [r["state"] for r in saved(tmp_path).values()] == [State.NEEDS_MANUAL_REVIEW.value]
    assert not site.names_card("Account Ending 1-12345 2345", "Bravo Card (2345)",
                               require_number_label=True)


def test_plain_credit_line_text_is_not_a_selected_card_number(switcher_run, tmp_path):
    credit = dict(A, name="Line of Credit 22222", digits="", pdf="Reference 22222")
    out, pressed, captures = switcher_run([credit, B], plain=True)
    assert pressed == [1] and captures == [1], out
    kept = saved(tmp_path)
    assert [(r["account"], r["date"], r["state"]) for r in kept.values()] == [
        ("Bravo Card (22222)", "2030-11-22", State.COMPLETED.value)]


def test_a_numberless_account_without_a_list_can_switch_to_a_numbered_card(switcher_run, tmp_path):
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([credit, B])
    assert pressed == [1] and captures == [1], out
    assert panel_reads(out)["new_files"] == 1, out
    assert noted_whole(tmp_path) is False


def test_switch_from_a_blank_credit_line_waits_for_a_visible_list(switcher_run, tmp_path):
    credit = dict(name="Line of Credit", digits="", dates=[])
    out, pressed, captures = switcher_run([credit, B], hidden_list=True)
    assert pressed == [1] and not captures, out
    assert panel_reads(out)["list_not_read"] == 1, out
    assert records(tmp_path, "discovery.json") == {}


def test_switch_to_a_tagged_name_with_an_untagged_masked_number(switcher_run):
    out, pressed, captures = switcher_run([A, B], untagged=True)
    assert pressed[:2] == [1, 0] and sorted(captures) == [0, 1], out
    assert panel_reads(out)["new_files"] == 2, out


def test_switch_to_an_untagged_masked_number_with_a_hyphen(switcher_run):
    bravo = dict(B, digits="23456", untagged_display="••••-23456")
    out, pressed, captures = switcher_run([A, bravo], untagged=True)
    assert pressed[:2] == [1, 0] and sorted(captures) == [0, 1], out
    assert panel_reads(out)["new_files"] == 2, out


@pytest.mark.parametrize("resume", [False, True], ids=["run-all", "resume-an-older-list"])
def test_a_redrawn_credit_line_pdf_needs_more_than_a_matching_reference(switcher_run, tmp_path,
                                                                        resume):
    card = dict(B, dates=["2030-11-22", "2030-10-22"])
    credit = dict(card, name="Line of Credit", digits="", pdf="Reference 22222")
    out, pressed, captures = switcher_run([credit, card], redraw_old=True, resume=resume)
    assert pressed == [1] and captures == [0, 0], out
    assert panel_reads(out)["new_files"] == 0, out
    assert [r["state"] for r in saved(tmp_path).values()] == [State.NEEDS_MANUAL_REVIEW.value] * 2


def test_a_rejected_pdf_is_discarded_when_manual_review_cannot_take_it(switcher_run, tmp_path,
                                                                    monkeypatch):
    def cannot_move(*args):
        raise PermissionError("Manual Review is read-only")

    monkeypatch.setattr(app_mod.receipt_pdf, "move_to_review", cannot_move)
    credit = dict(B, name="Line of Credit", digits="", pdf="Reference 22222")
    out, pressed, captures = switcher_run([credit, B], redraw_old=True, resume=True)
    assert pressed == [1] and captures == [0], out
    assert not list((tmp_path / "out").rglob("*.pdf"))
    result = panel_reads(out)
    assert (result["failed"], result["manual_review"], result["new_files"]) == (1, 0, 0), out
    assert "Moved to Manual Review" not in out
    rec, = records(tmp_path, "progress.json").values()
    assert rec["state"] == State.FAILED.value
    assert not rec["downloaded_ok"] and not rec["pdf_path"] and not rec["pdf_filename"]
    index, = (tmp_path / "out").glob("*Document Index.csv")
    with index.open(encoding="utf-8-sig", newline="") as f:
        row, = csv.DictReader(f)
    assert row["Processing Status"] == State.FAILED.value
    assert not row["PDF Full Path"] and not row["PDF Filename"]


def test_a_switch_timeout_keeps_the_card_ending_out_of_the_log(switcher_run, tmp_path, caplog):
    credit = dict(name="Line of Credit", digits="", dates=[])
    with caplog.at_level("INFO", logger=site.log.name):
        out, pressed, captures = switcher_run([A, B, credit], stalled=True)
    assert pressed == [1] and not captures, out
    assert panel_reads(out)["stopped"] == 1, out
    report, written = read_failure(tmp_path)
    assert report["reason"] == "the card did not switch"
    assert any("selected card display did not update" in msg for msg in caplog.messages)
    for text in (caplog.text, written, out):
        assert "22222" not in text and "Bravo Card" not in text


def test_a_pilot_does_not_call_a_list_with_a_card_left_out_clean(attached, serve, tmp_path, capsys,
                                                                 monkeypatch):
    monkeypatch.setattr(pressing, "PRESS_MS", 1000)
    amex = serve(cards=[A, CANCELED, B], list_ms=500)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys, "--pilot")
    report = folded(out[out.index("PILOT RESULTS"):])

    assert "No problems detected" not in report
    assert "Not read: Canceled Card (55555)" in report


def test_two_empty_cards_in_a_row_do_not_cost_the_third_card(attached, serve, tmp_path, capsys):
    """Two empty cards and then a full one, with the page's own words for the
    first two. After an empty card there are no Download buttons, so the wait
    has only the words to go by, and the wait held the region around them,
    which never goes, and stopped the run at the second card."""
    amex = serve(cards=[EMPTY_ONE, EMPTY_TWO, B], list_ms=1000)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)
    said = folded(out)

    kept = saved(tmp_path)
    assert sorted((r["category"], r["card"]) for r in kept.values()) == [
        ("Statement", "22222"), ("Year-End Summary", "22222")], (kept, said)
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value and rec["account"] == "Bravo Card (22222)", rec
    assert noted_whole(tmp_path) is True
    assert panel_reads(out)["stopped"] == 0, said


@pytest.mark.parametrize("cfg,success", [
    (dict(list_never=True), False), (dict(), True), (dict(cards=[EMPTY_ONE]), True)],
    ids=["nothing-drawn", "a-list", "the-pages-own-empty-words"])
def test_login_says_success_only_on_a_list_it_saw(attached, serve, tmp_path, capsys, cfg, success):
    """A tab at the statements address with nothing drawn says no session.
    A blank page once read as signed in on another provider."""
    amex = serve(switcher="none", **cfg)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys, "--login")
    said = folded(out)

    assert ("Success: connected" in said) is success, said
    assert ("the Documents list did not load" in said) is not success, said


# What a person with one card has on main, word for word. A key of a record
# that changes downloads the whole history again under a new name.
ONE_CARD = {
    "Statement:2030-11-07:Monthly Statement - November 7, 2030:Unnamed":
        "2030-11-07 American Express Monthly Statement.pdf",
    "Year-End Summary:2030-12-31:2030 Year-End Summary:Unnamed":
        "2030-12-31 American Express Year-End Summary.pdf",
}


def source_urls(tmp_path):
    """The Source URL of each row of the index, which main leaves empty."""
    index = [p for p in (tmp_path / "out").rglob("*.csv")
             if "Source URL" in p.read_text(encoding="utf-8-sig").splitlines()[0]]
    with index[0].open(encoding="utf-8-sig", newline="") as f:
        return [row["Source URL"] for row in csv.DictReader(f)]


def holds_one_cards_archive(tmp_path):
    kept = saved(tmp_path)
    assert {k: r["name"] for k, r in kept.items()} == ONE_CARD
    assert source_urls(tmp_path) == ["", ""]
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value and rec["account"] == "", rec
        assert rec["card"] == SOLO["digits"], rec


@pytest.mark.parametrize("switcher", ["none", "normal"])
def test_one_card_that_reads_as_one_card_keeps_its_archive_and_says_nothing(
        attached, serve, tmp_path, capsys, switcher):
    amex = serve(cards=[SOLO], switcher=switcher)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    holds_one_cards_archive(tmp_path)
    assert noted_whole(tmp_path) is True
    assert panel_reads(out)["manual_review"] == 0
    assert "could not be read" not in out and "Not read" not in out


@pytest.mark.parametrize("cfg,shown", [
    (dict(switcher="off"), "Solo Card (77777)"), (dict(switcher="no_options"), "Solo Card (77777)"),
    (dict(switcher_copies=True, switcher_gone=True), "the card on show"),
    (dict(tip_over_switcher=True), "Solo Card (77777)")],
    ids=["off", "no_options", "none_showing", "covered"])
def test_a_switcher_that_cannot_be_read_keeps_one_cards_path_and_is_not_quiet(
        attached, serve, tmp_path, capsys, monkeypatch, cfg, shown):
    """Nothing pressed the switcher before cards were told apart, so this
    person's run works today and has to go on working, with the same keys,
    names and bytes. It may be several cards behind a broken switcher, so the
    run says what it read, counts it, and does not note the list as whole."""
    monkeypatch.setattr(pressing, "PRESS_MS", 1000)
    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    amex = serve(cards=[SOLO], **cfg)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)
    said = folded(out)

    holds_one_cards_archive(tmp_path)
    assert "could not be read, so only %s was read" % shown in said
    assert "!! Not read: any card but %s" % shown in out[out.rindex("[2/2]"):]
    assert "Discovery complete" not in said
    result = panel_reads(out)
    assert (result["manual_review"], result["stopped"], result["new_files"]) == (1, 0, 2), result
    assert noted_whole(tmp_path) is False
    failures = sorted((tmp_path / "out").rglob("failure-*.json"))
    assert len(failures) == 1
    written = failures[0].read_text(encoding="utf-8")
    assert "the card options did not show" in written
    assert "Solo" not in written and "77777" not in written


@pytest.mark.parametrize("cfg,shown", [
    (dict(switcher="no_options"), "Alpha Card (11111)"),
    (dict(switcher_copies=True, switcher_gone=True), "the card on show")],
    ids=["no_options", "none_showing"])
def test_several_cards_behind_a_switcher_that_cannot_be_read_are_not_called_whole(
        attached, serve, tmp_path, capsys, monkeypatch, cfg, shown):
    """Two cards behind a broken switcher on a first run. What can be read is
    read, the second card is said not to be, and Resume does not call it done."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    amex = serve(**cfg)
    their_tab(attached, amex)
    conf = config(tmp_path, attached)
    code, out = run_all(conf, capsys)

    kept = saved(tmp_path)
    assert sorted(r["card"] for r in kept.values()) == ["11111", "11111"], kept
    assert "only %s was read" % shown in folded(out)
    assert noted_whole(tmp_path) is False

    code, out = run_all(conf, capsys, "--resume")
    assert "everything in scope is complete" not in folded(out)
    assert panel_reads(out)["list_not_read"] == 1


@pytest.mark.parametrize("switcher", ["no_options", "none"])
def test_a_switcher_that_cannot_be_read_stops_an_archive_filed_by_card(attached, serve, tmp_path,
                                                                       capsys, monkeypatch, switcher):
    """An archive filed by card is not one card, and carrying on would save
    its statements again under no card's name, with every other card unread.
    A page with no switcher at all is no different for such an archive."""
    cfg = config(tmp_path, attached)
    their_tab(attached, serve())
    code, out = run_all(cfg, capsys)
    assert len(saved(tmp_path)) == 4

    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    their_tab(attached, serve(switcher=switcher))
    code, out = run_all(cfg, capsys)

    assert panel_reads(out)["stopped"] == 1, folded(out)
    assert "holds statements filed by card" in folded(out)
    assert all(r["account"] for r in records(tmp_path, "discovery.json").values())
    assert len(saved(tmp_path)) == 4
    assert noted_whole(tmp_path) is False


def test_an_address_that_moves_first_is_not_the_old_list_going(attached, serve, tmp_path, capsys):
    """The address moves as the card is pressed and the old list stays past
    the wait for it. The address never moves on the real page, so all it can
    do here is say the old list went while it still shows, and A's list would
    go under B."""
    amex = serve(list_ms=7000, address_moves_first=True)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    assert panel_reads(out)["stopped"] == 1, folded(out)
    assert not [r for r in records(tmp_path, "discovery.json").values()
                if digits_of(r["account"]) == B["digits"]]
    assert saved(tmp_path) == {}


@pytest.mark.parametrize("start,flags,saved_first", [
    (0, (), 2), (1, (), 0), (1, ("--all", "--yes", "--year", "2030"), 0)],
    ids=["on-the-way-to-the-second-card", "on-the-way-to-the-first-card", "in-a-scoped-run"])
def test_a_stop_at_a_switch_leaves_nothing_for_a_resume_to_take(attached, serve, tmp_path, capsys,
                                                                monkeypatch, start, flags, saved_first):
    """A download stops with the switcher on the next card and the old list
    still on show. The year-end summaries share a date, so a Resume that took
    the switcher's word saved the old card's summary as the new card's,
    Completed. Resume now saves nothing, and Run All, which goes through the
    waits, saves each card's own. The third switch of the run is the first of
    its download. Starting on the second card, it is on the way to the first,
    the first card Run All comes to, which it would read on the switcher's
    word. A stop in a scoped run leaves no note that says so, so nothing may
    hang on the note."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    amex = serve(start=start, list_ms=300, list_ms_of={"3": -1})
    their_tab(attached, amex)
    conf = config(tmp_path, attached)

    code, out = run_all(conf, capsys, *flags)
    result = panel_reads(out)
    assert (result["stopped"], result["list_not_read"]) == (1, 1), folded(out)
    assert "the card's statements did not open" in folded(out)
    assert "press Resume" not in folded(out)
    assert "Resume would only stop here again, so run Pilot or Run All" in folded(out)
    kept = saved(tmp_path)
    assert len(kept) == saved_first, kept
    served = list(amex.downloads)

    code, out = run_all(conf, capsys, "--resume")
    assert "so nothing was taken" in folded(out)
    assert panel_reads(out)["list_not_read"] == 1
    assert amex.downloads == served, "a Resume pressed a Download on a list it could not trust"
    assert saved(tmp_path) == kept

    code, out = run_all(conf, capsys)
    holds_each_cards_own(tmp_path, out)


def test_one_option_left_of_an_archive_filed_by_card_keeps_its_keys(attached, serve, tmp_path, capsys):
    """Two cards, and later a switcher with only one of them. That card is read
    under its label, so nothing it saved comes again, and what is new is named
    by card. The one-card way would save its whole history again unnamed."""
    conf = config(tmp_path, attached)
    their_tab(attached, serve())
    code, out = run_all(conf, capsys)
    assert len(saved(tmp_path)) == 4

    amex = serve(cards=[dict(A, dates=["2030-12-11"] + A["dates"])])
    their_tab(attached, amex)
    code, out = run_all(conf, capsys)

    assert amex.downloads == ["11111/st-2030-12-11.pdf"], (amex.downloads, folded(out))
    kept = saved(tmp_path)
    assert len(kept) == 5
    new = [r for r in kept.values() if r["date"] == "2030-12-11"]
    assert new[0]["account"] == "Alpha Card (11111)" and new[0]["card"] == "11111", new
    assert "Alpha Card (11111)" in new[0]["name"]
    assert all(r["account"] for r in records(tmp_path, "discovery.json").values())
    assert noted_whole(tmp_path) is True


def test_a_dialog_left_open_is_closed_before_the_switcher_is_read(attached, serve, tmp_path, capsys):
    """A run that stopped at the file type dialog left it open, and it covers
    the switcher. On main a person with one card just went on, so it is closed
    first, and the run reads as any other."""
    amex = serve(cards=[SOLO], dialog_left_open=True)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    holds_one_cards_archive(tmp_path)
    assert "could not be read" not in out
    assert noted_whole(tmp_path) is True
    assert panel_reads(out)["manual_review"] == 0


@pytest.mark.parametrize("where", ["prepend", "append"], ids=["before", "after"])
def test_a_hidden_copy_of_the_options_costs_one_card_nothing(attached, serve, tmp_path, capsys, where):
    """A hidden copy doubled the card's label, which stopped a run that works
    on main, or was first and read as a switcher with no card."""
    amex = serve(cards=[SOLO], option_copies=where)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    holds_one_cards_archive(tmp_path)
    assert noted_whole(tmp_path) is True
    assert panel_reads(out)["manual_review"] == 0


@pytest.mark.parametrize("where", ["prepend", "append"], ids=["before", "after"])
def test_a_hidden_copy_of_the_options_costs_two_cards_nothing(attached, serve, tmp_path, capsys, where):
    amex = serve(option_copies=where)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    holds_each_cards_own(tmp_path, out)


@pytest.mark.parametrize("cards", [[SOLO], [A, B]], ids=["one-shown", "two-shown"])
def test_a_hidden_option_naming_another_card_stops_and_nothing_is_called_whole(
        attached, serve, tmp_path, capsys, cards):
    """A card in a collapsed group, say. It cannot be chosen, so leaving it out
    would be a quiet short list, and with one card shown it would go the
    one-card way. The run names it and stops before any card is read."""
    amex = serve(cards=cards, hidden_options=[dict(name="Business Card", digits="88888")])
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)
    said = folded(out)

    assert "Business Card (88888) could not be chosen in the card switcher" in said
    assert panel_reads(out)["stopped"] == 1, said
    assert noted_whole(tmp_path) is False
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {} and amex.downloads == []
    assert not [p for p in amex.pressed if p.startswith("option/")], amex.pressed


def test_a_hidden_option_without_digits_leaves_the_numbered_card_read(attached, serve, tmp_path,
                                                                      capsys):
    amex = serve(cards=[SOLO], hidden_options=[dict(name="Business Card", digits="")])
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)

    assert "!! Not read: a card without a number." in out
    assert "Business Card" not in out
    result = panel_reads(out)
    assert (result["stopped"], result["manual_review"], result["new_files"]) == (0, 1, 2)
    assert noted_whole(tmp_path) is False
    assert set(amex.downloads) == {"77777/st-2030-11-07.pdf", "77777/ye-2030.pdf"}
    for rec in saved(tmp_path).values():
        assert rec["state"] == State.COMPLETED.value
        assert rec["account"] == "Solo Card (77777)" and rec["card"] == "77777"


def read_failure(tmp_path):
    """The one failure file, as data and as the text it is."""
    failures = sorted((tmp_path / "out").rglob("failure-*.json"))
    assert len(failures) == 1, failures
    written = failures[0].read_text(encoding="utf-8")
    return json.loads(written), written


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
def test_a_list_redrawn_in_stages_is_waited_for_to_its_last_part(attached, serve, tmp_path, capsys,
                                                                 width):
    """The monthly rows are replaced and the year-end rows a second and a half
    later. A year-end summary carries only its year, so one read from the old
    card's rows while they still show is saved as the new card's, Completed."""
    amex = serve(stage_ms=1500)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)

    holds_each_cards_own(tmp_path, out)


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
@pytest.mark.parametrize("cfg,counts", [
    (dict(reuse_rows=True), (2, 0, 1, 1, 1)),
    (dict(reuse_rows=True, stage_ms=1500), (2, 0, 1, 1, 1)),
    (dict(reuse_rows=True, cards=[A, dict(B, dates=A["dates"])]), (2, 0, 0, 1, 1)),
    (dict(reuse_rows="ye", cards=[A, dict(B, years=["2031"])]), (2, 1, 1, 1, 0)),
    (dict(keyed="all", cards=[dict(A, dates=["2030-11-11", "2030-10-11"]),
                              dict(B, dates=["2030-11-11", "2030-10-22"])]), (3, 1, 0, 1, 1)),
    (dict(keyed="ye", cards=[A, dict(B, dates=[])]), (2, 1, 0, 1, 0)),
    (dict(keyed="ye", ye_section=True, cards=[A, dict(B, dates=[])]), (2, 1, 0, 1, 0)),
    (dict(list_ms_of={"1": -1}), (2, 0, 0, 1, 1))],
    ids=["rows-reused", "rows-reused-in-stages", "rows-reused-same-ids",
         "year-end-row-under-another-id", "statement-row-kept-by-its-id",
         "no-row-of-the-next-card-comes", "shown-again-with-no-row-of-the-next-card",
         "list-never-changes"])
def test_a_list_that_stays_in_any_part_stops_with_the_list_unread(attached, serve, tmp_path, capsys,
                                                                  monkeypatch, width, cfg, counts):
    """A Download that goes on showing cannot be told from the old card's, even
    under a new test id, since the rows can change one by one. So the run stops
    and nothing is listed under the next card. The one exception is a year-end
    row kept just as it was, once the next card's own rows show, and these are
    the shapes around it that still stop, a year-end row under another test id,
    a monthly statement kept by its test id on two cards that close on the
    same day, and year-end rows kept with no row of the next card drawn. The
    failure file counts what showed, what went, what stayed under another id,
    and what stayed by what it was, a year-end summary or a monthly statement,
    so one report says what the real page does, and it holds nothing else of
    the page's."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 3000)
    amex = serve(list_ms=300, **cfg)
    their_tab(attached, amex, width)
    code, out = run_all(config(tmp_path, attached), capsys)
    result = panel_reads(out)

    assert (result["stopped"], result["list_not_read"]) == (1, 1), folded(out)
    assert "the card's statements did not open" in folded(out)
    assert noted_whole(tmp_path) is False
    assert records(tmp_path, "discovery.json") == {}
    assert saved(tmp_path) == {} and amex.downloads == []

    report, written = read_failure(tmp_path)
    shown, gone, renamed, year_end, statement = counts
    assert report["extra"] == {"downloads_shown": shown, "downloads_gone": gone,
                               "stayed_under_another_id": renamed, "stayed_year_end": year_end,
                               "stayed_statement": statement}, report["extra"]
    for word in ("2030-", "year-end-summary", "recent-statements", "11111", "22222", "Alpha", "Bravo"):
        assert word not in written, word


# A card of many statements and two year-end summaries, and a newer card of
# one statement with the same two years, as a tester's two cards were, 204
# Downloads and 30 (#135).
MANY = dict(A, dates=["2030-11-11", "2030-10-11", "2030-09-11"], years=["2029", "2030"])
FEW = dict(B, dates=["2030-11-22"], years=["2029", "2030"])


@pytest.mark.parametrize("width", [WIDE, NARROW], ids=["wide", "narrow"])
def test_year_end_rows_kept_through_a_switch_are_left_out_and_the_rest_is_read(
        attached, serve, tmp_path, capsys, width):
    """A tester's two cards stopped at the first switch with 202 of 204
    Downloads gone and none under another id (#135). A year-end summary's
    test id holds only its year, so a page that keeps its rows by test id
    keeps those rows through the switch, with the card before's PDF behind
    them. Every monthly statement of both cards is saved, each its own. No
    year-end row is pressed or listed for either card, and the run says so
    by year, counts it and does not note the list as whole, so a Resume
    takes nothing. It comes again on every such run, so it writes no
    failure file, which is kept for something that went wrong."""
    amex = serve(cards=[MANY, FEW], keyed="ye", list_ms=300)
    their_tab(attached, amex, width)
    conf = config(tmp_path, attached)
    code, out = run_all(conf, capsys)
    holds_statements_and_leaves_the_summaries(tmp_path, amex, out)

    code, out = run_all(conf, capsys, "--resume")
    assert "stopped before it read the whole list" in folded(out)
    assert panel_reads(out)["list_not_read"] == 1


def holds_statements_and_leaves_the_summaries(tmp_path, amex, out):
    """Each card's statements saved as its own, and the year-end summaries
    of both, whose rows were kept, left out, said and counted."""
    said = folded(out)
    result = panel_reads(out)
    assert result["stopped"] == 0, said
    listed = records(tmp_path, "discovery.json")
    assert sorted((digits_of(r["account"]), r["date"]) for r in listed.values()) == (
        [("11111", d) for d in sorted(MANY["dates"])] + [("22222", d) for d in FEW["dates"]]), said
    kept = saved(tmp_path)
    assert len(kept) == 4, (kept, said)
    for rec in kept.values():
        assert rec["state"] == State.COMPLETED.value and rec["card"] == digits_of(rec["account"]), rec
    assert not [d for d in amex.downloads if "/ye-" in d], amex.downloads
    tail = out[out.rindex("[4/4]"):]
    for label in ("Alpha Card (11111)", "Bravo Card (22222)"):
        assert ("!! Not read: the year-end summaries of 2029 and 2030 of %s, whose Downloads "
                "stayed from the card before." % label) in tail, tail
    assert ("The Downloads of the year-end summaries of 2029 and 2030 stayed on the page from "
            "the card before, so whose they are could not be told.") in said
    assert (result["manual_review"], result["new_files"]) == (2, 4), result
    assert noted_whole(tmp_path) is False
    assert not list((tmp_path / "out").rglob("failure-*.json"))


def test_kept_rows_of_a_type_the_archive_does_not_take_leave_nothing_out(attached, serve, tmp_path,
                                                                        capsys):
    """An archive that takes statements alone lists no year-end summary, so
    year-end rows kept at a switch leave nothing out. Nothing is counted for
    review or said to be unread, and the list is noted whole, at the switches
    of the listing and those made while the statements are taken."""
    amex = serve(cards=[MANY, FEW], keyed="ye", list_ms=300)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached, types=("Statement",)), capsys)
    said = folded(out)
    result = panel_reads(out)

    assert (result["stopped"], result["manual_review"], result["new_files"]) == (0, 0, 4), said
    for rec in saved(tmp_path).values():
        assert rec["state"] == State.COMPLETED.value and rec["card"] == digits_of(rec["account"]), rec
    assert "Not read" not in said and "stayed on the page" not in said, said
    assert noted_whole(tmp_path) is True


def test_a_row_hidden_at_a_switch_and_shown_again_by_its_section_is_left_out(attached, serve,
                                                                             tmp_path, capsys):
    """The next card's list draws its Year End Summary section closed, so the
    rows kept from the card before go out of sight and count as gone, until
    the app opens the section and they show again. They are the card
    before's all the same, so they are left out like rows that stayed."""
    amex = serve(cards=[MANY, FEW], keyed="ye", list_ms=300, ye_section=True)
    their_tab(attached, amex)
    code, out = run_all(config(tmp_path, attached), capsys)
    holds_statements_and_leaves_the_summaries(tmp_path, amex, out)


def test_a_second_resume_after_a_switch_that_kept_rows_takes_nothing(attached, serve, tmp_path,
                                                                     capsys):
    """A list read whole on a page that drew each card anew, then a Resume on
    a page that keeps the year-end rows. The Resume's own switch keeps them,
    so that summary is not pressed and the list is noted as not whole. The
    next Resume, a run of its own on the tab left on that card, makes no
    switch and knows nothing of the kept row, so it takes nothing at all.
    It used to press the kept row and get the card before's summary."""
    conf = config(tmp_path, attached)
    their_tab(attached, serve(list_ms=300))
    code, out = run_all(conf, capsys, "--all", "--yes", "--type", "Statement")
    assert noted_whole(tmp_path) is True

    amex = serve(keyed="ye", list_ms=300)
    their_tab(attached, amex)
    code, out = run_all(conf, capsys, "--resume")
    said = folded(out)
    assert "Nothing was pressed, and it is left for review." in said, said
    assert noted_whole(tmp_path) is False
    taken = list(amex.downloads)
    assert "22222/ye-2030.pdf" not in taken and "11111/ye-2030.pdf" not in taken[1:], taken

    code, out = run_all(conf, capsys, "--resume")
    assert "stopped before it read the whole list" in folded(out)
    assert panel_reads(out)["list_not_read"] == 1
    assert amex.downloads == taken, amex.downloads


def test_a_year_end_row_kept_through_a_switch_is_never_pressed_for_a_card(attached, serve, tmp_path,
                                                                          capsys):
    """Year-end summaries listed by an earlier run, on a page that drew each
    card's rows anew, and taken on a page that keeps them by test id. After
    a switch the row on show may be the card before's, so it is not pressed
    for either card, and each is left for review with nothing saved."""
    conf = config(tmp_path, attached)
    their_tab(attached, serve(list_ms=300))
    code, out = run_all(conf, capsys, "--all", "--yes", "--type", "Statement")
    assert sorted(r["category"] for r in records(tmp_path, "discovery.json").values()) == [
        "Statement", "Statement", "Year-End Summary", "Year-End Summary"]
    assert len(saved(tmp_path)) == 2

    amex = serve(keyed="ye", list_ms=300)
    their_tab(attached, amex)
    code, out = run_all(conf, capsys)
    said = folded(out)

    assert amex.downloads == [], (amex.downloads, said)
    left = [r for r in records(tmp_path, "progress.json").values()
            if r["category"] == "Year-End Summary"]
    assert len(left) == 2, left
    for rec in left:
        assert rec["state"] == State.NEEDS_MANUAL_REVIEW.value and not rec.get("pdf_path"), rec
        assert "Its row stayed on the page from the card before" in rec.get("notes", ""), rec
    assert said.count("Nothing was pressed, and it is left for review.") == 2, said
    assert not list((tmp_path / "out").rglob("Manual Review/*.pdf"))


# ---------------------------------------------------------------------------
# A corporate card that ends in the same digits as a personal card (#461)
# ---------------------------------------------------------------------------

# Its list is dated as Alpha's is, so a list of the wrong card would be read
# without a word, and only which card's list each Download came from tells.
CORPORATE = dict(A, name="Corporate Card")
LEAVE_OUT_CORPORATE = {"leave_out_cards": ["Corporate Card"]}


def test_both_cards_of_a_shared_ending_left_in_still_stop_and_name_the_setting(switcher_run,
                                                                               tmp_path):
    out, pressed, captures = switcher_run([A, CORPORATE, B])
    assert panel_reads(out)["stopped"] == 1, out
    assert "share the same account ending" in out
    assert "leave_out_cards" in out
    assert not pressed and not captures
    assert records(tmp_path, "discovery.json") == {}


@pytest.mark.parametrize("order", ["personal-on-show", "corporate-on-show"])
def test_a_card_left_out_by_name_lets_its_twin_and_the_rest_be_read(switcher_run, tmp_path, order):
    cards = [A, CORPORATE, B] if order == "personal-on-show" else [CORPORATE, A, B]
    corporate = cards.index(CORPORATE)
    out, pressed, captures = switcher_run(cards, settings=LEAVE_OUT_CORPORATE)
    assert panel_reads(out)["stopped"] == 0, out
    assert corporate not in pressed and corporate not in captures, (pressed, captures)
    # With the corporate card on show its digits are Alpha's, and Alpha is
    # still switched to, never read on the switcher's digits alone.
    assert cards.index(A) in captures and cards.index(B) in captures, captures
    if order == "corporate-on-show":
        assert cards.index(A) in pressed, pressed
    done = saved(tmp_path)
    assert {r["account"] for r in done.values()} == {"Alpha Card (11111)", "Bravo Card (22222)"}
    assert all(r["state"] == State.COMPLETED.value for r in done.values()), done
    assert "Left out by leave_out_cards: Corporate Card (11111)." in out
    summary = (tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")
    assert "Cards left out by setting: Corporate Card (11111)" in summary
    # Leaving a card out is the person's own choice, so the list is whole.
    assert noted_whole(tmp_path)


def test_with_the_corporate_card_on_show_its_twin_alone_is_still_switched_to(switcher_run,
                                                                            tmp_path):
    # Alpha is the one card read, and the switcher shows its digits, yet the
    # list on show is the corporate card's.
    out, pressed, captures = switcher_run([CORPORATE, A], settings=LEAVE_OUT_CORPORATE)
    assert panel_reads(out)["stopped"] == 0, out
    assert pressed == [1] and captures == [1], (pressed, captures)
    assert {r["account"] for r in saved(tmp_path).values()} == {"Alpha Card (11111)"}


def test_a_card_is_left_out_by_its_whole_name_whatever_its_case_and_signs(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([CORPORATE, A, B],
                                          settings={"leave_out_cards": ["  corporate   CARD® "]})
    assert panel_reads(out)["stopped"] == 0, out
    assert 0 not in pressed and 0 not in captures


def test_part_of_a_name_leaves_no_card_out(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([A, CORPORATE, B],
                                          settings={"leave_out_cards": ["Corporate"]})
    assert panel_reads(out)["stopped"] == 1, out
    assert "share the same account ending" in out
    assert not pressed and not captures


def test_a_card_with_its_own_ending_left_out_is_never_pressed(switcher_run, tmp_path):
    # Bravo on show, so Alpha is reached through a switch.
    out, pressed, captures = switcher_run([B, A], settings={"leave_out_cards": ["Bravo Card"]})
    assert panel_reads(out)["stopped"] == 0, out
    assert 0 not in pressed and 0 not in captures
    assert {r["account"] for r in saved(tmp_path).values()} == {"Alpha Card (11111)"}
    assert "Left out by leave_out_cards: Bravo Card (22222)." in out


def test_resume_on_the_corporate_card_switches_to_its_twin_for_its_records(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([CORPORATE, A], resume=True,
                                          settings=LEAVE_OUT_CORPORATE)
    assert pressed == [1] and captures == [1], out
    assert {r["account"] for r in saved(tmp_path).values()} == {"Alpha Card (11111)"}


def test_resume_reads_no_record_an_earlier_list_holds_of_a_card_left_out(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([A, CORPORATE], resume=True,
                                          settings=LEAVE_OUT_CORPORATE)
    assert not pressed and not captures, out
    assert saved(tmp_path) == {}


@pytest.mark.parametrize("value", ["Corporate Card", [""], [3], {"Corporate Card": 1}],
                         ids=["a-string", "an-empty-name", "a-number", "a-mapping"])
def test_a_leave_out_cards_that_is_not_a_list_of_names_stops_before_the_browser(
        switcher_run, tmp_path, value):
    out, pressed, captures = switcher_run([A, CORPORATE], settings={"leave_out_cards": value})
    assert panel_reads(out)["stopped"] == 1, out
    assert "leave_out_cards in this app's config.json has to be a list of card names" in folded(out)
    assert not pressed and not captures


def test_read_leave_out_cards_gives_each_name_once_as_it_matches():
    assert app_mod.read_leave_out_cards(None) == []
    assert app_mod.read_leave_out_cards([]) == []
    assert app_mod.read_leave_out_cards(["Corporate Card®", "corporate card", "Bravo  Card"]) \
        == ["corporate card", "bravo card"]


def test_a_card_of_a_shared_ending_whose_option_id_is_gone_is_never_chosen_by_digits(monkeypatch):
    page = SimpleNamespace(locator=lambda css: Nodes(), wait_for_timeout=lambda ms: None)
    site._SHARED_ENDINGS[id(page)] = {"11111"}
    closed = []
    monkeypatch.setattr(site, "_shown_switcher", lambda page: object())
    monkeypatch.setattr(site, "_current_card_digits", lambda page: "11111")
    monkeypatch.setattr(site, "_current_card_name", lambda page: "Alpha Card")
    monkeypatch.setattr(site, "_list_comes", lambda page: True)
    monkeypatch.setattr(site, "_wait_for_options", lambda page: object())
    monkeypatch.setattr(site, "_close_switcher", lambda page, cb: closed.append(cb))
    monkeypatch.setattr(pressing, "click", lambda *a, **k: None)

    def no_digits(page):
        raise AssertionError("an option was looked for by its digits")

    monkeypatch.setattr(site, "_shown_options", no_digits)
    try:
        with pytest.raises(pressing.Stop) as stop:
            site.select_card(page, {"digits": "11111", "name": "Corporate Card",
                                    "tid": "simple_switcher_product_option_9"})
    finally:
        site._SHARED_ENDINGS.pop(id(page), None)
    assert stop.value.reason == "the card option is gone"
    assert closed


@pytest.mark.parametrize("shown, expected", [("Alpha Card", True), ("Corporate Card", False),
                                             ("", False)])
def test_a_card_of_a_shared_ending_is_told_on_show_by_its_name(monkeypatch, shown, expected):
    page = SimpleNamespace()
    monkeypatch.setattr(site, "_current_card_digits", lambda page: "11111")
    monkeypatch.setattr(site, "_current_card_name", lambda page: shown)
    alpha = {"digits": "11111", "name": "Alpha Card®"}
    assert site.shows_card(page, alpha)
    site._SHARED_ENDINGS[id(page)] = {"11111"}
    try:
        assert site.shows_card(page, alpha) is expected
    finally:
        site._SHARED_ENDINGS.pop(id(page), None)


@pytest.mark.parametrize("unread", [[], None], ids=["no-switcher", "switcher-unread"])
@pytest.mark.parametrize("leave_out, shared, shown, expected", [
    (["Corporate Card"], set(), "Alpha Card", True),
    (["Corporate Card"], set(), "Corporate Card", False),
    (["Corporate Card"], set(), "", False),
    ([], {"11111"}, "Corporate Card", False),
    ([], {"11111"}, "Alpha Card", True),
    ([], set(), "", True),
], ids=["left-out-set-twin-on-show", "left-out-on-show", "left-out-set-no-name",
        "shared-other-on-show", "shared-this-on-show", "unique-ending-as-before"])
def test_with_no_switcher_to_read_a_card_is_taken_by_its_whole_label_when_one_is_left_out(
        monkeypatch, unread, leave_out, shared, shown, expected):
    page = SimpleNamespace()
    monkeypatch.setattr(site, "close_file_type_dialog", lambda page, quiet=False: None)
    monkeypatch.setattr(site, "list_cards", lambda page, leave_out=(): unread)
    monkeypatch.setattr(site, "_current_card_digits", lambda page: "11111")
    monkeypatch.setattr(site, "_current_card_name", lambda page: shown)
    if shared:
        site._SHARED_ENDINGS[id(page)] = shared
    try:
        assert site.ensure_card(page, "Alpha Card (11111)", leave_out) is expected
    finally:
        site._SHARED_ENDINGS.pop(id(page), None)


def test_resume_on_the_corporate_card_with_the_switcher_unread_presses_nothing(
        switcher_run, tmp_path, monkeypatch):
    # The corporate card is on show with the personal card's digits, and the
    # switcher cannot be read, so the personal card's record is not taken.
    monkeypatch.setattr(site, "list_cards", lambda page, leave_out=(): None)
    out, pressed, captures = switcher_run([CORPORATE, A], resume=True,
                                          settings=LEAVE_OUT_CORPORATE)
    assert not pressed and not captures, out
    assert not any(r["state"] == State.COMPLETED.value for r in saved(tmp_path).values())


@pytest.mark.parametrize("on_show, read", [(CORPORATE, False), (A, True)],
                         ids=["left-out-on-show", "twin-on-show"])
def test_a_first_run_with_the_switcher_unread_never_reads_a_card_left_out(
        switcher_run, tmp_path, monkeypatch, on_show, read):
    monkeypatch.setattr(site, "list_cards", lambda page, leave_out=(): None)
    out, pressed, captures = switcher_run([on_show], settings=LEAVE_OUT_CORPORATE)
    assert not pressed
    if read:
        assert captures == [0], out
        assert "could not be read, so only" in folded(out)
    else:
        assert panel_reads(out)["stopped"] == 1, out
        assert "may be one leave_out_cards names" in folded(out)
        assert not captures and records(tmp_path, "discovery.json") == {}


def test_resume_names_the_card_left_out_whose_records_it_passed_over(switcher_run, tmp_path):
    out, pressed, captures = switcher_run([A, CORPORATE], resume=True,
                                          settings=LEAVE_OUT_CORPORATE)
    assert not pressed and not captures, out
    summary = (tmp_path / "out" / "run-summary.txt").read_text(encoding="utf-8")
    assert "Cards left out by setting: Corporate Card (11111)" in summary


def test_every_card_left_out_stops_and_names_the_setting(switcher_run, tmp_path):
    out, pressed, captures = switcher_run(
        [CORPORATE, A], settings={"leave_out_cards": ["Corporate Card", "Alpha Card"]})
    assert panel_reads(out)["stopped"] == 1, out
    assert "Every card in the card switcher is named in leave_out_cards" in folded(out)
    assert "No statement download controls" not in out
    assert not pressed and not captures


def test_a_setting_that_cannot_be_read_leaves_the_last_list_noted_whole(switcher_run, tmp_path):
    switcher_run([A, B])
    assert noted_whole(tmp_path)
    out, pressed, captures = switcher_run([A, B], settings={"leave_out_cards": "Bravo Card"})
    assert panel_reads(out)["stopped"] == 1, out
    assert noted_whole(tmp_path)


def test_a_hidden_first_copy_of_a_card_option_is_passed_over_for_the_one_that_shows(monkeypatch):
    tid = "simple_switcher_product_option_1"
    hidden = SimpleNamespace(is_visible=lambda: False)
    shown = SimpleNamespace(is_visible=lambda: True)
    copies = Nodes([hidden, shown])
    page = SimpleNamespace(wait_for_timeout=lambda ms: None,
                           locator=lambda css: copies if css == site._by_test_id("=", tid) else Nodes())
    site._SHARED_ENDINGS[id(page)] = {"11111"}
    monkeypatch.setattr(site, "_shown_switcher", lambda page: object())
    monkeypatch.setattr(site, "_current_card_digits", lambda page: "11111")
    monkeypatch.setattr(site, "_current_card_name", lambda page: "Corporate Card")
    monkeypatch.setattr(site, "_list_comes", lambda page: True)
    monkeypatch.setattr(site, "_wait_for_options", lambda page: object())
    monkeypatch.setattr(site, "_get_no_statements_element",
                        lambda page: SimpleNamespace(element_handle=lambda: object()))
    pressed = []

    class Pressed(Exception):
        pass

    def click(page, control, **kwargs):
        if kwargs.get("step") == "switch card":
            pressed.append(control)
            raise Pressed
    monkeypatch.setattr(pressing, "click", click)
    try:
        with pytest.raises(Pressed):
            site.select_card(page, {"digits": "11111", "name": "Alpha Card", "tid": tid})
    finally:
        site._SHARED_ENDINGS.pop(id(page), None)
    assert pressed == [shown]


def test_the_one_card_left_in_already_on_show_with_its_twin_left_out_stops(switcher_run, tmp_path):
    # A run that stopped can leave the switcher on Alpha with the corporate
    # card's list still under it, and both PDFs name 11111, so Alpha is never
    # read with no switch made.
    out, pressed, captures = switcher_run([A, CORPORATE], settings=LEAVE_OUT_CORPORATE)
    assert panel_reads(out)["stopped"] == 1, out
    assert "Choose any other card in the card switcher yourself" in folded(out)
    assert not pressed and not captures
    assert saved(tmp_path) == {}


def test_a_card_with_its_own_ending_on_show_with_the_others_left_out_stops_too(switcher_run,
                                                                               tmp_path):
    # The PDF check would refuse the other card's PDF, but its rows would be
    # listed as this card's and its PDF downloaded, so it is not read either.
    out, pressed, captures = switcher_run([B, CORPORATE, A], settings={
        "leave_out_cards": ["Corporate Card", "Alpha Card"]})
    assert panel_reads(out)["stopped"] == 1, out
    assert "Choose any other card in the card switcher yourself" in folded(out)
    assert not pressed and not captures


@pytest.mark.parametrize("unread", [[], None], ids=["no-switcher", "switcher-unread"])
def test_a_first_run_with_no_switcher_never_reads_a_card_left_out(switcher_run, tmp_path,
                                                                  monkeypatch, unread):
    monkeypatch.setattr(site, "list_cards", lambda page, leave_out=(): unread)
    out, pressed, captures = switcher_run([CORPORATE], settings=LEAVE_OUT_CORPORATE)
    assert panel_reads(out)["stopped"] == 1, out
    assert "may be one leave_out_cards names" in folded(out)
    assert not pressed and not captures


@pytest.mark.parametrize("command", [("--pilot",), ("--resume",)], ids=["pilot", "resume"])
def test_pilot_and_resume_name_the_cards_left_out_at_the_end(switcher_run, tmp_path, command):
    # Resume reads no list, so it names the card whose records it passed over.
    resume = command == ("--resume",)
    out, pressed, captures = switcher_run([A, CORPORATE] if resume else [CORPORATE, A, B],
                                          settings=LEAVE_OUT_CORPORATE, resume=resume,
                                          command=command)
    assert panel_reads(out)["stopped"] == 0, out
    tail = out.rsplit("PAPERPULL_RUN_RESULT", 1)[0].strip().splitlines()[-6:]
    assert "Left out by leave_out_cards: Corporate Card (11111)." in tail, out
