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


def page_html(rows=ROWS, extra="", hidden_rows=(), opens=None, header=True):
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
            () => window.open(targets[a.dataset.n], '_blank')));
        }
      });
    """ % (__import__("json").dumps(targets), __import__("json").dumps(shadow))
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
    state = {"html": page_html(), "asked": []}

    def answer(route):
        url = route.request.url
        if url.startswith(PAGE):
            route.fulfill(status=200, content_type="text/html", body=state["html"])
        elif url.startswith("https://" + BUCKET_HOST + "/"):
            state["asked"].append(url)
            digits = url.split("/")[-1].split("_")[1]
            number = digits[:4] + "-" + digits[4:]
            route.fulfill(status=200, content_type="application/pdf",
                          body=text_pdf(["Republic Services", "Invoice %s" % number]))
        else:
            route.abort()
    ctx.route("**/*", answer)

    class Answer:
        def __init__(self, url):
            state["asked"].append(url)
            digits = url.split("?")[0].split("/")[-1].split("_")[1]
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


    def ask_again(page, url):

        return Answer(url)
    monkeypatch.setattr(site, "_ask_again", ask_again)
    pg = ctx.new_page()

    def load(html=None):
        if html is not None:
            state["html"] = html
        pg.goto(PAGE)
        pg.wait_for_function("() => document.querySelector('rs-billing').shadowRoot")
        return pg
    pg.load = load
    pg.state = state
    site._KEPT.clear()
    yield pg
    ctx.close()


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
