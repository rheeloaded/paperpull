"""Stopping a recording and reading the result on the Run page."""

import subprocess
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright")

PANEL = Path(__file__).resolve().parents[1] / "static" / "app.js"

CHECK = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const [path, reply] = process.argv.slice(1);
const nodes = new Map();
const get = id => {
  if (!nodes.has(id)) nodes.set(id, {addEventListener() {}});
  return nodes.get(id);
};
const timers = new Map();
let timerId = 0, now = 0;
const realTimeout = globalThis.setTimeout;
const requests = [];
const context = {
  reply, assert, requests, AbortController, Response, URLSearchParams, realTimeout, cutOff: false,
  window: {addEventListener() {}},
  document: {addEventListener() {}, getElementById: get, querySelectorAll: () => []},
  setTimeout(fn, ms) { timers.set(++timerId, {fn, at: now + (ms || 0)}); return timerId; },
  clearTimeout(id) { timers.delete(id); },
  expire() { for (const [id, t] of [...timers]) { timers.delete(id); t.fn(); } },
  advance(ms) {
    now += ms;
    for (const [id, t] of [...timers]) if (t.at <= now) { timers.delete(id); t.fn(); }
  },
  async fetch(url, {body, signal}) {
    assert.equal(url, '/api/record/stop');
    requests.push(JSON.parse(body));
    if (requests.length > 1 || reply === 'no id') return Response.json({stopping: true});
    if (reply === 'refused') return Response.json({}, {status: 400});
    if (reply === 'write failed') return Response.json({}, {status: 500});
    if (reply === 'unknown run') return Response.json({stopping: false});
    if (reply === 'unreadable') return new Response('<html>');
    if (reply === 'lost') throw new TypeError('Failed to fetch');
    return new Promise((resolve, reject) => {
      context.answerLate = () => resolve(Response.json({stopping: true}));
      signal.addEventListener('abort', () => { context.cutOff = true; reject(new Error('aborted')); });
    });
  },
};
const page = fs.readFileSync(path, 'utf8').replace('__SERVER__', String(reply === 'saved on server'));
const check = `
  (async () => {
    Object.assign(RUN, {state: 'running', action: 'record', app: 'Shop Docs', account: 'primary',
      provider: 'Testco', scope: {}, startedAt: new Date(), lines: []});
    if (reply.startsWith('saved')) {
      ROWS = [{app: RUN.app, account: RUN.account, provider: RUN.provider, slug: 'testco'}];
      Object.assign(RUN, {state: 'done', code: '0', endedAt: new Date()});
      RUN.outcome = runOutcome();
      renderRun();
      const html = $('r-body').innerHTML;
      assert.match(html, /Recording saved/);
      assert.equal(RUN.outcome.say, "It's in Testco's Diagnostics folder. Before you share it, open it and look for " +
        "your name, account numbers, addresses or amounts. PaperPull hides what it can, but it can miss some. " +
        "Then attach it to the provider's issue on GitHub.");
      assert.match(html, /Remove or hide anything private/);
      assert.doesNotMatch(html, /never text from your account/i);
      assert.match(html, SERVER ? /data-do="report-download"/ : /data-do="report-reveal"/);
      assert.match(html, SERVER ? /Download the file to attach/ : /Show the file/);
      assert.ok(html.includes('href="https://github.com/rheeloaded/paperpull/issues'));
      return;
    }
    recordingApp = RUN.app;
    if (reply !== 'no id' && reply !== 'held') recordingStarted('0123456789abcdef');
    const stop = stopRecording();
    if (reply === 'held') {
      // The id comes just before the press would time out. The Stop it
      // releases has ten seconds of its own and is not cut short.
      advance(9950);
      assert.equal(requests.length, 0, 'held until the id comes');
      recordingStarted('0123456789abcdef');
      assert.equal(requests.length, 1, 'sent when the id comes');
      advance(100);
      assert.equal($('stoprec').disabled, true, 'not cut short at the first ten seconds');
      advance(10000);
      await stop;
      await new Promise(resolve => realTimeout(resolve, 0));
      assert.equal($('stoprec').disabled, false, 'back once its own ten seconds pass');
      return;
    }
    assert.equal($('stoprec').disabled, true);
    if (reply === 'no id' || reply === 'no reply') expire();
    // A Stop with no answer yet is left to arrive, never cut off.
    if (reply === 'no reply') await new Promise(resolve => realTimeout(resolve, 0));
    else await stop;
    assert.equal($('stoprec').disabled, false, 'Stop can be pressed again');
    assert.match($('stoprec').innerHTML, /Stop recording/);
    assert.match($('stoprec-status').textContent, /recording .*still be running.*Press Stop recording again/i);
    assert.equal(RUN.state, 'running');
    renderRun();
    assert.match($('r-body').innerHTML, /id="stoprec-status" role="status"/);
    if (reply === 'no reply') {
      assert.equal(cutOff, false, 'the request the browser still holds is not cut off');
      answerLate();
      await stop;
      assert.equal(requests.length, 1);
    }
    if (reply === 'no id') {
      // The press made before the id came is still sent once it comes.
      recordingStarted('0123456789abcdef');
      await new Promise(resolve => realTimeout(resolve, 0));
      assert.equal(requests.length, 1, 'the earlier press is sent when the id comes');
      expire();
      assert.equal($('stoprec').disabled, true, 'a confirmed Stop waits for the run to end');
      return;
    }
    await stopRecording();
    expire();
    assert.equal($('stoprec').disabled, true, 'a confirmed Stop waits for the run to end');
    assert.equal($('stoprec-status').textContent, '');
    assert.deepEqual({...requests.at(-1)}, {app: 'Shop Docs', account: 'primary', run: '0123456789abcdef'});
  })()
`;
// Leave out the startup calls so only the Stop request is sent.
process.exitCode = 1;
vm.runInNewContext(page.slice(0, page.lastIndexOf('\napplyTheme();')) + check, context)
  .then(() => { process.exitCode = 0; })
  .catch(error => { console.error(error); process.exitCode = 1; });
"""


def check_recording(reply):
    driver = Path(playwright.__file__).parent / "driver"
    node = driver / ("node.exe" if (driver / "node.exe").is_file() else "node")
    result = subprocess.run([str(node), "-e", CHECK, str(PANEL), reply],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr or "The Stop check did not finish."


@pytest.mark.parametrize("reply", ["refused", "write failed", "unknown run", "unreadable",
                                   "lost", "no reply", "no id", "held"])
def test_a_stop_without_confirmation_can_be_pressed_again(reply):
    check_recording(reply)


@pytest.mark.parametrize("reply", ["saved", "saved on server"])
def test_a_saved_recording_offers_the_file_and_issue_after_a_privacy_check(reply):
    check_recording(reply)
