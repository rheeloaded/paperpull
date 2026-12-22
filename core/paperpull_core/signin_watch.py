"""Whether the person has finished signing in, from their window's address.

Pressing Open sign-in window used to leave the person to come back to the
panel and press Get new. The panel now watches the sign-in window and starts
the run itself once the person has got past the sign-in pages and reached
any page the app requires.

WHAT IS LOOKED AT

The address and the title of each tab, as the browser's own debugging port
on this computer lists them (/json/list). An app can also name a page and
a selector in RUN_READY. Its url is fixed and has no query. Once a tab
settles at that address, the probe counts matches and can count them as
zero while a dialog is shown. No page is opened, no control is pressed,
and nothing is sent to the provider. The panel page hears only the answer.

Every app can say whether it is looking at a sign-in page, in its own
looks_signed_out, but that asks the page for a password field, which is
reading the page, and each app has its own copy. What they all share, in
data, is one list of the addresses sign-in pages have (LOGIN_URL_MARKERS)
and one list of the provider's own addresses (URLS). So those two lists are
what is used here, and one rule serves every provider.

THE RULE

A tab is signed in when it is on the provider's own site, it is not on a
sign-in page, and it is somewhere only signing in gets a person: at one of
the provider's own addresses for an account, or anywhere else after having
been on a sign-in page. It has to stay there for a few looks, since a
sign-in passes through several addresses on its way.

A sign-in page, for this purpose, is one the provider's own list names,
one whose address or title has the words of a sign-in or of a second step
in it (a code, a verification, a security check), or the address the
window opened at. Being wrong in that direction costs nothing but the
press of Get new that was always there, so the words are many.

A provider this cannot be worked out for has no plan (plan_for), and its
sign-in goes on as it always did. The rule cannot see a sign-in that
changes nothing in the address, such as a form that replaces itself on one
page, and the wait then ends by itself after a while.

A WRONG ANSWER

Wrong "signed in" is meant to be rare and is harmless. The run starts, its
own check of the page finds nobody signed in, and it stops as it always
has, with the page saying to sign in. It is one run. Only a person pressing
Open sign-in window ever starts another wait.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import sys
from http.client import IncompleteRead
from typing import Iterable, List, Optional
from urllib.parse import urlsplit

from .characters import whole_json
from .run_reporting import MARK_ENV, marked

# The line a run under the panel prints once the window is open. It carries
# the run's mark as a result line does (gui/run_result.sign_in_plan).
PLAN_PREFIX = "PAPERPULL_SIGN_IN_PLAN "

# How many looks in a row a tab has to stay at one address. The panel looks
# every two seconds or so.
SETTLED_LOOKS = 3
READY_PROBE_SECONDS = 4

# What a tab is, on the provider's site.
SIGNING_IN, STARTED_HERE, AN_ACCOUNT_PAGE, SOMEWHERE_ELSE = (
    "signing in", "where the window opened", "an account page", "somewhere else on the site")

# The words of a sign-in or of a second step, in an address. Those of a
# provider's own list come on top of these.
_ADDRESS_WORDS = re.compile(
    r"(?<![a-z0-9])(?:mfa|2fa|otp|sso|saml|oauth2?|captcha)(?![a-z0-9])"
    r"|log[-_]?(?:in|on|out|off)|sign[-_]?(?:in|on|out|up)"
    r"|two[-_]?(?:factor|step)|2[-_]?step|multi[-_]?factor"
    r"|verif(?:y|ication)|authenticat|challenge|passcode|security[-_]?code"
    r"|one[-_]?time|step[-_]?up|forgot|reset[-_]?password|password|recover"
    r"|enroll|register|checkpoint|interstitial|trust(?:ed)?[-_]?device"
    r"|session[-_]?(?:expired|timeout|ended?)|timed?[-_]?out")

# The same in a page's title, which a person reads, so in the words they read.
_TITLE_WORDS = re.compile(
    r"sign[- ]?(?:in|on)|log[- ]?(?:in|on)|signed out|logged out"
    r"|verif(?:y|ication)|two[- ]?(?:step|factor)|2[- ]?step|multi[- ]?factor"
    r"|security (?:code|check)|one[- ]?time|passcode|authenticat|confirm your identity"
    r"|confirm it.s you|verify it.s you|challenge|captcha|forgot|reset your password|create (?:an )?account"
    r"|enroll|session (?:has )?expired|timed out|access denied|just a moment|attention required"
    r"|are you (?:a robot|human)|pardon our interruption"
    r"|\btan[- ](?:eingeben|eingabe)\b|\b(?:phototan|pushtan|freigabe)\b")


def _parts(url):
    """(host, path, fragment) of an address, in lower case, the path with no
    trailing slash, or None for one that is not a web page."""
    try:
        s = urlsplit(url or "")
        if s.scheme not in ("http", "https") or not s.hostname:
            return None
        return s.hostname.lower(), s.path.rstrip("/").lower(), s.fragment.lower()
    except ValueError:
        return None


def _same_page(a, b) -> bool:
    """One page, whatever the query of either says. A fragment counts, since
    a page that routes by its fragment says where it is there."""
    pa, pb = _parts(a), _parts(b)
    return pa is not None and pa == pb


def _site(host: str) -> str:
    """The last two parts of a host, a provider's own site."""
    return ".".join(host.split(".")[-2:])


