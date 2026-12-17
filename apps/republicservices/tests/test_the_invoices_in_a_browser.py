"""Republic Services' invoice table and an invoice's own link, in a real
browser.

The page is made up in the shape the recording showed (#286). A custom
element with an open shadow root holds four tabs and their panels, the
third shown, holding a table whose rows each have the invoice number as
the only words of a link drawn as a button, then two cells of text. The
link opens a new tab at a presigned S3 address, which the browser here,
like the recorder's, also takes as a download. Every request is answered
by the test, nothing reaches a network, and every value is invented.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import republicservices_site as site  # noqa: E402
from paperpull_core import pressing  # noqa: E402
from paperpull_core.testkit import text_pdf  # noqa: E402

PAGE = "https://www.republicservices.com/billing"
BUCKET_HOST = "abc-docs-billing-123456789012-us-east-1.s3.us-east-1.amazonaws.com"
ROWS = [("0412-001234567", "03/15/2026", "$123.45"),
        ("0412-001234568", "02/15/2026", "$118.20"),
        ("0412-001234569", "01/15/2026", "$121.07")]


def pdf_url(number):
    return ("https://%s/pdfs/2026/March/2026_x_x12345678901_pdf_images2026/"
            "301234567890_%s_20260315.pdf?X-Amz-Algorithm=AWS4-HMAC-SHA256"
            "&X-Amz-Signature=0a1b2c&x-id=GetObject" % (BUCKET_HOST, number.replace("-", "")))


def page_html(rows=ROWS, extra="", hidden_rows=(), opens=None, header=True, payment=False):
    """`opens` maps an invoice number to the address its link opens, its
    own PDF address by default."""
    opens = opens or {}
    targets = {n: opens.get(n, pdf_url(n)) for n, *_ in list(rows) + list(hidden_rows)}

    def body(rs):
        return "".join(
            '<tr><td class="c"><a role="button" tabindex="0" data-n="%s">%s</a></td>'
            '<td class="c">%s</td><td class="c">%s</td></tr>' % (n, n, d, a)
            for n, d, a in rs)
    head = "<tr><th>Invoice</th><th>Date</th><th>Amount</th></tr>" if header else ""
    shadow = (
        '<h1>Billing</h1><h2>Account <span>Service</span></h2>'
        '<ul role="tablist"><li role="tab">Overview</li><li role="tab">Payments</li>'
        '<li role="tab">Invoices</li><li role="tab">Autopay</li></ul>'
        '<div role="tabpanel" hidden><table><tr><td><a role="button">Pay now</a></td></tr>'
        '</table></div>'
        '<div role="tabpanel" hidden><table>%s</table></div>'
        '<div role="tabpanel"><div><table>%s%s</table>%s</div></div>'
        '<div role="tabpanel" hidden></div>' % (body(hidden_rows), head, body(rows), extra))
    script = """
      const targets = %s;
      customElements.define('rs-billing', class extends HTMLElement {
        connectedCallback() {
          const root = this.attachShadow({mode: 'open'});
          root.innerHTML = %s;
          root.querySelectorAll('a[data-n]').forEach(a => a.addEventListener('click',
            () => {
              if (!%s) { window.open(targets[a.dataset.n], '_blank'); return; }
              // The tab opens at once and goes to the address the payment
              // service gives, as the live press did (#286).
              const w = window.open('', '_blank');
              const asked = fetch('/aa/payment/api/v1/accounts/12/invoices/34/pdf')
                .then(r => r.json());
              // "early": the tab goes to its address before the answer is in.
              if (%s) { w.location = targets[a.dataset.n]; }
              else { asked.then(d => { w.location = d.data.url; }); }
            }));
        }
      });
    """ % (__import__("json").dumps(targets), __import__("json").dumps(shadow),
           "true" if payment else "false", "true" if payment == "early" else "false")
    return ("<!doctype html><html><body><main><rs-billing></rs-billing></main>"
            "<script>%s</script></body></html>" % script)


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        driver = pw.sync_playwright().start()
        launched = driver.chromium.launch(headless=True)
    except Exception as e:
        pytest.skip("no browser to drive: %s" % e)
    yield launched
    launched.close()
    driver.stop()


@pytest.fixture()
def tab(browser, monkeypatch):
    """A context whose every request the test answers: the billing page
    with `tab.html`, any address on the bucket's host with a PDF naming
    the number in its file name, anything else refused."""
    ctx = browser.new_context(accept_downloads=True)
    pg = _wired(ctx, ctx.new_page(), monkeypatch)
    yield pg
    ctx.close()


@pytest.fixture()
def staged(browser, tmp_path, monkeypatch):
    """The browser's own context, as an attached browser's is, its downloads
    pointed at the app's folder (capture.set_download_dir) the way a run
    points them, and each PDF served as an attachment, as the recording's
    press began a download. `staged.dl_dir` is the folder."""
    from paperpull_core import capture
    try:
        ctx = browser.browser_type.launch_persistent_context(
            str(tmp_path / "profile"), headless=True, accept_downloads=True)
    except Exception as e:
        pytest.skip("no browser to drive: %s" % e)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg = _wired(ctx, pg, monkeypatch, attachment=True)
    # A small PDF has finished before the cancel lands, as over an attached
    # browser it does, so the browser's file stays where it wrote it. Here
    # the cancel is left out, which is that same end.
    monkeypatch.setattr(site.intake, "discard", lambda download: None)
    pg.dl_dir = tmp_path / "downloads"
    pg.load()
    assert capture.set_download_dir(pg, pg.dl_dir)
    yield pg
    ctx.close()


def _wired(ctx, pg, monkeypatch, attachment=False):
    state = {"html": page_html(), "asked": []}

    def answer(route):
        url = route.request.url
        if url.startswith(PAGE + "/hop?to="):
            # A page of the site that sends its tab on to the address given.
            to = __import__("urllib.parse").parse.unquote(url.split("?to=", 1)[1])
            route.fulfill(status=200, content_type="text/html",
                          body="<script>location.replace(%s)</script>"
                          % __import__("json").dumps(to))
        elif "/aa/payment/api/" in url:
            # The payment service's answer, now, later (held until the test
            # lets it go) or never.
            state["asked"].append(url)
            if state.get("payment") == "now":
                route.fulfill(status=200, content_type="application/json",
                              body=state["payment_body"])
            else:
                state["held"] = route
        elif url.startswith(PAGE):
            route.fulfill(status=200, content_type="text/html", body=state["html"])
        elif url.startswith("https://" + BUCKET_HOST + "/") and state.get("viewer"):
            # The PDF drawn in frames inside its tab, as a browser's own PDF
            # viewer draws it (#286): one frame at another address, one at
            # the PDF's own address once more. The bytes are the address
            # asked again (ask_again below).
            state["asked"].append(url)
            route.fulfill(status=200, content_type="text/html", body=(
                '<iframe src="%s/viewer-frame"></iframe><iframe src="%s"></iframe>'
                % (PAGE, url.replace("&", "&amp;"))) if "frame=1" not in url else "<p>pdf</p>")
        elif url.startswith("https://" + BUCKET_HOST + "/"):
            state["asked"].append(url)
            name = url.split("?")[0].split("/")[-1]
            digits = (name.split("_")[1] if name.count("_") >= 2 and name.split("_")[1].isdigit()
                      else "0412001234568")
            number = digits[:4] + "-" + digits[4:]
            headers = {"Content-Type": "application/pdf"}
            if name.startswith("Example_Invoices") and state.get("shown"):
                # Shown by the tab, not downloaded, so that the tab's own
                # answer finishes and its body can be read.
                headers = {"Content-Type": "text/plain"}
            elif attachment:
                headers["Content-Disposition"] = 'attachment; filename="%s"' % (
                    url.split("?")[0].split("/")[-1])
            route.fulfill(status=200, headers=headers,
                          body=text_pdf(["Republic Services", "Invoice %s" % number]))
        else:
            route.abort()
    ctx.route("**/*", answer)

    class Answer:
        def __init__(self, url):
            state["asked"].append(url)
            name = url.split("?")[0].split("/")[-1]
            digits = (name.split("_")[1] if name.count("_") >= 2 and name.split("_")[1].isdigit()
                      else "0412001234568")
            self.url, self.status = url, 200
            self.data = text_pdf(["Republic Services",
                                  "Invoice %s-%s" % (digits[:4], digits[4:])])

        def body(self):
            return self.data

        @property
        def headers(self):
            return {"content-type": "application/pdf", "content-length": str(len(self.data))}

    # The address asked once more is answered here too, since the browser's
    # own request context takes no route and nothing may reach a network.
    # test_the_invoice_list.py drives the real _ask_again with a stand-in.
    def ask_again(page, url, vouched=False):
        state["vouched_ask"] = vouched
        return Answer(url)
    monkeypatch.setattr(site, "_ask_again", ask_again)

    def load(html=None):
        if html is not None:
            state["html"] = html
        pg.goto(PAGE)
        pg.wait_for_function("() => document.querySelector('rs-billing').shadowRoot")
        return pg
    pg.load = load
    pg.state = state
    site._KEPT.clear()
    return pg


def test_the_rows_in_the_shown_panel_are_read_through_the_shadow_root(tab):
    tab.load(page_html(hidden_rows=[("0412-007654321", "12/15/2025", "$99.00")]))
    got = site.read_listing(tab, wait_ms=2000)
    assert got.invoices == [site.Invoice(n, "2026-%s-15" % d[:2], a) for n, d, a in ROWS]
    assert got.pager is False


@pytest.mark.parametrize("extra", [
    '<button type="button">Next</button>',
    '<a href="#">Show more</a>',
    '<button type="button" aria-label="Next page">&gt;</button>',
    '<button type="button">2</button>',
])
def test_a_control_for_more_beside_the_table_is_counted(tab, extra):
    tab.load(page_html(extra=extra))
    assert site.read_listing(tab, wait_ms=2000).pager is True


def test_a_hidden_control_for_more_is_not_counted(tab):
    tab.load(page_html(extra='<button type="button" style="display:none">Next</button>'))
    assert site.read_listing(tab, wait_ms=2000).pager is False


def test_a_row_of_the_table_that_is_no_invoice_stops_the_list(tab):
    html = page_html().replace("</table></div>", "<tr><td>Balance forward</td><td>"
                               "</td><td>$0.00</td></tr></table></div>")
    tab.load(html)
    with pytest.raises(site.ListStopped):
        site.read_listing(tab, wait_ms=2000)


def test_a_sign_in_form_is_signed_out(tab):
    tab.load(page_html().replace("<main>", '<main><input type="password">'))
    with pytest.raises(site.SessionExpired):
        site.read_listing(tab, wait_ms=2000)


def test_an_invoice_is_taken_from_the_tab_its_link_opens(tab):
    tab.load()
    data = site.take_invoice(tab, ROWS[1][0], "2026-02-15", staged=True)
    assert data[:5] == b"%PDF-" and b"0412-001234568" in data
    # Every tab the press opened is closed, and nothing else was opened.
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_nothing_is_pressed_when_downloads_could_not_be_pointed_away(tab):
    tab.load()
    with pytest.raises(site.ListStopped):
        site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=False)
    assert tab.state["asked"] == []


def test_an_invoice_not_on_the_list_or_of_another_date_stops_the_list(tab):
    tab.load()
    with pytest.raises(site.ListStopped):
        site.take_invoice(tab, "0412-001230000", "2026-03-15", staged=True)
    with pytest.raises(site.ListStopped):
        site.take_invoice(tab, ROWS[0][0], "2026-03-16", staged=True)
    assert tab.state["asked"] == []
    assert len(tab.context.pages) == 1


def test_a_link_that_opens_another_invoices_address_stops_the_run(tab):
    tab.load(page_html(opens={ROWS[0][0]: pdf_url(ROWS[2][0])}))
    with pytest.raises(pressing.Stop):
        site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=True)
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_a_link_that_opens_another_host_stops_the_run(tab):
    tab.load(page_html(opens={ROWS[0][0]: pdf_url(ROWS[0][0]).replace(
        BUCKET_HOST, "abc-docs-billing-123456789012-us-east-1.s3.us-west-2.amazonaws.com")}))
    with pytest.raises(pressing.Stop):
        site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=True)
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_frames_inside_the_invoices_tab_are_not_where_it_went(tab):
    # #286: over an attached browser that shows PDFs, its own viewer draws
    # the PDF in frames inside the tab, which the run heard as the tab going
    # to a second address, and every invoice stopped with nothing taken.
    tab.state["viewer"] = True
    tab.load()
    data = site.take_invoice(tab, ROWS[1][0], "2026-02-15", staged=True)
    assert data[:5] == b"%PDF-" and b"0412-001234568" in data
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_a_tab_that_goes_to_two_addresses_still_stops_and_says_their_kinds(tab):
    from urllib.parse import quote
    n = ROWS[0][0]
    tab.load(page_html(opens={n: PAGE + "/hop?to=" + quote(pdf_url(n), safe="")}))
    with pytest.raises(pressing.Stop) as stop:
        site.take_invoice(tab, n, "2026-03-15", staged=True)
    assert stop.value.reason == "the tab did not go to one address"
    assert stop.value.facts["tab_addresses"] == {"this_site": 1, "invoice_pdf": 1}
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_the_same_file_is_never_kept_for_two_invoices(tab):
    tab.load()
    site._KEPT.clear()
    first = site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=True)
    site._KEPT[__import__("hashlib").sha256(first).hexdigest()] = ROWS[1][0]
    with pytest.raises(pressing.Stop):
        site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=True)


def test_a_link_turned_off_is_not_pressed_and_the_invoice_waits(tab):
    tab.load()
    # The first invoice's link drawn as a turned off button of the same words.
    tab.evaluate("""(n) => {
      const root = document.querySelector('rs-billing').shadowRoot;
      const a = root.querySelector('a[data-n="' + n + '"]');
      const b = document.createElement('button');
      b.type = 'button'; b.disabled = true; b.textContent = n;
      b.addEventListener('click', () => window.open('about:blank'));
      a.replaceWith(b);
    }""", ROWS[0][0])
    assert site.take_invoice(tab, ROWS[0][0], "2026-03-15", staged=True) is None
    assert tab.state["asked"] == []
    assert len(tab.context.pages) == 1


def test_the_browsers_own_copy_of_a_taken_invoice_is_deleted(staged):
    data = site.take_invoice(staged, ROWS[0][0], "2026-03-15", staged=True,
                             dl_dir=staged.dl_dir)
    assert data[:5] == b"%PDF-"
    assert list(staged.dl_dir.iterdir()) == []


def test_the_browsers_own_copy_of_a_refused_invoice_is_deleted_too(staged):
    staged.load(page_html(opens={ROWS[0][0]: pdf_url(ROWS[2][0])}))
    with pytest.raises(pressing.Stop):
        site.take_invoice(staged, ROWS[0][0], "2026-03-15", staged=True, dl_dir=staged.dl_dir)
    assert list(staged.dl_dir.iterdir()) == []


def test_a_file_that_was_in_the_folder_before_is_left(staged):
    kept = staged.dl_dir / "someone-elses.pdf"
    kept.write_bytes(b"%PDF-1.4 not this invoice")
    site.take_invoice(staged, ROWS[1][0], "2026-02-15", staged=True, dl_dir=staged.dl_dir)
    assert list(staged.dl_dir.iterdir()) == [kept]


@pytest.mark.parametrize("control, more", [
    ('<button type="button">Load more invoices</button>', True),
    ('<a href="#">View all invoices</a>', True),
    ('<a href="#">Older invoices</a>', True),
    ('<button type="button">Next page</button>', True),
    ('<button type="button">Load more</button>', False),
    ('<a href="#">Learn more about recycling</a>', False),
    ('<nav><a href="#">Invoice History</a></nav>', False),
    ('<a href="#">View all alerts</a>', False),
    ('<a href="#">See all services</a>', False),
])
def test_only_a_control_for_more_invoices_counts_anywhere_on_the_page(tab, control, more):
    tab.load(page_html().replace("<main>", "<main><footer>%s</footer>" % control))
    assert site.read_listing(tab, wait_ms=2000).pager is more


@pytest.mark.parametrize("control, more", [
    ('<a href="#">Learn more about AutoPay</a>', False),
    ('<a href="#">View all alerts</a>', False),
    ('<button type="button">Pay now</button>', False),
    ('<nav><button type="button">1</button><button type="button">2</button>'
     '<button type="button">Next</button></nav>', True),
    ('<button type="button">Load more</button>', True),
])
def test_in_the_invoices_panel_a_bare_more_is_no_pager(tab, control, more):
    tab.load(page_html(extra=control))
    assert site.read_listing(tab, wait_ms=2000).pager is more


def test_diagnose_names_each_control_counted_as_one_for_more(tab):
    tab.load(page_html(extra='<button type="button">Next page</button>'
                             '<a href="#">Learn more about AutoPay</a>'))
    report = site.survey(tab)
    assert report["pagers"] == 1 and report["pager_labels"] == ["Next page"]


UNFAMILIAR = ("https://%s/pdfs/2026/March/f/Example_Invoices_0320.pdf?X-Amz-Signature=0a"
              % BUCKET_HOST)


def _payment_page(tab, mode, early=False):
    import json
    number = ROWS[1][0]
    tab.state["payment"] = mode
    tab.state["payment_body"] = json.dumps(
        {"data": {"invoiceNumber": number.replace("-", ""), "url": UNFAMILIAR}})
    tab.load(page_html(payment="early" if early else True, opens={number: UNFAMILIAR}))
    return number


def _release_after(tab, ms):
    """Let the held payment answer go once the run has waited `ms`."""
    real, spent = tab.wait_for_timeout, [0]

    def waited(n):
        real(n)
        spent[0] += n
        if tab.state.get("held") is not None and spent[0] >= ms:
            held, tab.state["held"] = tab.state["held"], None
            held.fulfill(status=200, content_type="application/json",
                         body=tab.state["payment_body"])
    tab.wait_for_timeout = waited


def test_a_payment_answer_that_comes_late_still_takes_an_unfamiliar_address(tab, tmp_path):
    tab.state["shown"] = True
    number = _payment_page(tab, "held", early=True)
    _release_after(tab, 3500)
    data = site.take_invoice(tab, number, "2026-02-15", staged=True)
    assert data[:5] == b"%PDF-"
    _delivered(data, tmp_path, number)
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_a_payment_answer_that_never_comes_stops_and_closes_the_tab(tab, monkeypatch):
    monkeypatch.setattr(site, "PAYMENT_FINISH_WAIT_MS", 1500)
    number = _payment_page(tab, "held", early=True)
    with pytest.raises(pressing.Stop) as stop:
        site.take_invoice(tab, number, "2026-02-15", staged=True)
    assert stop.value.reason == "the tab is not at a known pdf address"
    assert stop.value.facts["payment_answer"]["seen"] == 0
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def _delivered(data, tmp_path, number):
    """The bytes as delivery checks them: saved, opened as a PDF and carrying
    this invoice's number."""
    from paperpull_core import receipt_pdf
    out = tmp_path / "invoice.pdf"
    out.write_bytes(data)
    result = receipt_pdf.validate_pdf(out, 200, expect_tokens=[number])
    assert result.ok, result.reason
    assert number.encode() in data


