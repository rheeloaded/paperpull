"""Santander Bank's checking and savings statements, twenty a page with two
icons a row, in a real offline Chromium. Invented statements only."""
import ast
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_santanderus import (browser, opened, page_html, pdf_of, quick, run,  # noqa: E402,F401
                              site)
import santanderus_docs as docs  # noqa: E402
from paperpull_core import failure, pressing  # noqa: E402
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
    assert asked == [(address, 0, False)]


def test_a_tab_of_another_site_is_refused_and_named(opened, tmp_path):
    page = opened(bank_html(statements(2)))
    page.evaluate("() => { window.deliver = n => { window.open('https://vendor.invalid/v/' + n); }; }")
    with pytest.raises(pressing.NoAnswer) as stop:
        site.download_document(page, "DD Combined Statement", "2026-12-01", tmp_path / "s.pdf",
                               listed_account=ACCOUNT)
    assert "vendor.invalid" in stop.value.lines[0] and stop.value.facts["off_site"] == 1
    assert not any("vendor.invalid" in url for url in page.context.asked)
    assert not (tmp_path / "s.pdf").exists()


COVER = ("const d = document.createElement('div'); d.setAttribute('role', 'status');"
         " d.textContent = 'In progress...'; d.className = 'cover';"
         " d.style = 'position:fixed;inset:0;background:#fffa'; document.body.append(d);")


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


def test_a_list_left_out_does_not_stop_the_other(opened, run):
    loans = "<select><option>Loan *1111</option><option>Loan *2222</option></select>"
    page = both(opened, **{"/mortgages/statements/loans-tax-forms": page_html(extra=loans)})
    with pytest.raises(SystemExit):
        run(page, "--all", "--start-date", "2026-11-01", pages=BOTH)
    assert len(list((run.out / "Statements").iterdir())) == 2


def test_a_page_with_no_list_stops_and_says_which_setting(opened, run, capsys):
    page = both(opened, **{"/mortgages/statements/loans-tax-forms": HOME})
    with pytest.raises(SystemExit):
        run(page, "--all", pages=BOTH)
    assert "statement_pages" in capsys.readouterr().out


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
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*.pdf")) == [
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
    assert [str(p.relative_to(root)) for p in root.rglob("*.pdf")] == [
        "mortgage/statements/2026/2026-11-30-santander-mortgage.pdf"]
