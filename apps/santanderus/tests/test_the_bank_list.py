"""Santander Bank's checking and savings statements, twenty a page with two
icons a row, in a real offline Chromium. Invented statements only."""
import ast
import base64
import http.server
import itertools
import json
import re
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_santanderus import (ROWS, Shared, browser, known, opened, page_html, pdf_of,  # noqa: E402,F401
                              quick, run, site)
import santanderus_docs as docs  # noqa: E402
from paperpull_core import delivery, failure, intake, pressing, testkit  # noqa: E402
from paperpull_core.run_reporting import ListNotRead  # noqa: E402
from paperpull_core.words import shape_tree, words_for  # noqa: E402

HEADS = ("STATUS", "DOCUMENTS", "ACCOUNT", "DATE SENT", "ACTIONS")
ACCOUNT = "SIMPLY RIGHT CHECKING - *4821"

PDF_ICONS = {
    "label": ('<a href="#" aria-label="Download PDF" class="pdf">&#9660;</a>',
              '<a href="#" aria-label="Download TXT" class="txt">&#9660;</a>'),
    "alt": ('<a href="#" class="pdf"><img alt="PDF" width="9" height="9"></a>',
            '<a href="#" class="txt"><img alt="TXT" width="9" height="9"></a>'),
    "class": ('<i class="pdf fa fa-file-pdf-o" style="display:inline-block;width:9px;height:9px"></i>',
              '<i class="txt fa fa-file-text-o" style="display:inline-block;width:9px;height:9px"></i>'),
    "file": ('<img class="a" src="/img/icon-pdf.svg" width="9" height="9">',
             '<img class="b" src="/img/icon-txt.svg" width="9" height="9">'),
}
ARROWS = {
    "label": ('<a href="#" data-turn="-1" aria-label="Previous page">&lsaquo;</a>',
              '<a href="#" data-turn="1" aria-label="Next page">&rsaquo;</a>'),
    "sign": ('<a href="#" data-turn="-1">&lt;</a>', '<a href="#" data-turn="1">&gt;</a>'),
    "class": ('<a href="#" data-turn="-1"><i class="icon-chevron-left"> </i></a>',
              '<a href="#" data-turn="1"><i class="icon-chevron-right"> </i></a>'),
    "file": ('<img data-turn="-1" src="/img/arrow-left.svg" width="9" height="9">',
             '<img data-turn="1" src="/img/arrow-right.svg" width="9" height="9">'),
}


def statements(n):
    return [("DD Combined Statement", ACCOUNT, f"{12 - k % 12:02d}/01/{2026 - k // 12}")
            for k in range(n)]


def clicks(page):
    """Every press of a tab, kept as a run loads its page again."""
    return page.evaluate("JSON.parse(sessionStorage.clicks || '[]')")


def bank_html(rows=None, icons="label", arrows="label", at_end="off", extra=""):
    rows = statements(45) if rows is None else rows
    return """<!doctype html><title>Documents</title>
<x-decoy><template shadowrootmode="open"><a href="#">x</a><img></template></x-decoy>
<nav><a href="#">Pay bills</a><a href="#" aria-label="Next offer">&gt;</a></nav>
<h1>Documents</h1>%s
<table><thead><tr>%s</tr></thead><tbody></tbody></table><div class="foot">%s <b></b> %s
<a href="#" aria-label="Last page">&raquo;</a></div><footer><a href="#">Contact</a></footer>
<script>
const ROWS = %s, ICONS = %s, END = "%s"; let at = 0; window.clicks = JSON.parse(sessionStorage.clicks || "[]"); window.turns = 0;
const draw = () => {
  document.querySelector('tbody').innerHTML = ROWS.slice(at * 20, at * 20 + 20).map((r, i) =>
    `<tr data-n="${at * 20 + i}"><td><i aria-label="${r[0]} status off"></i></td>` +
    `<td><a href="#">${r[0]}<span>Document PDF</span></a></td><td>${r[1]}</td><td>${r[2]}</td>` +
    `<td>${ICONS[0]}${ICONS[1]}</td></tr>`).join('');
  const last = Math.max(0, Math.ceil(ROWS.length / 20) - 1);
  for (const a of document.querySelectorAll('[data-turn]')) {
    const stop = at === (a.dataset.turn > 0 ? last : 0);
    a.className = stop && END === 'off' ? 'disabled' : '';
    a.style.display = stop && END === 'gone' ? 'none' : '';
  }
};
draw();
document.addEventListener('click', e => {
  e.preventDefault();
  const turn = e.target.closest('[data-turn]');
  if (turn) {
    if (turn.classList.contains('disabled')) return;
    window.turns++; const to = at + +turn.dataset.turn;
    if (to >= 0 && to * 20 < ROWS.length) { document.querySelector('tbody').innerHTML = '';
      setTimeout(() => { at = to; draw(); }, 150); }
    return;
  }
  const tr = e.target.closest('tr[data-n]');
  const hit = e.target.closest('td:last-child > *');
  window.clicks.push(tr && hit ? tr.dataset.n : e.target.textContent);
  sessionStorage.clicks = JSON.stringify(window.clicks);
  if (tr && hit === hit.parentElement.firstElementChild && window.deliver)
    return window.deliver(tr.dataset.n);
  if (tr && hit === hit.parentElement.firstElementChild)
    location.href = `https://apiint.santanderbank.com/f/${tr.dataset.n}`;
});
</script>""" % (extra, "".join(f"<th>{h}</th>" for h in HEADS), *ARROWS[arrows],
                json.dumps(rows), json.dumps(PDF_ICONS[icons]), at_end)


@pytest.mark.parametrize("arrows", ARROWS)
@pytest.mark.parametrize("at_end", ["off", "gone", "on"])
def test_every_page_is_read(opened, arrows, at_end):
    page = opened(bank_html(arrows=arrows, at_end=at_end))
    if at_end == "on" :
        # An arrow that never says it leads nowhere cannot be told at the
        # first page, whose rows are a full twenty, so the run stops.
        with pytest.raises(site.ListStopped, match="did not turn"):
            site.collect_documents(page)
        return
    docs = site.collect_documents(page)
    assert len(docs) == 45 and len({d["date"] for d in docs}) == 45
    assert docs[0] == {"title": "DD Combined Statement", "date": "2026-12-01",
                       "document_id": "", "listed_account": ACCOUNT}
    assert page.evaluate("window.clicks") == []


@pytest.mark.parametrize("extra, whole", [("", False), ("<p id=count></p>", True)])
def test_a_full_last_page_with_no_next_arrow_needs_the_lists_count(opened, extra, whole):
    """Previous alone does not say that the list ends here."""
    page = opened(bank_html(statements(40), at_end="gone", extra=extra))
    page.evaluate("""() => { const b = document.querySelector('tbody'), c = document.querySelector('#count');
      const say = () => { const n = b.rows.length && +b.rows[0].dataset.n;
        if (c && b.rows.length) c.textContent = `${n + 1} - ${n + b.rows.length} of 40`; };
      new MutationObserver(say).observe(b, {childList: true}); say(); }""")
    listed = site.collect_documents(page)
    assert len(listed) == 40 and (listed.unread is None) is whole
    if not whole:
        assert listed.unread.reason == "no next page control was known"


def test_a_next_arrow_drawn_late_is_waited_for_once(opened, monkeypatch):
    """It comes on the second page only after the page was read once."""
    page, real = opened(bank_html(statements(45))), site._turn
    page.evaluate("""() => { const b = document.querySelector('tbody'), n = document.querySelector('[data-turn="1"]');
      new MutationObserver(() => { if (!b.querySelector('[data-n="20"]') || window.late) return;
        window.late = 1; n.hidden = true; }).observe(b, {childList: true}); }""")

    def turn(page, way, sure=True, again=False, heard=None):
        if again:
            page.evaluate("document.querySelector('[data-turn=\"1\"]').hidden = false")
        return real(page, way, sure, again, heard=heard)
    monkeypatch.setattr(site, "_turn", turn)
    listed = site.collect_documents(page)
    assert len(listed) == 45 and not listed.unread


def test_a_statement_before_a_full_last_page_is_still_found(opened, tmp_path):
    page = opened(bank_html(statements(40), at_end="gone"))
    page.evaluate("() => { at = 1; draw(); }")
    out = tmp_path / "s.pdf"
    assert site.download_document(page, "DD Combined Statement", "2026-11-01", out,
                                  listed_account=ACCOUNT)
    assert b"statement 1" in out.read_bytes()


@pytest.mark.parametrize("n, turns", [(7, 0), (20, 0), (21, 2)])
def test_the_size_of_a_list(opened, n, turns):
    page = opened(bank_html(statements(n)))
    assert len(site.collect_documents(page)) == n
    assert page.evaluate("window.turns") == turns


def test_a_full_page_with_an_unknown_arrow_is_not_called_whole(opened):
    page = opened(bank_html())
    page.evaluate("document.querySelectorAll('[data-turn]').forEach(a => {"
                  " a.removeAttribute('aria-label'); a.textContent = 'o'; })")
    listed = site.collect_documents(page)
    assert len(listed) == 20 and "not read whole" in str(listed.unread)
    assert listed.unread.reason == "no next page control was known"


TWICE = """() => { const b = document.querySelector('tbody');
  new MutationObserver(() => { const on = b.querySelector('[data-n="20"]'), was = document.querySelector('.twin');
    if (on && !was) document.querySelector('.foot').insertAdjacentHTML('beforeend',
      '<a href="#" class="twin" aria-label="Next page">n</a>');
    if (!on && was) was.remove(); }).observe(b, {childList: true}); }"""


def test_a_middle_page_with_two_next_arrows_is_not_the_end(opened, run, capsys):
    page = opened(bank_html() + "<script>(%s)()</script>" % TWICE)
    with pytest.raises(SystemExit):
        run(page, "--discover")
    assert "Not all of Santander's statements list was read" in capsys.readouterr().out
    assert len(json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))) == 40
    assert listing_note(run)["complete"] is False
    text = next((run.out / "Diagnostics").glob("failure-*.json")).read_text(encoding="utf-8")
    assert "several next page controls" in text


def listing_note(run):
    return json.loads(next(run.out.rglob("last-listing.json")).read_text(encoding="utf-8"))


@pytest.mark.parametrize("said, whole", [("1 - 20 of 45", False), ("1 - 20 of 20", True),
                                         ("1 - 3 of 5", True)])
def test_the_lists_own_count_is_believed_over_its_arrows(opened, said, whole):
    """A count of something else on the page says nothing of this list."""
    page = opened(bank_html(statements(20), extra="<p>%s</p>" % said))
    listed = site.collect_documents(page)
    assert len(listed) == 20 and (listed.unread is None) is whole


COUNTS = {"below it": ("", "<p>1 - 7 of 7</p>"),
          "in its pager": ("<div class=pagination><span>Showing 1 to 7 of 7</span></div>", "")}


@pytest.mark.parametrize("where", COUNTS)
@pytest.mark.parametrize("comes", [False, True])
def test_a_pager_that_counts_a_row_not_shown_is_not_whole(opened, monkeypatch, where, comes):
    """The last row may still be on its way, so the page is read twice."""
    above, below = COUNTS[where]
    page, real = opened(bank_html(statements(7), extra=above).replace(
        '<div class="foot">', below + '<div class="foot">')), site._documents
    page.evaluate("() => { const r = document.querySelector('tbody').rows[6]; window.last = r; r.remove(); }")
    reads = []

    def documents(page, settle=False):
        if reads and comes:
            page.evaluate("document.querySelector('tbody').append(window.last)")
        reads.append(1)
        return real(page, settle)
    monkeypatch.setattr(site, "_documents", documents)
    listed = site.collect_documents(page)
    assert len(listed) == (7 if comes else 6) and (listed.unread is None) is comes


def test_a_mortgage_list_that_counts_a_row_not_shown_is_not_whole(opened):
    page = opened(page_html().replace("</table>", "</table><p>1 - 4 of 4</p>"))
    listed = site.collect_documents(page)
    assert len(listed) == 3 and listed.unread.reason == "the count says there are other statements"


def test_a_next_button_of_another_form_is_not_pressed(opened):
    form = '<form onsubmit="window.sent = 1; return false"><button aria-label="Next">Next</button></form>'
    page = opened(bank_html(statements(20)))
    page.evaluate("f => { document.querySelector('.foot').outerHTML = f; }", form)
    listed = site.collect_documents(page)
    assert listed.unread and page.evaluate("[window.clicks, window.sent]") == [[], None]


@pytest.mark.parametrize("step", [
    "<button>Next step</button>", "<button>Next</button>", "<h2>Order checks</h2><a href='#'>&gt;</a>",
    "<div class='wizard'><button aria-label='Next'>&gt;</button></div>",
    "<div role='dialog'><button aria-label='Next page'>&gt;</button></div>"])
def test_a_next_of_something_else_below_the_list_is_not_pressed(opened, step):
    page = opened(bank_html(statements(20)))
    page.evaluate("f => { document.querySelector('.foot').outerHTML = f; }", step)
    assert site.collect_documents(page).unread
    assert page.evaluate("window.clicks") == []


# The bar as its first owner described it. The arrows are there only where they lead on.
BAR = {"signs": ("|<", "<", ">"), "icons": (
    "First page <i aria-hidden=true>first_page</i>", "Previous page <i aria-hidden=true>chevron_left</i>",
    "Next page <i aria-hidden=true>chevron_right</i>")}


def barred(opened, n, start=0, look="signs", says="${a + 1} - ${b} records", arrows="", **more):
    page = opened(bank_html(statements(n), **more))
    page.evaluate("""([n, at, look, says, arrows]) => {
      const foot = document.querySelector('.foot'), bar = document.createElement('div');
      bar.className = 'pagination'; foot.replaceWith(bar);
      const body = document.querySelector('tbody'), rows = ROWS.slice(); window.went = [];
      const text = new Function('a', 'b', 'return `' + says + '`');
      const show = () => {
        ROWS.splice(0, ROWS.length, ...rows.slice(at * 20, at * 20 + 20)); draw();
        body.querySelectorAll('tr').forEach((r, i) => { r.dataset.n = at * 20 + i; });
        const a = at * 20, b = Math.min(n, a + 20);
        const has = {first: at > 0, prev: at > 0, next: b < n, ...JSON.parse(arrows || '{}')};
        bar.innerHTML = `<span>${text(a, b)}</span>` + ['first', 'prev', 'next'].map((k, i) =>
          has[k] ? `<a href="#" data-go="${k}">${look[i]}</a>` : '').join(' ');
      };
      bar.addEventListener('click', e => { const go = e.target.closest('[data-go]').dataset.go;
        window.went.push(go); const to = go === 'first' ? 0 : at + (go === 'next' ? window.step || 1 : -1);
        if (to >= 0 && to * 20 < n) { at = to; show(); } });
      show(); }""", [n, start, BAR[look], says, arrows])
    return page


@pytest.mark.parametrize("look", BAR)
@pytest.mark.parametrize("n, start, went", [
    (24, 0, ["next", "prev"]), (24, 1, ["prev", "next", "prev"]), (20, 0, []), (7, 0, []),
    (40, 0, ["next", "prev"]), (45, 0, ["next", "next", "prev", "prev"])])
def test_the_records_bar_says_where_the_list_stands(opened, look, n, start, went):
    page = barred(opened, n, start, look)
    listed = site.collect_documents(page)
    assert len(listed) == n and listed.unread is None
    assert page.evaluate("window.went") == went


def test_the_bar_decides_over_a_count_elsewhere(opened):
    listed = site.collect_documents(barred(opened, 24, extra="<p>1 - 20 of 20</p>"))
    assert len(listed) == 24 and listed.unread is None


@pytest.mark.parametrize("n, start, more, read", [
    # The second page with no way back, or with the first page's button alone.
    (24, 1, {"arrows": '{"first": false, "prev": false}'}, 4),
    (24, 1, {"arrows": '{"prev": false}'}, 4),
    (40, 1, {"arrows": '{"first": false, "prev": false}'}, 20),
    # A bar that counts other rows than show.
    (7, 0, {"says": "1 - 8 records"}, 7), (20, 0, {"says": "1 - 40 records"}, 20),
    # A next arrow that leads nowhere.
    (20, 0, {"arrows": '{"next": true}'}, 20), (7, 0, {"arrows": '{"next": true}'}, 7)])
