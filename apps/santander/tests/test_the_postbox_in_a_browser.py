"""The Openbank Postbox as Santander 1Plus Visa Card shows it, in a real
offline Chromium, with invented rows, cards and PDFs.

The page is served at https://meine.openbank.de/olb/#/communications/postbox by a route,
so nothing leaves the machine. Each row's download button makes a PDF from
a blob of the page's own origin, as the portal does, and the PDF carries
the masked card of its row in its metadata, so a test can say which row's
document was saved."""
import base64
import io
import json
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import santander_site as site  # noqa: E402
from paperpull_core import intake, run_reporting  # noqa: E402

POSTBOX_URL = "https://meine.openbank.de/olb/#/communications/postbox"
OWNER = "Dana Beispiel"
# Invented masked cards, the shape the portal shows.
CARD_A = "**** **** **** 4821"
CARD_B = "**** **** **** 7350"
PRODUCT = "1Plus Visa Card"


def pdf_of(marker: str) -> str:
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Subject": marker})
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode()


def row(title, mask, key, product=PRODUCT, cls=""):
    return (
        f'<li class="postboxItem__wrapper___r1 {cls}" data-key="{key}">'
        f'<p class="postboxItem__title___t1">{title}</p>'
        f'<div class="postboxItem__alephPostboxProductName___p1">{product}</div>'
        f'<div class="postboxItem__alephPostboxIBAN___i1">{mask}</div>'
        f'<div class="postboxItem__downloadIcon___d1"><button aria-label="">'
        f'<svg width="16" height="16"></svg></button></div></li>')


def group(date, *rows):
    return (f'<div class="postboxDateWrapper__group___g1">'
            f'<p class="postboxDateWrapper__date___dt">{date}</p><ul>{"".join(rows)}</ul></div>')


