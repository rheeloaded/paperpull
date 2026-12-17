"""Offline regression for row-bound downloads and unread messages."""
from io import BytesIO
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest
from playwright.sync_api import sync_playwright
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parents[1] / "core"))

import norisbank_docs
import norisbank_site as site


def row(key, *, unread=False):
    badge = '<div data-test="unreadBadge">Ungelesen</div>' if unread else ""
    return f"""
    <cirrus-file-row><db-list-row>
      <div class="file-row__title" data-test="name">Kontoauszug {key}</div>
      <div data-test="date">01.11.2026</div>
      {badge}
      <div data-test="menu"><button type="button" aria-expanded="false"
        aria-controls="menu-{key}" onclick="openMenu(this, '{key}')">Aktionen</button></div>
    </db-list-row></cirrus-file-row>"""


def test_run_downloads_only_the_read_row_from_its_own_menu(tmp_path, monkeypatch):
    document = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(document)
    pdf = document.getvalue().ljust(4000, b" ")
    requests = []
    html = """
    <meta charset="utf-8">
    <script>
    function openMenu(button, key) {
      button.setAttribute('aria-expanded', 'true');
      const menu = document.createElement('div');
      menu.setAttribute('role', 'menu');
      menu.id = button.getAttribute('aria-controls');
      const download = document.createElement('button');
      download.setAttribute('role', 'menuitem');
      download.textContent = 'Herunterladen';
      download.onclick = () => {
        window.location.href = '/document-' + key + '.pdf';
        button.setAttribute('aria-expanded', 'false');
        menu.remove();
      };
      menu.append(download);
      document.body.append(menu);
    }
    </script>
    """ + row("unread", unread=True) + row("read")

    def serve(route):
        if route.request.url.endswith(".pdf"):
            requests.append(route.request.url)
            return route.fulfill(body=pdf, headers={
                "Content-Type": "application/pdf",
                "Content-Disposition": "attachment; filename=statement.pdf",
            })
        return route.fulfill(content_type="text/html; charset=utf-8", body=html)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", serve)
            page.goto(site.BASE + "/#" + site.POSTBOX + "test")
            cfg = tmp_path / "config.json"
            cfg.write_text(json.dumps({
                "owner": "Example", "output_dir": str(tmp_path),
                "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
                "delay_min_seconds": 0, "delay_max_seconds": 0,
            }), encoding="utf-8")
            monkeypatch.setattr(norisbank_docs.App, "page", lambda self: page)
            assert norisbank_docs.main(["--config", str(cfg), "--discover"]) == 0
            assert requests == []
            arguments = ["--config", str(cfg), "--all", "--yes"]
            assert norisbank_docs.main(arguments) == 0
            assert norisbank_docs.main(arguments) == 0
            assert page.locator('[data-test="unreadBadge"]').count() == 1
        finally:
            browser.close()

    assert requests == [site.BASE + "/document-read.pdf"]
    assert len(list(tmp_path.rglob("*.pdf"))) == 1


def _page_with(playwright, html):
    browser = playwright.chromium.launch(args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
    ])
    page = browser.new_page()
    page.route("**/*", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body='<meta charset="utf-8">' + html))
    page.goto(site.BASE + "/#" + site.POSTBOX + "test")
    return browser, page


def test_a_postfach_showing_more_rows_is_not_read_whole():
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, row("read") + "<button>Mehr anzeigen</button>")
        try:
            with pytest.raises(site.ListStopped, match="not read whole"):
                site.list_documents(page)
        finally:
            browser.close()


def test_a_rows_own_menu_is_not_taken_for_more_rows():
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, row("one") + row("two"))
        try:
            assert len(site.list_documents(page)) == 2
        finally:
            browser.close()


def test_unread_and_alike_rows_are_counted_and_left():
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, row("a", unread=True) + row("b") + row("b"))
        try:
            assert site.collect_documents(page) == []
            assert site.left_aside() == {"unread": 1, "alike": 2}
        finally:
            browser.close()


def test_a_menu_button_under_another_label_is_never_pressed(tmp_path):
    html = row("read").replace(">Aktionen<", ">Konto schliessen<")
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, html)
        try:
            with pytest.raises(site.ListStopped, match="label"):
                site.download_document(page, "Kontoauszug read", "2026-11-01",
                                       tmp_path / "x.pdf")
            assert page.locator('[aria-expanded="true"]').count() == 0
        finally:
            browser.close()