def test_a_bar_that_speaks_against_it_is_not_the_whole_list(opened, n, start, more, read):
    page = barred(opened, n, start, **more)
    listed = site.collect_documents(page)
    assert len(listed) == read and listed.unread
    assert "first" not in page.evaluate("window.went")


def test_pages_that_do_not_run_on_are_not_the_whole_list(opened):
    page = barred(opened, 84)
    page.evaluate("window.step = 2")
    listed = site.collect_documents(page)
    assert listed.unread.reason == "the count says there are other statements"


def test_a_statement_of_each_page_of_the_bar_is_saved(opened, run):
    page = barred(opened, 24)
    for n, key in ((0, "0"), (20, "20")):
        when = site.parse_date(statements(24)[n][2])
        assert site.download_document(page, "DD Combined Statement", when, run.out.parent / f"{n}.pdf",
                                      listed_account=ACCOUNT)
        assert clicks(page)[-1] == key


@pytest.mark.parametrize("way", ["its own", "an address in a new tab"])
def test_a_clock_that_moves_in_steps_does_not_make_the_press_late(opened, run, monkeypatch, way):
    """Before Python 3.13 the monotonic clock of Windows moves about every
    16 ms, so a tab could seem to open before the press that opened it. The
    steps are longer here, so that it would show on every system."""
    real = time.monotonic
    monkeypatch.setattr(site, "time", SimpleNamespace(
        **{name: getattr(time, name) for name in ("time", "sleep", "perf_counter")},
        monotonic=lambda: real() // 0.5 * 0.5))
    page = barred(opened, 24)
    if way in WAYS:
        page.evaluate("f => { window.deliver = eval(f); }", WAYS[way])
    for n in range(4):
        when = site.parse_date(statements(24)[n][2])
        assert site.download_document(page, "DD Combined Statement", when, run.out.parent / f"{n}.pdf",
                                      listed_account=ACCOUNT).ok


@pytest.mark.parametrize("foot", [
    "<img src='/img/approve-arrow-right.svg' width=9 height=9>",
    "<a href='#' class='btnConfirm'><i class='icon-chevron-right'> </i></a>",
    "<a href='#' id='submitNext' aria-label='Next page'>&gt;</a>",
    "<nav class='pagination'><a href='#' class='pay' aria-label='Next page'>&gt;</a></nav>",
    "<div><a href='#'>&gt;</a><a href='#'>Contact us</a></div>",
    "<div>Accept the new terms <a href='#'>&gt;</a></div>"])
def test_an_arrow_that_names_an_action_or_stands_with_one_is_not_pressed(opened, foot):
    page = opened(bank_html(statements(20)))
    page.evaluate("f => { document.querySelector('.foot').outerHTML = f; }", foot)
    assert site.collect_documents(page).unread
    assert page.evaluate("window.clicks") == []


def test_one_arrow_alone_that_is_an_image_turns_the_page(opened):
    page = opened(bank_html(statements(21)).replace(
        '<div class="foot">', '<div class="foot" hidden></div><img data-turn="1" '
        'src="/img/arrow-right.svg" width="9" height="9"><div hidden>'))
    listed = site.collect_documents(page)
    assert len(listed) == 21 and not listed.unread


@pytest.mark.parametrize("pager, whole", [
    ("<a href='#'>1</a> <a href='#'>2</a>", False),
    ("<a href='/list?page=1'>1</a> <a href='/list?page=2'>2</a>", False),
    ("<b aria-current=page>1</b> <a href='#'>2</a>", False),
    ("<a href='#'><i class='glyph'>*</i></a>", False),
    ("<a href='#'>1</a> <b class=active>2</b>", False),
    ("<a href='#' class=active>1</a>", True)])
def test_a_pager_by_numbers_or_not_understood_is_not_called_whole(opened, pager, whole):
    page = opened(bank_html(statements(7)))
    page.evaluate("f => { document.querySelector('.foot').outerHTML = `<div class=pagination>${f}</div>`; }",
                  pager)
    listed = site.collect_documents(page)
    assert len(listed) == 7 and (listed.unread is None) is whole


@pytest.mark.parametrize("pager, whole", [
    ("%s <a href='#'>1</a> <a href='#'>2</a> %s", False),
    ("<a href='#'>1</a> <a href='#'>2</a> %s", False),
    ("<a href='#' aria-label='Previous page'>&lt;</a> <a href='#'>1</a> <a href='#'>2</a> %s", True),
    ("%s <b aria-current=page>1</b> <a href='#' aria-label='Go to page 2'>2</a> %s", False),
    ("%s <b aria-current=page aria-label='Page 1 of 5'>1</b> <a href='#' title='Page 2 of 5'><i></i>&bull;</a> %s",
     False),
    ("%s <a href='#' aria-label='Go to page 2'>2</a> %s", False),
    ("%s Page 1 of 2 %s", False),
    ("%s Page <b>1</b> of <b>2</b> %s", False),
    ("%s <span>1 / 2</span> %s", False),
    ("%s <b aria-current=page aria-label='Page 1 of 2'>1</b> %s", False),
    ("%s Page 2 of 2 %s", True),
    ("%s <span>20 per page</span> <span>12/2026</span> %s", True),
    ("<a href='#' aria-label='Previous page'>&lt;</a> <a href='#' aria-label='Go to page 1'>1</a>"
     " <b aria-current=page>2 (current)</b> %s", True),
    ("%s %s", True),
    ("%s %s <a href='#' aria-label='Last page'>&raquo;</a>", True)])
def test_a_numbered_page_beats_an_arrow_turned_off(opened, pager, whole):
    """On a full page of a pager that does not say which page shows."""
    page = opened(bank_html(statements(20)))
    off = "<a href='#' class=disabled aria-label='%s page'>%s</a>"
    arrows = [off % ("Previous", "&lt;"), off % ("Next", "&gt;")][-pager.count("%s"):]
    page.evaluate("f => { document.querySelector('.foot').outerHTML = `<div class=pagination>${f}</div>`; }",
                  pager % tuple(arrows))
    state, _ = site._hold(page)
    assert len(site._arrows(state, "next")) == 1
    if whole:
        assert site._turn(page, "next") is False
    else:
        with pytest.raises(site.NotReadWhole):
            site._turn(page, "next")


@pytest.mark.parametrize("pick, whole", [
    ("<div role=combobox tabindex=0>SIMPLY RIGHT CHECKING - *4821</div>", False),
    ("<label>Account <input role=combobox value='Everyday'></label>", False),
    ("<button aria-haspopup=listbox>Savings</button>", False),
    ("<button aria-haspopup=listbox>Current month</button>", False),
    ("<label><input type=radio name=a checked>Checking</label>", False),
    ("<label><input type=checkbox>Savings</label>", False),
    ("<select><option>Checking *4821</option><option>Savings *1111</option></select>", False),
    ("<div role=combobox aria-label=Account>All</div>", True),
    ("<label>Account <input role=combobox value='All accounts'></label>", True),
    ("<button aria-haspopup=listbox>20</button>", True),
    ("<label><input type=radio name=a checked>All accounts</label>", True)])
def test_a_filter_of_any_kind_is_not_the_whole_list(opened, pick, whole):
    listed = site.collect_documents(opened(bank_html(statements(7), extra=pick)))
    assert len(listed) == 7 and (listed.unread is None) is whole


def test_a_list_drawn_anew_as_it_is_asked_for_is_still_the_banks(opened, monkeypatch):
    page, asked = opened(bank_html(statements(21))), []
    real = site.which_list
    monkeypatch.setattr(site, "which_list", lambda p: real(p) if asked else asked.append(1) or "")
    assert len(site.collect_documents(page)) == 21


def test_an_arrow_that_leads_to_another_site_loads_nothing_there(opened):
    page = opened(bank_html())
    page.evaluate("""() => { document.querySelector('[data-turn="1"]').addEventListener('click', e => {
      e.stopPropagation(); e.preventDefault(); location.href = '/away/1'; }); }""")
    with pytest.raises(pressing.NoAnswer) as stop:
        site.collect_documents(page)
    assert stop.value.reason == "the press opened another site" and stop.value.step == "page the table"
    assert not any("elsewhere" in url for url in page.context.asked)
    assert site.shows_statements(page)


@pytest.mark.parametrize("more", ["<button>Show more statements</button>", "<a href='#'>Load more</a>"])
def test_a_show_more_control_below_a_short_list_is_not_the_end(opened, run, more):
    page = opened(bank_html(statements(7)).replace("<footer>", more + "<footer>"))
    with pytest.raises(ListNotRead):
        run(page, "--discover")
    assert listing_note(run)["complete"] is False
    assert len(json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))) == 7


@pytest.mark.parametrize("other", [
    "<nav><a href='#'>View all</a></nav>", "<a href='/OnlineBanking/offers'>See all</a>"])
def test_a_show_more_of_something_else_says_nothing_of_the_list(opened, other):
    page = opened(bank_html(statements(7)).replace("<footer>", other + "<footer>"))
    assert not site.collect_documents(page).unread


def test_a_page_the_arrow_passed_over_is_not_called_read(opened):
    """The count goes from 1 - 20 to 41 - 60, as an arrow that turns two pages
    at once would have it."""
    page = opened(bank_html(statements(60), extra="<p id='count'></p>"))
    page.evaluate("""() => { const b = document.querySelector('tbody');
      const say = () => { const rows = b.rows; if (!rows.length) return;
        const n = +rows[0].dataset.n; document.querySelector('#count').textContent =
          `${n + 1} - ${n + rows.length} of 60`; };
      new MutationObserver(say).observe(b, {childList: true}); say();
      document.querySelector('[data-turn="1"]').dataset.turn = 2; }""")
    listed = site.collect_documents(page)
    assert len(listed) == 40
    assert listed.unread.reason == "the count says there are other statements"


def test_an_arrow_that_would_submit_is_not_pressed(opened):
    """The whole page in one form, as some sites build it."""
    page = opened(bank_html())
    page.evaluate("""() => { const f = document.createElement('form');
      f.append(...document.querySelectorAll('table, .foot')); document.body.append(f);
      document.querySelector('[data-turn="1"]').outerHTML =
        '<button data-turn="1" aria-label="Next page">n</button>'; }""")
    listed = site.collect_documents(page)
    assert listed.unread.reason == "the page control is no plain control"
    assert page.evaluate("window.turns") == 0


def test_a_pdf_button_that_would_submit_is_not_pressed(opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("""() => { const a = document.querySelector('tr[data-n="0"] .pdf');
      a.outerHTML = '<form action="/x"><button>Download PDF</button></form>'; }""")
    with pytest.raises(site.ListStopped) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert stop.value.reason == "the statement control is no plain control"
    assert page.evaluate("window.clicks") == []


def test_a_filter_not_at_all_stops(opened):
    pick = "<select><option>All</option><option %s>Current Month</option></select>"
    with pytest.raises(site.ListStopped, match="filter"):
        site.collect_documents(opened(bank_html(extra=pick % "selected")))
    assert len(site.collect_documents(opened(bank_html(statements(3), extra=pick % "")))) == 3


@pytest.mark.parametrize("icons", PDF_ICONS)
def test_the_pdf_icon_of_the_right_row_on_the_right_page(opened, tmp_path, icons):
    page = opened(bank_html(icons=icons))
    docs = site.collect_documents(page)
    for n in (0, 41, 22):
        out = tmp_path / f"{n}.pdf"
        assert site.download_document(page, docs[n]["title"], docs[n]["date"], out,
                                      listed_account=ACCOUNT)
        assert b"statement %d" % n in out.read_bytes()
    assert page.evaluate("window.clicks") == ["0", "41", "22"]


WAYS = {
    "an address in a new tab": "n => { window.open('/pdf/' + n, '_blank'); }",
    "one that gives it once": "n => { window.open('/OnlineBanking/once/' + n, '_blank'); }",
    "a tab its page cannot reach": "n => { window.open('/once/' + n, '_blank', 'noopener'); }",
    "a named tab": "n => { window.open('/pdf/' + n, 'statement'); }",
    "a tab opened first": "n => { const w = window.open('', '_blank');"
                          " setTimeout(() => { w.location = '/once/' + n; }, 700); }",
    "a form": "n => { const f = document.createElement('form'); f.method = 'post';"
        " f.target = '_blank'; f.action = '/once/post/' + n; f.innerHTML = '<input name=a value=b>';"
        " document.body.append(f); HTMLFormElement.prototype.submit.call(f); }",
}


def open_tabs(page):
    """Every tab by the browser's own list. Playwright does not show one
    whose first request was canceled, which is how one was left open."""
    session = page.context.browser.new_browser_cdp_session()
    try:
        return sorted(t["targetId"] for t in session.send("Target.getTargets")["targetInfos"]
                      if t["type"] == "page")
    finally:
        session.detach()


def test_a_tab_of_the_persons_is_never_closed(opened):
    """One open before the press, and one the person opens meanwhile."""
    page = opened(bank_html(statements(2)))
    old = page.context.new_page()
    with site._Watched(page, "save the statement"):
        theirs = page.context.new_page()
        theirs.goto("https://rolb.santanderbank.com/OnlineBanking/#theirs")
    assert not old.is_closed() and not theirs.is_closed()
    assert len(open_tabs(page)) >= 3


def test_a_page_is_loaded_in_front(opened, monkeypatch):
    page, shown = opened(bank_html(statements(2))), []
    monkeypatch.setattr(page, "bring_to_front", lambda: shown.append(page.url))
    site.open_list(page, "bank")
    assert shown == []          # it shows already, so nothing moves
    site.open_list(page, "bank", again=True)
    assert len(shown) == 1


@pytest.mark.parametrize("way", WAYS)
def test_a_pdf_that_opens_in_a_new_tab_is_taken_and_the_tab_closed(opened, tmp_path, way, monkeypatch):
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 9000)
    page = opened(bank_html(statements(3)))
    page.evaluate("f => { window.deliver = eval(f); }", WAYS[way])
    docs = site.collect_documents(page)
    before = open_tabs(page)
    for n in (0, 2, 1):
        out = tmp_path / f"{n}.pdf"
        assert site.download_document(page, docs[n]["title"], docs[n]["date"], out,
                                      listed_account=ACCOUNT)
        assert b"statement %d" % n in out.read_bytes()
        assert page.context.pages == [page] and open_tabs(page) == before
    assert page.evaluate("window.clicks") == ["0", "2", "1"]


def test_a_tab_that_gives_no_pdf_is_asked_once_and_says_what_came(opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = n => { window.open('/once/post/' + n); }; }")
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert "answered 403" in stop.value.lines[0] and stop.value.facts["status"] == 403
    assert len(page.context.given) == 1


ELSEWHERE = {
    "a form sent": "const f = document.createElement('form'); f.method = 'post';"
                   " f.action = '/once/post/0'; f.innerHTML = '<input name=word value=made-up>';"
                   " document.body.append(f); f.submit();",
    "a link followed": "location.href = '/pdf/0';",
    "a tab opened": "window.open('/pdf/0');",
}


@pytest.mark.parametrize("what", ELSEWHERE)
def test_another_tab_is_never_read_replayed_or_closed(opened, tmp_path, what):
    """A sign-in sent in another tab of the same browser while a statement is
    waited for, a PDF opened there, and a tab that one opens."""
    other = "<h1>Other</h1><script>addEventListener('storage', () => { %s });</script>" % ELSEWHERE[what]
    page = opened(bank_html(statements(2)), at={"/other": other})
    theirs = page.context.new_page()
    theirs.goto("https://rolb.santanderbank.com/other")
    page.evaluate("() => { window.deliver = () => localStorage.setItem('go', Math.random()); }")
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    facts = stop.value.facts
    assert (facts["method"], facts["new_tabs"], facts["unknown_tabs"]) == ("", 0, 0)
    assert not (tmp_path / "s.pdf").exists() and not theirs.is_closed()
    # It went where it was going, once, and a tab it opened is still there.
    assert sum("/post/0" in u or "/pdf/0" in u for u in page.context.asked) == 1
    assert len(page.context.pages) == (3 if what == "a tab opened" else 2)


SENT = ("const f = document.createElement('form'); f.method = 'post'; f.target = '_blank';"
        " f.action = '%s'; f.innerHTML = '<input name=word value=made-up>';"
        " document.body.append(f); f.submit();")


