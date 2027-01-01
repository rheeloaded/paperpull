"""Tests for multi-card account support, card switcher navigation,
and single-card download ordering (#134).
"""
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import amex_docs as app_mod
import amex_site as site
from amex_docs import Document
from paperpull_core import pressing, testkit
from paperpull_core.models import State

BASE = "https://global.americanexpress.com"


# ---------------------------------------------------------------------------
# Unit Tests: Account name cleaning & Document keying
# ---------------------------------------------------------------------------

def test_clean_account_name():
    assert site.clean_account_name("Amex EveryDay® Card") == "Amex EveryDay Card"
    assert site.clean_account_name("Blue Cash Everyday™") == "Blue Cash Everyday"
    assert site.clean_account_name("  Gold   Card®  ") == "Gold Card"
    assert site.clean_account_name("") == ""


def test_document_key_and_summary_differ_by_card():
    doc1 = Document(
        title="Monthly Statement - October 11, 2026",
        category="Statement",
        date="2026-10-11",
        account="Blue Cash Everyday (12345)",
        summary="Monthly Statement Blue Cash Everyday (12345)",
    )
    doc2 = Document(
        title="Monthly Statement - October 11, 2026",
        category="Statement",
        date="2026-10-11",
        account="Amex EveryDay Card (67890)",
        summary="Monthly Statement Amex EveryDay Card (67890)",
    )
    assert doc1.key != doc2.key
    assert doc1.key.endswith(":Blue Cash Everyday (12345)")
    assert doc2.key.endswith(":Amex EveryDay Card (67890)")


def test_select_groups_by_card_account():
    """Verify that _select groups by card account while preserving newest-to-oldest order."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.args = SimpleNamespace(max_docs=None, start_date=None, end_date=None, doc_types=[])
    app.config = {"default_start_date": "", "document_types": ["Statement"]}
    app.discovery = SimpleNamespace(data={
        "k1": {"category": "Statement", "date": "2031-10-11", "account": "Card B (22222)", "title": "Statement"},
        "k2": {"category": "Statement", "date": "2031-09-18", "account": "Card A (11111)", "title": "Statement"},
        "k3": {"category": "Statement", "date": "2031-08-19", "account": "Card A (11111)", "title": "Statement"},
        "k4": {"category": "Statement", "date": "2031-05-11", "account": "Card B (22222)", "title": "Statement"},
    })
    app._in_scope = lambda doc: True

    selected = app_mod.App._select(app)
    accounts = [d.account for d in selected]
    dates = [d.date for d in selected]

    # All Card A statements should come together, followed by Card B
    assert accounts == ["Card A (11111)", "Card A (11111)", "Card B (22222)", "Card B (22222)"]
    # Within Card A, dates should be descending
    assert dates[:2] == ["2031-09-18", "2031-08-19"]
    # Within Card B, dates should be descending
    assert dates[2:] == ["2031-10-11", "2031-05-11"]


def test_select_pilot_takes_from_both_cards():
    """Verify that a pilot / limited run selects documents across multiple cards
    to test the switch, then groups by card."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.args = SimpleNamespace(max_docs=None, start_date=None, end_date=None, doc_types=[])
    app.config = {"default_start_date": "", "document_types": ["Statement"]}
    app.discovery = SimpleNamespace(data={
        "k1": {"category": "Statement", "date": "2031-10-11", "account": "Card A (11111)", "title": "Statement"},
        "k2": {"category": "Statement", "date": "2031-09-11", "account": "Card A (11111)", "title": "Statement"},
        "k3": {"category": "Statement", "date": "2031-08-11", "account": "Card A (11111)", "title": "Statement"},
        "k4": {"category": "Statement", "date": "2031-07-11", "account": "Card A (11111)", "title": "Statement"},
        "k5": {"category": "Statement", "date": "2031-06-11", "account": "Card A (11111)", "title": "Statement"},
        "k6": {"category": "Statement", "date": "2031-05-18", "account": "Card B (22222)", "title": "Statement"},
        "k7": {"category": "Statement", "date": "2031-04-18", "account": "Card B (22222)", "title": "Statement"},
        "k8": {"category": "Statement", "date": "2031-03-18", "account": "Card B (22222)", "title": "Statement"},
    })
    app._in_scope = lambda doc: True

    selected = app_mod.App._select(app, limit=5)
    accounts = [d.account for d in selected]
    # Both cards must be included in the pilot of 5
    assert "Card A (11111)" in accounts
    assert "Card B (22222)" in accounts
    assert len(selected) == 5
    # Grouped by card
    assert accounts == ["Card A (11111)", "Card A (11111)", "Card A (11111)", "Card B (22222)", "Card B (22222)"]


def test_one_card_archive_from_main_keeps_its_records():
    """An archive written by main has account='', producing keys ending in :Unnamed.
    On a single-card account, the new code must keep account='' so existing
    downloaded records are recognized and not downloaded again."""
    main_doc = Document(
        title="Monthly Statement - October 11, 2026",
        category="Statement",
        date="2026-10-11",
        account="",
        summary="Monthly Statement",
    )
    assert main_doc.key.endswith(":Unnamed")

    app = SimpleNamespace(_leave_out=lambda: [])
    app.args = SimpleNamespace(redownload=False)
    app.progress = {
        main_doc.key: {"state": State.COMPLETED.value, "downloaded_ok": True}
    }

    # Discovering with a single card produces a doc with account=""
    new_doc = Document(
        title="Monthly Statement - October 11, 2026",
        category="Statement",
        date="2026-10-11",
        account="",
        summary="Monthly Statement",
    )
    assert new_doc.key == main_doc.key
    assert app_mod.App._already_done(app, new_doc) is True


# ---------------------------------------------------------------------------
# Browser integration tests (Playwright against mocked SPA HTML)
# ---------------------------------------------------------------------------

HTML_OVERVIEW = """<!doctype html><html><head><meta charset="utf-8"><title>Account Overview</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
  <span data-testid="simple_switcher_display_number">••••12345</span>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay® Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
opts.forEach(opt => {
  opt.addEventListener('click', () => {
    window.location.href = '/dashboard?account_key=' + opt.getAttribute('data-testid');
  });
});
</script>
</body></html>"""

HTML_DASHBOARD = """<!doctype html><html><head><meta charset="utf-8"><title>Card Dashboard</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox">
  <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
  <span data-testid="simple_switcher_display_number">••••12345</span>
</div>
<a href="/activity/statements?account_key=CARD_1">Statements &amp; Activity</a>
</body></html>"""

HTML_STATEMENTS_CARD1 = """<!doctype html><html><head><meta charset="utf-8"><title>Statements and Year End Summaries</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay® Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<section>
  <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-10-11/download-button">Download</button>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  window.location.href = '/activity/statements?account_key=CARD_2';
});
</script>
</body></html>"""

HTML_STATEMENTS_CARD2 = """<!doctype html><html><head><meta charset="utf-8"><title>Statements and Year End Summaries</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Amex EveryDay® Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday®</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay® Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<section>
  <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-09-18/download-button">Download</button>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
</script>
</body></html>"""

HTML_SAME_NAME_NO_NUMBER = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
  </div>
</div>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
</script>
</body></html>"""

HTML_IN_PLACE_REDRAW = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<section id="table-area">
  <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-10-11/download-button">Download</button>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  setTimeout(() => {
    document.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `
      <span data-testid="simple_switcher_display_name">Amex EveryDay Card</span>
      <span data-testid="simple_switcher_display_number">••••67890</span>
    `;
    document.querySelector('#table-area').innerHTML = `
      <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-09-18/download-button">Download</button>
    `;
  }, 1000);
});
</script>
</body></html>"""