def page_html(groups, pdfs, extra="", active="Alle Dokumente", outside=""):
    tabs = "".join(
        f'<li class="{"postboxNavigation__isActive___a1" if name == active else "x"}">'
        f'<button>{name}</button></li>'
        for name in ("Alle Dokumente", "Ungelesen", "Mitteilungen"))
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Openbank</title></head><body>
<header><p>Willkommen, {OWNER}</p></header>
<main><div class="MainPage__postboxMainWrapper___m1">
<ul class="postboxNavigation__wrapper___n1">{tabs}</ul>
<div id="groups">{"".join(groups)}</div>{extra}
</div>{outside}</main>
<script>
window.PDFS = {json.dumps(pdfs)};
window.clicks = [];
document.addEventListener('click', event => {{
  const button = event.target.closest('div[class*="postboxItem__downloadIcon___"] > button');
  if (!button) return;
  const key = button.closest('li').dataset.key;
  window.clicks.push(key);
  if (window.deliver) return window.deliver(key);
  const bytes = Uint8Array.from(atob(window.PDFS[key]), c => c.charCodeAt(0));
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([bytes], {{type: 'application/pdf'}}));
  link.download = 'Dokument.pdf';
  document.body.append(link);
  link.click();
  link.remove();
}});
</script></body></html>"""


TWO_CARDS = [
    group("15.11.2026",
          row("Kreditkartenabrechnung", CARD_A, "a-nov"),
          row("Kreditkartenabrechnung", CARD_B, "b-nov")),
    group("15.10.2026",
          row("Kreditkartenabrechnung", CARD_A, "a-oct")),
]
PDFS = {"a-nov": pdf_of("card A november"), "b-nov": pdf_of("card B november"),
        "a-oct": pdf_of("card A october"), "chg": pdf_of("terms"),
        "big": pdf_of("big")}


REAL_SETTLE_MS = getattr(site, "SETTLE_MS", 1000)


@pytest.fixture(autouse=True)
def short_settle(monkeypatch):
    """The fixture Postbox is drawn at once, so its rows need hold still only
    briefly. The test of a list arriving in two steps keeps the real pause."""
    monkeypatch.setattr(site, "SETTLE_MS", 300, raising=False)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch(args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture
def open_postbox(browser):
    """open_postbox(groups, extra="", active=...) gives a tab on the Postbox."""
    contexts = []

    def opened(groups=TWO_CARDS, extra="", active="Alle Dokumente", outside=""):
        context = browser.new_context(accept_downloads=True)
        contexts.append(context)
        page = context.new_page()
        html = page_html(groups, PDFS, extra, active, outside)

        def answer(route):
            url = route.request.url
            if url.startswith("https://elsewhere.invalid/"):
                # A PDF from another host, sent as an attachment, so the
                # browser downloads it and the tab stays on the Postbox.
                route.fulfill(status=200, body=base64.b64decode(PDFS["a-nov"]),
                              headers={"Content-Type": "application/pdf",
                                       "Content-Disposition": 'attachment; filename="Dokument.pdf"'})
            else:
                route.fulfill(content_type="text/html", body=html)

        page.route("**/*", answer)
        page.goto(POSTBOX_URL)
        return page

    yield opened
    for context in contexts:
        context.close()


# -- listing ----------------------------------------------------------------

def test_every_row_is_listed_with_its_date_title_and_card(open_postbox):
    docs = site.collect_documents(open_postbox())
    assert docs == [
        {"title": "Kreditkartenabrechnung", "date": "2026-11-15", "account": f"{PRODUCT} {CARD_A}"},
        {"title": "Kreditkartenabrechnung", "date": "2026-11-15", "account": f"{PRODUCT} {CARD_B}"},
        {"title": "Kreditkartenabrechnung", "date": "2026-10-15", "account": f"{PRODUCT} {CARD_A}"},
    ]


def test_a_period_filter_keeps_only_its_dates(open_postbox):
    docs = site.collect_documents(open_postbox(), keep=lambda date: date < "2026-11-01")
    assert [d["date"] for d in docs] == ["2026-10-15"]


def test_another_tab_selected_stops_the_list(open_postbox):
    with pytest.raises(site.ListStopped, match="Alle Dokumente"):
        site.collect_documents(open_postbox(active="Ungelesen"))


def test_a_checked_filter_stops_the_list(open_postbox):
    page = open_postbox(extra='<label><input type="checkbox" checked> Kreditkarte</label>')
    with pytest.raises(site.ListStopped, match="filter"):
        site.collect_documents(page)


def test_a_date_in_another_form_stops_the_list(open_postbox):
    page = open_postbox([group("2026-11-15", row("Kreditkartenabrechnung", CARD_A, "a-nov"))])
    with pytest.raises(site.ListStopped, match="date format"):
        site.collect_documents(page)


def test_a_row_without_its_download_button_stops_the_list(open_postbox):
    page = open_postbox()
    page.evaluate("document.querySelector('li[data-key=\"b-nov\"] button').remove()")
    with pytest.raises(site.ListStopped, match="PDF button"):
        site.collect_documents(page)


def test_two_rows_of_one_identity_stop_the_list(open_postbox):
    page = open_postbox([group("15.11.2026",
                               row("Kreditkartenabrechnung", CARD_A, "a-nov"),
                               row("Kreditkartenabrechnung", CARD_A, "a-oct"))])
    with pytest.raises(site.ListStopped, match="same date, title and product"):
        site.collect_documents(page)


def test_a_signed_out_tab_stops_as_signed_out(open_postbox):
    page = open_postbox()
    page.goto("https://meine.openbank.de/olb/")
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)


# -- pagination -------------------------------------------------------------

@pytest.mark.parametrize("extra", [
    '<button type="button">Mehr anzeigen</button>',
    '<button type="button">Weitere Dokumente laden</button>',
    '<a href="#/postbox?page=2">Nächste Seite</a>',
    '<nav class="Pagination__wrapper___p9"><button>1</button><button>2</button></nav>',
    '<nav aria-label="Seitennavigation"><button>2</button></nav>',
    '<button type="button">Mehr</button>',
    '<button type="button">Weitere Dokumente</button>',
    '<button type="button">Ältere Dokumente</button>',
    '<button type="button">Alle anzeigen</button>',
    '<button type="button">Mehr anzeigen (12)</button>',
    '<a href="#/postbox">Weitere Dokumente laden (40)</a>',
])
def test_a_postbox_with_more_rows_behind_a_control_stops_the_list(open_postbox, extra):
    """This app presses no show-more or page control, so a Postbox showing
    one is not read whole, and the run must not call it whole."""
    with pytest.raises(site.ListStopped, match="not read whole"):
        site.collect_documents(open_postbox(extra=extra))


@pytest.mark.parametrize("outside", [
    '<nav class="Pagination__wrapper___p9"><button>2</button></nav>',
    '<button type="button">Mehr anzeigen</button>',
])
def test_a_further_page_control_just_outside_the_postbox_stops_the_list(open_postbox, outside):
    with pytest.raises(site.ListStopped, match="not read whole"):
        site.collect_documents(open_postbox(outside=outside))


@pytest.mark.parametrize("label", [
    "Weitere Informationen", "Mehr erfahren", "Weitere Aktionen", "Mehr Optionen",
    "Weitere Produkte", "Weiter",
])
@pytest.mark.parametrize("where", ["postbox", "outside"])
def test_an_ordinary_control_of_the_page_is_not_a_further_page(open_postbox, label, where):
    """A banner, a help link or a menu beside the list says nothing of a
    further page, so it must not stop every run."""
    control = f'<button type="button">{label}</button>'
    page = (open_postbox(extra=control) if where == "postbox"
            else open_postbox(outside=control))
    assert len(site.collect_documents(page)) == 3


@pytest.mark.parametrize("label", ["Mehr anzeigen", "Weitere Dokumente", "Mehr", "Mehr Optionen"])
def test_a_control_inside_a_document_row_is_not_a_further_page(open_postbox, label):
    """A row's own overflow menu belongs to that document, not to the list."""
    page = open_postbox()
    page.evaluate("""label => {
      for (const row of document.querySelectorAll('li[data-key]')) {
        const menu = document.createElement('button');
        menu.type = 'button';
        menu.textContent = label;
        row.append(menu);
      }
    }""", label)
    assert len(site.collect_documents(page)) == 3