def press_the_first(page, out):
    """The stop a press of the first statement ends in."""
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", out,
                               listed_account=ACCOUNT)
    assert not out.exists()
    return stop.value


def test_a_sign_in_sent_beside_a_blank_tab_of_the_presss_own_is_not_read(opened, tmp_path, monkeypatch):
    """Another tab opens a window that sends a form while the statement's own
    new tab is still blank."""
    monkeypatch.setattr(site, "_ask", lambda *a: pytest.fail("the form was sent again"))
    other = "<script>addEventListener('storage', () => { %s });</script>" % (SENT % "/once/post/0")
    page = opened(bank_html(statements(2)), at={"/other": other})
    theirs = page.context.new_page()
    theirs.goto("https://rolb.santanderbank.com/other")
    page.evaluate("() => { window.deliver = () => { window.open('about:blank');"
                  " localStorage.setItem('go', Math.random()); }; }")
    facts = press_the_first(page, tmp_path / "s.pdf").facts
    assert (facts["method"], facts["new_tabs"]) == ("", 1)
    sent = [s for s in page.context.sent if "/post/0" in s[1]]
    assert sent == [("POST", "https://rolb.santanderbank.com/once/post/0", "word=made-up")]


def test_two_tabs_of_the_press_are_not_told_apart_so_neither_is_taken(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "_ask", lambda *a: pytest.fail("a request was made again"))
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { window.open('about:blank'); %s }; }"
                  % (SENT % "/once/post/0"))
    before = open_tabs(page)
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert stop.reason == "a new tab could not be matched to the press"
    assert stop.facts["unknown_tabs"] == 1 and stop.facts["method"] == ""
    assert open_tabs(page) == before


class Looked(dict):
    """A request that notes when what it sends is looked at."""
    looks = []

    def get(self, key, default=None):
        if key.startswith("postData"):
            self.looks.append(key)
        return super().get(key, default)


@pytest.fixture
def looks(browser, monkeypatch):
    Looked.looks = []
    on = Shared.on
    monkeypatch.setattr(Shared, "on", lambda self, name, handler: on(
        self, name, lambda event: handler(dict(event, request=Looked(event["request"]))
                                          if "request" in event else event)))
    return Looked.looks


def test_a_form_of_the_one_proven_tab_is_looked_at(looks, opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (SENT % "/once/post/0"))
    assert site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                                  listed_account=ACCOUNT)
    assert looks


@pytest.mark.parametrize("address, sent", [("/OnlineBanking/again", 1), ("/login/verify", 0)])
def test_a_form_sent_in_the_statements_tab_before_the_press_is_not_looked_at(
        looks, opened, tmp_path, address, sent):
    """A sign-in there, while the press waits for a cover to go."""
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { %s setTimeout(() => { %s }, 600); setTimeout(() => d.remove(), 1500); }" % (
        COVER, (SENT % address).replace("_blank", "_self")))
    try:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    except (SystemExit, site.ListStopped, Error):
        pass                # the page can leave at any step of it, a read of it too
    assert looks == [] and len([s for s in page.context.sent if s[0] == "POST"]) == sent


@pytest.mark.parametrize("sent", [
    (SENT % "/once/post/0").replace("_blank", "_self"),
    "window.open('about:blank'); " + SENT % "/once/post/0"])
def test_a_form_of_no_one_proven_tab_is_not_looked_at(looks, opened, tmp_path, monkeypatch, sent):
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 1500)
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % sent)
    try:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    except pressing.Stop:
        pass                # a viewer that shows the PDF in the tab's place covers it
    assert looks == [] and [s for s in page.context.sent if s[0] == "POST"]


def test_a_second_blank_tab_beside_the_statements_leaves_it_unsaved(opened, tmp_path, monkeypatch):
    """A blank tab asks for nothing, so only the list of tabs tells of it."""
    monkeypatch.setattr(site, "_ask", lambda *a: pytest.fail("the request was made again"))
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = n => { window.open('/pdf/' + n);"
                  " setTimeout(() => window.open('about:blank'), 100); }; }")
    before = open_tabs(page)
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert stop.reason == "a new tab could not be matched to the press"
    assert stop.facts["new_tabs"] == 2 and open_tabs(page) == before


def test_nothing_is_pressed_when_the_tabs_cannot_be_listed(opened, tmp_path, monkeypatch):
    def unread(self):
        raise RuntimeError("no list")
    monkeypatch.setattr(site._Watched, "_tabs", unread)
    page = opened(bank_html(statements(2)))
    with pytest.raises(pressing.NotPressed):
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert clicks(page) == []


@pytest.mark.parametrize("address", [
    "/OnlineBanking/transfers/confirm", "/OnlineBanking/billPay/submit", "/login/verify",
    "/OnlineBanking/profile/updateAddress", "https://apiint.santanderbank.com/v/0"])
def test_a_form_to_an_action_or_another_host_is_not_sent(opened, tmp_path, address):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (SENT % address))
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert stop.reason.startswith("the press would send a form to an")
    assert stop.facts["method"] == "post" and stop.facts["path"].count("/") == address.replace(
        "https://", "").count("/")
    assert not [s for s in page.context.sent if s[0] == "POST"]


@pytest.mark.parametrize("address, field", [
    ("/OnlineBanking/?action=confirmTransfer", "x"), ("/OnlineBanking/?submit=", "x"),
    ("/OnlineBanking/", "transferAmount"), ("/OnlineBanking/", "password")])
@pytest.mark.parametrize("kind", ["application/x-www-form-urlencoded", "multipart/form-data", "text/plain"])
def test_a_form_whose_query_or_fields_name_an_action_is_not_sent(opened, tmp_path, address, field, kind):
    page = opened(bank_html(statements(2)))
    page.evaluate("k => { window.deliver = () => { %s }; }" % (SENT % address).replace(
        "name=word", "name=" + field).replace("f.submit();", "f.enctype = k; f.submit();"), kind)
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert stop.reason == "the press would send a form to an action"
    assert not [s for s in page.context.sent if s[0] == "POST"]


PDF_FORM = {name: "made-up" for name in (
    "authenticationType", "token", "dse_applicationName", "dse_operationName", "dse_pageId",
    "dse_processorState", "dse_processorId", "dse_nextEventName", "dse_threadId", "dse_errorPage",
    "datosDocumento.existeDocumento", "datosDocumento.mostrarDoc", "datosInternos.mostrarTextoPlano")}
STEPS = ["the operation of the form is about money", "the next step of the form is about money"]
SETS = [said.replace("money", "settings") for said in STEPS]


def without(*names):
    return {name: value for name, value in PDF_FORM.items() if name not in names}


@pytest.mark.parametrize("fields, refused", [
    (PDF_FORM, ""),
    (dict(PDF_FORM, dse_operationName="showDocument", dse_nextEventName="submit"), ""),
    (dict(PDF_FORM, token="transferFunds"), ""),        # no other value is looked at
    (dict(PDF_FORM, confirmOrder="x"), "the press would send a form to an action"),
    (dict(PDF_FORM, AuthenticationType="x"), "the press would send a form to an action"),
    (dict(PDF_FORM, dse_applicationName2="x"), "the press would send a form to an action"),
    (without("dse_operationName", "dse_nextEventName"), "the press would send a form to an action"),
    (dict(PDF_FORM, dse_operationName="internalTransferOp"), STEPS[0]),
    (dict(PDF_FORM, dse_nextEventName="doBillPay"), STEPS[1]),
    (dict(PDF_FORM, dse_operationName="viewStatementDetailPdf", dse_nextEventName="confirm"), ""),
    (dict(PDF_FORM, dse_operationName="updateDeliveryPreferences", dse_nextEventName="confirm"), SETS[0]),
    (dict(PDF_FORM, dse_nextEventName="saveSettings"), SETS[1])])
@pytest.mark.parametrize("kind", ["application/x-www-form-urlencoded", "multipart/form-data", "text/plain"])
def test_the_form_of_the_pdf_icon_goes_through_and_no_other_like_it(
        opened, tmp_path, caplog, fields, refused, kind):
    page = opened(bank_html(statements(2)))
    page.evaluate("""([fields, kind]) => { window.deliver = () => {
      const f = document.createElement('form'); f.method = 'post'; f.target = '_blank'; f.enctype = kind;
      f.action = '/once/post/0';
      for (const [name, value] of Object.entries(fields)) { const i = document.createElement('input');
        i.name = name; i.value = value; f.append(i); }
      document.body.append(f); f.submit(); }; }""", [fields, kind])
    if not refused:
        assert site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                                      listed_account=ACCOUNT).ok
        assert (tmp_path / "s.pdf").read_bytes() == pdf_of("0")
        sent = [s for s in page.context.sent if s[0] == "POST"]
        assert len(sent) == 1 and all(name in sent[0][2] for name in fields)
        return
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert stop.reason == refused
    assert not [s for s in page.context.sent if s[0] == "POST"]
    told = caplog.text + json.dumps(stop.facts) + " ".join(stop.lines)
    assert not re.search("Transfer|BillPay|Delivery|Settings|made-up", told)


def test_a_form_too_large_to_read_is_not_sent(opened, tmp_path, monkeypatch):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (SENT % "/once/post/0"))
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", 4)
    assert press_the_first(page, tmp_path / "s.pdf").reason == "what the press would send could not be read"
    assert not [s for s in page.context.sent if s[0] == "POST"]


@pytest.mark.parametrize("limit, read", [(7, True), (6, False)])
def test_the_parts_of_a_form_are_held_to_the_limit_together(monkeypatch, limit, read):
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", limit)
    watched = site._Watched(None, "save the statement", take=True)
    watched.mine, watched.children = "the list", {"its tab"}
    monkeypatch.setattr(watched, "_tabs", lambda: [
        {"targetId": "its tab", "openerId": "the list", "url": "about:blank"}])
    parts = [{"bytes": base64.b64encode(part).decode()} for part in (b"a=1", b"&b=2")]
    _, kept = watched._may_load({"frameId": "its tab", "requestId": "1", "request": {
        "url": site.BASE + "/pdf", "method": "POST", "headers": {}, "hasPostData": True,
        "postDataEntries": parts}}, 0)
    assert bool(kept) is read
    assert [r["reason"] for r in watched.refused] == [] if read else [
        "what the press would send could not be read"]


def test_a_tab_the_page_opens_before_the_press_is_not_the_statements(opened, tmp_path, monkeypatch):
    """While the press waits for a cover to go."""
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 1500)
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => {}; %s"
                  " setTimeout(() => window.open('/pdf/9'), 600); setTimeout(() => d.remove(), 1800); }"
                  % COVER)
    facts = press_the_first(page, tmp_path / "s.pdf").facts
    assert clicks(page) == ["0"] and facts["method"] == ""


def failing(page, monkeypatch, method, times=99):
    """The browser's answer to one of the app's commands is an error."""
    shared, left = page.context.browser.new_browser_cdp_session(), [times]
    real = shared.send

    def send(name, params=None):
        if name == method and left[0] and shared.app:
            left[0] -= 1
            raise RuntimeError("no answer")
        return real(name, params)
    monkeypatch.setattr(shared, "send", send)


def test_a_request_whose_cancel_failed_is_not_made_again(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "_ask", lambda *a: pytest.fail("the form was sent again"))
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (SENT % "/once/post/0"))
    failing(page, monkeypatch, "Fetch.failRequest")
    assert press_the_first(page, tmp_path / "s.pdf").reason == "a new tab could not be canceled"


def test_a_load_that_could_not_go_on_is_let_go_once_more(opened, monkeypatch):
    page = opened(bank_html(statements(2)), at={"/other": "<h1>Other</h1>"})
    failing(page, monkeypatch, "Fetch.continueRequest", times=1)
    with site._Watched(page, "save the statement"):
        theirs = page.context.new_page()
        theirs.goto("https://rolb.santanderbank.com/other", timeout=4000)
    assert theirs.locator("h1").inner_text() == "Other"


@pytest.mark.parametrize("pressed", [False, True])
def test_a_load_that_cannot_go_on_ends_the_watch_at_once(opened, tmp_path, monkeypatch, pressed):
    """Before the press, which is then kept from the page, and after it."""
    page = opened(bank_html(statements(2)), at={"/other":
        "<script>addEventListener('storage', () => { location.href = '/pdf/9'; });</script>"})
    theirs = page.context.new_page()
    theirs.goto("https://rolb.santanderbank.com/other")
    page.bring_to_front()
    go = "localStorage.setItem('go', 1);"
    page.evaluate("() => { window.deliver = () => { %s }; %s }" % (
        go if pressed else "", "" if pressed else COVER + " setTimeout(() => { %s }, 500);"
        " setTimeout(() => d.remove(), 2500);" % go))
    failing(page, monkeypatch, "Fetch.continueRequest")
    shared, ended = page.context.browser.new_browser_cdp_session(), []
    monkeypatch.setattr(shared, "detach", lambda: ended.append(len(clicks(page))) or setattr(shared, "app", None))
    assert press_the_first(page, tmp_path / "s.pdf").reason == "a load could not be let go on"
    assert ended == [int(pressed)] and len(clicks(page)) == int(pressed)


def test_a_watch_that_cannot_be_ended_stops_the_run(opened, tmp_path, monkeypatch):
    page = opened(bank_html(statements(2)))
    page.evaluate("f => { window.deliver = eval(f); }", WAYS["an address in a new tab"])

    def stuck():
        raise RuntimeError("no answer")
    monkeypatch.setattr(page.context.browser.new_browser_cdp_session(), "detach", stuck)
    assert press_the_first(page, tmp_path / "s.pdf").reason == "the browser could not be let go"


def test_no_tab_waits_while_the_pdf_is_asked_for_and_written(opened, tmp_path, monkeypatch):
    page, held = opened(bank_html(statements(2))), []
    page.evaluate("f => { window.deliver = eval(f); }", WAYS["an address in a new tab"])
    shared, ask, write = (page.context.browser.new_browser_cdp_session(), site._ask,
                          site.delivery.place)
    monkeypatch.setattr(site, "_ask", lambda *a: held.append(shared.app) or ask(*a))
    monkeypatch.setattr(site.delivery, "place",
                        lambda *a: held.append(shared.app) or write(*a))
    assert site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                                  listed_account=ACCOUNT)
    assert held == [None, None]


