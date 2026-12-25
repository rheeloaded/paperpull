"""An empty filing preview has no changes to apply."""

import subprocess
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright")

PANEL = Path(__file__).resolve().parents[1] / "static" / "app.js"

CHECK = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const [path, kind] = process.argv.slice(1);
const nodes = new Map();
const get = id => {
  if (!nodes.has(id)) nodes.set(id, {addEventListener() {}, showModal() {}, scrollIntoView() {}});
  return nodes.get(id);
};
const page = fs.readFileSync(path, 'utf8').replace('__SERVER__', 'false');
const setup = `
  const ottonova = {app: 'Health Documents', account: 'primary', provider: 'ottonova'};
  const other = {app: 'Other Documents', account: 'primary', provider: 'Other'};
  ROWS = [ottonova, other];
  META = {apps: {[ottonova.app]: {}, [other.app]: {}}};
  let lines = ['Proposed changes for 1 file(s).'];
  let otherLines = ['1 file(s) would be renamed.'];
  let starts = 0;
  startRun = (r, action, opts) => {
    starts++;
    RUN.lines = r === ottonova ? lines : otherLines;
    opts.onDone('0');
    return true;
  };
`;
const check = kind === 'batch' ? `
  nmOffer([ottonova.app, other.app]);
  lines = ['No changes proposed.'];
  otherLines = ['Every file is already named the way this app names them.'];
  nmRename(false);
  assert.equal($('nmapplybtn').disabled, true);
  assert.equal($('nmofferstate').textContent, 'No changes proposed.');
  nmRename(true);
  assert.equal(starts, 2);

  lines = ['Proposed changes for 1 file(s).'];
  nmRename(false);
  assert.equal($('nmapplybtn').disabled, false);

  lines = ['No changes proposed.'];
  otherLines = ['1 file(s) would be renamed.'];
  nmRename(false);
  assert.equal($('nmapplybtn').disabled, false);
` : `
  const [open, run, apply, state] = {
    rename: [openRename, rnRun, 'rn-apply', 'rn-state'],
    naming: [r => nmOffer([r.app]), nmRename, 'nmapplybtn', 'nmofferstate'],
    move: [r => { $('dcpick').value = r.app + '\\nprimary'; }, dcMove, 'dcmovebtn', 'dcstate'],
  }[kind];
  open(ottonova);
  run(false);
  assert.equal($(apply).disabled, false);
  lines = ['No changes proposed.'];
  run(false);
  assert.equal($(apply).disabled, true);
  assert.equal($(state).textContent, 'No changes proposed.');
  run(true);
  assert.equal(starts, 2);
  open(other);
  run(false);
  assert.equal($(apply).disabled, false);
`;
// Leave out the startup calls so the preview runs are the only ones asked for.
vm.runInNewContext(page.slice(0, page.lastIndexOf('\napplyTheme();')) + setup + check, {
  kind, assert,
  window: {addEventListener() {}},
  document: {addEventListener() {}, getElementById: get},
});
"""


@pytest.mark.parametrize("kind", ["rename", "naming", "move", "batch"])
def test_an_empty_filing_preview_keeps_apply_disabled(kind):
    driver = Path(playwright.__file__).parent / "driver"
    node = driver / ("node.exe" if (driver / "node.exe").is_file() else "node")
    result = subprocess.run([str(node), "-e", CHECK, str(PANEL), kind],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