HTML_SWITCH_NEVER_TAKES = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<section id="table-area">
  <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-10-11/download-button">Download</button>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  // Option clicked but the page never updates to Card 2
});
</script>
</body></html>"""


HTML_SAME_LABEL_AND_NUMBER = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
</script>
</body></html>"""

HTML_ONE_CARD_MISSING_DIGITS = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay</span>
  </div>
</div>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
</script>
</body></html>"""

HTML_FOOTER_HELP_LINE = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<section id="table-area">
  <p>Statement period: October 2026</p>
</section>
<footer>
  <p>If there are no statements available yet, please contact customer care.</p>
</footer>
</body></html>"""

HTML_GERMAN_NO_STATEMENTS = """<!doctype html><html><head><meta charset="utf-8"><title>Abrechnungen</title></head>
<body>
<section id="table-area">
  <p>Es liegen keine Abrechnungen vor.</p>
</section>
</body></html>"""

HTML_GERMAN_PAPERLESS_NOTICE = """<!doctype html><html><head><meta charset="utf-8"><title>Abrechnungen</title></head>
<body>
<section id="table-area">
  <p>Sie erhalten keine Abrechnungen per Post.</p>
</section>
</body></html>"""

HTML_EVAL_DISABLED_LATE_REDRAW = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title>
<script>
window.eval = function () { throw new Error('eval is disabled'); };
</script>
</head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Blue Cash Everyday</span>
    <span data-testid="simple_switcher_display_number">••••12345</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Amex EveryDay Card</span>
    <span data-testid="simple_switcher_display_number">••••67890</span>
  </div>
</div>
<section id="table-area">
  <button id="old-btn" data-testid="axp-pdf-statements/common/Table/recent-statements/2026-10-11/download-button">Download</button>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  setTimeout(() => {
    document.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `
      <span data-testid="simple_switcher_display_name">Amex EveryDay Card</span>
      <span data-testid="simple_switcher_display_number">••••67890</span>
    `;
  }, 100);
  setTimeout(() => {
    document.querySelector('#table-area').innerHTML = `
      <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-09-18/download-button">Download</button>
    `;
  }, 1200);
});
</script>
</body></html>"""

HTML_EMPTY_CARD_TRANSITION = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Empty Card</span>
    <span data-testid="simple_switcher_display_number">••••11111</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Empty Card</span>
    <span data-testid="simple_switcher_display_number">••••11111</span>
  </div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Full Card</span>
    <span data-testid="simple_switcher_display_number">••••22222</span>
  </div>
</div>
<section id="table-area">
  <p id="empty-msg">No billing statements available</p>
</section>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  cb.setAttribute('aria-expanded', 'false');
  opts.forEach(o => o.style.display = 'none');
  setTimeout(() => {
    document.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `
      <span data-testid="simple_switcher_display_name">Full Card</span>
      <span data-testid="simple_switcher_display_number">••••22222</span>
    `;
  }, 100);
  setTimeout(() => {
    document.querySelector('#table-area').innerHTML = `
      <button data-testid="axp-pdf-statements/common/Table/recent-statements/2026-09-18/download-button">Download</button>
    `;
  }, 1200);
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_1"]').addEventListener('click', () => {
  cb.setAttribute('aria-expanded', 'false');
  opts.forEach(o => o.style.display = 'none');
  setTimeout(() => {
    document.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `
      <span data-testid="simple_switcher_display_name">Empty Card</span>
      <span data-testid="simple_switcher_display_number">••••11111</span>
    `;
  }, 100);
  setTimeout(() => {
    document.querySelector('#table-area').innerHTML = `<p id="empty-msg">No billing statements available</p>`;
  }, 1200);
});
</script>
</body></html>"""

HTML_TURNED_OFF_CARD_OPTION = """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body>
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Active Card</span>
    <span data-testid="simple_switcher_display_number">••••11111</span>
  </div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Active Card</span>
    <span data-testid="simple_switcher_display_number">••••11111</span>
  </div>
  <button disabled data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">
    <span data-testid="simple_switcher_display_name">Canceled Card</span>
    <span data-testid="simple_switcher_display_number">••••99999</span>
  </button>
</div>
<button data-testid="axp-pdf-statements/common/Table/recent-statements/2030-11-11/download-button">Download</button>
<script>
const cb = document.querySelector('[data-testid="simple_switcher_combobox"]');
const opts = document.querySelectorAll('[role="option"]');
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
</script>
</body></html>"""


class MockAmexServer:
    def __init__(self):
        self.routes = {
            "/overview": HTML_OVERVIEW,
            "/dashboard": HTML_DASHBOARD,
            "/activity/statements": HTML_STATEMENTS_CARD1,
        }
        self.navigated = []

    def handle(self, route):
        req = route.request
        parts = urlsplit(req.url)
        path = parts.path
        if req.is_navigation_request():
            self.navigated.append(path + ("?" + parts.query if parts.query else ""))
        if "account_key=CARD_2" in parts.query:
            body = HTML_STATEMENTS_CARD2
        elif path in self.routes:
            body = self.routes[path]
        else:
            body = "<p>American Express</p>"
        route.fulfill(content_type="text/html", body=body)


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    driver = pw.sync_playwright().start()
    try:
        b = driver.chromium.launch(headless=True)
    except Exception as e:
        driver.stop()
        pytest.skip(f"no browser available: {e}")
    yield b
    b.close()
    driver.stop()


@pytest.fixture
def open_page(browser):
    contexts = []

    def _open(url_path: str, server: MockAmexServer):
        ctx = browser.new_context()
        contexts.append(ctx)
        ctx.route("**/*", server.handle)
        pg = ctx.new_page()
        pg.goto(BASE + url_path)
        return pg

    yield _open
    for ctx in contexts:
        ctx.close()


def test_list_cards_and_current_card_label(open_page):
    server = MockAmexServer()
    page = open_page("/activity/statements", server)

    cards = site.list_cards(page)
    assert len(cards) == 2
    assert cards[0]["label"] == "Blue Cash Everyday (12345)"
    assert cards[0]["digits"] == "12345"
    assert cards[1]["label"] == "Amex EveryDay Card (67890)"
    assert cards[1]["digits"] == "67890"

    label = site.current_card_label(page)
    assert label == "Blue Cash Everyday (12345)"


def test_the_switcher_lists_both_options_with_the_same_name_and_no_number(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_SAME_NAME_NO_NUMBER)
    cards = site.list_cards(pg)
    assert [c["tid"] for c in cards] == ["simple_switcher_product_option_CARD_1",
                                         "simple_switcher_product_option_CARD_2"]
    assert [(c["label"], c["digits"]) for c in cards] == [("Blue Cash Everyday", "")] * 2
    ctx.close()


def test_card_switch_redraws_in_place_after_delay(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_IN_PLACE_REDRAW)
    cards = site.list_cards(pg)
    assert len(cards) == 2
    # Switch to card 2 which takes 1 second to redraw in place
    assert site.select_card(pg, cards[1]) is True
    # Verify that the switch completed and card 2 statements are collected
    docs = site.collect_download_docs(pg, account=cards[1]["label"])
    assert len(docs) == 1
    assert docs[0].date_text == "2026-09-18"
    assert docs[0].account == "Amex EveryDay Card (67890)"
    ctx.close()