@pytest.fixture
def real(browser, monkeypatch):
    """The bank list from a server on this machine, with the browser's own
    session and nothing of it replaced."""
    asked, both = [], threading.Barrier(2)

    class Pages(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path.startswith("/on/"):
                time.sleep(1.2)
                self.send_response(302)
                self.send_header("Location", self.path[3:])
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            pdf = "/pdf/" in self.path or "/file/" in self.path
            body = (pdf_of(self.path.rsplit("/", 1)[-1]) if pdf else b"{}" if "/data" in self.path
                    else page_html().encode() if "/mortgage" in self.path
                    else bank_html(statements(2)).encode())
            if "turn=" in self.path:
                both.wait(20)
                time.sleep(0.2 * int(self.path[6]))
            if "once=" in self.path:
                asked.append(self.path)
                time.sleep(2.5 if len(asked) == 1 else 7)
            time.sleep(float((re.search(r"wait=([\d.]+)", self.path) or [0, 0])[1]))
            self.send_response(200)
            if "/data" in self.path:
                self.send_header("Content-Type", "application/json")
            if "/file/" in self.path:
                self.send_header("Content-Disposition", 'attachment; filename="s.pdf"')
            if "/data" not in self.path:
                self.send_header("Content-Type", "application/pdf" if pdf else "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_port
    monkeypatch.setattr(site, "BASE", base)
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").startswith(base + "/"))
    context = browser.new_context(accept_downloads=True)
    page, theirs = context.new_page(), context.new_page()
    page.goto(base + "/list")
    page.evaluate("() => { window.deliver = n => { window.open('/pdf/' + n); }; }")

    def loads_as_usual():
        """Another tab, old or new, is answered with nothing of the app's running."""
        theirs.goto(base + "/other", timeout=4000)
        tab = context.new_page()
        tab.goto(base + "/another", timeout=4000)
        tab.close()
        return True
    page.loads_as_usual = loads_as_usual
    yield page
    context.close()
    server.shutdown()


def test_the_browsers_own_session_is_let_go_after_a_press(real, tmp_path):
    out = tmp_path / "s.pdf"
    assert site.download_document(real, "DD Combined Statement", "2026-12-01", out,
                                  listed_account=ACCOUNT)
    assert b"statement 0" in out.read_bytes() and real.loads_as_usual()
    assert len(real.context.pages) == 2


@pytest.mark.parametrize("after", [False, True])
def test_the_browsers_own_session_is_let_go_when_a_press_fails(real, tmp_path, monkeypatch, after):
    press = pressing.click_when_clear

    def breaks(*args, **kwargs):
        if after:
            press(*args, **kwargs)
        raise RuntimeError("something else")
    monkeypatch.setattr(pressing, "click_when_clear", breaks)
    with pytest.raises(RuntimeError, match="something else"):
        site.download_document(real, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert real.loads_as_usual() and len(real.context.pages) == 2


COVER = ("const d = document.createElement('div'); d.setAttribute('role', 'status');"
         " d.textContent = 'In progress...'; d.className = 'cover';"
         " d.style = 'position:fixed;inset:0;background:#fffa'; document.body.append(d);")
FILES = {
    "a link": "const a = document.createElement('a'); a.href = '%s'; a.download = 's.pdf';"
              " HTMLAnchorElement.prototype.click.call(a);",
    "a frame": "const f = document.createElement('iframe'); f.src = '%s'; document.body.append(f);",
    "a script": "fetch('%s').then(r => r.blob()).then(b => { const a = document.createElement('a');"
                " a.href = URL.createObjectURL(b); a.download = 's.pdf';"
                " HTMLAnchorElement.prototype.click.call(a); });",
}


LISTS = {"mortgage": (lambda: page_html(rows=[("E-Statement", "900000002", "Oct 31, 2026")]), "2026-10-31"),
         "bank": (lambda: bank_html(statements(1)), "2026-12-01")}


def comes_meanwhile(monkeypatch, then):
    """`then` runs while a statement's PDF is on its way, whichever list."""
    for where, name in ((site, "_ask"), (intake, "save_download_as")):
        def late(*a, real=getattr(where, name), **kw):
            then()
            return real(*a, **kw)
        monkeypatch.setattr(where, name, late)


@pytest.mark.parametrize("which", LISTS)
def test_a_statement_is_not_saved_over_a_file_that_came_meanwhile(opened, run, monkeypatch, capsys, which):
    html, date = LISTS[which]
    page, theirs = opened(html()), b"a file a sync client put here"
    if which == "bank":
        page.evaluate("f => { window.deliver = eval(f); }", WAYS["an address in a new tab"])
    with monkeypatch.context() as meanwhile:
        def put():
            folder = run.out / "Statements"
            folder.mkdir(parents=True, exist_ok=True)
            names.append(docs.build_pdf_filename(date, taken[0].summary, "", record=taken[0]))
            (folder / names[0]).write_bytes(theirs)
        names, taken, one = [], [], docs.App.download_one
        meanwhile.setattr(docs.App, "download_one",
                          lambda self, page, doc, name: taken.append(doc) or one(self, page, doc, name))
        comes_meanwhile(meanwhile, put)
        run(page, "--all")
    assert "The next run tries it again" in capsys.readouterr().out
    assert [(p.name, p.read_bytes()) for p in (run.out / "Statements").iterdir()] == [(names[0], theirs)]
    assert not list((run.out / "Manual Review").iterdir())
    assert taken[0].state == docs.State.FAILED.value and not taken[0].downloaded_ok
    told = next(run.out.rglob("failure-*.json")).read_text(encoding="utf-8")
    assert "the document could not be saved" in told and delivery.NOT_PLACED in told
    # The next run asks again and takes a free name.
    page = opened(html())
    if which == "bank":
        page.evaluate("f => { window.deliver = eval(f); }", WAYS["an address in a new tab"])
    assert run(page, "--all") == 0
    saved = {p.name: p.read_bytes() for p in (run.out / "Statements").iterdir()}
    assert len(saved) == 2 and saved.pop(names[0]) == theirs
    assert all(data.startswith(b"%PDF") for data in saved.values())


@pytest.mark.parametrize("which", LISTS)
@pytest.mark.parametrize("outcome", [delivery.SAVED, delivery.NOT_PLACED])
def test_a_run_saves_through_delivery_as_it_is_signed(opened, run, monkeypatch, which, outcome):
    strict = testkit.StrictDelivery(outcome).install(monkeypatch)
    page = opened(LISTS[which][0]())
    if which == "bank":
        page.evaluate("f => { window.deliver = eval(f); }", WAYS["an address in a new tab"])
    run(page, "--all")
    assert [call.name for call in strict.calls] == ["place"]
    assert strict.calls[0].arguments["data"].startswith(b"%PDF")
    assert len(list(run.out.rglob("*.pdf"))) == (outcome == delivery.SAVED)


def test_the_start_of_a_pdf_is_not_saved_as_the_mortgage_statement(opened, run, monkeypatch):
    read = intake.read_file
    monkeypatch.setattr(intake, "read_file", lambda *a, **kw: read(*a, **kw)[:40])
    run(opened(LISTS["mortgage"][0]()), "--all")
    assert not list(run.out.rglob("*.pdf"))


def press_a_mortgage(real, out, first, then):
    """Press one while `first` has been asked for, and `then` is what it does."""
    real.goto(site.BASE + "/mortgage")
    real.evaluate("() => { window.deliver = () => { %s }; %s }" % (then, first))
    return site.download_document(real, "E-Statement", "2026-10-31", out, document_id="900000002")


@pytest.mark.parametrize("how", [*FILES, "the tab itself"])
def test_a_mortgage_download_asked_for_by_the_press_is_saved(real, tmp_path, how):
    """Slow, and for an address with other data of the page's on its way."""
    out = tmp_path / "s.pdf"
    assert press_a_mortgage(real, out, "" if how == "a script" else "fetch('/data?wait=1.2');",
                            FILES.get(how, "location.href = '%s';") % "/wait=1.5/file/900000002")
    assert b"statement 900000002" in out.read_bytes()


def press_as_the_page_works(real, out, monkeypatch, how, work):
    """Press a mortgage statement while `work` goes on, which the page begins
    once the press is watched."""
    enter = site._Watched.__enter__

    def begins(self):
        entered = enter(self)
        real.evaluate("() => { %s }" % work)
        real.wait_for_timeout(300)
        return entered
    monkeypatch.setattr(site._Watched, "__enter__", begins)
    return press_a_mortgage(real, out, "", FILES[how] % "/file/900000002")


WORK = {"an answer just before": "fetch('/data');",
        "a cover that goes as it comes": COVER + " fetch('/data?wait=1').then(r => r.text()).then(() => d.remove());",
        "a cover that goes before more": COVER + " setTimeout(() => { d.remove(); fetch('/data'); }, 900);"}


@pytest.mark.parametrize("work", WORK)
def test_a_press_waits_until_the_page_has_its_answers(real, tmp_path, monkeypatch, work):
    """A file a script makes cannot be told from an answer that came right
    before the press, so the press waits a little after one (#354)."""
    out = tmp_path / "s.pdf"
    assert press_as_the_page_works(real, out, monkeypatch, "a script", WORK[work]).ok
    assert b"statement 900000002" in out.read_bytes() and clicks(real) == ["900000002"]


class Asked:
    """A request as _Answers reads one, whose answer lets another in."""
    resource_type, url, redirected_from = "fetch", site.BASE + "/data", None

    def __init__(self, then=lambda: None):
        self.then = then

    def response(self):
        self.then()
        return type("Said", (), {"status": 200, "headers": {"content-type": "text/css"}})


def test_an_answer_that_comes_as_another_is_read_is_no_fault():
    answers = site._Answers(None)
    first = Asked(lambda: answers._come(Asked()))
    answers._ask(first)
    answers._come(first)
    assert answers.may_be_earlier(site._now() + 0.5) is False


def test_a_press_waits_after_an_answer_that_came_before_it_listened(real, tmp_path):
    out = tmp_path / "s.pdf"
    real.goto(site.BASE + "/mortgage")
    real.evaluate("() => fetch('/data').then(r => r.text()).then(() => { window.came = performance.now(); })")
    real.evaluate("() => { window.deliver = () => { window.pressed = performance.now(); %s }; }"
                  % FILES["a script"] % "/file/900000002")
    assert site.download_document(real, "E-Statement", "2026-10-31", out, document_id="900000002")
    assert real.evaluate("window.pressed - window.came") > 1000 and out.exists()


@pytest.mark.parametrize("timings", ["full", "unread"])
def test_a_page_whose_timings_cannot_say_waits_as_long_after_it_began_to_listen(monkeypatch, timings):
    now = [100.0]
    monkeypatch.setattr(site, "_now", lambda: now[0])

    def evaluate(*a):
        if timings == "unread":
            raise RuntimeError
    page = type("Page", (), {"on": lambda *a: None, "remove_listener": lambda *a: None,
                             "evaluate": evaluate})()
    with site._Answers(page) as answers:
        assert answers.still() is False
        now[0] += 1.31
        assert answers.still() is True


@pytest.mark.parametrize("cover", ["", COVER])
def test_the_control_is_checked_again_after_the_wait(real, tmp_path, monkeypatch, cover):
    """The answer it waits for may draw the list anew."""
    work = cover + ("fetch('/data').then(r => r.text()).then(() => setTimeout(() => {"
                    " const a = document.querySelector('[data-id=\"900000002\"]');"
                    " a.dataset.id = a.textContent = '900000009'; %s }, 400));" % ("d.remove();" if cover else ""))
    with pytest.raises(site.ListStopped):
        press_as_the_page_works(real, tmp_path / "s.pdf", monkeypatch, "a script", work)
    assert clicks(real) == [] and not (tmp_path / "s.pdf").exists()


@pytest.mark.parametrize("how", ["a link", "a script"])
def test_a_page_that_is_never_still_is_pressed_and_judged_as_ever(real, tmp_path, monkeypatch, how):
    monkeypatch.setattr(site, "STILL_WAIT_MS", 1500)
    out, polls = tmp_path / "s.pdf", "setInterval(() => fetch('/data'), 250);"
    if how == "a link":     # told by its own load
        assert press_as_the_page_works(real, out, monkeypatch, how, polls).ok
        return
    with pytest.raises(pressing.NoAnswer) as stop:
        press_as_the_page_works(real, out, monkeypatch, how, polls)
    assert stop.value.reason == "a download could not be matched to the press" and not out.exists()


@pytest.mark.parametrize("how", FILES)
def test_a_download_asked_for_before_the_press_is_not_saved_as_it(real, tmp_path, how):
    """One still on its way as the statement is pressed, which brings none."""
    out = tmp_path / "s.pdf"
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, FILES[how] % "/wait=2.5/file/900000001", "")
    assert stop.value.reason == "a download could not be matched to the press"
    assert stop.value.facts["downloads"] == 1 and not out.exists()


def test_a_scripts_file_beside_data_asked_for_before_the_press_is_not_saved(real, tmp_path):
    out = tmp_path / "s.pdf"
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, "fetch('/data?wait=1.2');",
                         FILES["a script"] % "/wait=1.5/file/900000002")
    assert stop.value.reason == "a download could not be matched to the press" and not out.exists()


@pytest.mark.parametrize("how", FILES)
@pytest.mark.parametrize("theirs, own", [(1, 2), (2, 1)])
def test_two_downloads_since_the_press_stop_whichever_came_first(real, tmp_path, how, theirs, own):
    """Each is answered once both are asked for, one a moment after the other."""
    out = tmp_path / "s.pdf"
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, FILES[how] % ("/turn=%d/file/900000001" % theirs),
                         FILES[how] % ("/turn=%d/file/900000002" % own))
    assert not out.exists() and stop.value.facts["downloads"] == 2


PERSON = {
    "a press of another row": lambda p: p.get_by_text("900000001", exact=True).click(),
    "a key on another row": lambda p: p.get_by_text("900000001", exact=True).press("Enter"),
    "a second press of the row": lambda p: p.get_by_text("900000002", exact=True).click(),
    "a press in a frame": lambda p: p.frame_locator("#near").locator("h1").click(),
    "a press in another site's frame": lambda p: p.frame_locator("#far").locator("h1").click(),
}


@pytest.mark.parametrize("how", [*PERSON, "nothing"])
def test_a_press_of_the_persons_while_a_statement_is_taken_stops_it(real, tmp_path, monkeypatch, how):
    """The statement brings none, and the other row or the frame does."""
    out, press = tmp_path / "s.pdf", pressing.click_when_clear
    real.goto(site.BASE + "/mortgage")
    # A frame in a sandbox is to the page one of another site.
    real.evaluate("""() => { for (const id of ['near', 'far']) {
      const f = document.createElement('iframe'); f.id = id; f.src = '/list';
      if (id === 'far') f.sandbox = 'allow-scripts'; document.body.append(f); } }""")
    for name in ("#near", "#far"):
        real.frame_locator(name).locator("h1").wait_for()
    brings = "n => n === '%s' && (location.href = '/file/' + n)" % (
        "900000002" if "frame" in how or how == "nothing" else "900000001")
    real.evaluate("() => { window.deliver = %s; }" % brings)

    def then(page, *args, **kwargs):
        said = press(page, *args, **kwargs)
        PERSON.get(how, lambda p: None)(real)
        return said
    monkeypatch.setattr(pressing, "click_when_clear", then)

    def take():
        return site.download_document(real, "E-Statement", "2026-10-31", out, document_id="900000002")
    if how == "nothing":
        assert take() and b"statement 900000002" in out.read_bytes()
        return
    with pytest.raises(pressing.NoAnswer) as stop:
        take()
    assert stop.value.reason == "the page was pressed while a statement was saved"
    assert "Leave the window alone while a statement is taken" in " ".join(stop.value.lines)
    assert not out.exists()


def test_a_press_while_the_pdf_is_asked_for_again_stops_it_too(real, tmp_path, monkeypatch):
    out, ask = tmp_path / "s.pdf", site._ask

    def pressed_meanwhile(page, held):
        said = ask(page, held)
        page.locator("h1").click()
        return said
    monkeypatch.setattr(site, "_ask", pressed_meanwhile)
    assert press_the_first(real, out).reason == "the page was pressed while a statement was saved"


def test_data_asked_for_before_the_press_and_sent_on_since_is_an_earlier_one(real, tmp_path):
    """The answer that sends it on calls itself a page."""
    out = tmp_path / "s.pdf"
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, FILES["a script"] % "/on/wait=1.5/file/900000001", "")
    assert stop.value.reason == "a download could not be matched to the press" and not out.exists()


def test_a_download_that_comes_in_the_cleanup_is_judged_too(real, tmp_path, monkeypatch):
    out = tmp_path / "s.pdf"
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 300)
    monkeypatch.setattr(site, "SECOND_WAIT_MS", 1)
    leaves = site._Watched.__exit__

    def slow(self, *error):
        self.page.wait_for_timeout(3000)
        return leaves(self, *error)
    monkeypatch.setattr(site._Watched, "__exit__", slow)
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, FILES["a frame"] % "/wait=2/file/900000001", "")
    assert stop.value.reason == "a download could not be matched to the press"
    assert stop.value.facts["downloads"] == 1 and not out.exists()


def test_a_tab_that_closed_at_once_is_counted(real, tmp_path):
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, tmp_path / "s.pdf", "", "window.open('about:blank').close();"
                         " setTimeout(() => { window.open('/wait=1/list'); }, 100);")
    assert stop.value.facts["new_tabs"] == 2


def test_an_earlier_download_of_the_same_address_is_not_vouched_for(real, tmp_path):
    """Asked for before the watch, and the press asks for the same address,
    which never answers, as one address can give every statement."""
    out, same = tmp_path / "s.pdf", "/once=2.5/file/900000001"
    with pytest.raises(pressing.NoAnswer) as stop:
        press_a_mortgage(real, out, FILES["a frame"] % same, FILES["a frame"] % same)
    assert stop.value.reason == "a download could not be matched to the press" and not out.exists()


def test_a_redirect_whose_start_was_not_seen_is_an_earlier_one(real):
    with site._Watched(real, "save the statement") as watched:
        watched._note({"requestId": "5.1", "redirectedRequestId": "5.0"}, 9.0)
        watched._note({"requestId": "6.0"}, 9.0)
        watched._note({"requestId": "6.1", "redirectedRequestId": "6.0"}, 10.0)
    assert watched.sent == {"5.1": float("-inf"), "6.0": 9.0, "6.1": 9.0}