@pytest.mark.parametrize("label", [
    "Mehr Dokumente", "Weitere Nachrichten", "Ältere Einträge", "Weitere Seiten",
    "Weitere Mitteilungen anzeigen", "Mehr (5)", "Ältere Dokumente laden (40)",
])
def test_more_document_words_stop_the_list(open_postbox, label):
    with pytest.raises(site.ListStopped, match="not read whole"):
        site.collect_documents(open_postbox(extra=f'<button type="button">{label}</button>'))


def test_the_tab_named_alle_dokumente_is_not_a_further_page(open_postbox):
    """The Postbox's own tabs, Alle Dokumente among them, stand beside every
    list and say nothing of a further page."""
    assert len(site.collect_documents(open_postbox())) == 3


def test_a_hidden_show_more_control_is_not_a_further_page(open_postbox):
    page = open_postbox(extra='<button type="button" hidden>Mehr anzeigen</button>')
    assert len(site.collect_documents(page)) == 3


# -- identity ---------------------------------------------------------------

def test_each_card_gets_its_own_rows_pdf_on_the_same_day(open_postbox, tmp_path):
    page = open_postbox()
    docs = site.collect_documents(page)
    for doc, marker in ((docs[1], b"card B november"), (docs[0], b"card A november"),
                        (docs[2], b"card A october")):
        out = tmp_path / f"{doc['account'][-4:]}-{doc['date']}.pdf"
        assert site.download_document(page, doc["title"], doc["date"], out,
                                      account=doc["account"])
        assert marker in out.read_bytes()
    assert page.evaluate("window.clicks") == ["b-nov", "a-nov", "a-oct"]