def test_card_switch_that_never_takes_stops_the_run(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_SWITCH_NEVER_TAKES)
    cards = site.list_cards(pg)
    assert len(cards) == 2
    # Switching to card 2 when switch never takes must raise NoAnswer
    with pytest.raises(pressing.NoAnswer) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.list_unread is True
    ctx.close()


def test_select_card_and_collect_download_docs(open_page):
    server = MockAmexServer()
    page = open_page("/activity/statements", server)

    # First card statements
    docs1 = site.collect_download_docs(page, account="Blue Cash Everyday (12345)")
    assert len(docs1) == 1
    assert docs1[0].date_text == "2026-10-11"
    assert docs1[0].account == "Blue Cash Everyday (12345)"

    # Switch to second card
    cards = site.list_cards(page)
    assert site.select_card(page, cards[1]) is True

    # Second card statements
    docs2 = site.collect_download_docs(page, account="Amex EveryDay Card (67890)")
    assert len(docs2) == 1
    assert docs2[0].date_text == "2026-09-18"
    assert docs2[0].account == "Amex EveryDay Card (67890)"


def test_goto_documents_from_overview(open_page):
    server = MockAmexServer()
    page = open_page("/overview", server)

    # Multi-card login lands on /overview: goto_documents clicks a card to reach /dashboard
    # and then reaches /activity/statements.
    assert site.goto_documents(page) is True
    assert "/activity/statements" in page.url


def test_select_limit_1_with_two_cards_returns_one():
    """Verify that --max-docs 1 with 2 cards in discovery returns at most 1 document (#134)."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.args = SimpleNamespace(max_docs=None, start_date=None, end_date=None, doc_types=[])
    app.config = {"default_start_date": "", "document_types": ["Statement"]}
    app.discovery = SimpleNamespace(data={
        "k1": {"category": "Statement", "date": "2026-10-11", "account": "Card A (11111)", "title": "Statement"},
        "k2": {"category": "Statement", "date": "2026-09-18", "account": "Card B (22222)", "title": "Statement"},
    })
    app._in_scope = lambda doc: True
    selected = app_mod.App._select(app, limit=1)
    assert len(selected) == 1


def test_ensure_card_digits_extraction(monkeypatch):
    """Verify that ensure_card extracts digits strictly from (digits)
    rather than mixing in product numbers like 2% (#134)."""
    fake_page = SimpleNamespace()
    monkeypatch.setattr(site, "_current_card_digits", lambda p: "12345")
    monkeypatch.setattr(site, "close_file_type_dialog", lambda p, quiet=False: None)
    monkeypatch.setattr(site, "list_cards", lambda p, leave_out=(): [{"digits": "12345"}])
    assert site.ensure_card(fake_page, "Blue Cash 2% Everyday (12345)") is True


def test_ensure_card_reads_an_untagged_ending_when_the_switcher_lists_no_cards(monkeypatch):
    display = SimpleNamespace(locator=lambda css: SimpleNamespace(count=lambda: 0),
                              inner_text=lambda: "Bravo Card\n23456")
    monkeypatch.setattr(site, "_switcher_selected_container", lambda page: display)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda page, quiet=False: None)
    monkeypatch.setattr(site, "list_cards", lambda page, leave_out=(): None)
    assert site.ensure_card(SimpleNamespace(), "Bravo Card (23456)") is True


def test_two_cards_with_same_label_and_same_number_stops_the_run(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_SAME_LABEL_AND_NUMBER)
    with pytest.raises(pressing.Stop) as exc_info:
        site.list_cards(pg)
    assert exc_info.value.reason == "two cards share a label"
    ctx.close()


def test_the_switcher_lists_an_option_without_digits(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_ONE_CARD_MISSING_DIGITS)
    assert [(c["label"], c["digits"]) for c in site.list_cards(pg)] == [
        ("Blue Cash Everyday (12345)", "12345"), ("Amex EveryDay", "")]
    ctx.close()


def test_digits_in_a_product_name_do_not_identify_the_card_on_show(monkeypatch):
    name = SimpleNamespace(is_visible=lambda: True, inner_text=lambda: "Line of Credit 12345")
    fields = {site._SWITCHER_NAME_SEL: SimpleNamespace(count=lambda: 1, first=name),
              site._SWITCHER_NUM_SEL: SimpleNamespace(count=lambda: 0)}
    display = SimpleNamespace(locator=fields.__getitem__, inner_text=name.inner_text)
    monkeypatch.setattr(site, "_switcher_selected_container", lambda page: display)
    assert site._current_card_digits(SimpleNamespace()) == ""


def test_has_no_statements_ignores_footer_and_detects_german(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_FOOTER_HELP_LINE)
    # Help text inside <footer> should NOT trigger has_no_statements
    assert site.has_no_statements(pg) is False

    pg.set_content(HTML_GERMAN_NO_STATEMENTS)
    # German phrase inside <section> should trigger has_no_statements
    assert site.has_no_statements(pg) is True
    ctx.close()


def test_cmd_discover_stops_when_statements_page_fails_twice(monkeypatch):
    """cmd_discover must raise SystemExit(0) when goto_documents fails twice,
    and write a failure file first (#228)."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.page = lambda: SimpleNamespace(url="https://global.americanexpress.com/dashboard")
    app.check_session = lambda p: None
    written = []
    app.write_failure = lambda step, reason, **_kw: written.append((step, reason))
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(site, "goto_documents", lambda p: False)

    with pytest.raises(SystemExit) as exc:
        app_mod.App.cmd_discover(app)
    assert exc.value.code == 0
    assert written == [("open the statements list", "the statements page could not be reached")]


def test_cmd_discover_stops_when_card_has_zero_buttons_and_no_message(monkeypatch):
    """cmd_discover must raise SystemExit(0) when a card has 0 buttons and no empty message."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.page = lambda: SimpleNamespace(url="https://global.americanexpress.com/activity/statements")
    app.check_session = lambda p: None
    app.discovery = SimpleNamespace(data={})
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda p, quiet=False: None)
    monkeypatch.setattr(site, "card_on_show_last", lambda p, cards: cards)
    monkeypatch.setattr(site, "list_cards", lambda p, leave_out=(): [{"index": 0, "tid": "1", "label": "Card 1 (11111)", "digits": "11111", "name": "Card 1"},
                                                        {"index": 1, "tid": "2", "label": "Card 2 (22222)", "digits": "22222", "name": "Card 2"}])
    monkeypatch.setattr(site, "select_card", lambda p, c: True)
    monkeypatch.setattr(site, "collect_download_docs", lambda p, account="": [])
    monkeypatch.setattr(site, "has_no_statements", lambda p: False)

    with pytest.raises(SystemExit) as exc:
        app_mod.App.cmd_discover(app)
    assert exc.value.code == 0