def test_a_blank_tab_opened_before_the_press_gives_no_statement(opened, tmp_path, monkeypatch):
    """It gets its address only once the statement is pressed."""
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 1500)
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { window.w.location = '/pdf/9'; }; %s"
                  " setTimeout(() => { window.w = window.open('about:blank'); }, 500);"
                  " setTimeout(() => d.remove(), 1500); }" % COVER)
    before = len(open_tabs(page))
    stop = press_the_first(page, tmp_path / "s.pdf")
    assert clicks(page) == ["0"] and len(open_tabs(page)) == before + 1
    assert (stop.facts["method"], stop.facts["new_tabs"]) == ("", 0)
    assert sum("/pdf/9" in u for u in page.context.asked) == 1


def test_a_form_of_a_mortgage_tab_that_has_loaded_is_not_looked_at(looks, opened, tmp_path, monkeypatch):
    """One that asks to sign in again, say."""
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 2500)
    page = opened(page_html())
    page.evaluate("""() => { window.deliver = () => { const w = window.open('/OnlineBanking/again');
      setTimeout(() => { const d = w.document, f = d.createElement('form'); f.method = 'post';
        f.action = '/OnlineBanking/again'; f.innerHTML = '<input name=word value=made-up>';
        d.body.append(f); w.HTMLFormElement.prototype.submit.call(f); }, 900); }; }""")
    with pytest.raises(pressing.NoAnswer):
        site.download_document(page, "E-Statement", "2026-10-31", tmp_path / "s.pdf",
                               document_id="900000002")
    assert looks == [] and [s[0] for s in page.context.sent].count("POST") == 1


def test_a_form_the_statements_tab_itself_would_send_is_held_to_the_same(opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (
        SENT % "/OnlineBanking/transfers/confirm").replace("_blank", "_self"))
    press_the_first(page, tmp_path / "s.pdf")
    assert not [s for s in page.context.sent if s[0] == "POST"] and site.shows_statements(page)


def test_a_file_put_in_a_form_is_sent_as_it_was(opened, tmp_path):
    """A form's body in bytes that are no text."""
    page = opened(bank_html(statements(1)))
    page.evaluate("() => { window.deliver = () => { %s }; }" % (SENT % "/once/post/0").replace(
        "f.submit();", "f.enctype = 'multipart/form-data'; f.firstChild.value = 'caf\u00e9'; f.submit();"))
    assert site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                                  listed_account=ACCOUNT)
    assert "form-data" in page.context.sent[-1][2]


def test_an_answer_that_stalls_ends(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "ASK_MS", 500, raising=False)
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = n => { window.open('/stall/' + n); }; }")
    before = open_tabs(page)
    with pytest.raises(pressing.NoAnswer):
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert open_tabs(page) == before


TWO = [("DD Combined Statement", "CHECKING - *1111", "12/01/2026"),
       ("DD Combined Statement", "SAVINGS - *2222", "12/01/2026")]
MOVES = {
    "rows swap places": "() => { const b = document.querySelector('tbody'); b.append(b.rows[0]); }",
    "rows are drawn anew": "() => { const [a, b] = document.querySelectorAll('tbody tr');"
                           " const h = a.cells[2].textContent; a.cells[2].textContent ="
                           " b.cells[2].textContent; b.cells[2].textContent = h;"
                           " a.dataset.n = 1; b.dataset.n = 0; }",
    "the icons swap rows": "() => { const [a, b] = document.querySelectorAll('tbody .pdf');"
                           " const at = b.nextSibling; a.parentElement.prepend(b);"
                           " at.parentElement.prepend(a); }",
}


@pytest.mark.parametrize("how", MOVES)
def test_a_list_that_moves_before_the_press_files_no_other_accounts_pdf(
        opened, tmp_path, monkeypatch, how):
    page, real = opened(bank_html(TWO)), pressing.click_when_clear

    def press(page, *args, **kwargs):
        page.evaluate(MOVES[how])
        return real(page, *args, **kwargs)
    monkeypatch.setattr(pressing, "click_when_clear", press)
    out = tmp_path / "s.pdf"

    def get():
        return site.download_document(page, TWO[0][0], "2026-12-01", out, listed_account=TWO[0][1])
    if how == "rows swap places":
        assert get() and b"statement 0" in out.read_bytes()
        return
    with pytest.raises(pressing.NoAnswer) as stop:
        get()
    assert stop.value.reason == "the row changed as it was pressed" and not out.exists()
    assert page.evaluate("window.clicks") == []      # the press never reached the page


@pytest.mark.parametrize("change", [
    "r.cells[2].innerHTML = '<span hidden>SIMPLY RIGHT CHECKING - *4821</span><span>SAVINGS - *1</span>'",
    "r.cells[0].firstChild.setAttribute('aria-label', 'Payment Notice status off')",
    "const f = document.createElement('form'); r.querySelector('.pdf').after(f);"
    " r.querySelector('.pdf').setAttribute('href', 'javascript:document.forms[0].submit()')"])
def test_a_row_that_shows_or_does_something_else_by_the_press_is_not_pressed(
        opened, tmp_path, monkeypatch, change):
    """With every word it held still in the page's source."""
    page, real = opened(bank_html(statements(2)).replace(
        "<td>${r[1]}</td>", "<td><span>${r[1]}</span><span hidden>SAVINGS - *1</span></td>")), pressing.click_when_clear
    if "cells[2]" in change:
        change = ("const [a, b] = r.cells[2].children; a.hidden = true; b.hidden = false")

    def press(page, *args, **kwargs):
        page.evaluate("() => { const r = document.querySelector('tbody tr'); %s; }" % change)
        return real(page, *args, **kwargs)
    monkeypatch.setattr(pressing, "click_when_clear", press)
    assert press_the_first(page, tmp_path / "s.pdf").reason == "the row changed as it was pressed"
    assert clicks(page) == []


def test_a_row_drawn_for_another_account_right_after_it_was_found_is_not_pressed(
        opened, tmp_path, monkeypatch):
    """The same row and icon, before the press is looked out for."""
    page, real = opened(bank_html(TWO)), site._Held.__init__

    def late(self, *args):
        page.evaluate(MOVES["rows are drawn anew"])
        real(self, *args)
    monkeypatch.setattr(site._Held, "__init__", late)
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, TWO[0][0], "2026-12-01", tmp_path / "s.pdf",
                               listed_account=TWO[0][1])
    assert stop.value.reason == "the row changed as it was pressed" and clicks(page) == []


INNER = "<input type='image' class='pdf' alt='PDF' width='9' height='9' src='/img/pdf-v2.svg'>"


@pytest.mark.parametrize("inner, late", [(INNER, False), (INNER, True), (
    "<label for='go' class='pdf' aria-label='PDF'>p</label>", False)])
def test_an_icon_that_holds_something_that_submits_is_not_pressed(
        opened, tmp_path, monkeypatch, inner, late):
    """The whole list in a form, and the press landing on what is in the icon."""
    page, real = opened(bank_html(statements(2))), pressing.click_when_clear
    change = """i => { const f = document.createElement('form'), t = document.querySelector('table');
      f.method = 'post'; f.action = '/once/post/0'; t.before(f); f.append(t);
      f.insertAdjacentHTML('beforeend', '<button id=go hidden></button>');
      document.querySelector('tbody .pdf').outerHTML = `<span onclick="1" aria-label="PDF">${i}</span>`; }"""
    if late:
        page.evaluate(change, "<i style='display:inline-block;width:9px;height:9px'></i>")

        def press(page, *args, **kwargs):
            page.evaluate("i => { document.querySelector('tbody [onclick]').innerHTML = i; }", inner)
            return real(page, *args, **kwargs)
        monkeypatch.setattr(pressing, "click_when_clear", press)
    else:
        page.evaluate(change, inner)
    with pytest.raises((site.ListStopped, pressing.NoAnswer)) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert stop.value.reason == ("the row changed as it was pressed" if late else
                                 "the statement control is no plain control")
    assert clicks(page) == [] and not [s for s in page.context.sent if s[0] == "POST"]


def test_one_icon_turned_off_leaves_the_other_rows(opened, run):
    page = opened(bank_html(statements(3)).replace("draw();\ndocument", "draw();"
                  " document.querySelector('tr[data-n=\"1\"] .pdf').setAttribute('aria-disabled', 'true');\ndocument"))
    run(page, "--all")
    assert clicks(page) == ["0", "2"]
    records = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    assert sorted(r["state"] for r in records.values()) == ["Completed", "Completed", "Failed"]


LONG = ["SANTANDER PREMIER PLUS MONEY MARKET SAVINGS %s - *4821" % word for word in ("FIRST", "SECOND")]


ALIKE = {"their beginning": LONG,
         "a slash": ["HIS/HERS CHECKING - *4821", "HISHERS CHECKING - *4821"],
         "all but the end": ["S" * 130 + " ONE", "S" * 130 + " TWO"]}


@pytest.mark.parametrize("names", ALIKE.values(), ids=ALIKE)
def test_accounts_whose_names_are_alike_are_both_saved(opened, run, names):
    page = opened(bank_html([("DD Combined Statement", a, "12/01/2026") for a in names]))
    assert run(page, "--all") == 0
    assert clicks(page) == ["0", "1"]
    assert len(json.loads((run.out / "progress.json").read_text(encoding="utf-8"))) == 2


OLD = {"cut to forty": (LONG[0], LONG[0][:40] + "-4821"), "short": (ACCOUNT, ACCOUNT.replace("*", "")),
       "whole": (LONG[0], LONG[0].replace("*", ""))}


@pytest.mark.parametrize("account, kept_as", OLD.values(), ids=OLD)
def test_a_statement_saved_under_an_older_key_is_not_saved_again(opened, run, account, kept_as):
    """As the version its first owner ran wrote it, and the one after."""
    page = opened(bank_html([("DD Combined Statement", account, "12/01/2026")]))
    assert run(page, "--all") == 0
    old = "2026-12-01:DD Combined Statement:%s:" % kept_as
    for name in ("progress.json", "discovery.json"):
        path = run.out / name
        records = json.loads(path.read_text(encoding="utf-8"))
        assert len(records) == 1 and old not in records
        path.write_text(json.dumps({old: next(iter(records.values()))}), encoding="utf-8")
    assert run(page, "--all") == 0
    assert clicks(page) == ["0"]
    assert old not in json.loads((run.out / "progress.json").read_text(encoding="utf-8"))


def saved(account, **more):
    return dict(docs.Document(title="T", date="2026-12-01", listed_account=account).to_dict(),
                downloaded_ok=True, pdf_filename=account, **more)


@pytest.mark.parametrize("order", list(itertools.permutations([
    "Savings 5%", "Savings 5%25", "Savings 5%2525"])))
def test_a_chain_of_keys_keeps_every_record(order):
    """One account's new key is the next one's old key."""
    records = {"2026-12-01:T:%s:" % a: saved(a) for a in order}
    assert docs.move_cut_keys(records) == 3
    assert {k: r["listed_account"] for k, r in records.items()} == {
        docs.Document.from_dict(saved(a)).key: a for a in order}


def test_two_records_that_swap_keys_are_both_kept(monkeypatch):
    other = {"a": "b", "b": "a"}
    monkeypatch.setattr(docs.Document, "key", property(lambda d: other[d.listed_account]))
    monkeypatch.setattr(docs.Document, "old_keys", property(lambda d: {d.listed_account}))
    records = {"a": saved("a"), "b": saved("b")}
    docs.move_cut_keys(records)
    assert {k: r["listed_account"] for k, r in records.items()} == {"b": "a", "a": "b"}


def test_a_record_that_has_to_stay_is_not_replaced_by_the_next_one(monkeypatch):
    """The third goes to the second's key, which the first keeps it from leaving."""
    other = {"first": "elsewhere", "second": "a", "third": "b"}
    monkeypatch.setattr(docs.Document, "key", property(lambda d: other[d.listed_account]))
    monkeypatch.setattr(docs.Document, "old_keys", property(
        lambda d: {"second": {"b"}, "third": {"c"}}.get(d.listed_account, set())))
    records = {"c": saved("third"), "b": saved("second"), "a": saved("first")}
    docs.move_cut_keys(records)
    assert {k: r["listed_account"] for k, r in records.items()} == {
        "a": "first", "b": "second", "c": "third"}


def test_a_record_another_one_stands_in_the_way_of_stays_where_it_is():
    new = docs.Document.from_dict(saved("A/B")).key
    records = {"2026-12-01:T:AB:": saved("A/B"), new: saved("something else")}
    docs.move_cut_keys(records)
    assert len(records) == 2


def in_one_place(run, store):
    """One saved statement of another account under the key of the list's one."""
    key = docs.Document(title="DD Combined Statement", date="2026-12-01", listed_account=ACCOUNT).key
    other = docs.Document(title="DD Combined Statement", date="2026-12-01", listed_account="SAVINGS")
    record = dict(other.to_dict(), downloaded_ok=True, state="Completed", pdf_filename="other.pdf")
    path = run.out / store
    run.out.mkdir(exist_ok=True)
    path.write_text(json.dumps({key: record}), encoding="utf-8")
    return path, key, path.read_text(encoding="utf-8")


@pytest.mark.parametrize("store", ["progress.json", "discovery.json"])
@pytest.mark.parametrize("flags", [("--discover",), ("--all",), ("--all", "--redownload")])
def test_a_listed_statement_whose_place_is_anothers_stops_the_run(opened, run, capsys, store, flags):
    page = opened(bank_html(statements(1)))
    path, _, was = in_one_place(run, store)
    with pytest.raises(SystemExit):
        run(page, *flags)
    assert "claim one place" in capsys.readouterr().out
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(was) and clicks(page) == []
    other = run.out / ("discovery.json" if store == "progress.json" else "progress.json")
    assert not other.exists() or json.loads(other.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("store", ["progress.json", "discovery.json"])
@pytest.mark.parametrize("flags", [("--resume",), ("--resume", "--redownload")])
def test_two_saved_statements_in_one_place_stop_before_either_file_changes(opened, run, store, flags):
    page = opened(bank_html(statements(1)))
    path, key, _ = in_one_place(run, store)
    records = json.loads(path.read_text(encoding="utf-8"))
    mine = docs.Document(title="DD Combined Statement", date="2026-12-01", listed_account=ACCOUNT)
    records[min(mine.old_keys)] = mine.to_dict()
    # One more that would move, so the file would be written.
    moving = docs.Document(title="T", date="2026-12-01", listed_account="A/B")
    records["2026-12-01:T:AB:"] = moving.to_dict()
    path.write_text(json.dumps(records), encoding="utf-8")
    was = path.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="claim one place"):
        run(page, *flags)
    assert path.read_text(encoding="utf-8") == was and clicks(page) == []


def test_a_history_moved_with_minimal_is_still_passed_over(opened, run):
    """Its records hold no name, which makes none of them another's."""
    page = opened(bank_html(statements(2)))
    key = docs.Document(title="DD Combined Statement", date="2026-12-01", listed_account=ACCOUNT).key
    run.out.mkdir(exist_ok=True)
    (run.out / "progress.json").write_text(json.dumps(
        {key: {"state": "Completed", "downloaded_ok": True}}), encoding="utf-8")
    assert run(page, "--all") == 0
    assert clicks(page) == ["1"]


def test_a_record_of_another_account_is_never_dropped():
    """Two statements saved to two files, one under each older key."""
    def record(account, name):
        return dict(docs.Document(title="T", date="2026-12-01", listed_account=account).to_dict(),
                    downloaded_ok=True, pdf_filename=name)
    one, two = ALIKE["all but the end"]
    records = {"2026-12-01:T:%s:" % ("S" * 40): record(one, "one.pdf"),
               "2026-12-01:T:%s:" % ("S" * 120): record(two, "two.pdf")}
    assert docs.move_cut_keys(records) == 2
    assert sorted(r["pdf_filename"] for r in records.values()) == ["one.pdf", "two.pdf"]
    assert docs.move_cut_keys(records) == 0