def test_a_row_gone_since_the_list_is_never_replaced_by_its_neighbour(open_postbox, tmp_path):
    page = open_postbox()
    docs = site.collect_documents(page)
    page.evaluate("document.querySelector('li[data-key=\"b-nov\"]').remove()")
    out = tmp_path / "b.pdf"
    with pytest.raises(site.ListStopped, match="no longer"):
        site.download_document(page, docs[1]["title"], docs[1]["date"], out,
                               account=docs[1]["account"])
    assert not out.exists()
    assert page.evaluate("window.clicks") == []


def test_a_row_moved_to_another_day_is_not_taken(open_postbox, tmp_path):
    page = open_postbox()
    page.evaluate("""() => {
      const row = document.querySelector('li[data-key="a-oct"]');
      row.closest('div').querySelector('p').textContent = '16.10.2026';
    }""")
    out = tmp_path / "a.pdf"
    with pytest.raises(site.ListStopped):
        site.download_document(page, "Kreditkartenabrechnung", "2026-10-15", out,
                               account=f"{PRODUCT} {CARD_A}")
    assert page.evaluate("window.clicks") == []


# -- what is delivered ------------------------------------------------------

def test_a_download_from_another_host_is_refused(open_postbox, tmp_path):
    page = open_postbox()
    page.evaluate("window.deliver = () => { location.href = 'https://elsewhere.invalid/Dokument.pdf'; }")
    out = tmp_path / "a.pdf"
    with pytest.raises(site.ListStopped, match="did not deliver a Postbox PDF"):
        site.download_document(page, "Kreditkartenabrechnung", "2026-11-15", out,
                               account=f"{PRODUCT} {CARD_A}")
    assert not out.exists()


def test_a_download_not_named_as_a_pdf_is_refused(open_postbox, tmp_path):
    page = open_postbox()
    page.evaluate("""window.deliver = () => {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob(['<html></html>'], {type: 'text/html'}));
      link.download = 'Dokument.html';
      document.body.append(link); link.click();
    }""")
    out = tmp_path / "a.pdf"
    with pytest.raises(site.ListStopped, match="did not deliver a Postbox PDF"):
        site.download_document(page, "Kreditkartenabrechnung", "2026-11-15", out,
                               account=f"{PRODUCT} {CARD_A}")
    assert not out.exists()