def test_cmd_discover_single_card_preserves_unnamed_key(monkeypatch):
    """cmd_discover with one card listed passes account='' to collect_download_docs,
    preserving the :Unnamed key from main."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.page = lambda: SimpleNamespace(url="https://global.americanexpress.com/activity/statements")
    app.check_session = lambda p: None
    app.args = SimpleNamespace(start_date=None)
    app.config = {"default_start_date": "", "document_types": ["Statement"]}
    app.rules = []
    app.stats = {"discovered": 0, "skipped_out_of_scope": 0}
    app._record_rawdoc = lambda r, url: app_mod.App._record_rawdoc(app, r, url)
    stored_keys = {}
    app.discovery = SimpleNamespace(
        data=stored_keys,
        get=lambda k: stored_keys.get(k),
        update=lambda k, v, save=False: stored_keys.setdefault(k, v),
        save=lambda **k: None,
    )
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(app_mod.listing, "read_whole", lambda a: None)
    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda p, quiet=False: None)
    monkeypatch.setattr(site, "list_cards", lambda p, leave_out=(): [{"index": 0, "tid": "1", "label": "Only Card (12345)", "digits": "12345", "name": "Only Card"}])
    monkeypatch.setattr(site, "collect_download_docs", lambda p, account="": [
        site.RawDoc(title="Monthly Statement - October 11, 2026", date_text="2026-10-11", href="tid1", account=account)
    ])
    monkeypatch.setattr(app_mod.doc_types, "should_skip", lambda t, r: False)
    monkeypatch.setattr(app_mod.doc_types, "classify_document", lambda t, r: ("Statement", "Monthly Statement", "high"))
    monkeypatch.setattr(app_mod.doc_types, "wanted", lambda c, cfg: True)

    n = app_mod.App.cmd_discover(app, quiet=True)
    assert n == 1
    assert len(stored_keys) == 1
    recorded_key = list(stored_keys.keys())[0]
    assert recorded_key.endswith(":Unnamed")


def test_download_one_leaves_missing_card_for_manual_review(monkeypatch):
    """When a document's card is not found in the switcher, download_one leaves
    the document in State.NEEDS_MANUAL_REVIEW and returns cleanly without raising."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app._card_count = 2
    app.discovery = SimpleNamespace(data={})
    app.paths = SimpleNamespace(
        folder_for=lambda c: Path("/tmp"),
        manual_review=Path("/tmp/manual_review"),
    )
    app.config = {"max_path_length": 200, "min_pdf_bytes": 100}
    app.stats = {"duplicate_filenames": 0, "manual_review": 0}
    app.check_session = lambda p: None
    recorded = []
    app._record = lambda doc, st, notes="": recorded.append((st, notes))
    app._write_row = lambda *a, **k: None

    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "ensure_card", lambda p, acct, leave_out=(): False)  # Card not in switcher

    doc = Document(title="Monthly Statement", category="Statement", date="2026-10-11",
                   account="Closed Card (99999)")
    fake_page = SimpleNamespace()
    app_mod.App.download_one(app, fake_page, doc, "stmt.pdf")

    assert len(recorded) == 1
    state, notes = recorded[0]
    assert state == State.NEEDS_MANUAL_REVIEW
    assert "Could not switch to card" in notes or "not found in switcher" in notes


@pytest.mark.parametrize("card_count,skipped", [(2, 0), (1, 1)],
                         ids=["multiple-cards", "only-card-skipped"])
def test_download_one_leaves_an_unassigned_document_for_review(monkeypatch, card_count, skipped):
    app = SimpleNamespace(_leave_out=lambda: [])
    app._card_count = card_count
    app.discovery = SimpleNamespace(data={})
    app.paths = SimpleNamespace(
        folder_for=lambda c: Path("/tmp"),
        manual_review=Path("/tmp/manual_review"),
    )
    app.config = {"max_path_length": 200, "min_pdf_bytes": 100}
    app.stats = {"duplicate_filenames": 0, "manual_review": 0, "skipped_without_number": skipped}
    app.check_session = lambda p: None
    recorded = []
    app._record = lambda doc, st, notes="": recorded.append((st, notes))
    app._write_row = lambda *a, **k: None

    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "download_document", lambda *args: pytest.fail("pressed a Download"))

    doc = Document(title="Monthly Statement", category="Statement", date="2026-10-11",
                   account="")
    fake_page = SimpleNamespace()
    app_mod.App.download_one(app, fake_page, doc, "stmt.pdf")

    assert len(recorded) == 1
    state, notes = recorded[0]
    assert state == State.NEEDS_MANUAL_REVIEW
    assert "multiple cards" in notes


def test_card_switch_with_eval_disabled(browser):
    """Amex turns window.eval off. select_card must wait for the old button to hide
    via driver-level wait_for_element_state, not evaluate(), and succeed."""
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_EVAL_DISABLED_LATE_REDRAW)
    cards = site.list_cards(pg)
    assert len(cards) == 2
    assert site.select_card(pg, cards[1]) is True
    docs = site.collect_download_docs(pg, account=cards[1]["label"])
    assert len(docs) == 1
    assert docs[0].date_text == "2026-09-18"
    assert docs[0].account == "Amex EveryDay Card (67890)"
    ctx.close()


def test_card_switch_empty_to_full_card(browser):
    """When switching from an empty card to a full card, select_card must hold the
    previous card's empty message and wait until it clears, not returning immediately."""
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_EMPTY_CARD_TRANSITION)
    assert site.has_no_statements(pg) is True
    cards = site.list_cards(pg)
    assert len(cards) == 2
    assert site.select_card(pg, cards[1]) is True
    # Card 2 has statements, not an empty message
    assert site.has_no_statements(pg) is False
    docs = site.collect_download_docs(pg, account=cards[1]["label"])
    assert len(docs) == 1
    assert docs[0].date_text == "2026-09-18"
    ctx.close()


def test_cmd_discover_one_empty_card_one_full_card(browser, monkeypatch):
    """cmd_discover on an account with Card 1 empty and Card 2 having statements
    completes cleanly and records Card 2's statements."""
    app = SimpleNamespace(_leave_out=lambda: [])
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_EMPTY_CARD_TRANSITION)
    app.page = lambda: pg
    app.check_session = lambda p: None
    stored_docs = {}
    app.discovery = SimpleNamespace(
        data=stored_docs,
        update=lambda k, v, save=False: stored_docs.setdefault(k, v),
        save=lambda **k: None,
    )
    app._record_rawdoc = lambda r, url: 1
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(app_mod.listing, "read_whole", lambda a: None)
    monkeypatch.setattr(site, "goto_documents", lambda p: True)

    app.stats = {"discovered": 0}
    n = app_mod.App.cmd_discover(app, quiet=True)
    assert n == 1
    ctx.close()


def test_card_switch_turned_off_option_leaves_its_card(browser, monkeypatch):
    """A disabled/turned off card option in the switcher is not pressed. The
    card is marked for Discover to go on without it, the switcher is closed
    so nothing covers the next press, and the card on show stays on show."""
    monkeypatch.setattr(pressing, "PRESS_MS", 500)
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_TURNED_OFF_CARD_OPTION)
    cards = site.list_cards(pg)
    assert len(cards) == 2
    # Card 2 is disabled
    assert site.select_card(pg, cards[1]) is False
    assert cards[1]["turned_off"] is True
    assert pg.locator(site._SWITCHER_COMBOBOX_SEL).get_attribute("aria-expanded") == "false"
    assert site.current_card_label(pg) == "Active Card (11111)"
    ctx.close()


def test_german_paperless_notice_not_treated_as_no_statements(browser):
    """The notice 'Sie erhalten keine Abrechnungen per Post' must not match has_no_statements."""
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_content(HTML_GERMAN_PAPERLESS_NOTICE)
    assert site.has_no_statements(pg) is False
    ctx.close()