def _is_sign_in_address(url: str, markers: Iterable[str]) -> bool:
    low = (url or "").lower()
    return any(m and m.lower() in low for m in markers) or bool(_ADDRESS_WORDS.search(low))


def plan_for(start: str, urls: dict, markers: Iterable[str], ready: Optional[dict] = None) -> Optional[dict]:
    """What to watch for one provider, or None when this rule cannot tell.

    start is the address the window opened at, urls the app's URLS and
    markers its LOGIN_URL_MARKERS. Without RUN_READY, the window must have
    opened at a sign-in address or the app must name an account page."""
    if _parts(start) is None or not isinstance(urls, dict):
        return None
    markers = [str(m).lower() for m in markers if isinstance(m, str) and m]
    others = {k: v for k, v in urls.items()
              if k not in ("login", "home") and isinstance(v, str) and _parts(v)}
    hosts_of_others = {_parts(v)[0] for v in others.values()}
    start_host = _parts(start)[0]
    inside = [v for v in others.values() if not _is_sign_in_address(v, markers)]
    if ready is not None:
        if _parts(ready["url"]) is None:
            return None
        inside.append(ready["url"])
    home = urls.get("home")
    if isinstance(home, str) and _parts(home) and (_parts(home)[1] or _parts(home)[0] in hosts_of_others) \
            and not _is_sign_in_address(home, markers):
        inside.append(home)
    # Other hosts the account pages are on, which show nothing of a sign-in
    # themselves. The host the window opened at and any host a sign-in page
    # is on are for paths alone, and so is a www. host, the public site's.
    login = urls.get("login")
    login_host = _parts(login)[0] if isinstance(login, str) and _parts(login) else None
    hosts = sorted(h for h in {_parts(v)[0] for v in inside} - {start_host, login_host} if not h.startswith("www."))
    # A root page says nothing, since every site has one.
    deep = [v for v in inside if _parts(v)[1] or _parts(v)[2]]
    dedicated = _is_sign_in_address(start, markers)
    if not (dedicated or hosts or deep or ready):
        return None
    plan = {"start": start, "markers": markers, "inside": sorted(set(inside)), "hosts": hosts,
            "dedicated": dedicated, "start_is_inside": any(_same_page(start, v) for v in deep)}
    if ready is not None:
        plan["ready"] = ready
    return plan


def _ready_address(url: str, address: str) -> bool:
    """The app's exact page, allowing the tab's query and fragment to vary."""
    try:
        return urlsplit(url)._replace(query="", fragment="") == urlsplit(address)
    except ValueError:
        return False