@pytest.mark.parametrize("status, kept", [(200, True), (302, False), (403, False)])
def test_a_tab_on_santanders_other_host_is_asked_for_once(opened, tmp_path, monkeypatch, status, kept):
    """The list's page may not read that host, so the browser's own request
    context asks it, held to Santander's hosts with no redirect followed."""
    asked = []

    class Answer:
        headers = {"content-type": "application/pdf"}

        def body(self):
            return pdf_of("0")

        def dispose(self):
            asked.append("let go")

    def get(client, url, guard, *, hops, timeout):
        asked.append((url, hops, guard("https://vendor.invalid/")))
        answer = Answer()
        answer.status = status
        return answer

    monkeypatch.setattr(site.redirects, "get", get)
    page = opened(bank_html(statements(2)))
    address = "https://apiint.santanderbank.com/v/0"
    page.evaluate("u => { window.deliver = () => { window.open(u); }; }", address)
    out = tmp_path / "s.pdf"
    if kept:
        assert site.download_document(page, "DD Combined Statement", "2026-12-01", out,
                                      listed_account=ACCOUNT)
        assert b"statement 0" in out.read_bytes()
    else:
        with pytest.raises(pressing.NoAnswer):
            site.download_document(page, "DD Combined Statement", "2026-12-01", out,
                                   listed_account=ACCOUNT)
        assert not out.exists()
    assert asked == [(address, 0, False), "let go"]


def test_a_tab_of_another_site_is_refused_and_named(opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = n => { window.open('https://vendor.invalid/v/' + n); }; }")
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert "vendor.invalid" in stop.value.lines[0] and stop.value.facts["off_site"] == 1
    assert not any("vendor.invalid" in url for url in page.context.asked)
    assert not (tmp_path / "s.pdf").exists()


def test_a_press_waits_for_the_page_to_finish_its_work(opened, tmp_path):
    """Santander lays "In progress..." over everything while it works."""
    page = opened(bank_html())
    page.evaluate("() => { const cover = () => { %s setTimeout(() => d.remove(), 1200); }; cover();"
                  " new MutationObserver(() => { if (!document.querySelector('.cover')) cover(); })"
                  " .observe(document.querySelector('tbody'), {childList: true}); }" % COVER)
    docs = site.collect_documents(page)
    assert len(docs) == 45
    out = tmp_path / "s.pdf"
    assert site.download_document(page, docs[41]["title"], docs[41]["date"], out,
                                  listed_account=ACCOUNT)
    assert page.evaluate("window.clicks") == ["41"]


def test_a_run_loads_the_list_anew_so_a_menu_left_open_is_gone(opened, run):
    page = opened(bank_html(statements(3)))
    page.evaluate("() => { %s }" % COVER)
    assert run(page, "--all") == 0
    assert clicks(page) == ["0", "1", "2"]


def test_a_cover_that_stays_stops_with_nothing_pressed(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "LOADING_MS", 800)
    html = bank_html(statements(3)) + "<script>(() => { %s })()</script>" % COVER
    page = opened(html)
    with pytest.raises(pressing.Covered):
        site.download_document(page, "DD Combined Statement", "2026-11-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert page.evaluate("window.clicks") == []


def test_icons_that_do_not_say_which_stop_before_any_press(opened):
    page = opened(bank_html(statements(3)))
    page.evaluate("document.querySelectorAll('td:last-child a').forEach(a => {"
                  " a.removeAttribute('aria-label'); a.className = 'x'; a.textContent = '*'; })")
    with pytest.raises(site.ListStopped, match="one PDF control"):
        site.collect_documents(page)
    assert page.evaluate("window.clicks") == []


@pytest.mark.parametrize("marks, ok", [
    ("PDF", True), ("Download PDF", True), ("icon-pdf.svg", True), ("fa fa-file-pdf-o", True),
    ("TXT", False), ("PDF or TXT", False), ("Delete PDF", False), ("", False), ("Download", False)])
def test_what_is_a_pdf_control(marks, ok):
    assert site.is_pdf_control(marks) is ok


@pytest.mark.parametrize("marks, way, ok", [
    ("Next", "next", True), ("Next page", "next", True), (">", "next", True),
    ("icon-chevron-right", "next", True), ("Previous", "prev", True), ("‹", "prev", True),
    ("Next payment", "next", False), ("Last page", "next", False), (">>", "next", False),
    ("Next month", "next", False), ("Next step", "next", False), ("Go to next page", "next", True), ("Previous", "next", False), ("Copyright", "next", False)])
def test_what_turns_a_page(marks, way, ok):
    assert site.is_page_turn(marks, way) is ok


def test_a_run_takes_only_the_list_that_shows(opened, run, capsys):
    """Both lists in one history, each read with its own page open."""
    mortgage = opened(page_html())
    assert run(mortgage, "--pilot", "--max-docs", "1") == 0
    bank = opened(bank_html(statements(3)))
    assert run(bank, "--all") == 0
    assert bank.evaluate("window.clicks") == ["0", "1", "2"]
    assert run(mortgage, "--all") == 0
    assert len(mortgage.evaluate("window.clicks")) == 3
    records = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    assert sorted(r["account"] for r in records.values()) == \
        ["Checking and Savings"] * 3 + ["Mortgage"] * 3
    assert len({r["pdf_filename"] for r in records.values()}) == 6


def test_another_notice_is_left_by_hand(opened, run, capsys):
    bank = opened(bank_html([("Change in Terms", ACCOUNT, "12/02/2026"), *statements(2)]))
    assert run(bank, "--all") == 0
    assert "Left alone" in capsys.readouterr().out
    assert bank.evaluate("window.clicks") == ["1", "2"]


def test_a_mortgage_documents_key_holds_no_account(opened, run):
    """The first version wrote keys of this shape, so none may change."""
    assert run(opened(page_html()), "--discover") == 0
    data = json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))
    assert "2026-11-30:E-Statement:Unnamed:900000003" in data


BOTH = ["mortgage", "bank"]
HOME = "<h1>Accounts</h1>"


def both(opened, **at):
    return opened(HOME, at={"/mortgages/statements/loans-tax-forms": page_html(),
                            "/statements-and-documents/statements": bank_html(statements(22)), **at})


def test_one_run_opens_both_pages_and_saves_everything(opened, run, capsys):
    page = both(opened)
    assert run(page, "--all", pages=BOTH) == 0
    said = capsys.readouterr().out
    assert "Mortgage: 3 document(s)" in said and "Checking and Savings: 22 document(s)" in said
    assert len(list((run.out / "Statements").iterdir())) == 25
    assert run(page, "--all", pages=BOTH) == 0
    assert "new-this-run" not in capsys.readouterr().out


def test_a_resume_opens_the_page_each_document_is_on(opened, run):
    page = both(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    page.goto("https://rolb.santanderbank.com/OnlineBanking/#")
    assert run(page, "--resume", "--start-date", "2026-11-01", pages=BOTH) == 0
    assert len(list((run.out / "Statements").iterdir())) == 3


@pytest.mark.parametrize("where", ["on two pages", "on one page"])
def test_a_statement_listed_twice_is_passed_over_until_it_is_one_again(opened, run, capsys, where):
    rows = statements(22)
    assert run(opened(bank_html(rows)), "--discover") == 0
    two = opened(bank_html([*rows, rows[0]] if where == "on two pages" else [rows[0], *rows]))
    with pytest.raises(ListNotRead):
        run(two, "--discover")
    capsys.readouterr()
    # Each page of it that is searched shows one, or it is listed once again
    # with a part of the list not read, where the other may be.
    for page, mode in [(two, "--resume"), (opened(bank_html(rows)), "--resume"), (opened(bank_html(
            rows, extra="<button aria-haspopup=listbox>Savings</button>")), "--all")]:
        with pytest.raises(ListNotRead):
            run(page, mode, "--start-date", "2026-12-01")
        assert clicks(page) == []
    said = capsys.readouterr().out
    assert "1 document(s) without a PDF are passed over, since the list showed two" in said
    assert "everything in scope is complete" not in said
    page = opened(bank_html(rows))
    with pytest.raises(ListNotRead):
        run(page, "--resume", "--start-date", "2026-11-01")
    assert clicks(page) == ["1"]            # the other is saved
    assert run(page, "--all", "--start-date", "2026-12-01") == 0
    assert clicks(page) == ["1", "0"]


SAYS = "f => { document.querySelector('.foot').insertAdjacentHTML('beforeend', f); }"


@pytest.mark.parametrize("says, whole", [
    ("<p>Page 1 of 2</p>", False), ("<b aria-current=page>1</b> <a href='#'>2</a>", False),
    ("<p>Page 1 of 1</p>", True), ("", True)])
@pytest.mark.parametrize("n", [10, 20])
def test_an_arrow_that_does_nothing_is_no_end_where_the_page_says_it_goes_on(opened, n, says, whole):
    page = opened(bank_html(statements(n), at_end="on"))
    page.evaluate(SAYS, says)
    page.evaluate("document.querySelector('[data-turn=\"-1\"]').className = 'disabled'")
    if not whole:
        listed = site.collect_documents(page)
        assert len(listed) == n and listed.unread.reason == "the list did not change its page"
    elif n == 10:
        assert site.collect_documents(page).unread is None
    else:
        with pytest.raises(site.ListStopped, match="did not turn"):
            site.collect_documents(page)


def test_a_statement_is_still_saved_where_the_arrow_does_nothing(opened, run):
    page = opened(bank_html(statements(2), at_end="on", extra="<script>addEventListener('load', () => {"
                  " document.querySelector('[data-turn=\"-1\"]').className = 'disabled';"
                  " document.querySelector('.foot').append('Page 1 of 2'); })</script>"))
    with pytest.raises(ListNotRead):
        run(page, "--all")
    assert clicks(page) == ["0", "1"]


@pytest.mark.parametrize("says, whole", [("Page 2 of 2", False), ("2 / 2", False), ("Page 1 of 1", True)])
def test_a_page_after_the_first_with_no_way_back_is_not_whole(opened, says, whole):
    page = opened(bank_html(statements(7)))
    page.evaluate("f => { document.querySelector('.foot').outerHTML = `<div class=pagination>${f}</div>`; }",
                  "<a href='#'>1</a> %s <a href='#' class=disabled aria-label='Next page'>&gt;</a>" % says)
    listed = site.collect_documents(page)
    assert len(listed) == 7 and (listed.unread is None) is whole


def straddling(n=22):
    """The twentieth statement twice, the last of a page and the first of the next."""
    rows = statements(n)
    return [*rows[:20], *rows[19:]]


def test_a_second_one_on_the_next_page_since_the_list_was_read_stops_a_resume(opened, run, capsys):
    rows = statements(22)
    when = site.parse_date(rows[19][2])
    assert run(opened(bank_html(rows)), "--discover") == 0
    page = opened(bank_html(straddling()))
    with pytest.raises(ListNotRead):
        run(page, "--resume", "--start-date", when, "--end-date", when)
    assert clicks(page) == []
    assert "Two statements have the same date, name and account" in capsys.readouterr().out
    # With no other beside it, the first and the last of a page are saved.
    page = opened(bank_html(rows))
    assert run(page, "--all", "--start-date", when, "--end-date", when) == 0
    assert clicks(page) == ["19"]


@pytest.mark.parametrize("rows, pressed", [(straddling(), []), (statements(22), ["20"])])
def test_a_second_one_on_the_page_before_is_seen_too(opened, tmp_path, rows, pressed):
    page = opened(bank_html(rows))
    assert site._turn(page, "next")
    wanted = "DD Combined Statement", site.parse_date(rows[20][2]), tmp_path / "s.pdf"
    if pressed:
        assert site.download_document(page, *wanted, listed_account=ACCOUNT)
    else:
        with pytest.raises(site.ListStopped) as stop:
            site.download_document(page, *wanted, listed_account=ACCOUNT)
        assert stop.value.twice
    assert clicks(page) == pressed


def test_a_resume_is_not_complete_for_a_list_never_read(opened, run, capsys):
    page = both(opened, **{"/statements-and-documents/statements": bank_html(statements(2))})
    since = ("--start-date", "2026-11-01")
    assert run(page, "--all", "--only", "bank", *since, pages=BOTH) == 0
    with pytest.raises(ListNotRead):
        run(page, "--resume", *since, pages=BOTH)
    assert run(page, "--all", *since, pages=BOTH) == 0
    assert run(page, "--resume", *since, pages=BOTH) == 0
    assert "everything in scope is complete" in capsys.readouterr().out


def test_only_reads_one_page(opened, run, capsys):
    page = both(opened)
    assert run(page, "--discover", "--only", "bank", pages=BOTH) == 0
    assert "Mortgage:" not in capsys.readouterr().out
    assert page.url.endswith("/statements-and-documents/statements")


def test_one_page_alone_does_not_clear_a_stopped_run(opened, run, capsys):
    page = both(opened, **{"/mortgages/statements/loans-tax-forms": HOME})
    with pytest.raises(SystemExit):
        run(page, "--discover", pages=BOTH)
    assert run(page, "--all", "--only", "bank", "--max-docs", "1", pages=BOTH) == 0
    assert listing_note(run)["complete"] is False
    page = both(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    assert listing_note(run)["complete"] is True
    assert run(page, "--discover", "--only", "bank", pages=BOTH) == 0
    assert listing_note(run)["complete"] is True


def test_one_page_alone_keeps_the_time_the_whole_list_was_read(opened, run):
    page = both(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    path = next(run.out.rglob("last-listing.json"))
    note = dict(json.loads(path.read_text(encoding="utf-8")), whole_at="2026-01-02T03:04:05")
    path.write_text(json.dumps(note), encoding="utf-8")
    assert run(page, "--discover", "--only", "bank", pages=BOTH) == 0
    note = listing_note(run)
    assert note["complete"] is True and note["whole_at"] == "2026-01-02T03:04:05"


def test_a_list_left_out_does_not_stop_the_other(opened, run):
    loans = "<select><option>Loan *1111</option><option>Loan *2222</option></select>"
    page = both(opened, **{"/mortgages/statements/loans-tax-forms": page_html(extra=loans)})
    with pytest.raises(SystemExit):
        run(page, "--all", "--start-date", "2026-11-01", pages=BOTH)
    assert len(list((run.out / "Statements").iterdir())) == 2


ADDRESS = {"mortgage": "/mortgages/statements/loans-tax-forms",
           "bank": "/statements-and-documents/statements"}
OTHER = {"mortgage": "bank", "bank": "mortgage"}
LISTED = {"mortgage": 3, "bank": 2}


def goes_to(path):
    return 302, "text/html", b"", {"Location": site.BASE + path}


NO_LIST = {"an empty page": " ", "a message": "<p>You have no statements.</p>",
           "another page": goes_to("/OnlineBanking/summary"),
           "a table with no rows": page_html(rows=[])}


def two(opened, **shows):
    """Both pages, each with what `shows` gives for it or its list, and what
    they show, which a test may change."""
    at = {ADDRESS["mortgage"]: page_html(), ADDRESS["bank"]: bank_html(statements(2))}
    at.update({ADDRESS[kind]: shown for kind, shown in shows.items()})
    return opened(HOME, at=at), at


def pdfs(run):
    return sorted(p.name for p in run.out.rglob("*.pdf"))


def says_to_take_out(kind):
    return f'take "{kind}" out of "statement_pages"'


@pytest.mark.parametrize("missing", BOTH)
@pytest.mark.parametrize("mode, shown", [("--all", shown) for shown in NO_LIST] + [
    ("--discover", "a message"), ("--pilot", "a message"), ("--dry-run", "a message")])
def test_a_page_with_no_list_does_not_stop_the_other(opened, run, capsys, missing, mode, shown):
    page, _ = two(opened, **{missing: NO_LIST[shown]})
    with pytest.raises(ListNotRead):
        run(page, mode, pages=BOTH)
    said = capsys.readouterr().out
    assert says_to_take_out(missing) in said and says_to_take_out(OTHER[missing]) not in said
    assert f"{LISTED[OTHER[missing]]} document(s) listed" in said
    assert len(pdfs(run)) == (LISTED[OTHER[missing]] if mode in ("--all", "--pilot") else 0)
    assert listing_note(run)["complete"] is False
    told = next(run.out.rglob("failure-*.json")).read_text(encoding="utf-8")
    assert "the page showed no list" in told
    # Taken out of the setting, the same run ends clean.
    assert run(page, mode, pages=[OTHER[missing]]) == 0


@pytest.mark.parametrize("missing", BOTH)
def test_documents_found_on_a_page_that_shows_no_list_stay_pending(opened, run, capsys, missing):
    page, at = two(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    list_of, at[ADDRESS[missing]] = at[ADDRESS[missing]], NO_LIST["a message"]
    known = json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))
    theirs = {k: v for k, v in known.items() if docs.Document.from_dict(v).listing == missing}
    for mode in ("--resume", "--resume", "--all"):
        # The second Resume has nothing left but what is on the missing page.
        with pytest.raises(ListNotRead):
            run(page, mode, pages=BOTH)
        said = capsys.readouterr().out
        assert says_to_take_out(missing) in said
        assert f"{LISTED[missing]} document(s) found there earlier stay pending" in said
        assert len(pdfs(run)) == LISTED[OTHER[missing]]
        now = json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))
        assert {k: now[k] for k in theirs} == theirs
        assert listing_note(run)["complete"] is False
    at[ADDRESS[missing]] = list_of
    assert run(page, "--all", pages=BOTH) == 0
    assert len(pdfs(run)) == 5 and listing_note(run)["complete"] is True