def test_download_one_on_single_card_does_not_call_list_cards(monkeypatch):
    """On a single-card account, download_one does not call list_cards when doc.account is empty."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app._card_count = 1
    app.paths = SimpleNamespace(
        folder_for=lambda c: Path("/tmp"),
        manual_review=Path("/tmp/manual_review"),
    )
    app.config = {"max_path_length": 200, "min_pdf_bytes": 100}
    class _Stats(dict):
        def __missing__(self, key):
            if key in ("new_files", "dates"):
                self[key] = []
            else:
                self[key] = 0
            return self[key]

    app.stats = _Stats()
    app.check_session = lambda p: None
    app.discovery = SimpleNamespace(data={})
    app.journal = SimpleNamespace(checkpoint=lambda *a, **kw: None)
    app._record = lambda *a, **kw: None
    app._write_row = lambda *a, **kw: None

    called = []
    taken = []
    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "list_cards", lambda p, leave_out=(): called.append("list_cards") or [])
    monkeypatch.setattr(site, "download_document", lambda p, c, d, o: taken.append(d) or True)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda p, quiet=True: None)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a, **kw: SimpleNamespace(ok=True, message="", size_bytes=1000, page_count=1))

    doc = Document(title="Monthly Statement", category="Statement", date="2026-10-11", account="")
    fake_page = SimpleNamespace()
    app_mod.App.download_one(app, fake_page, doc, "stmt.pdf")

    assert called == [], "list_cards should not be called for single-card account downloads"
    assert taken == ["2026-10-11"], "the document went to review instead of being taken"


# ---------------------------------------------------------------------------
# A card switch, on pages made for what each wait is there for
# ---------------------------------------------------------------------------

def statement_row(date: str) -> str:
    """One row, with its Download twice, the copy for a wide window and the
    hidden one for a narrow window, the wide one first."""
    tid = "axp-pdf-statements/common/Table/recent-statements/%s/download-button" % date
    return ('<div class="row"><button class="dl" data-testid="%s">Download</button>'
            '<button class="dl mobile" style="display:none" data-testid="%s">Download</button></div>'
            % (tid, tid))


def switch_page(area: str, on_switch: str = "", style: str = "", before: str = "",
                on_load: str = "", on_back: str = "") -> str:
    """A statements page with eval off and two cards, Alpha on show, that
    counts the presses of Bravo's option in #presses. `area` is what the
    statements area holds and `on_switch` what pressing Bravo's option does,
    with moveSwitcher() to show Bravo in the switcher and draw(html) to fill
    the statements area. `before` is drawn ahead of the switcher, #card-switcher,
    `on_load` runs as the page opens, and `on_back` runs when Alpha's option
    is pressed, which shows Alpha in the switcher."""
    def card(name, digits):
        return ('<span data-testid="simple_switcher_display_name">%s</span>'
                '<span data-testid="simple_switcher_display_number">••••%s</span>' % (name, digits))
    return """<!doctype html><html><head><meta charset="utf-8"><title>Statements</title>
<script>window.eval = function () { throw new Error('eval is disabled'); };</script>
<style>%(style)s</style></head><body>
%(before)s
<div id="card-switcher" data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;">
  <div data-testid="simple_switcher_selected_option_display">%(alpha)s</div>
</div>
<div role="listbox">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option" style="display:none;">%(alpha)s</div>
  <div data-testid="simple_switcher_product_option_CARD_2" role="option" style="display:none;">%(bravo)s</div>
</div>
<section id="table-area">%(area)s</section>
<span id="presses">0</span>
<script>
const cb = document.getElementById('card-switcher');
const opts = document.querySelectorAll('[role="option"]');
const area = document.getElementById('table-area');
function moveSwitcher() {
  cb.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `%(bravo)s`;
}
function draw(html) { area.innerHTML = html; }
cb.addEventListener('click', () => {
  const open = cb.getAttribute('aria-expanded') === 'true';
  cb.setAttribute('aria-expanded', open ? 'false' : 'true');
  opts.forEach(o => o.style.display = open ? 'none' : 'block');
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_2"]').addEventListener('click', () => {
  const presses = document.getElementById('presses');
  presses.textContent = Number(presses.textContent) + 1;
  cb.setAttribute('aria-expanded', 'false');
  opts.forEach(o => o.style.display = 'none');
  %(on_switch)s
});
document.querySelector('[data-testid="simple_switcher_product_option_CARD_1"]').addEventListener('click', () => {
  cb.setAttribute('aria-expanded', 'false');
  opts.forEach(o => o.style.display = 'none');
  cb.querySelector('[data-testid="simple_switcher_selected_option_display"]').innerHTML = `%(alpha)s`;
  %(on_back)s
});
%(on_load)s
</script></body></html>""" % {"alpha": card("Alpha Card", "11111"), "bravo": card("Bravo Card", "22222"),
                              "area": area, "on_switch": on_switch, "style": style,
                              "before": before, "on_load": on_load, "on_back": on_back}


@pytest.fixture
def page_of(browser):
    """A page in a context of its own, drawn from the html handed to it."""
    contexts = []

    def _page(html: str):
        ctx = browser.new_context()
        contexts.append(ctx)
        pg = ctx.new_page()
        pg.set_content(html)
        return pg

    yield _page
    for ctx in contexts:
        ctx.close()


@pytest.mark.parametrize("text,account,named", [
    ("Account Ending 1-11111", "Alpha Card (11111)", True),
    ("Account Ending 1-22222", "Alpha Card (11111)", False),
    ("Card Number XXXX-XXXXXX-11111", "Alpha Card (11111)", True),
    ("Reference 111112", "Alpha Card (11111)", False),
    ("", "Alpha Card (11111)", False),
    ("Account Ending 1-11111", "Alpha Card", False),
])
def test_a_pdf_names_its_card_by_the_digits_it_ends_in(text, account, named):
    assert site.names_card(text, account) is named


def test_a_list_none_of_whose_downloads_shows_stops_before_the_switch(page_of, monkeypatch):
    """A button that does not show reads as gone from the start, so with every
    Download hidden there is nothing to hold, and the old list would be taken
    for the new card's. The card is not pressed, and the switcher is closed."""
    monkeypatch.setattr(site, "LIST_WAIT_MS", 500)
    pg = page_of(switch_page(statement_row("2030-11-11"), style=".dl { display: none; }"))
    cards = site.list_cards(pg)
    with pytest.raises(pressing.Stop) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.reason == "no download button shows"
    assert pg.locator("#presses").inner_text() == "0"
    assert pg.locator(site._SWITCHER_COMBOBOX_SEL).get_attribute("aria-expanded") == "false"


def test_a_list_that_goes_as_the_switcher_opens_stops_before_the_switch(page_of):
    """The list showed, and is gone by the time it is to be held, so there is
    again nothing to hold. The card is not pressed, and the switcher is closed."""
    pg = page_of(switch_page(statement_row("2030-11-11"), on_load=(
        "cb.addEventListener('click', () => document.querySelectorAll('.dl')"
        ".forEach(b => b.style.display = 'none'));")))
    with pytest.raises(pressing.Stop) as stop:
        site.select_card(pg, {"label": "Bravo Card (22222)", "digits": "22222"})
    assert stop.value.reason == "no download button shows"
    assert pg.locator("#presses").inner_text() == "0"
    assert pg.locator(site._SWITCHER_COMBOBOX_SEL).get_attribute("aria-expanded") == "false"