def _place(url: str, title: str, plan: dict) -> Optional[str]:
    """Where a tab is, or None when it says nothing about this sign-in:
    another site, or a page still loading with no title yet."""
    parts = _parts(url)
    if parts is None:
        return None
    host, path, fragment = parts
    sites = {_site(_parts(plan["start"])[0])} | {_site(_parts(v)[0]) for v in plan["inside"]}
    if _site(host) not in sites:
        return None
    if _is_sign_in_address(url, plan["markers"]) or _TITLE_WORDS.search((title or "").lower()):
        return SIGNING_IN
    if not (title or "").strip():
        return None
    ready = plan.get("ready")
    if ready:
        return AN_ACCOUNT_PAGE if _ready_address(url, ready["url"]) else None
    if _same_page(url, plan["start"]):
        return STARTED_HERE
    if host in plan["hosts"]:
        return AN_ACCOUNT_PAGE
    for v in plan["inside"]:
        h, p, f = _parts(v)
        if h == host and ((p and (path == p or path.startswith(p + "/")))
                          or (f and path == p and (fragment == f or fragment.startswith(f + "/")))):
            return AN_ACCOUNT_PAGE
    return SOMEWHERE_ELSE


class Watch:
    """One wait for one sign-in. look() is given the tabs each time, and
    says True once a tab has settled on an eligible address. poll() also
    checks what the app needs that page to show."""

    def __init__(self, plan: dict, python: str = sys.executable):
        self.plan = plan
        self.python = python
        # A window that opened on a sign-in page has already been on one.
        self.saw_sign_in = bool(plan.get("dedicated"))
        self._last = None
        self._held = 0

    def look(self, tabs: Iterable[dict]) -> bool:
        good, signing_in = None, False
        for tab in tabs:
            url, title = str(tab.get("url") or ""), str(tab.get("title") or "")
            place = _place(url, title, self.plan)
            if place == SIGNING_IN:
                signing_in = True
                if not _same_page(url, self.plan["start"]):
                    self.saw_sign_in = True
            elif good is None and (place == AN_ACCOUNT_PAGE or (self.saw_sign_in and (
                    place == SOMEWHERE_ELSE or (place == STARTED_HERE and self.plan.get("start_is_inside"))))):
                good = url
        # A tab on an account page beside one still signing in is most often
        # a tab left over from before, and says nothing.
        if signing_in or good is None:
            self._last, self._held = None, 0
            return False
        here = _parts(good)
        if here != self._last:
            self._last, self._held = here, 0
        self._held += 1
        return self._held >= SETTLED_LOOKS

    def poll(self, port) -> Optional[bool]:
        """True when the run can start, or None when the browser did not answer.

        Raise ReadyProbeFailed when the page check could not run.
        """
        tabs = read_tabs(port)
        if tabs is None:
            return None
        ready = self.plan.get("ready")
        return self.look(tabs) and (ready is None or ready["selector"] is None
                                    or _probe_ready_page(port, ready, self.python))


class ReadyProbeFailed(RuntimeError):
    """The check could not run. Browser and page details stay in the probe."""


_NOT_READY = 3
_PROBE = (
    "import json, sys\n"
    "core, port, ready = json.load(sys.stdin)\n"
    "sys.path.insert(0, core)\n"
    "from paperpull_core.signin_watch import _shows_ready_page, _NOT_READY\n"
    "sys.exit(0 if _shows_ready_page(port, ready) else _NOT_READY)\n"
)

# A shown dialog blocks the list unless its label points to its own row's menu.
ROW_DIALOG_SHOWN_JS = r"""([rows, menu]) => Array.from(document.body.querySelectorAll(
    '[role="dialog"], [role="alertdialog"], dialog[open]')).some(d => {
  const row = d.closest(rows);
  const ids = (d.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
  const own = !!row && d.getAttribute('role') === 'dialog' && d.tagName !== 'DIALOG'
    && Array.from(row.querySelectorAll(menu)).some(b => b.id && ids.includes(b.id));
  return !own && !!(d.offsetWidth || d.offsetHeight || d.getClientRects().length)
    && getComputedStyle(d).visibility !== 'hidden';
})"""