@pytest.mark.parametrize(("enabled", "guard"), [
    (True, "row_menu_label_refused"),
    (False, "row_menu_unavailable"),
])
def test_first_row_stop_names_its_guard_in_the_failure_file(
        tmp_path, monkeypatch, enabled, guard):
    label = "Example private menu label"
    page = Mock(url=site.BASE + "/#" + site.POSTBOX)
    page.is_closed.return_value = False
    menu = page.locator.return_value.nth.return_value.locator.return_value
    menu.count.return_value = 1
    menu.is_visible.return_value = True
    menu.is_enabled.return_value = enabled
    menu.get_attribute.return_value = label
    monkeypatch.setattr(site, "list_documents", lambda page: [{
        "title": "Kontoauszug read", "date": "2026-11-01", "category": "",
        "account": "", "unread": False,
    }])
    monkeypatch.setattr(norisbank_docs.App, "page", lambda app: page)
    monkeypatch.setattr(norisbank_docs.App, "check_session", lambda app, page: None)
    press = Mock()
    monkeypatch.setattr(site.pressing, "click", press)

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path),
        "profile_dir": str(tmp_path / "profile"), "delay_min_seconds": 0,
        "delay_max_seconds": 0,
    }), encoding="utf-8")

    with pytest.raises(norisbank_docs.listing.ListNotRead):
        norisbank_docs.main(["--config", str(cfg), "--all", "--yes"])

    press.assert_not_called()
    (path,) = tmp_path.rglob("failure-all-*.json")
    payload = path.read_text(encoding="utf-8")
    report = json.loads(payload)
    assert report["step"] == "read the documents list"
    assert report["extra"] == {guard: True}
    assert label not in payload


ICON_MENU = (
    '<button class="db-button db-button--icon-only db-button--tertiary db-button--md" '
    'type="button" id="db-menu-button-6" aria-label="{label}" aria-expanded="false" '
    'aria-haspopup="menu" aria-controls="menu-read"><db-icon>more</db-icon></button>')


class _Pressed(Exception):
    pass


def _icon_row(button):
    html = row("read")
    start = html.index("<button")
    return html[:start] + button + html[html.index("</button>") + len("</button>"):]


def _press_attempt(tmp_path, monkeypatch, button):
    def press(page, locator, **kw):
        raise _Pressed
    monkeypatch.setattr(site.pressing, "click", press)
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, _icon_row(button))
        try:
            site.download_document(page, "Kontoauszug read", "2026-11-01", tmp_path / "x.pdf")
        finally:
            browser.close()


def test_an_icon_only_menu_button_named_by_its_aria_label_is_pressed(tmp_path, monkeypatch):
    with pytest.raises(_Pressed):
        _press_attempt(tmp_path, monkeypatch, ICON_MENU.format(label="Dokumentaktion Menü"))
    with pytest.raises(_Pressed):
        _press_attempt(tmp_path, monkeypatch, ICON_MENU.format(label="dokumentaktion menü"))


@pytest.mark.parametrize("button", [
    ICON_MENU.format(label="Konto Menü"),
    ICON_MENU.format(label="Dokumentaktion Menü extra"),
    ICON_MENU.format(label="Dokumentaktion Menü").replace(' aria-haspopup="menu"', ""),
    ICON_MENU.format(label="Dokumentaktion Menü").replace('"menu"', '"dialog"', 1),
])
def test_a_near_miss_icon_menu_button_is_refused(tmp_path, monkeypatch, button):
    with pytest.raises(site.ListStopped, match="label"):
        _press_attempt(tmp_path, monkeypatch, button)


def test_the_guard_takes_only_the_menu_labels():
    for label in ("Herunterladen", "Download", "Aktionen", "Dokumentaktionen",
                  "Dokumentaktion Menü", "dokumentaktion MENÜ"):
        assert site.is_safe_control(label), label
    for label in ("Kontoauszug", "Löschen", "Als gelesen markieren", "Überweisen", "",
                  "Konto Menü", "Menü", "Dokumentaktion", "Dokumentaktion Menüs"):
        assert not site.is_safe_control(label), label


def _guards():
    import re
    here = Path(__file__).resolve().parent.parent
    found = set()
    for name in ("norisbank_site.py", "norisbank_docs.py"):
        found |= set(re.findall(r'guard(?:: str)? ?= ?"([a-z_]+)"',
                                (here / name).read_text(encoding="utf-8")))
    return sorted(found)