def test_discover_stops_on_a_switch_that_failed_for_any_other_reason(monkeypatch):
    """Only a card the page has turned off is gone on from. Any other False
    from select_card is a switch that failed, which stops Discover."""
    app = SimpleNamespace(_leave_out=lambda: [])
    app.page = lambda: SimpleNamespace(url="https://global.americanexpress.com/activity/statements")
    app.check_session = lambda p: None
    app.discovery = SimpleNamespace(data={})
    noted = []
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(app_mod.listing, "read_whole", lambda a: noted.append("whole"))
    monkeypatch.setattr(site, "goto_documents", lambda p: True)
    monkeypatch.setattr(site, "close_file_type_dialog", lambda p, quiet=False: None)
    monkeypatch.setattr(site, "card_on_show_last", lambda p, cards: cards)
    monkeypatch.setattr(site, "list_cards", lambda p, leave_out=(): [
        {"index": 0, "tid": "1", "label": "Card 1 (11111)", "digits": "11111", "name": "Card 1"},
        {"index": 1, "tid": "2", "label": "Card 2 (22222)", "digits": "22222", "name": "Card 2"}])
    monkeypatch.setattr(site, "select_card", lambda p, c: False)

    with pytest.raises(pressing.NoAnswer):
        app_mod.App.cmd_discover(app)
    assert noted == []


def test_the_empty_message_held_is_the_words_and_not_the_region_around_them(page_of):
    """The region around the words stays whatever is drawn in it, so a wait on
    it could only run out. The words are held however deep they sit."""
    pg = page_of(switch_page('<div class="wrap"><p id="empty"><span id="words">'
                             "No statements available</span></p></div>"))
    el = site._get_no_statements_element(pg)
    assert el.get_attribute("id") == "words"


def test_the_region_is_held_when_nothing_inside_it_says_the_words(page_of):
    pg = page_of(switch_page("No statements available"))
    assert site._get_no_statements_element(pg).get_attribute("id") == "table-area"


def test_a_switcher_that_opens_on_no_card_answers_none_and_is_closed(page_of, monkeypatch):
    monkeypatch.setattr(site, "LINK_WAIT_MS", 300)
    pg = page_of("""<!doctype html><meta charset="utf-8">
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="cursor:pointer;"
     onclick="this.setAttribute('aria-expanded', this.getAttribute('aria-expanded') === 'true' ? 'false' : 'true')">
  <span data-testid="simple_switcher_display_name">Solo Card</span>
</div>""")
    assert site.list_cards(pg) is None
    assert pg.locator(site._SWITCHER_COMBOBOX_SEL).get_attribute("aria-expanded") == "false"


def test_no_switcher_at_all_is_an_empty_list_and_not_a_switcher_unread(page_of, monkeypatch):
    monkeypatch.setattr(site, "LINK_WAIT_MS", 300)
    assert site.list_cards(page_of("<!doctype html><p>Statements</p>")) == []


def test_a_document_of_a_card_behind_a_switcher_that_will_not_open_is_left(page_of, monkeypatch,
                                                                         capsys):
    """A statement filed by card and a switcher that shows none is left for
    review by the caller, which a False says, and never taken from whatever
    card is on show."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 300)
    pg = page_of("""<!doctype html><meta charset="utf-8">
<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox">
  <span data-testid="simple_switcher_display_number">••••11111</span>
</div>""")
    assert site.ensure_card(pg, "Bravo Card (22222)") is False


def test_goto_documents_leaves_the_switcher_alone_where_the_link_shows(open_page, monkeypatch):
    """A person with one card reached the statements through this link before
    any switcher was pressed, so a switcher that would not open, here one
    turned off, must not stop them on /overview."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 100)
    server = MockAmexServer()
    server.routes["/overview"] = """<!doctype html><html><head><meta charset="utf-8"><title>Overview</title></head>
<body>
<button disabled data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox">Solo Card</button>
<a href="/activity/statements">Statements &amp; Activity</a>
</body></html>"""
    page = open_page("/overview", server)
    assert site.goto_documents(page) is True
    assert "/activity/statements" in page.url


@pytest.mark.parametrize("html,says", [
    ("<main><section id='table-area'><p>No statements available</p></section></main>", True),
    ("<main><section id='table-area'></section><section><p>Older cards, there are no statements "
     "available before 2015.</p></section></main>", False),
    ("<main><section id='table-area'></section><p>If you just opened your account, you have no "
     "statements yet.</p></main>", False),
    ("<main><section id='table-area'></section><section><p>You chose paperless, so you will get "
     "no billing statements by mail.</p></section></main>", False),
    ("<main><section id='table-area'><p>You chose paperless, so you will get no billing "
     "statements by mail.</p></section></main>", False),
    ("<main><section id='table-area'></section><section><p>Sie erhalten keine Abrechnungen per "
     "Post.</p></section></main>", False),
    ("<main><section id='table-area'></section></main><footer><p>There are no statements "
     "available yet.</p></footer>", False),
    ("<main><section id='table-area'></section></main><footer><div class='empty-note'>There are "
     "no statements available yet.</div></footer>", False),
], ids=["the-pages-own-words", "help-line-in-a-section", "help-line-in-a-paragraph",
        "paperless-note-in-a-section", "paperless-note-in-the-area", "german-paperless-note",
        "footer-help-line", "footer-help-line-in-an-empty-note"])
def test_only_the_statements_own_region_says_a_card_is_empty(page_of, html, says):
    """A card read as empty is a card whose statements are never read, so a
    help line with the same words and no list drawn must not pass for it."""
    assert site.has_no_statements(page_of("<!doctype html>" + html)) is says


NEW_ROW = statement_row("2030-11-22")