def test_an_oversized_download_is_refused_and_leaves_no_file(open_postbox, tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", 64)
    page = open_postbox()
    out = tmp_path / "a.pdf"
    with pytest.raises(intake.TooLarge):
        site.download_document(page, "Kreditkartenabrechnung", "2026-11-15", out,
                               account=f"{PRODUCT} {CARD_A}")
    assert not out.exists()


@pytest.mark.parametrize("title, left", [
    ("Änderung der Bedingungen", True),
    ("Bestätigung Kartenbestellung", True),
    ("Kreditkartenabrechnung", False),
])
def test_a_title_that_reads_like_an_account_action_is_left_alone(title, left):
    """Decided before any download, from the title alone, so a download
    raises nothing but a stop (test_every_app_stops_when_its_list_stops_while_it_downloads)."""
    assert site.leaves_alone(title) is left


def test_a_download_asked_for_a_title_left_alone_presses_nothing_and_stops(open_postbox, tmp_path):
    """The run never asks, as it decides first. Asked anyway, the download
    stops rather than press the row."""
    page = open_postbox([group("20.11.2026",
                               row("Änderung der Bedingungen", "", "chg", product=""))])
    out = tmp_path / "c.pdf"
    with pytest.raises(site.ListStopped):
        site.download_document(page, "Änderung der Bedingungen", "2026-11-20", out)
    assert page.evaluate("window.clicks") == []
    assert not out.exists()


def test_no_download_raises_anything_but_a_stop_for_a_title():
    assert not hasattr(site, "LeftAlone")


# -- whole runs -------------------------------------------------------------

@pytest.fixture
def in_a_terminal(monkeypatch):
    monkeypatch.delenv(run_reporting.MARK_ENV, raising=False)


@pytest.fixture
def run(tmp_path, monkeypatch, in_a_terminal):
    """run(page, *args) runs the app against `page`, as a person would."""
    import santander_docs

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": OWNER, "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "min_pdf_bytes": 100, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")

    def running(page, *args):
        monkeypatch.setattr(santander_docs.App, "page", lambda self: page)
        return santander_docs.main([*args, "--config", str(cfg)])

    running.out = tmp_path / "out"
    return running


def saved(out):
    return sorted(p.read_bytes() for p in out.rglob("*.pdf"))


def test_discover_opens_postbox_from_the_dashboard(open_postbox, run):
    page = open_postbox()
    page.goto("https://meine.openbank.de/olb/#/dashboard")
    page.evaluate("""() => {
      const groups = document.querySelector('#groups');
      groups.hidden = true;
      window.addEventListener('hashchange', () => {
        setTimeout(() => { groups.hidden = false; }, 250);
      }, {once: true});
    }""")
    watch_every_press(page)
    assert run(page, "--discover") == 0
    assert page.url == POSTBOX_URL
    assert page.evaluate("window.clicks") == []
    assert page.evaluate("window.others") == []


def test_open_postbox_leaves_the_sign_in_page_alone(open_postbox):
    page = open_postbox()
    page.goto(site.URLS["login"])
    with pytest.raises(site.SessionExpired):
        site.open_postbox(page)
    assert page.url == site.URLS["login"]


def test_a_whole_run_saves_each_document_once_and_a_second_run_none(open_postbox, run):
    page = open_postbox()
    assert run(page, "--all", "--yes") == 0
    assert len(saved(run.out)) == 3
    assert run(page, "--all", "--yes") == 0
    assert sorted(page.evaluate("window.clicks")) == ["a-nov", "a-oct", "b-nov"]


def test_resume_after_a_stop_takes_only_what_is_left(open_postbox, run, monkeypatch):
    import santander_docs
    page = open_postbox()
    taken = []

    def stop_after_the_first(self, factor=1.0):
        taken.append(1)
        raise KeyboardInterrupt

    monkeypatch.setattr(santander_docs.App, "_delay", stop_after_the_first)
    assert run(page, "--all", "--yes") == 130
    assert len(saved(run.out)) == 1
    monkeypatch.setattr(santander_docs.App, "_delay", lambda self, factor=1.0: None)
    assert run(page, "--resume") == 0
    assert len(saved(run.out)) == 3
    clicks = page.evaluate("window.clicks")
    assert len(clicks) == 3 and len(set(clicks)) == 3


def test_a_list_that_stops_mid_run_is_not_called_whole_by_resume(open_postbox, run):
    """The second card's row goes once the first PDF is taken. The run
    stops, a Resume carries on with what is left, and still says the list
    was not read to its end."""
    page = open_postbox()
    page.evaluate("""() => {
      const first = window.clicks.push.bind(window.clicks);
      window.clicks.push = key => {
        const n = first(key);
        if (n === 1) document.querySelector('li[data-key="b-nov"]').remove();
        return n;
      };
    }""")
    with pytest.raises(SystemExit):
        run(page, "--all", "--yes")
    assert len(saved(run.out)) == 1
    page.reload()
    with pytest.raises(SystemExit):
        run(page, "--resume")
    assert len(saved(run.out)) == 3
    assert sorted(page.evaluate("window.clicks")) == ["a-oct", "b-nov"]
    # A run that lists reads it whole again and takes nothing twice.
    assert run(page, "--all", "--yes") == 0
    assert sorted(page.evaluate("window.clicks")) == ["a-oct", "b-nov"]


def test_a_document_left_alone_does_not_stop_the_documents_after_it(open_postbox, run):
    page = open_postbox([
        group("20.11.2026", row("Änderung der Bedingungen", "", "chg", product="")),
        *TWO_CARDS])
    assert run(page, "--all", "--yes") == 0
    assert len(saved(run.out)) == 3
    assert "chg" not in page.evaluate("window.clicks")


def test_a_document_left_for_a_download_by_hand_is_said_on_every_run_and_fails_none(
        open_postbox, run, capsys):
    page = open_postbox([
        group("20.11.2026", row("Änderung der Bedingungen", "", "chg", product="")),
        *TWO_CARDS])
    assert run(page, "--all", "--yes") == 0
    capsys.readouterr()
    assert run(page, "--all", "--yes") == 0
    said = capsys.readouterr().out
    assert "by hand" in said
    assert "chg" not in page.evaluate("window.clicks")
    # Resume says it as well, and still fails nothing.
    capsys.readouterr()
    assert run(page, "--resume") == 0
    assert "by hand" in capsys.readouterr().out


def test_diagnose_counts_rows_that_look_unread_and_keeps_no_text(open_postbox, run):
    page = open_postbox([
        group("15.11.2026",
              row("Kreditkartenabrechnung", CARD_A, "a-nov", cls="postboxItem__isUnread___u1"),
              row("Kreditkartenabrechnung", CARD_B, "b-nov")),
        group("15.10.2026",
              row("Kreditkartenabrechnung", CARD_A, "a-oct").replace(
                  '<p class="postboxItem__title___t1">',
                  '<span aria-label="Ungelesen"></span><p class="postboxItem__title___t1">')),
    ])
    run(page, "--diagnose")
    report_file = run.out / "Diagnostics" / "diagnose-documents.json"
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["unread_rows"] == {"rows": 3, "unread": 2}
    text = report_file.read_text(encoding="utf-8")
    for private in ("4821", "7350", "Dana", "Beispiel"):
        assert private not in text
    assert page.evaluate("window.clicks") == []


def test_the_failure_file_holds_no_card_title_or_name_of_the_page(open_postbox, run):
    page = open_postbox()
    page.evaluate("""() => {
      const first = window.clicks.push.bind(window.clicks);
      window.clicks.push = key => {
        const n = first(key);
        document.querySelector('li[data-key="b-nov"]')?.remove();
        return n;
      };
    }""")
    with pytest.raises(SystemExit):
        run(page, "--all", "--yes")
    files = list((run.out / "Diagnostics").glob("*"))
    assert files, "no failure file was written"
    text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files if p.is_file())
    for private in ("4821", "7350", "Dana", "Beispiel"):
        assert private not in text