def test_every_guard_is_found():
    # The default and the stops of both files, so a parametrized list that
    # came back short would not pass every key below by finding none.
    guards = _guards()
    assert "guard_not_named" in guards
    assert "multiple_postbox_tabs" in guards
    assert len(guards) >= 19


@pytest.mark.parametrize("guard", _guards())
def test_every_guard_reaches_the_failure_file_as_written(guard):
    # #294, a key the failure file's word filter does not know is written
    # with its letters hidden, and then names no check at all.
    from paperpull_core import failure, words
    kept = words.shape_tree(failure._only_safe({guard: True}),
                            words.words_for("norisbank"))
    assert kept == {guard: True}


# -- the run opens the mailbox itself, and the account in paths (#294) -------

SPA = """
<meta charset="utf-8">
<script>
window.opened = [];
function rows(count) {
  for (let i = document.querySelectorAll('cirrus-file-row').length; i < count; i++) {
    const unread = i === 0;
    document.body.insertAdjacentHTML('beforeend',
      '<cirrus-file-row><db-list-row onclick="window.opened.push(' + i + ')">' +
      '<div class="file-row__title" data-test="name">Kontoauszug ' + i + '</div>' +
      '<div data-test="date">01.11.2026</div>' +
      (unread ? '<div data-test="unreadBadge">Ungelesen</div>' : '') +
      '</db-list-row></cirrus-file-row>');
  }
}
function route() {
  if (!location.hash.startsWith('#/messages/postbox/dashboard')) return;
  setTimeout(() => rows(1), 300);
  setTimeout(() => rows(3), 800);
}
window.addEventListener('hashchange', route);
route();
</script>
"""


def _spa_page(playwright, start):
    browser = playwright.chromium.launch(args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
    ])
    page = browser.new_page()
    page.route("**/*", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body=SPA))
    page.goto(site.BASE + start)
    return browser, page


@pytest.mark.parametrize("start", ["/#/overview", "/olb/start#/overview"])
def test_a_tab_on_the_site_is_sent_to_the_mailbox_and_its_rows_are_waited_for(start):
    with sync_playwright() as playwright:
        browser, page = _spa_page(playwright, start)
        try:
            site.open_postbox(page)
            assert site.is_postbox(page)
            # The rows come in two steps and the list is read only when still.
            assert len(site.list_documents(page)) == 3
            # Nothing was pressed, and the unread row was not opened.
            assert page.evaluate("window.opened") == []
        finally:
            browser.close()


def test_a_tab_already_on_the_mailbox_is_not_sent_again():
    page = Mock(url=site.BASE + "/#" + site.POSTBOX + "x")
    site.open_postbox(page)
    page.goto.assert_not_called()


@pytest.mark.parametrize("address", [
    "https://example.test/#/overview",
    site.BASE + "/",
    site.BASE + "/#/login",
])
def test_a_tab_that_is_off_the_site_or_signed_out_is_never_moved(address):
    page = Mock(url=address)
    page.locator.return_value.count.return_value = 0
    with pytest.raises(site.ListStopped) as stopped:
        site.open_postbox(page)
    assert stopped.value.guard == "postbox_not_signed_in"
    page.goto.assert_not_called()


def test_a_tab_with_a_password_field_or_a_code_prompt_is_never_moved(monkeypatch):
    page = Mock(url=site.BASE + "/#/overview")
    page.title.return_value = ""
    page.locator.return_value.count.return_value = 1
    with pytest.raises(site.ListStopped):
        site.open_postbox(page)
    page.goto.assert_not_called()
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = "Bitte Bestätigungscode eingeben"
    with pytest.raises(site.ListStopped):
        site.open_postbox(page)
    page.goto.assert_not_called()


def test_a_mailbox_that_does_not_open_keeps_the_present_stop():
    page = Mock(url=site.BASE + "/#/overview")
    page.title.return_value = ""
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = ""
    page.goto.side_effect = RuntimeError("Example private text")
    with pytest.raises(site.ListStopped) as stopped:
        site.open_postbox(page)
    assert stopped.value.guard == "postbox_not_signed_in"
    assert "private" not in str(stopped.value)


def test_a_mailbox_that_shows_no_rows_ends_the_wait_at_its_deadline(monkeypatch):
    monkeypatch.setattr(site, "POSTBOX_WAIT_MS", 600)
    with sync_playwright() as playwright:
        browser, page = _page_with(playwright, "")
        try:
            page.goto(site.BASE + "/#/overview")
            site.open_postbox(page)
            with pytest.raises(site.ListStopped) as stopped:
                site.list_documents(page)
            assert stopped.value.guard == "no_visible_rows"
        finally:
            browser.close()