def test_a_list_that_redraws_while_the_switcher_never_moves_stops(page_of, monkeypatch):
    """The list changes and the switcher goes on showing the old card, so
    whose list this is could not be told, and it is read as nobody's."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    pg = page_of(switch_page(statement_row("2030-11-11"), "draw(`%s`);" % NEW_ROW))
    cards = site.list_cards(pg)
    with pytest.raises(pressing.NoAnswer) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.reason == "the card did not switch"


@pytest.mark.parametrize("on_switch", [
    "moveSwitcher(); draw(''); setTimeout(() => draw(`%s`), 2000);" % NEW_ROW,
    "moveSwitcher(); area.hidden = true; "
    "setTimeout(() => { draw(`%s`); area.hidden = false; }, 2000);" % NEW_ROW,
], ids=["cleared", "hidden"])
def test_a_list_that_goes_at_once_and_comes_back_is_waited_for(page_of, on_switch):
    """The old list goes the moment the card is pressed and the new one comes
    two seconds later. Read in between, the card has no list, or the old one
    still in the page under a hidden parent."""
    pg = page_of(switch_page(statement_row("2030-11-11"), on_switch))
    cards = site.list_cards(pg)
    assert site.select_card(pg, cards[1]) is True
    docs = site.collect_download_docs(pg, account=cards[1]["label"])
    assert [d.date_text for d in docs] == ["2030-11-22"]


def test_goto_documents_arrives_on_a_card_with_no_statements(open_page, monkeypatch):
    """An empty card has no Download to arrive by. The address says the page
    is open, and the list is for the caller to read."""
    monkeypatch.setattr(site, "LIST_WAIT_MS", 200)
    server = MockAmexServer()
    server.routes["/activity/statements"] = HTML_GERMAN_NO_STATEMENTS
    page = open_page("/activity/statements", server)
    assert site.goto_documents(page) is True
    assert site.list_shows(page) is True


def test_a_card_with_no_list_and_no_message_beside_a_full_card_stops_discover(page_of, monkeypatch):
    """The second card shows neither a list nor the page's own words. The first
    card's statements keep the check after the loop happy, so the check has to
    be made card by card, or the list is noted whole with a card missing."""
    monkeypatch.setattr(site, "LIST_WAIT_MS", 500)
    pg = page_of(switch_page(statement_row("2030-11-11"), "moveSwitcher(); draw('');",
                             on_back="draw(`%s`);" % statement_row("2030-11-11")))
    app = SimpleNamespace(page=lambda: pg, _leave_out=lambda: [], check_session=lambda p: None,
                          _record_rawdoc=lambda r, url: 1, stats={"discovered": 0},
                          discovery=SimpleNamespace(data={}, save=lambda **k: None))
    noted = []
    monkeypatch.setattr(app_mod.listing, "started", lambda a: None)
    monkeypatch.setattr(app_mod.listing, "read_whole", lambda a: noted.append("whole"))
    monkeypatch.setattr(site, "goto_documents", lambda p: True)

    with pytest.raises(SystemExit):
        app_mod.App.cmd_discover(app, quiet=True)
    assert noted == []


def test_a_read_that_fails_never_counts_as_the_old_list_gone():
    """Any evaluate throws on American Express, so a wait that took a throw
    for the list having gone would pass at once there."""
    class Broken:
        def is_visible(self):
            raise RuntimeError("eval is disabled")

    broken = Broken()
    assert site._still_showing(SimpleNamespace(wait_for_timeout=lambda ms: None), [broken]) == [broken]


def year_row(year: str, attr: str = "data-testid") -> str:
    """A year-end summary's row, its Download twice like statement_row's."""
    tid = "axp-pdf-statements/common/Table/year-end-summary/%s/download-button" % year
    return ('<div class="row ye"><button class="dl" %s="%s">Download</button>'
            '<button class="dl mobile" style="display:none" %s="%s">Download</button></div>'
            % (attr, tid, attr, tid))


def test_a_kept_row_renamed_after_the_switch_is_refused_by_its_name_then(page_of, monkeypatch):
    """The year-end row stays through the switch as it was, and the page
    renames it to the next card's year later, with the card before's PDF
    still behind it. The row is read again each time it is asked about, so
    whatever it is named by then is refused. The year it carried at the
    switch alone would have let the press through under its new name."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 1000)
    rename = ("document.querySelectorAll('.row.ye button').forEach(b => b.setAttribute('data-testid', "
              "b.getAttribute('data-testid').replace('/2030/', '/2029/')));")
    pg = page_of(switch_page(statement_row("2030-11-11") + year_row("2030"),
                             "moveSwitcher(); area.firstElementChild.outerHTML = `%s`; "
                             "setTimeout(() => { %s }, 6000);" % (NEW_ROW, rename)))
    cards = site.list_cards(pg)
    assert site.select_card(pg, cards[1]) is True
    assert site.kept_on_show(pg) == {("ye", "2030")}
    assert site.stayed_from_the_card_before(pg, "Year-End Summary", "2030-12-31") is True
    assert site.stayed_from_the_card_before(pg, "Statement", "2030-11-22") is False

    pg.wait_for_timeout(6500)
    assert site.kept_on_show(pg) == {("ye", "2029")}
    assert site.stayed_from_the_card_before(pg, "Year-End Summary", "2029-12-31") is True


@pytest.mark.parametrize("attr", ["data-testid", "data-test-id"])
def test_the_next_cards_own_rows_are_told_from_the_kept_ones_by_either_name(page_of, monkeypatch, attr):
    """A page in another language writes test ids as data-test-id (#107), and
    a kept year-end row under either name says nothing of the next card's list."""
    monkeypatch.setattr(site, "LIST_WAIT_MS", 500)
    kept_only = page_of("<!doctype html><main>%s</main>" % year_row("2030", attr))
    assert site._new_rows_come(kept_only, ["2030"]) is False
    with_new = page_of("<!doctype html><main>%s%s</main>" % (
        year_row("2030", attr), statement_row("2030-11-22").replace("data-testid", attr)))
    assert site._new_rows_come(with_new, ["2030"]) is True


def test_a_kept_row_renamed_while_its_section_opens_is_not_pressed(page_of, tmp_path):
    """The check is made at the last moment before the press. Opening the
    Year End Summary section takes a press and a wait, and the page renames
    the kept row to the document's name meanwhile, so a check made before the
    section opened would have let the press through."""
    pg = page_of("""<!doctype html><meta charset="utf-8">
<script>window.eval = function () { throw new Error('eval is disabled'); };</script>
<button type="button" id="ye-head" aria-expanded="false">Year End Summary</button>
<section id="table-area">%s</section><span id="presses">0</span>
<script>
document.getElementById('ye-head').addEventListener('click', (e) => {
  e.target.setAttribute('aria-expanded', 'true');
  document.querySelectorAll('.row.ye button').forEach(b => b.setAttribute('data-testid',
    b.getAttribute('data-testid').replace('/2031/', '/2030/')));
});
document.querySelectorAll('.row.ye button').forEach(b => b.addEventListener('click', () => {
  const p = document.getElementById('presses'); p.textContent = Number(p.textContent) + 1;
}));
</script>""" % year_row("2031"))
    site._note_kept(pg, [pg.locator(".row.ye button").first.element_handle()])
    try:
        assert site.stayed_from_the_card_before(pg, "Year-End Summary", "2030-12-31") is False
        with pytest.raises(site.KeptRow):
            site.download_document(pg, "Year-End Summary", "2030-12-31", tmp_path / "summary.pdf")
        assert pg.locator("#ye-head").get_attribute("aria-expanded") == "true"
        assert pg.locator("#presses").inner_text() == "0"
    finally:
        site._KEPT.pop(id(pg), None)


def test_a_kept_row_that_cannot_be_read_could_be_any_documents():
    class Broken:
        def get_attribute(self, name, **kwargs):
            raise RuntimeError("eval is disabled")

    page = SimpleNamespace()
    site._note_kept(page, [Broken()])
    try:
        assert site.kept_on_show(page) is None
        assert site.stayed_from_the_card_before(page, "Statement", "2030-11-11") is True
    finally:
        site._KEPT.pop(id(page), None)
    assert site.kept_on_show(page) == set()


def test_a_kept_row_whose_test_id_cannot_be_read_is_never_left_out_as_a_year_end_row():
    """A row that stayed and cannot be read now could be anything, so the
    switch is not taken for one that kept only year-end rows."""
    class Broken:
        def get_attribute(self, name, **kwargs):
            raise RuntimeError("eval is disabled")

    broken = Broken()
    tid = "axp-pdf-statements/common/Table/year-end-summary/2030/download-button"
    assert site._kept_years([(broken, [tid])], [broken]) is None


def test_an_empty_message_that_never_goes_stops_the_switch(page_of, monkeypatch):
    """The switcher moves and the words of the card before stay, with no list
    drawn. Whether the new card is empty or its list is late cannot be told,
    so it is not called empty."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 500)
    pg = page_of(switch_page("<p>No statements available</p>", "moveSwitcher();"))
    cards = site.list_cards(pg)
    with pytest.raises(pressing.NoAnswer) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.reason == "the statements did not switch"
    assert stop.value.list_unread is True


# A hidden copy of the switcher, drawn first, naming a card nobody has. Each
# read of it would answer this card or nothing.
HIDDEN_SWITCHER = """<div data-testid="simple_switcher_combobox" aria-expanded="false" role="combobox" style="display:none">
  <div data-testid="simple_switcher_selected_option_display">
    <span data-testid="simple_switcher_display_name">Hidden Copy</span>
    <span data-testid="simple_switcher_display_number">••••99999</span>
  </div>