def test_a_vouched_pdf_the_browser_downloads_is_asked_once_more_and_saved(tab, tmp_path):
    # The tester's likely setup: application/pdf, so the tab's own answer is
    # a download and never reports finished. The payment answer names the
    # invoice and this exact address, so that one address is asked again.
    number = _payment_page(tab, "now", early=True)
    data = site.take_invoice(tab, number, "2026-02-15", staged=True)
    assert data[:5] == b"%PDF-"
    _delivered(data, tmp_path, number)
    assert tab.state["vouched_ask"] is True
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_an_unvouched_unfamiliar_pdf_is_never_asked_again(tab):
    import json
    number = _payment_page(tab, "now", early=True)
    tab.state["payment_body"] = json.dumps(
        {"data": {"invoiceNumber": "0412001234569", "url": UNFAMILIAR}})
    with pytest.raises(pressing.Stop):
        site.take_invoice(tab, number, "2026-02-15", staged=True)
    assert "vouched_ask" not in tab.state


def test_a_pdf_in_another_folder_whose_name_holds_the_number_is_taken(tab, tmp_path):
    # #286 (0.79.0): no payment request, a folder the recording never
    # showed, and the pressed invoice's number whole in the file name.
    number = ROWS[1][0]
    url = ("https://%s/docs/2026/03/f/301234567890_%s_20260315.pdf?X-Amz-Signature=0a"
           % (BUCKET_HOST, number.replace("-", "")))
    tab.load(page_html(opens={number: url}))
    data = site.take_invoice(tab, number, "2026-02-15", staged=True)
    _delivered(data, tmp_path, number)
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