def test_the_help_says_no_command_is_unbuilt():
    import santander_docs
    assert "not built" not in santander_docs.build_parser().format_help()


# -- the run opens the Postbox itself (#291) ---------------------------------

DASHBOARD_URL = "https://meine.openbank.de/olb/#/dashboard"


def on_the_dashboard(page, on_arrival=""):
    """Moves the Postbox tab to the signed-in dashboard, with the Postbox's
    groups hidden, and runs `on_arrival` once the tab is sent back to it."""
    page.goto(DASHBOARD_URL)
    page.evaluate("""script => {
      document.querySelector('#groups').hidden = true;
      window.addEventListener('hashchange', () => { (0, eval)(script); }, {once: true});
    }""", on_arrival)
    return page


def test_a_postbox_whose_groups_arrive_in_two_steps_is_read_whole(open_postbox, monkeypatch):
    """The portal may draw one date group before the rest. A list read at the
    first group would be called whole with documents missing."""
    monkeypatch.setattr(site, "SETTLE_MS", REAL_SETTLE_MS, raising=False)
    page = on_the_dashboard(open_postbox(), """
      const groups = document.querySelector('#groups');
      const later = groups.lastElementChild;
      later.hidden = true;
      setTimeout(() => { groups.hidden = false; }, 150);
      setTimeout(() => { later.hidden = false; }, 600);
    """)
    site.open_postbox(page)
    assert [d["date"] for d in site.collect_documents(page)] == [
        "2026-11-15", "2026-11-15", "2026-10-15"]