</div>"""


def test_a_hidden_first_copy_of_the_switcher_is_passed_over(page_of):
    """Listing, reading the card on show, switching and closing all go by the
    copy that shows. The first copy answered [] from list_cards, which reads
    two cards as one with nothing said."""
    pg = page_of(switch_page(statement_row("2030-11-11"), "moveSwitcher(); draw(`%s`);" % NEW_ROW,
                             before=HIDDEN_SWITCHER))
    cards = site.list_cards(pg)
    assert [c["label"] for c in cards] == ["Alpha Card (11111)", "Bravo Card (22222)"]
    assert pg.locator("#card-switcher").get_attribute("aria-expanded") == "false"
    assert site.current_card_label(pg) == "Alpha Card (11111)"
    assert site.select_card(pg, cards[1]) is True
    assert pg.locator("#presses").inner_text() == "1"
    assert site.current_card_label(pg) == "Bravo Card (22222)"
    assert [d.date_text for d in site.collect_download_docs(pg)] == ["2030-11-22"]


def test_a_copy_that_shows_late_is_waited_for_past_a_hidden_first_copy(page_of, monkeypatch):
    """The wait ends when any copy shows. page.wait_for_selector watches the
    first copy alone, so it would run out its whole time on the hidden one."""
    pg = page_of(switch_page(statement_row("2030-11-11"), style="#card-switcher { display: none; }",
                             before=HIDDEN_SWITCHER,
                             on_load="setTimeout(() => { cb.style.display = 'block'; }, 1000);"))
    waits = testkit.Waits(monkeypatch)
    with waits.counted() as taken:
        cards = site.list_cards(pg)
    assert len(cards) == 2
    assert not [w for w in taken if "Timeout" in w.what], taken


def test_the_card_on_show_is_read_from_the_display_that_shows(page_of):
    """A display drawn beside the switcher rather than inside it, with the
    first copy of it hidden."""
    pg = page_of("""<!doctype html><meta charset="utf-8">
<div data-testid="simple_switcher_combobox" role="combobox">Change card</div>
<div data-testid="simple_switcher_selected_option_display" style="display:none">
  <span data-testid="simple_switcher_display_name">Hidden Copy</span>
  <span data-testid="simple_switcher_display_number">••••99999</span>
</div>
<div data-testid="simple_switcher_selected_option_display">
  <span data-testid="simple_switcher_display_name">Alpha Card</span>
  <span data-testid="simple_switcher_display_number">••••11111</span>
</div>""")
    assert site.current_card_label(pg) == "Alpha Card (11111)"


def test_goto_documents_presses_the_copy_of_the_switcher_that_shows(open_page, monkeypatch):
    monkeypatch.setattr(site, "LINK_WAIT_MS", 100)
    monkeypatch.setattr(site, "LIST_WAIT_MS", 200)
    server = MockAmexServer()
    server.routes["/overview"] = HTML_OVERVIEW.replace("<body>", "<body>" + HIDDEN_SWITCHER).replace(
        "const cb = document.querySelector('[data-testid=\"simple_switcher_combobox\"]');",
        "const cb = document.querySelectorAll('[data-testid=\"simple_switcher_combobox\"]')[1];")
    page = open_page("/overview", server)
    assert site.goto_documents(page) is True
    assert "/activity/statements" in page.url


def test_copies_of_the_switcher_with_none_showing_cannot_say_which_cards_there_are(page_of,
                                                                                   monkeypatch):
    """A switcher in the page that does not show is not a page with no
    switcher, so the answer is None, never the [] of one card."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 300)
    pg = page_of(switch_page(statement_row("2030-11-11"), style="#card-switcher { display: none; }",
                             before=HIDDEN_SWITCHER))
    assert site.list_cards(pg) is None
    assert site.select_card(pg, {"label": "Bravo Card (22222)", "digits": "22222"}) is False


def test_an_old_list_that_never_goes_leaves_the_list_unread(page_of, monkeypatch):
    """The switcher moves and the old list stays. Only a run that lists goes
    through this wait again, so the stop leaves the list unread."""
    monkeypatch.setattr(site, "LINK_WAIT_MS", 500)
    pg = page_of(switch_page(statement_row("2030-11-11"), "moveSwitcher();"))
    cards = site.list_cards(pg)
    with pytest.raises(pressing.NoAnswer) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.reason == "the statements did not switch"
    assert stop.value.list_unread is True


@pytest.mark.parametrize("kind,after_a_press,answers", [
    (pressing.Covered, False, None), (pressing.Unread, False, None), (pressing.NotPressed, True, None),
    (pressing.Covered, True, "stops"), (pressing.NoAnswer, True, "stops"), (pressing.Unsure, True, "stops")],
    ids=["covered", "unread", "not-pressed", "came-over-as-it-was-pressed", "no-answer", "unsure"])
def test_a_press_of_the_switcher_that_did_not_land_answers_none(page_of, monkeypatch, kind,
                                                                after_a_press, answers):
    """A press refused or not made leaves the page as it was, so the run goes
    on as it did before anything pressed the switcher. A press that may have
    reached something stops the run like any other."""
    pg = page_of(switch_page(statement_row("2030-11-11")))

    def press(*args, **kwargs):
        raise kind("open the card switcher", "the press", ["The press."], after_a_press=after_a_press)
    monkeypatch.setattr(pressing, "click", press)
    if answers == "stops":
        with pytest.raises(kind):
            site.list_cards(pg)
    else:
        assert site.list_cards(pg) is None


def test_goto_documents_presses_the_option_that_shows(open_page, monkeypatch):
    monkeypatch.setattr(site, "LINK_WAIT_MS", 100)
    monkeypatch.setattr(site, "LIST_WAIT_MS", 200)
    server = MockAmexServer()
    server.routes["/overview"] = HTML_OVERVIEW.replace('<div role="listbox">', """<div style="display:none">
  <div data-testid="simple_switcher_product_option_CARD_1" role="option">Hidden Copy</div>
</div>
<div role="listbox">""")
    page = open_page("/overview", server)
    assert site.goto_documents(page) is True
    assert "/activity/statements" in page.url


@pytest.mark.parametrize("after_a_press", [True, False], ids=["may-have-landed", "refused"])
def test_a_stop_at_the_option_leaves_the_list_unread_once_it_may_have_landed(page_of, monkeypatch,
                                                                            after_a_press):
    """A press of the option that may have reached the page can move the
    switcher with the run stopped, so a Resume must not carry on from it. One
    refused before it was made changed nothing."""
    pg = page_of(switch_page(statement_row("2030-11-11")))
    cards = site.list_cards(pg)
    real = pressing.click

    def press(page, locator, **kwargs):
        if kwargs.get("step") == "switch card":
            raise pressing.NoAnswer("switch card", "the press", ["The press."], after_a_press=after_a_press)
        return real(page, locator, **kwargs)
    monkeypatch.setattr(pressing, "click", press)
    with pytest.raises(pressing.NoAnswer) as stop:
        site.select_card(pg, cards[1])
    assert stop.value.list_unread is after_a_press
