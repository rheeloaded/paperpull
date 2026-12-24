"""Run the PostBox dialog guard with a visible panel beside a visible row."""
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
const guard = eval('(' + fs.readFileSync(0, 'utf8') + ')');
const [selector, prompt, label] = process.argv.slice(1);
const row = {
  offsetWidth: 100,
  getBoundingClientRect: () => ({left: 0, right: 100, top: 0, bottom: 20}),
  contains: () => false,
};
const panel = {
  tagName: 'ASIDE',
  offsetWidth: 100,
  innerText: prompt,
  getAttribute: name => ({role: 'dialog', 'aria-label': label || null})[name] ?? null,
  getBoundingClientRect: () => ({left: 150, right: 250, top: 0, bottom: 20}),
  closest: () => null,
  querySelectorAll: () => [],
  contains: () => false,
};
global.window = {innerWidth: 800, innerHeight: 600};
global.getComputedStyle = () => ({visibility: 'visible', position: 'static'});
global.document = {
  body: {querySelectorAll: () => [panel]},
  querySelectorAll: sel => sel === selector ? [row] : [],
};
console.log(guard(selector));
"""


@pytest.mark.parametrize("prompt, label", [
    pytest.param("Bestätigen Sie den Auftrag auf Ihrem photoTAN-Lesegerät", "",
                 id="lesegeraet"),
    pytest.param("Confirm the order on your photoTAN reader", "", id="reader"),
    pytest.param("Bitte freigeben", "Freigabe", id="freigabe"),
    pytest.param("Bestätigen Sie den Auftrag auf Ihrem photoTAN‑Lesegerät", "",
                 id="nonbreaking-hyphen"),
])
def test_an_approval_prompt_beside_the_postbox_stops_the_read(prompt, label):
    node, _ = compute_driver_executable()
    result = subprocess.run([node, "-e", HARNESS, site.ROWS, prompt, label],
                            input=site._DIALOG_JS, capture_output=True,
                            encoding="utf-8", check=True, timeout=15)
    assert result.stdout.strip() == "true"