def test_a_navigation_tab_drawn_late_is_not_read_as_another_tab(open_postbox, monkeypatch):
    # The real pause, so the tabs drawn 150 ms after the groups are well
    # inside it however slow the browser is.
    monkeypatch.setattr(site, "SETTLE_MS", REAL_SETTLE_MS, raising=False)
    page = on_the_dashboard(open_postbox(), """
      const tabs = document.querySelector('ul[class*="postboxNavigation__wrapper___"]');
      const parent = tabs.parentNode;
      tabs.remove();
      setTimeout(() => { parent.prepend(tabs); }, 300);
      setTimeout(() => { document.querySelector('#groups').hidden = false; }, 150);
    """)
    site.open_postbox(page)
    assert len(site.collect_documents(page)) == 3


def test_a_postbox_that_turns_into_the_sign_in_form_stops_as_signed_out(open_postbox):
    """A session that ran out shows the sign-in form where the Postbox was
    asked for. That is said as a sign-in, soon, not as an empty Postbox or
    a filter after the whole wait."""
    page = on_the_dashboard(open_postbox(), """
      setTimeout(() => {
        const form = document.createElement('form');
        form.innerHTML = '<input type="password" name="pin">';
        document.body.append(form);
      }, 200);
    """)
    site.open_postbox(page)
    with pytest.raises(site.SessionExpired, match="Sign in"):
        site.collect_documents(page)


def test_groups_that_never_come_stop_the_list_within_the_bound(open_postbox, monkeypatch):
    monkeypatch.setattr(site, "POSTBOX_WAIT_MS", 1500)
    page = on_the_dashboard(open_postbox())
    site.open_postbox(page)
    with pytest.raises(site.ListStopped, match="No dated document groups"):
        site.collect_documents(page)


def test_the_postbox_address_is_checked_before_the_tab_is_sent(open_postbox, monkeypatch):
    page = on_the_dashboard(open_postbox())
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    monkeypatch.setitem(site.URLS, "postbox",
                        "https://meine.openbank.de.elsewhere.invalid/olb/#/communications/postbox")
    with pytest.raises(site.ListStopped):
        site.open_postbox(page)
    assert page.url == DASHBOARD_URL
    assert asked == []


def test_a_code_prompt_on_the_dashboard_is_left_as_it_is(open_postbox):
    page = on_the_dashboard(open_postbox())
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<p>Bitte TAN eingeben</p>')")
    with pytest.raises(site.ListStopped, match="prompt"):
        site.open_postbox(page)
    assert page.url == DASHBOARD_URL


def test_a_tab_already_on_the_postbox_is_not_sent_anywhere(open_postbox):
    page = open_postbox()
    page.evaluate("window.stayed = true")
    site.open_postbox(page)
    assert page.url == POSTBOX_URL
    assert page.evaluate("window.stayed") is True


def test_a_postbox_opened_on_another_tab_says_to_choose_alle_dokumente_and_presses_nothing(
        open_postbox, run, capsys):
    page = on_the_dashboard(open_postbox(active="Ungelesen"), """
      document.querySelector('#groups').hidden = false;
    """)
    page.evaluate("""() => document.addEventListener('click',
        event => window.clicks.push('pressed:' + event.target.textContent), true)""")
    with pytest.raises(SystemExit):
        run(page, "--discover")
    assert "Alle Dokumente" in capsys.readouterr().out
    assert page.url == POSTBOX_URL
    assert page.evaluate("window.clicks") == []


def watch_every_press(page):
    """Every press anywhere on the page that is not a row's download button
    goes into window.others, caught before the page's own handlers. The
    fixture's own script clicks a blob link to hand over each PDF, which is
    no press of the run's, so only a trusted (input) click counts."""
    page.evaluate("""() => {
      window.others = [];
      document.addEventListener('click', event => {
        if (event.isTrusted
            && !event.target.closest('div[class*="postboxItem__downloadIcon___"]'))
          window.others.push(event.target.tagName + ':' + event.target.textContent);
      }, true);
    }""")