def test_a_list_that_keeps_growing_is_not_taken_for_whole(monkeypatch):
    monkeypatch.setattr(site, "POSTBOX_WAIT_MS", 600)
    monkeypatch.setattr(site, "SETTLE_MS", 5000)
    with sync_playwright() as playwright:
        browser, page = _spa_page(playwright, "/#/overview")
        try:
            with pytest.raises(site.ListStopped) as stopped:
                site.open_postbox(page)
            assert stopped.value.guard == "postbox_list_still_loading"
        finally:
            browser.close()


def test_the_run_opens_the_mailbox_for_discover(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path),
        "profile_dir": str(tmp_path / "profile"), "delay_min_seconds": 0,
        "delay_max_seconds": 0,
    }), encoding="utf-8")
    with sync_playwright() as playwright:
        browser, page = _spa_page(playwright, "/#/overview")
        try:
            monkeypatch.setattr(norisbank_docs.App, "page", lambda self: page)
            assert norisbank_docs.main(["--config", str(cfg), "--discover"]) == 0
            assert site.is_postbox(page)
            assert page.evaluate("window.opened") == []
        finally:
            browser.close()


# The account is part of a document's identity. Only its name in a path changes.
def _app(tmp_path, accounts, aliases=None):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path),
        "profile_dir": str(tmp_path / "profile"),
        "filename_pattern": "{account}/{date:yyyy-mm-dd} {summary}",
        **({"account_aliases": aliases} if aliases else {}),
    }), encoding="utf-8")
    (tmp_path / "discovery.json").write_text("{}", encoding="utf-8")
    app = norisbank_docs.App(norisbank_docs.build_parser().parse_args(["--config", str(cfg)]))
    for number, account in enumerate(accounts):
        app.discovery.update(str(number), {"account": account}, save=False)
    app._name_accounts()
    return app


def _folder(app, account):
    doc = norisbank_docs.Document(title="Kontoauszug", date="2026-11-01", summary="Kontoauszug",
                                  account=account)
    return build_name(doc).folder


def build_name(doc):
    return norisbank_docs.build_pdf_filename(doc.date, doc.summary, "", record=doc)


def test_the_currency_is_left_off_the_folder_and_the_identity_is_not(tmp_path):
    app = _app(tmp_path, ["Girokonto 1234 EUR"])
    doc = norisbank_docs.Document(title="Kontoauszug", date="2026-11-01",
                                  summary="Kontoauszug", account="Girokonto 1234 EUR")
    assert build_name(doc).folder == "Girokonto 1234"
    assert doc.key == "2026-11-01:Kontoauszug:Girokonto 1234 EUR:0"
    # A record read back from progress.json is named the same way, so Rename agrees.
    assert doc.to_dict()["account"] == "Girokonto 1234 EUR"


def test_accounts_that_differ_only_in_currency_keep_it(tmp_path):
    app = _app(tmp_path, ["Konto 1234 EUR", "Konto 1234 USD", "Girokonto 99 EUR"])
    assert _folder(app, "Konto 1234 EUR") == "Konto 1234 EUR"
    assert _folder(app, "Konto 1234 USD") == "Konto 1234 USD"
    assert _folder(app, "Girokonto 99 EUR") == "Girokonto 99"


def test_an_account_and_the_same_with_a_currency_are_not_mixed(tmp_path):
    app = _app(tmp_path, ["Konto 1234", "Konto 1234 EUR"])
    assert _folder(app, "Konto 1234") == "Konto 1234"
    assert _folder(app, "Konto 1234 EUR") == "Konto 1234 EUR"


def test_a_name_the_person_gave_an_account_wins(tmp_path):
    app = _app(tmp_path, ["Konto 1234 EUR"], aliases={"Konto 1234 EUR": "Mein Konto"})
    assert _folder(app, "Konto 1234 EUR") == "Mein Konto"


@pytest.mark.parametrize(("account", "shown"), [
    ("Girokonto 1234 EUR", "Girokonto 1234"),
    ("Konto CHF", "Konto"),
    ("EUR", "EUR"),
    ("Konto EURO", "Konto EURO"),
    ("Konto 1234EUR", "Konto 1234EUR"),
    ("Konto eur", "Konto eur"),
    ("Konto DKB", "Konto DKB"),
    ("", ""),
])
def test_only_a_currency_code_standing_alone_at_the_end_is_left_off(account, shown):
    from storage import without_currency
    assert without_currency(account) == shown