@pytest.mark.parametrize("args, pages, first", [
    ((), BOTH, "bank"), (("--only", "mortgage"), BOTH, "mortgage"), (("--only", "bank"), BOTH, "bank"),
    ((), ["mortgage"], "mortgage"), ((), ["bank"], "bank")])
def test_a_run_none_of_whose_pages_shows_a_list_stops(opened, run, capsys, args, pages, first):
    page, _ = two(opened, mortgage=HOME, bank=HOME)
    for mode in ("--all", "--discover", "--pilot"):
        with pytest.raises(ListNotRead):
            run(page, mode, *args, pages=pages)
        said = capsys.readouterr().out
        assert says_to_take_out(first) in said and "document(s) listed" not in said
    with pytest.raises(SystemExit):
        run(page, "--resume", *args, pages=pages)


STOPS = {"a sign-in page": "<input type=password>", "a redirect to one": goes_to("/login"),
         "a code": "<p>Enter the code we sent.</p>", "a limit in words": "<p>Too many requests</p>",
         "a limit": (429, "text/html", b" ", {}), "a fault": (503, "text/html", b"<p>Sorry</p>", {}),
         "no answer": (302, "text/html", b"", {"Location": "http://127.0.0.1:9/"}),
         "two lists": bank_html(statements(2)) + page_html()}


@pytest.mark.parametrize("shown", STOPS)
@pytest.mark.parametrize("mode", ["--all", "--resume"])
def test_only_a_missing_list_is_gone_on_without(opened, run, capsys, shown, mode):
    page, at = two(opened)
    if mode == "--resume":
        assert run(page, "--discover", pages=BOTH) == 0
        page.goto(site.BASE + "/OnlineBanking/summary")
        capsys.readouterr()
    at[ADDRESS["bank"]] = STOPS[shown]
    with pytest.raises(SystemExit):
        run(page, mode, pages=BOTH)
    assert pdfs(run) == [] and "goes on without" not in capsys.readouterr().out


def openings(page):
    """The statements pages opened since this was last asked, in order."""
    asked, page.context.asked[:] = list(page.context.asked), []
    return [kind for url in asked for kind in BOTH if url.endswith(ADDRESS[kind])]


@pytest.mark.parametrize("starts_on", BOTH)
def test_a_resume_takes_one_pages_documents_and_then_opens_the_next(opened, run, capsys, starts_on):
    page, _ = two(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    page.goto(site.BASE + ADDRESS[starts_on])
    openings(page), capsys.readouterr()
    assert run(page, "--resume", pages=BOTH) == 0
    assert openings(page) == ["bank", "mortgage"] and len(pdfs(run)) == 5
    said = capsys.readouterr().out
    assert re.findall(r"\[(\d)/(\d)\]", said) == [(str(n), "5") for n in range(1, 6)]
    assert listing_note(run)["complete"] is True


def test_a_limit_is_for_both_pages_and_opens_only_the_one_it_needs(opened, run):
    rows = [("DD Combined Statement", ACCOUNT, "01/0%d/2026" % n) for n in (2, 1)]
    page, _ = two(opened, bank=bank_html(rows))
    assert run(page, "--discover", pages=BOTH) == 0
    openings(page)
    assert run(page, "--resume", "--max-docs", "2", pages=BOTH) == 0
    assert openings(page) == ["mortgage"] and len(pdfs(run)) == 2


@pytest.mark.parametrize("shown", ["a sign-in page", "a redirect to one", "a code", "a limit", "a fault"])
def test_a_stop_at_the_second_page_keeps_what_the_first_gave(opened, run, capsys, shown):
    page, at = two(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    list_of, at[ADDRESS["mortgage"]] = at[ADDRESS["mortgage"]], STOPS[shown]
    with pytest.raises(ListNotRead):
        run(page, "--resume", pages=BOTH)
    done = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    assert len(pdfs(run)) == 2 == len(done) and all(
        r["downloaded_ok"] for r in done.values())
    assert listing_note(run)["complete"] is False
    assert "complete" not in capsys.readouterr().out.lower()
    at[ADDRESS["mortgage"]] = list_of
    page.goto(site.BASE + "/OnlineBanking/summary")
    assert run(page, "--all", pages=BOTH) == 0
    assert len(pdfs(run)) == 5 and listing_note(run)["complete"] is True


@pytest.mark.parametrize("dry", [False, True])
def test_a_resume_stopped_after_it_missed_a_page_is_not_complete(opened, run, monkeypatch, dry):
    page, at = two(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    at[ADDRESS["bank"]] = NO_LIST["a message"]

    def stopped(*a, **kw):
        raise KeyboardInterrupt
    monkeypatch.setattr(site, "download_document", stopped)
    assert run(page, "--resume", *["--dry-run"] * dry, pages=BOTH) == (0 if dry else 130)
    assert listing_note(run)["complete"] is dry


BLANK = ("900000004", "Dec 1, 2026")


def with_blank(status="<i></i>", extra=""):
    """The mortgage page with one more row, whose STATUS says nothing."""
    return page_html(rows=[(status, *BLANK), *ROWS], extra=extra)


def written(run, name="progress.json"):
    path = run.out / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_a_status_whose_words_come_late_is_waited_for(opened, run):
    late = ("<script>setTimeout(() => {document.querySelector('td i').textContent = 'E-Statement'}, 1200)"
            "</script>")
    page = opened(with_blank(extra=late))
    assert run(page, "--all") == 0
    assert len(pdfs(run)) == 4 and listing_note(run)["complete"] is True


@pytest.mark.parametrize("types", [None, ["Statement"]])
@pytest.mark.parametrize("args", [("--pilot",), ("--all",), ("--all", "--type", "Statement"),
                                  ("--all", "--year", "2026")])
def test_a_row_with_no_status_is_no_document_and_the_list_is_not_whole(
        opened, run, capsys, tmp_path, types, args):
    if types:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({**json.loads(cfg.read_text(encoding="utf-8")),
                                   "document_types": types}), encoding="utf-8")
    page, at = two(opened, mortgage=with_blank())
    with pytest.raises(ListNotRead):
        run(page, *args, pages=BOTH)
    assert "1 document(s) in the mortgage list show no STATUS" in capsys.readouterr().out
    assert len(pdfs(run)) == 5 and listing_note(run)["complete"] is False
    failed = next((run.out / "Diagnostics").glob("failure-*.json")).read_text(encoding="utf-8")
    assert "a row showed no status" in failed
    for mode in (["--resume"], ["--resume", "--type", "Statement"]):
        with pytest.raises(ListNotRead):
            run(page, *mode, pages=BOTH)
        assert "everything in scope is complete" not in capsys.readouterr().out
    assert BLANK[0] not in written(run) + written(run, "discovery.json")
    at[ADDRESS["mortgage"]] = with_blank("E-Statement")
    assert run(page, "--all", pages=BOTH) == 0
    assert len(pdfs(run)) == 6 and listing_note(run)["complete"] is True


@pytest.mark.parametrize("dates", [("--year", "2025"), ("--end-date", "2026-11-30")])
def test_a_row_with_no_status_outside_the_dates_is_not_waited_for(opened, run, monkeypatch, dates):
    page = opened(page_html(rows=[("<i></i>", *BLANK), *ROWS, ("E-Statement", "900000009", "Dec 31, 2025")]))
    monkeypatch.setattr(site, "LIST_WAIT_MS", 60000)
    began = time.monotonic()
    assert run(page, "--all", *dates) == 0
    assert time.monotonic() - began < 50 and BLANK[0] not in written(run, "discovery.json")
    assert len(pdfs(run)) == (1 if "2025" in dates else 4)


def test_a_statement_found_earlier_that_shows_no_status_now_does_not_stop_the_rest(opened, run):
    page, at = two(opened, mortgage=with_blank("E-Statement"))
    assert run(page, "--discover", pages=BOTH) == 0
    at[ADDRESS["mortgage"]] = with_blank()
    with pytest.raises(ListNotRead):
        run(page, "--all", pages=BOTH)
    assert len(pdfs(run)) == 5 and BLANK[0] in written(run, "discovery.json")
    at[ADDRESS["mortgage"]] = with_blank("E-Statement")
    assert run(page, "--all", pages=BOTH) == 0 and len(pdfs(run)) == 6


@pytest.mark.parametrize("left", [False, True])
@pytest.mark.parametrize("first", [(), ("--discover", "--year", "2025")])
def test_a_row_an_early_version_wrote_down_with_no_status_is_read_again(opened, run, capsys, left, first):
    page = opened(with_blank("E-Statement"))
    assert run(page, "--all", "--end-date", "2026-11-30") == 0
    assert run(page, "--discover") == 0
    known = json.loads(written(run, "discovery.json"))
    record = known.pop(next(k for k in known if BLANK[0] in k))
    key = f"{record['date']}:(no status):Unnamed:{BLANK[0]}"
    record.update(title="(no status)", category="Other Document")
    known[key] = record
    (run.out / "discovery.json").write_text(json.dumps(known), encoding="utf-8")
    if left:
        done = json.loads(written(run))
        done[key] = {**record, "by_hand": True, "state": docs.State.NO_RECEIPT_AVAILABLE.value}
        (run.out / "progress.json").write_text(json.dumps(done), encoding="utf-8")
    if first:
        run(page, *first)
    for mode in (["--resume", "--type", "Statement"], ["--resume"]):
        with pytest.raises(ListNotRead):
            run(page, *mode)
    assert "everything in scope is complete" not in capsys.readouterr().out
    assert run(page, "--all") == 0
    assert len(pdfs(run)) == 4 and "(no status)" not in written(run) + written(run, "discovery.json")


def test_a_row_with_no_status_stops_the_run_when_the_list_cannot_be_noted_as_not_whole(opened, run, monkeypatch):
    page = opened(with_blank("E-Statement"))
    assert run(page, "--discover") == 0
    known = json.loads(written(run, "discovery.json"))
    record = known.pop(next(k for k in known if BLANK[0] in k))
    key = f"{record['date']}:(no status):Unnamed:{BLANK[0]}"
    known[key] = dict(record, title="(no status)", category="Other Document")
    (run.out / "discovery.json").write_text(json.dumps(known), encoding="utf-8")
    monkeypatch.setattr(docs.listing, "_note", lambda app, whole, **more: False)
    for mode in (["--resume"], ["--resume", "--type", "Statement"], ["--verify"]):
        with pytest.raises(SystemExit) as stop:
            run(page, *mode)
        assert "could not write to its output folder" in str(stop.value.code)
    assert key in json.loads(written(run, "discovery.json"))
    assert "by_hand" not in (written(run) if (run.out / "progress.json").exists() else "")


@pytest.mark.parametrize("key, old", [("2026-12-01:(no status):Unnamed:900000004", True),
                                      ("2026-12-01:Statement:(no status):", False),
                                      ("2026-12-01:(no status):Checking 1234:", False)])
def test_only_the_key_an_early_version_wrote_for_no_status_is_taken_out(key, old):
    records = {key: {}}
    docs.move_cut_keys(records)
    assert (key not in records) is old


def test_a_document_left_by_hand_waits_for_its_page_too(opened, run, capsys):
    page, at = two(opened, mortgage=page_html(rows=[("Payment Notice", "900000004", "Dec 1, 2026")]))
    assert run(page, "--discover", pages=BOTH) == 0
    at[ADDRESS["mortgage"]] = NO_LIST["a message"]
    with pytest.raises(ListNotRead):
        run(page, "--resume", pages=BOTH)
    assert "1 document(s) found there earlier stay pending" in capsys.readouterr().out
    done = json.loads((run.out / "progress.json").read_text(encoding="utf-8"))
    assert len(done) == 2 and not [k for k in done if "900000004" in k]


def test_a_dry_run_notes_nothing_for_a_document_left_by_hand(opened, run, capsys):
    page, _ = two(opened, mortgage=page_html(rows=[("Payment Notice", "900000004", "Dec 1, 2026")]))
    assert run(page, "--discover", pages=BOTH) == 0
    before = {f: f.read_bytes() for f in run.out.rglob("*") if f.suffix in (".json", ".csv")}
    assert run(page, "--resume", "--dry-run", pages=BOTH) == 0
    assert "would be left for a download by hand" in capsys.readouterr().out
    done = run.out / "progress.json"
    assert not done.exists() or "900000004" not in done.read_text(encoding="utf-8")
    assert all("900000004" not in f.read_text(encoding="utf-8")
               for f in run.out.rglob("*.csv") if f not in before)


def test_a_list_whose_request_lost_its_connection_is_not_a_missing_one(opened, run, capsys):
    asked = "/api/v1/mortgages/1/statements"
    page, at = two(opened, mortgage=page_html(rows=[]) + "<script>fetch('%s').catch(() => 0)</script>" % asked)
    page.context.route("**" + asked, lambda route: route.abort("connectionreset"))
    with pytest.raises(ListNotRead):
        run(page, "--all", pages=BOTH)
    said = capsys.readouterr().out
    assert says_to_take_out("mortgage") not in said and "could not be read" in said


@pytest.mark.parametrize("asked, could", [("/api/v1/mortgages/1/statements", False),
                                          ("/api/v1/mortgages/1/statements/", False),
                                          ("/assets/icons/estatement.svg", True)])
def test_a_list_whose_own_answer_is_an_error_is_not_a_missing_one(opened, run, capsys, asked, could):
    page, at = two(opened, mortgage=page_html(rows=[]) + "<script>fetch('%s')</script>" % asked)
    at[asked] = (500, "application/json", b"{}", {})
    with pytest.raises(ListNotRead):
        run(page, "--all", pages=BOTH)
    said = capsys.readouterr().out
    assert (says_to_take_out("mortgage") in said) is could
    assert ("could not be read" in said) is not could and len(pdfs(run)) == (2 if could else 0)


def test_a_list_shown_beside_a_failed_request_for_it_is_not_read_whole(opened, run, capsys):
    asked = "/api/v1/mortgages/1/statements"
    page, at = two(opened, mortgage=page_html() + "<script>fetch('%s')</script>" % asked)
    at[asked] = (503, "application/json", b"{}", {})
    with pytest.raises(ListNotRead):
        run(page, "--discover", pages=BOTH)
    assert "could not be read" in capsys.readouterr().out and listing_note(run)["complete"] is False


API = "/api/v1/accounts/1/statements"


@pytest.fixture
def list_page(monkeypatch):
    """A table and its request events with a clock that advances as it waits."""
    listeners, now = {}, 0.0

    def wait(ms):
        nonlocal now
        now += ms / 1000

    row = {"cells": 3, "links": 1, "id": "900000003", "date": "Nov 30, 2026",
           "status": "E-Statement", "place": 0}
    state = {"tables": [{"kind": site.MORTGAGE, "rows": [row], "has_status": True, "columns": 3}],
             "bar": None, "count": None, "miscount": False, "older": False,
             "picker": False, "more": False}
    page = SimpleNamespace(state=state, on=listeners.__setitem__,
                           remove_listener=lambda name, handler: listeners.pop(name),
                           emit=lambda name, event: listeners[name](event), wait_for_timeout=wait)
    monkeypatch.setattr(site, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "_read", lambda page: page.state)
    return page


class ListRequest:
    def __init__(self, path=API, redirected_from=None):
        self.url, self.resource_type = site.BASE + path, "fetch"
        self.redirected_from, self.failure = redirected_from, None


def test_a_list_request_the_page_aborts_leaves_the_list_partial(list_page):
    with site._ListRequests(list_page) as heard:
        request = ListRequest()
        list_page.emit("request", request)
        request.failure = "net::ERR_ABORTED"
        list_page.emit("requestfailed", request)
        listed = site.collect_documents(list_page, heard=heard)
    assert len(listed) == 1 and listed.unread


def test_a_list_request_redirected_to_another_path_leaves_the_list_partial(list_page):
    with site._ListRequests(list_page) as heard:
        request = ListRequest()
        list_page.emit("request", request)
        list_page.emit("response", SimpleNamespace(request=request, status=302))
        list_page.emit("requestfinished", request)
        target = ListRequest("/api/v2/documents/statement-list", redirected_from=request)
        list_page.emit("request", target)
        listed = site.collect_documents(list_page, heard=heard)
    assert len(listed) == 1 and listed.unread


def test_an_open_request_for_one_statement_pdf_does_not_hold_up_the_list(list_page):
    with site._ListRequests(list_page) as heard:
        list_page.emit("request", ListRequest(API + "/42/pdf"))
        listed = site.collect_documents(list_page, heard=heard)
    assert len(listed) == 1 and listed.unread is None


@pytest.mark.parametrize("path", ["/list", "/search"])
def test_a_failed_request_under_the_statements_path_leaves_the_list_partial(list_page, path):
    with site._ListRequests(list_page) as heard:
        request = ListRequest(API + path)
        list_page.emit("request", request)
        list_page.emit("response", SimpleNamespace(request=request, status=503))
        list_page.emit("requestfinished", request)
        listed = site.collect_documents(list_page, heard=heard)
    assert len(listed) == 1 and listed.unread


def test_a_request_begun_before_the_page_was_opened_is_not_heard(list_page):
    """The page being left cancels it. Where the list is read it is heard."""
    request = ListRequest()
    request.failure = "net::ERR_ABORTED"
    with site._ListRequests(list_page, new_only=True) as opening:
        list_page.emit("requestfailed", request)
    with site._ListRequests(list_page) as reading:
        list_page.emit("requestfailed", request)
    assert not opening.failed and reading.failed


@pytest.mark.parametrize("fetched", [1, 2])
def test_a_list_that_asks_for_each_page_is_read_whole(opened, run, fetched):
    """One request is the turn's own, and a second one is a refresh."""
    extra = fetches(API, on_turn=True) * fetched
    page, at = two(opened, bank=bank_html(statements(22), extra=extra))
    at[API] = (200, "application/json", b"{}", {})
    if fetched == 1:
        assert run(page, "--discover", pages=BOTH) == 0
    else:
        with pytest.raises(ListNotRead):
            run(page, "--discover", pages=BOTH)
    assert listing_note(run)["complete"] is (fetched == 1)


@pytest.mark.parametrize("starts_before_press", [False, True])
def test_a_refresh_that_finishes_as_the_list_turns_back_leaves_the_list_partial(
        list_page, monkeypatch, starts_before_press):
    def view(first, dates):
        rows = [{"title": "DD Combined Statement", "account": ACCOUNT, "date": date,
                 "cells": 5, "place": i, "actions": [{"said": "Download PDF", "off": False}]}
                for i, date in enumerate(dates)]
        return dict(list_page.state, tables=[{"kind": site.BANK, "rows": rows, "columns": 5}],
                    bar={"first": first}, filtered=False, further=False, pages=[], page=None)

    first, second = view(1, ["11/01/2026"]), view(2, ["10/01/2026"])
    refreshed = view(1, ["12/01/2026", "11/01/2026"])
    list_page.state = first
    request = ListRequest()

    def hold(page):
        if starts_before_press and page.state is second and not heard.pending:
            list_page.emit("request", request)
        return page.state, None

    def arrows(state, way):
        goes = (state["bar"]["first"] == 1) == (way == "next")
        return [{"at": 0, "tag": "a", "off": not goes}]

    def press(*args, **kwargs):
        if list_page.state is first:
            list_page.state = second
        else:
            if not starts_before_press:
                list_page.emit("request", request)
            list_page.state = refreshed
            list_page.emit("response", SimpleNamespace(request=request, status=200))
            list_page.emit("requestfinished", request)

    held = SimpleNamespace(control=object(), css="a", what="the list's page arrow",
                           plain=lambda: True, reached=lambda: True, let_go=lambda: None)
    watched = SimpleNamespace(until_ended=lambda find: find, stop_if_refused=lambda name: None)
    monkeypatch.setattr(site, "_hold", hold)
    monkeypatch.setattr(site, "_arrows", arrows)
    monkeypatch.setattr(site, "_Held", lambda *args: held)
    monkeypatch.setattr(site, "_Watched", lambda *args, **kwargs: nullcontext(watched))
    monkeypatch.setattr(pressing, "click_when_clear", press)
    with site._ListRequests(list_page) as heard:
        listed = site.collect_documents(list_page, heard=heard)
    assert list_page.state is refreshed and not heard.pending
    assert len(listed) == 2 and listed.unread


def test_a_lone_refresh_on_one_turn_that_changes_a_later_page_leaves_the_list_partial(
        list_page, monkeypatch):
    """The browser pages this list, so a turn asks nothing. A refresh that
    comes alone as the list turns back leaves the first page as it was and
    changes only the second, and the list is still not called whole
    (review)."""
    def view(first, dates):
        rows = [{"title": "DD Combined Statement", "account": ACCOUNT, "date": date,
                 "cells": 5, "place": i, "actions": [{"said": "Download PDF", "off": False}]}
                for i, date in enumerate(dates)]
        return dict(list_page.state, tables=[{"kind": site.BANK, "rows": rows, "columns": 5}],
                    bar={"first": first}, filtered=False, further=False, pages=[], page=None)

    first, second = view(1, ["11/01/2026"]), view(2, ["10/01/2026"])
    list_page.state = first
    request = ListRequest()

    def arrows(state, way):
        goes = (state["bar"]["first"] == 1) == (way == "next")
        return [{"at": 0, "tag": "a", "off": not goes}]

    def press(*args, **kwargs):
        if list_page.state is first:
            list_page.state = second
        else:
            # The page's own refresh, alone, as the list turns back. It
            # adds an older statement to the second page only.
            list_page.emit("request", request)
            list_page.state = first
            list_page.emit("response", SimpleNamespace(request=request, status=200))
            list_page.emit("requestfinished", request)

    held = SimpleNamespace(control=object(), css="a", what="the list's page arrow",
                           plain=lambda: True, reached=lambda: True, let_go=lambda: None)
    watched = SimpleNamespace(until_ended=lambda find: find, stop_if_refused=lambda name: None)
    monkeypatch.setattr(site, "_hold", lambda page: (page.state, None))
    monkeypatch.setattr(site, "_arrows", arrows)
    monkeypatch.setattr(site, "_Held", lambda *args: held)
    monkeypatch.setattr(site, "_Watched", lambda *args, **kwargs: nullcontext(watched))
    monkeypatch.setattr(pressing, "click_when_clear", press)
    with site._ListRequests(list_page) as heard:
        listed = site.collect_documents(list_page, heard=heard)
    assert heard.turns == [0, 1]
    assert heard.overlapped_turn


@pytest.mark.parametrize("answers", [True, False])
def test_a_list_waits_for_a_request_that_started_as_it_opened(opened, run, monkeypatch, answers):
    extra = ("<script>fetch('%s').then(r => r.text()).then(row => "
             "document.querySelector('tbody').insertAdjacentHTML('beforeend', row))</script>" % API)
    page, at = two(opened, mortgage=page_html(rows=ROWS[:2], extra=extra))
    at[API] = (200, "text/html", b'<tr><td>E-Statement</td><td><a href="#">900000001</a></td>'
              b'<td>Sep 30, 2026</td></tr>', {})
    shared = page.context.browser.new_browser_cdp_session()
    give, wait = shared.give, page.wait_for_timeout
    pending, pauses = [], []

    def hold(asked, heads=None):
        if shared.given[asked][1] == at[API][2]:
            pending.append((asked, heads))
        else:
            give(asked, heads)

    def wait_then_answer(ms):
        if pending:
            pauses.append(ms)
            if answers and len(pauses) == 3:
                give(*pending.pop())
        wait(ms)

    monkeypatch.setattr(shared, "give", hold)
    monkeypatch.setattr(page, "wait_for_timeout", wait_then_answer)
    if answers:
        assert run(page, "--discover", pages=BOTH) == 0
    else:
        with pytest.raises(ListNotRead):
            run(page, "--discover", pages=BOTH)
    assert len(known(run)) == (5 if answers else 4)
    assert listing_note(run)["complete"] is answers


def test_a_list_with_an_open_request_is_not_called_missing(opened, run, capsys):
    page, _ = two(opened, mortgage=page_html(rows=[], extra=fetches(API + "/stall/")))
    with pytest.raises(ListNotRead):
        run(page, "--discover", pages=BOTH)
    said = capsys.readouterr().out
    assert says_to_take_out("mortgage") not in said and "could not be read" in said
    assert listing_note(run)["complete"] is False


def fetches(path, after_ms=0, on_turn=False):
    """A script that asks for `path` as the page's own does, a while after it
    loads or as a page of the list is turned."""
    if on_turn:
        return ("<script>document.addEventListener('click', e => {"
                " if (e.target.closest('[data-turn]')) fetch('%s').catch(() => 0); }, true)</script>" % path)
    return "<script>setTimeout(() => fetch('%s').catch(() => 0), %d)</script>" % (path, after_ms)


@pytest.mark.parametrize("how", ["while it settles", "as the bank list turns", "and then answers"])
def test_a_request_for_the_list_that_fails_as_it_is_read_leaves_it_unread(
        opened, run, capsys, monkeypatch, how):
    if how == "while it settles":
        monkeypatch.setattr(site, "SETTLE_MS", 1500)
        page, at = two(opened, mortgage=page_html(extra=fetches(API, 600)))
    elif how == "as the bank list turns":
        page, at = two(opened, bank=bank_html(statements(22), extra=fetches(API, on_turn=True)))
    else:
        later = "<script>fetch('%s?a=1').then(() => fetch('%s?b=2'))</script>" % (API, API)
        page, at = two(opened, mortgage=page_html(extra=later))
        at[API + "?b"] = (200, "application/json", b"{}", {})
    at[API] = (503, "application/json", b"{}", {})
    with pytest.raises(ListNotRead):
        run(page, "--discover", pages=BOTH)
    said = capsys.readouterr().out
    assert "asked Santander for its statements" in said or "could not be read" in said
    assert listing_note(run)["complete"] is False


@pytest.mark.parametrize("lost", [False, True])
def test_another_request_that_fails_as_the_list_is_read_is_no_fault(opened, run, monkeypatch, lost):
    monkeypatch.setattr(site, "SETTLE_MS", 1500)
    other = "/api/v1/accounts/1/summary"
    page, at = two(opened, mortgage=page_html(extra=fetches(other, 600)))
    if lost:
        page.context.route("**" + other, lambda route: route.abort("connectionreset"))
    else:
        at[other] = (503, "application/json", b"{}", {})
    # Listed only, since data answered by the page as a statement is pressed
    # keeps that press from saving its file, as it should.
    assert run(page, "--discover", pages=BOTH) == 0
    assert listing_note(run)["complete"] is True


def test_a_prompt_beside_the_list_stops_before_it_is_read(opened, run, capsys):
    page, _ = two(opened, bank=bank_html(statements(2), extra="<p>Enter the code we sent you.</p>"))
    with pytest.raises(ListNotRead):
        run(page, "--discover", pages=BOTH)
    said = capsys.readouterr().out
    assert "Resolve the Santander prompt" in said and "document(s)" not in said


def test_a_list_that_is_gone_after_this_run_read_it_stops_the_run(opened, run, monkeypatch, capsys):
    page, at = two(opened)
    take = site.download_document

    def then_gone(*a, **kw):
        got = take(*a, **kw)
        at[ADDRESS["bank"]] = HOME
        page.goto(site.BASE + "/OnlineBanking/summary")
        return got
    monkeypatch.setattr(site, "download_document", then_gone)
    with pytest.raises(ListNotRead):
        run(page, "--all", pages=BOTH)
    assert len(pdfs(run)) == 1 and "goes on without" not in capsys.readouterr().out


def test_a_page_that_asks_to_sign_in_stops(opened, run, capsys):
    page = both(opened, **{"/statements-and-documents/statements": "<input type=password>"})
    with pytest.raises(SystemExit):
        run(page, "--all", pages=BOTH)
    assert "sign-in page" in capsys.readouterr().out


def test_every_reason_reaches_the_failure_file_in_words():
    """A word off PaperPull's fixed list is written as its shape, so a reason
    holding one would not say which check failed."""
    words = words_for("Santander Bank", site)
    tree = ast.parse(Path(site.__file__).read_text(encoding="utf-8"))
    said = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str) and re.fullmatch(r"[a-z]+( [a-z]+){3,}", n.value)}
    assert {"the mortgage list has a picker", "several next page controls"} <= said
    for reason in said - {"save the statement"}:
        if "'" not in reason:
            assert shape_tree(failure._step(reason), words, full_list=True) == reason