def test_a_whole_run_from_the_dashboard_presses_only_download_buttons(open_postbox, run):
    page = on_the_dashboard(open_postbox(), """
      setTimeout(() => { document.querySelector('#groups').hidden = false; }, 250);
    """)
    watch_every_press(page)
    assert run(page, "--all", "--yes") == 0
    assert len(saved(run.out)) == 3
    assert sorted(page.evaluate("window.clicks")) == ["a-nov", "a-oct", "b-nov"]
    assert page.evaluate("window.others") == []


def test_groups_first_seen_just_before_the_bound_still_get_their_pause(open_postbox, monkeypatch):
    """Groups that arrive late but whole are read, not called a list that
    kept changing."""
    monkeypatch.setattr(site, "POSTBOX_WAIT_MS", 1000)
    monkeypatch.setattr(site, "SETTLE_MS", 600, raising=False)
    page = on_the_dashboard(open_postbox(), """
      setTimeout(() => { document.querySelector('#groups').hidden = false; }, 800);
    """)
    site.open_postbox(page)
    assert len(site.collect_documents(page)) == 3


def stopped_after_the_first_document(page, run, monkeypatch):
    import santander_docs

    def stop(self, factor=1.0):
        raise KeyboardInterrupt

    monkeypatch.setattr(santander_docs.App, "_delay", stop)
    assert run(page, "--all", "--yes") == 130
    assert len(saved(run.out)) == 1
    monkeypatch.setattr(santander_docs.App, "_delay", lambda self, factor=1.0: None)


def test_resume_from_the_dashboard_opens_the_postbox_and_takes_the_rest(
        open_postbox, run, monkeypatch):
    page = open_postbox()
    stopped_after_the_first_document(page, run, monkeypatch)
    on_the_dashboard(page, "document.querySelector('#groups').hidden = false;")
    watch_every_press(page)
    assert run(page, "--resume") == 0
    assert page.url == POSTBOX_URL
    assert len(saved(run.out)) == 3
    assert page.evaluate("window.others") == []


def test_resume_from_a_signed_out_tab_says_to_sign_in_and_goes_nowhere(
        open_postbox, run, monkeypatch, capsys):
    page = open_postbox()
    stopped_after_the_first_document(page, run, monkeypatch)
    page.goto(site.URLS["login"])
    capsys.readouterr()
    try:
        run(page, "--resume")
    except SystemExit:
        pass
    assert "sign in" in capsys.readouterr().out.lower()
    assert page.url == site.URLS["login"]
    assert len(saved(run.out)) == 1


FULL_CARD = "4000 1234 5678 4821"


def test_no_card_number_of_the_pdf_or_the_row_reaches_a_name_a_record_or_a_line(
        open_postbox, run, capsys, monkeypatch):
    """The bank's PDF prints the whole card number, which is saved as the bank
    made it. Nothing else the run writes or says carries it, and a file's
    name carries not even the row's masked last four."""
    full = {key: pdf_of(f"card {FULL_CARD} {key}") for key in ("a-nov", "b-nov", "a-oct")}
    page = open_postbox()
    page.evaluate("pdfs => Object.assign(window.PDFS, pdfs)", full)
    on_the_dashboard(page, "document.querySelector('#groups').hidden = false;")
    assert run(page, "--all", "--yes") == 0
    captured = capsys.readouterr()
    said = captured.out + captured.err
    pdfs = list(run.out.rglob("*.pdf"))
    assert len(pdfs) == 3
    digits = FULL_CARD.replace(" ", "")
    for path in run.out.rglob("*"):
        assert "4821" not in path.name and "7350" not in path.name
        if path.is_file() and path.suffix.lower() != ".pdf":
            text = path.read_text(encoding="utf-8", errors="replace")
            assert FULL_CARD not in text and digits not in text, path.name
    assert FULL_CARD not in said and digits not in said
    assert "4821" not in said and "7350" not in said
    assert "Dana" not in said and "Beispiel" not in said
