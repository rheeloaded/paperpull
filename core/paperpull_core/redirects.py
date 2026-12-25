"""Checking redirects before asking the next address.

Playwright's own request client, page.request and page.context.request,
asks from outside the page. It sends every cookie the attached browser
holds for the host it asks, and the attached browser is the person's own
profile, so that can be any site they use. Left to itself it follows twenty
redirects and checks none of them. Measured on 2026-10-05 in Chromium 153
attached over CDP, with Playwright 1.62 and 1.63 alike. A provider at
localhost answered a document's address with a 302 to 127.0.0.1, and the
client asked 127.0.0.1 with the cookie the browser held for it and handed
back that host's PDF, which capture.fetch_pdf then kept. With
max_redirects=0 it handed back the 302 itself, Location and all, and asked
nothing more.

So no call into that client follows a redirect by itself. An address the
browser already got its document from is asked again with max_redirects=0,
since it answered once without one. A provider's link asked for the first
time may well be sent on, to the document on another of the provider's
hosts, say, so it is asked here. Every hop is asked with max_redirects=0,
and a redirect's Location is checked with the app's own guard before it is
asked. One the guard refuses is never asked, and the redirect itself is the
answer, which is not ok and holds no document, so every caller already
treats it as nothing.

core/tests/test_no_request_follows_a_redirect_off_the_allowlist.py finds
every call into that client and holds each one to max_redirects=0, and
only this module reads where a redirect points.
"""
from __future__ import annotations

import logging
from paperpull_core.urls import join as join_url

log = logging.getLogger("paperpull.redirects")

# The answers that send a client on to another address.
REDIRECTS = (301, 302, 303, 307, 308)

# Playwright's own limit, so an app that never set one follows as many
# redirects on its provider's hosts as it always did. M&T, Amazon, FedEx
# and Stripe kept caps of three or five of their own, and still do.
HOPS = 20

# How long a sign-in page has to load its content, in milliseconds. Generous,
# since giving up also ends the redirect checks, but never without an end.
SIGN_IN_TIMEOUT = 300_000


class TooManyRedirects(Exception):
    """More redirects than the caller allows, every one of them to an
    address the guard allowed. Playwright raises "Max redirect count
    exceeded" for the same thing, and M&T reads it as a session that has
    ended, since that is what bounces its document requests."""


def get(client, url: str, is_safe_url, *, hops: int = HOPS, params=None, **kwargs):
    """What `url` answers when `client` asks it with the session's cookies,
    following a redirect only to an address `is_safe_url` allows.

    `client` is Playwright's page.request or page.context.request, and
    `is_safe_url` the app's own guard. Every hop is asked with
    max_redirects=0. A redirect's Location is read against the address that
    sent it and asked only when the guard allows it, and the guard is asked
    about the first address too. A redirect the guard
    refuses, or one that says nowhere, is handed back as the answer. More
    than `hops` redirects raise TooManyRedirects. `params` go with the first
    ask only, since a Location is a whole address, and anything else in
    `kwargs`, a timeout say, goes with every ask. A max_redirects among them
    is refused by Python itself, since every ask names its own."""
    if not is_safe_url(url):
        raise ValueError("refusing to ask an address off the app's own hosts")
    first = {"params": params} if params else {}
    for _ in range(hops + 1):
        resp = client.get(url, max_redirects=0, **first, **kwargs)
        first = {}
        if resp.status not in REDIRECTS:
            return resp
        where = (resp.headers.get("location") or "").strip()
        if not where:
            return resp
        # Read against the address asked, which with max_redirects=0 is the
        # answer's own, `params` and all.
        onward = join_url(resp.url or url, where)
        if not is_safe_url(onward):
            log.info("a redirect led off the app's own hosts and was not followed")
            return resp
        _let_go(resp)
        url = onward
    raise TooManyRedirects("more than %d redirects" % hops)


def open_sign_in(page, url: str, is_safe_url) -> bool:
    """Open a sign-in page in a tab the run owns, checking each main frame load."""
    if not is_safe_url(url):
        return False

    session = None
    loaded = False
    refused = False

    def check_load(event):
        nonlocal refused
        held = {"requestId": event["requestId"]}
        allowed = True
        if event["frameId"] == main_frame:
            request = event["request"]
            try:
                allowed = is_safe_url(request["url"] + (request.get("urlFragment") or ""))
            except Exception:
                allowed = False
        try:
            if allowed:
                session.send("Fetch.continueRequest", held)
            else:
                refused = True
                log.info("a sign-in redirect off the provider's site was refused")
                session.send("Fetch.failRequest", {**held, "errorReason": "BlockedByClient"})
        except Exception:
            refused = True
            log.info("a held sign-in load could not be answered")

    try:
        session = page.context.new_cdp_session(page)
        main_frame = session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
        session.on("Fetch.requestPaused", check_load)
        # A service worker can load a page without pausing its request here.
        session.send("Network.enable")
        session.send("Network.setBypassServiceWorker", {"bypass": True})
        # Chromium pauses each hop before sending it and gives us the address
        # it resolved. A Playwright route sees only the first request.
        session.send("Fetch.enable", {"patterns": [
            {"urlPattern": "*", "resourceType": "Document", "requestStage": "Request"}]})
        # Redirects are checked until the page's content has loaded, and a
        # slow page is given time to get there.
        page.goto(url, wait_until="domcontentloaded", timeout=SIGN_IN_TIMEOUT)
        # Answer any pause already raised before detaching.
        session.send("Page.getFrameTree")
        loaded = is_safe_url(page.url or "")
    except Exception as exc:
        if not refused:
            log.info("the sign-in page did not finish loading (%s)", type(exc).__name__)
        if session is not None:
            try:
                # End a failed navigation before releasing any held request.
                session.send("Page.stopLoading")
            except Exception:
                log.info("the sign-in load could not be stopped")
    finally:
        if session is not None:
            try:
                session.detach()
            except Exception:
                log.info("the sign-in guard could not be detached")
    return loaded and not refused


def leads_to(url: str, headers) -> str:
    """The address a redirect from `url` points to, or "" for one that says
    nowhere, for an app that weighs a redirect or says what kind of place it
    led to, and asks nothing there. `headers` are the answer's, as a mapping
    or as Chromium's own list of {name, value}."""
    pairs = (headers.items() if hasattr(headers, "items")
             else [(h.get("name"), h.get("value")) for h in headers or []])
    where = next((str(v or "").strip() for k, v in pairs if str(k).lower() == "location"), "")
    return join_url(url, where) if where else ""


def _let_go(resp) -> None:
    """Free a redirect's answer once its Location has been read."""
    try:
        resp.dispose()
    except Exception:
        pass