_COUNT_CLEAR_ROWS_JS = ("(rows, selectors) => rows.length && (("
                        + ROW_DIALOG_SHOWN_JS + ")(selectors) ? 0 : rows.length)")

# Use the driver's WebSocket client without creating any Playwright pages.
# Enabling the Page domain and installing Playwright's handlers can dismiss
# a native prompt. The session only reads the main frame in an isolated world.
_READ_READY_CDP_JS = r"""
const [endpoint, ready, addressWords, titleWords, countClearRows, notReady] =
  JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const socket = new WebSocket(endpoint);
socket.addEventListener('error', () => process.exit(notReady));
socket.addEventListener('close', () => process.exit(notReady));
setTimeout(() => process.exit(notReady), 3000);

let id = 0;
function send(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const request = ++id;
    function reply(event) {
      const message = JSON.parse(event.data);
      if (message.id !== request) return;
      socket.removeEventListener('message', reply);
      if (message.error) reject(message.error);
      else resolve(message.result);
    }
    socket.addEventListener('message', reply);
    socket.send(JSON.stringify({id: request, method, params, sessionId}));
  });
}

function canRead({url, title}) {
  if (!/^https?:/.test(url)) return false;
  const address = new URL(url);
  address.search = address.hash = '';
  return address.href === ready.url && !new RegExp(addressWords, 'i').test(url) &&
    title.trim() && !new RegExp(titleWords, 'i').test(title);
}

async function showsRows(target) {
  const {sessionId} = await send('Target.attachToTarget', {targetId: target.targetId, flatten: true});
  const {frameTree} = await send('Page.getFrameTree', {}, sessionId);
  const {executionContextId} = await send('Page.createIsolatedWorld',
    {frameId: frameTree.frame.id, worldName: 'paperpull-sign-in-watch'}, sessionId);
  // Let the renderer run a page task before reading. While a native prompt
  // blocks the page, the probe waits for the person or runs out of time.
  const expression = `new Promise(resolve => setTimeout(resolve, 0)).then(() => {
    const title = document.title;
    if (location.href !== ${JSON.stringify(target.url)} || !title.trim() ||
        new RegExp(${JSON.stringify(titleWords)}, 'i').test(title)) return false;
    const rows = Array.from(document.querySelectorAll(${JSON.stringify(ready.selector.replace(/:visible$/, ''))}));
    const visible = ${ready.selector.endsWith(':visible')} ? rows.filter(row => {
      const box = row.getBoundingClientRect();
      return box.width > 0 && box.height > 0 && getComputedStyle(row).visibility === 'visible';
    }) : rows;
    const selectors = ${JSON.stringify(ready.dialog_selectors || null)};
    return selectors ? !!(${countClearRows})(visible, selectors) : visible.length > 0;
  })`;
  const {result, exceptionDetails} = await send('Runtime.evaluate',
    {expression, contextId: executionContextId, awaitPromise: true, returnByValue: true}, sessionId);
  if (exceptionDetails) throw new Error('Could not count rows');
  return result.value === true;
}

socket.addEventListener('open', async () => {
  try {
    const {browserContextIds} = await send('Target.getBrowserContexts');
    const {targetInfos} = await send('Target.getTargets');
    for (const target of targetInfos) {
      if (target.type !== 'page' || target.subtype || browserContextIds.includes(target.browserContextId)
          || !canRead(target)) continue;
      if (!await showsRows(target)) continue;
      const {targetInfo} = await send('Target.getTargetInfo', {targetId: target.targetId});
      if (targetInfo.url === target.url && canRead(targetInfo)) process.exit(0);
    }
    process.exit(notReady);
  } catch (error) {
    // The tab or its document can disappear between any two replies.
    const gone = /no (?:target|session|frame)|session with given id not found|target closed/i;
    const navigated = /context.*(?:destroyed|with specified id)|cannot find.*context|inspected target navigated/i;
    process.exit(gone.test(error.message) || navigated.test(error.message) ? notReady : 1);
  }
});
"""