@pytest.mark.parametrize("names,reason", [
    (ROWS[1][0], None), (ROWS[0][0], "the payment answer names another invoice"),
    (None, "the payment answer did not finish")])
def test_a_named_pdf_waits_for_the_payment_answer_the_press_asked_for(
        tab, tmp_path, monkeypatch, names, reason):
    import json
    monkeypatch.setattr(site, "PAYMENT_FINISH_WAIT_MS", 4000)
    number = ROWS[1][0]
    url = ("https://%s/docs/2026/03/f/301234567890_%s_20260315.pdf?X-Amz-Signature=0a"
           % (BUCKET_HOST, number.replace("-", "")))
    tab.state["payment"] = "held"
    tab.state["payment_body"] = json.dumps({"data": {"invoiceNumber": names, "url": UNFAMILIAR}})
    tab.load(page_html(payment="early", opens={number: url}))
    if names:
        _release_after(tab, 3000)
    if reason is None:
        _delivered(site.take_invoice(tab, number, "2026-02-15", staged=True), tmp_path, number)
    else:
        with pytest.raises(pressing.Stop) as stop:
            site.take_invoice(tab, number, "2026-02-15", staged=True)
        assert stop.value.reason == reason
        assert stop.value.facts["payment_requests"]["seen"] == 1
    assert [p for p in tab.context.pages if not p.is_closed()] == [tab]


def test_the_request_context_sends_another_host_none_of_republics_cookies(browser):
    """What context.request sends to another host, here a local server. The
    app sets no extra headers on a context, and Playwright sends a context's
    own extra headers with this request too (measured), so none are set."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ctx = browser.new_context()
    try:
        ctx.add_cookies([{"name": "session", "value": "secret",
                          "domain": "www.republicservices.com", "path": "/"}])
        ctx.request.get("http://127.0.0.1:%d/x.pdf" % server.server_address[1], max_redirects=0)
    finally:
        ctx.close()
        server.shutdown()
    assert len(seen) == 1
    assert "cookie" not in seen[0]
    for name in ("authorization", "referer", "origin"):
        assert name not in seen[0]
    assert not [n for n in seen[0] if n.startswith("x-")]


def test_the_invoices_own_link_is_a_plain_link_outside_any_form(tab):
    tab.load()
    link = tab.get_by_role("button", name=ROWS[1][0], exact=True)
    assert site._control_facts(link) == {
        "link": True, "button": False, "in_form": False, "submit_type": False}
