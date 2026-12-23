"""Run the PostBox row reader with inline text and badges beside the title."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from playwright._impl._driver import compute_driver_executable

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
import comdirect_site as site

HARNESS = r"""
const fs = require('fs');
const read = eval('(' + fs.readFileSync(0, 'utf8') + ')');
const [selector, titleSelector, example] = process.argv.slice(1);
const text = data => ({nodeType: 3, data});
const element = (tagName, childNodes = []) => ({
  nodeType: 1, tagName, childNodes, offsetWidth: 100,
  get innerText() { return childNodes.map(n => n.data ?? n.innerText).join(''); },
  matches: () => false, closest: () => null,
  querySelector: () => null, querySelectorAll: () => [],
  getAttribute: () => null,
});
const span = data => element('SPAN', [text(data)]);
const splitTitle = example === 'title' || example === 'title-spans';
const title = splitTitle ? 'Neukunden-Information' : 'Finanzreport';
const prefix = span('Neu');
const tail = example === 'title-spans' ? span('kunden-Information') : text('kunden-Information');
prefix.nextSibling = tail;
const link = element('A', splitTitle ? [prefix, tail] : [text(title)]);
const titleParts = splitTitle ? link.childNodes.filter(n => n.nodeType === 1) : [];
for (const part of titleParts)
  part.closest = q => q.split(', ').includes('a') ? link : null;
link.getAttribute = name => name === 'aria-label' ? 'Dokument: ' + title : null;
link.querySelectorAll = q => q === '*' ? titleParts : [];
const badges = example.startsWith('badge') ? [span('Nicht'), span('gelesen')] : [];
if (example === 'badge-after-pdf') badges.unshift(span('PDF'));
const cell = element('TD', [link, ...badges]);
const row = element('TR', [cell]);
const table = {...element('TABLE'), tBodies: [{rows: [row]}]};
row.cells = [cell];
row.closest = q => q === 'table' ? table : null;
row.querySelectorAll = q => q === titleSelector ? [link] :
  q === '*' ? [cell, link, ...link.querySelectorAll('*'), ...badges] : [];
link.closest = q => q === 'td,th' ? cell : q.split(', ').includes('a') ? link : null;
global.Node = {ELEMENT_NODE: 1, TEXT_NODE: 3};
global.NodeFilter = {SHOW_TEXT: 4};
global.window = {innerWidth: 800, innerHeight: 600};
global.getComputedStyle = el => ({visibility: 'visible', fontWeight: '400',
  display: ['A', 'SPAN'].includes(el.tagName) ? 'inline' : 'block'});
global.document = {
  body: element('BODY'),
  querySelectorAll: q => q === selector ? [row] : [],
  createTreeWalker: () => ({nextNode: () => null}),
};
console.log(JSON.stringify(read(selector).rows[0]));
"""


@pytest.mark.parametrize("example, unread", [
    ("badge", True), ("title", False), ("badge-after-pdf", True), ("title-spans", False),
])
def test_split_badge_and_title_unread_state(example, unread):
    node, _ = compute_driver_executable()
    result = subprocess.run([node, "-e", HARNESS, site.ROWS, site.TITLE_LINK, example],
                            input=site._ROWS_JS, capture_output=True,
                            encoding="utf-8", check=True, timeout=15)
    assert site._looks_unread(json.loads(result.stdout)) is unread