def _probe_ready_page(port, ready: dict, python: str) -> bool:
    # A stalled renderer can leave the probe waiting for a reply or for
    # shutdown. End the probe process if it runs out of time.
    core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        probe = subprocess.run(
            [python, "-P", "-c", _PROBE], input=json.dumps([core, port, ready]).encode("utf-8"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=READY_PROBE_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        raise ReadyProbeFailed("Could not check the documents page.") from None
    if probe.returncode not in (0, _NOT_READY):
        raise ReadyProbeFailed("Could not check the documents page.")
    return probe.returncode == 0


def _shows_ready_page(port, ready: dict) -> bool:
    """Count matches on the app's page through the local debugging port."""
    from playwright._impl._driver import compute_driver_executable
    from .browser import open_local

    host = "127.0.0.1:%d" % port
    # Get the browser's socket directly, without an HTTP proxy.
    try:
        with open_local("http://%s/json/version" % host, timeout=3) as response:
            version = whole_json(json.load(response))
        address = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
        endpoint = urlsplit(address if isinstance(address, str) else "")
    except (IncompleteRead, OSError, ValueError):
        return False
    if endpoint.scheme != "ws" or endpoint.netloc != host:
        return False

    node, _ = compute_driver_executable()
    # The socket stays on loopback even when Node is set to use a proxy.
    probe = subprocess.run(
        [node, "-e", _READ_READY_CDP_JS],
        input=json.dumps([endpoint.geturl(), ready, _ADDRESS_WORDS.pattern, _TITLE_WORDS.pattern,
                          _COUNT_CLEAR_ROWS_JS, _NOT_READY]).encode("utf-8"),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env=dict(os.environ, NODE_OPTIONS="", NODE_USE_ENV_PROXY="0"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if probe.returncode not in (0, _NOT_READY):
        raise ReadyProbeFailed("Could not check the documents page.")
    return probe.returncode == 0


def read_tabs(port) -> Optional[List[dict]]:
    """The address and title of each page the browser on this debugging port
    has open, or None when no browser answers there. On this computer only."""
    import urllib.request
    from .browser import open_local
    try:
        with open_local(urllib.request.Request("http://127.0.0.1:%d/json/list" % int(port)), timeout=3) as r:
            pages = whole_json(json.load(r))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(pages, list):
        return None
    return [{"url": str(p.get("url") or ""), "title": str(p.get("title") or "")}
            for p in pages if isinstance(p, dict) and p.get("type") == "page"]


def _this_runs_site():
    """The app's own *_site module, the one this run imported, or None."""
    found = [m for name, m in list(sys.modules.items())
             if name.endswith("_site") and isinstance(getattr(m, "URLS", None), dict)]
    return found[0] if len(found) == 1 else None


def announce(start: str) -> None:
    """Under the panel, print what to watch for this sign-in on a line of
    its own that only the panel reads. A run from a terminal prints nothing,
    and nothing that goes wrong here is the reason a sign-in does not open."""
    mark = os.environ.get(MARK_ENV, "")
    if not mark:
        return
    try:
        site = _this_runs_site()
        if site is None:
            return
        # A first shell of a provider, whose site says it is not mapped yet,
        # downloads nothing, so no run follows its sign-in. A Get new started
        # here would only stop and leave the account offering Continue. The
        # step after its sign-in is a recording, which the person starts.
        if getattr(site, "NOT_MAPPED", ""):
            return
        ready = getattr(site, "RUN_READY", None)
        if ready is not None:
            from playwright.sync_api import BrowserType

            # The page probe uses the WebSocket client shipped with the
            # newer driver. On older installs still require the app's page.
            if "no_defaults" not in inspect.signature(BrowserType.connect_over_cdp).parameters:
                ready = {"url": ready["url"], "selector": None, "instruction": ready.get("instruction")}
        plan = plan_for(start, site.URLS, getattr(site, "LOGIN_URL_MARKERS", ()) or (), ready)
        if plan is not None:
            print(marked(PLAN_PREFIX, plan), flush=True)
    except Exception:
        return