def test_diagnose_describes_the_icons_and_arrows_without_the_account(opened, run):
    page = opened(bank_html())
    assert run(page, "--diagnose") == 0
    assert page.evaluate("window.turns") == 0
    text = "".join(p.read_text(encoding="utf-8") for p in (run.out / "Diagnostics").glob("*.json"))
    assert '"rows_with_one_pdf": 20' in text and "below_the_list" in text
    assert "4821" not in text and not re.search(r"SIMPLY", text, re.I)


def test_a_documents_folder_by_account_in_lowercase(opened, run, tmp_path, monkeypatch):
    """The layout its first owner chose, kept working through a Move."""
    page = opened(page_html())
    assert run(page, "--pilot", "--max-docs", "1") == 0
    cfg = tmp_path / "config.json"
    conf = json.loads(cfg.read_text(encoding="utf-8"))
    conf.update(documents_dir=str(tmp_path / "docs" / "santander"), kind_folders=False,
                filename_pattern="{account}/{kind}/{year}/{date:yyyy-mm-dd}-santander-{account}",
                account_aliases={"Mortgage": "mortgage", "Checking and Savings": "checking-savings"},
                kind_aliases={"Statement": "statements", "Tax Document": "tax-forms",
                              "Other Document": "other-documents"})
    cfg.write_text(json.dumps(conf), encoding="utf-8")
    assert run(opened(bank_html(statements(2))), "--all") == 0
    assert run(page, "--rename", "--apply") == 0
    monkeypatch.setenv("PAPERPULL_MOVE_DOCUMENTS", "1")
    assert run(page, "--rename", "--apply") == 0
    root = tmp_path / "docs" / "santander"
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*.pdf")) == [
        "checking-savings/statements/2026/2026-11-01-santander-checking-savings.pdf",
        "checking-savings/statements/2026/2026-12-01-santander-checking-savings.pdf",
        "mortgage/statements/2026/2026-11-30-santander-mortgage.pdf"]
    monkeypatch.delenv("PAPERPULL_MOVE_DOCUMENTS")
    assert run(page, "--pilot", "--max-docs", "1") == 0
    assert page.evaluate("window.clicks") == ["900000003"]
    # Its files deleted, only --redownload brings one back, under the new name.
    for pdf in root.rglob("*.pdf"):
        pdf.unlink()
    assert run(page, "--pilot", "--max-docs", "1", "--redownload") == 0
    monkeypatch.setenv("PAPERPULL_MOVE_DOCUMENTS", "1")
    assert run(page, "--rename", "--apply") == 0
    assert [p.relative_to(root).as_posix() for p in root.rglob("*.pdf")] == [
        "mortgage/statements/2026/2026-11-30-santander-mortgage.pdf"]


def test_a_run_takes_checking_and_savings_before_the_mortgage(opened, run, capsys):
    """The mortgage's documents come from another host, so nothing is opened
    after them, and a sign-out there cannot cost the page after it."""
    page, _ = two(opened)
    assert run(page, "--discover", pages=BOTH) == 0
    said = capsys.readouterr().out
    assert said.index("Checking and Savings:") < said.index("Mortgage:")
    page.goto(site.BASE + "/OnlineBanking/summary")
    openings(page)
    assert run(page, "--all", pages=BOTH) == 0
    opened_in = openings(page)
    assert opened_in[0] == "bank" and opened_in[-1] == "mortgage" and len(pdfs(run)) == 5
