"""A stand-in for paperpull_core.delivery, for an app's own tests.

0.34.0 shipped four providers that failed every document. Each passed
deliver() a keyword it did not take, the call raised before anything was
pressed, and the app's loop counted it as an ordinary failure. Every one
of those apps' tests passed, because none of them ran the code that
makes the call. The tests that could have run it needed a browser and a
signed-in account.

This is what lets them run it without either. Installed in place of
deliver, place and render, it binds every call to the real function's
signature first, so a keyword the real one would refuse raises the same
TypeError here, in the test, instead of on somebody's account. Then it
writes a small real PDF to the path it was given and says the document
was saved, so the app goes on through everything it does after a
capture and that is exercised too.

    from paperpull_core.testkit import StrictDelivery

    def test_a_run_reaches_the_capture_and_saves(monkeypatch, tmp_path):
        spy = StrictDelivery().install(monkeypatch)
        app.process([doc])
        assert spy.calls and spy.calls[0].name == "deliver"

text_pdf is the other half, a PDF that says something, for a test of
whether a saved document names what it was saved as, and receipt_app and
file_a_receipt hand one to a receipt app's own check.

stall_reads makes chosen elements of a real page fail to answer, for a
test of what an app does with an element it could not read.

drawn_browser starts a browser with a debugging port for an app to attach
to, and hands it over only once a tab has drawn a page, since a browser
that has only just started can abort its first navigation. With only_tab
that tab is the browser's only one, for an app that works in the first tab
it finds.

Waits counts the waits code takes, a pause or a wait of Playwright's that
ran out, for a test of how long code waited that a slow machine cannot
fail, and can give a module a clock that moves only by those waits.

Nothing here is used by a run. It is in the package so every app's tests
can import it the same way they import everything else.
"""
from __future__ import annotations

import inspect
import io
import itertools
import json
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from . import delivery as _delivery

NAMES = ("deliver", "place", "render")

# The real functions, taken when this module is imported, before any test
# has had a chance to replace them.
_REAL = {name: getattr(_delivery, name) for name in NAMES}


def sample_pdf(min_bytes: int = 4000) -> bytes:
    """A one-page PDF that opens in pypdf and clears every app's minimum
    size, which is two to three thousand bytes."""
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({"/Subject": "stand-in " + "x" * min_bytes})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def text_pdf(lines, min_bytes: int = 4000) -> bytes:
    """A one-page PDF whose lines pypdf reads back as text, for a test of
    what a saved receipt says rather than whether it is a PDF. Helvetica,
    so Latin-1 only, and padded past every app's minimum size."""
    def literal(line: str) -> str:
        return str(line).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = "".join("BT /F1 11 Tf 40 %d Td (%s) Tj ET\n" % (760 - 16 * i, literal(line))
                     for i, line in enumerate(lines)).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref)
    return bytes(out) + b" " * max(0, min_bytes - len(out))


def receipt_app(app_module, tmp_path, **config):
    """A receipt app's own App, built the way its main() builds it, with its
    output and browser profile under `tmp_path`. Nothing is opened."""
    cfg = Path(tmp_path) / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(Path(tmp_path) / "out"),
        "profile_dir": str(Path(tmp_path) / "profile"),
        "delay_min_seconds": 0, "delay_max_seconds": 0, **config}), encoding="utf-8")
    return app_module.App(app_module.build_parser().parse_args(["--config", str(cfg)]))


def check_partial_listing(app, mode, *, types=None):
    """Exercise a command over a partial list with one or more eligible rows."""
    import pytest

    from . import listing
    from .run_reporting import ListNotRead

    selected = []

    def process(rows, *, dry_run):
        assert listing.last(app) == listing.STOPPED
        selected.extend(row.key for row in rows)

    if types is None:
        app.process = process
    else:
        app.process_purchases = process
    app._pilot_report = lambda rows: None
    app.args.yes = True
    with pytest.raises(ListNotRead):
        if mode == "discover":
            app.cmd_discover(quiet=True)
        elif mode == "pilot":
            app.cmd_pilot()
        elif mode == "resume":
            listing.started(app)
            app.cmd_resume()
        elif types is None:
            app.cmd_run("all")
        else:
            app.cmd_run(types, "all")
    assert listing.last(app) == listing.STOPPED
    if mode != "discover":
        assert selected
        assert set(selected) <= app.discovery.data.keys()


@dataclass
class Filed:
    kept: bool          # what _finish_pdf answered
    path: Path          # where the PDF is now
    record: dict        # the purchase's record in progress.json


def file_a_receipt(app, purchase, lines, listed=None) -> Filed:
    """Hand an app's own _finish_pdf a PDF reading `lines`, left where its
    capture would have left it, and say what became of it. `listed` is the
    purchase's row as the order list showed it, put where the app's
    discovery keeps it. There is no page, so a retry that prints the page
    again fails, as it does when the page has gone."""
    if listed is not None:
        app.discovery.update(purchase.key, dict(listed))
    out = app.paths.root / "Saved" / "receipt.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text_pdf(lines))
    # Most take the page first. Uber's has no page to print again.
    if next(iter(inspect.signature(app._finish_pdf).parameters)) == "page":
        kept = app._finish_pdf(None, purchase, out)
    else:
        kept = app._finish_pdf(purchase, out)
    return Filed(bool(kept), Path(purchase.pdf_path), app.progress.get(purchase.key) or {})


def stall_reads(monkeypatch, stalled, locator=("element_handle",), handle=(), scripts=()):
    """Reading an element whose data-guid is in `stalled` raises
    Playwright's TimeoutError, the way reads did on the stalled CI runner
    of run 36792330947, and every other read answers as it would.

    `locator` names the Locator methods that stall and `handle` the
    ElementHandle methods. When `scripts` is given, an evaluate of an
    element stalls only for those scripts, so the page's other questions
    about it still answer. The element is known by its own data-guid,
    read the way the page would give it, before the stalled read runs.
    A read of several elements at once, as all_inner_texts is, stalls
    when any one of them is stalled."""
    from playwright.sync_api import ElementHandle, Locator, TimeoutError as PlaywrightTimeout
    stalled = set(stalled)
    guid_of_locator = Locator.get_attribute
    guids_of_locator = Locator.evaluate_all
    guid_of_handle = ElementHandle.get_attribute

    def stalling(name, real, guid_of, is_locator):
        def read(self, *args, **kwargs):
            if scripts and name in ("evaluate", "evaluate_handle") \
                    and (args[0] if args else kwargs.get("expression")) not in scripts:
                return real(self, *args, **kwargs)
            try:
                guids = {guid_of(self, "data-guid", timeout=2000) if is_locator else guid_of(self, "data-guid")}
            except Exception:
                # A locator of several elements, which a read of one refuses.
                try:
                    guids = set(guids_of_locator(self, "els => els.map(e => e.getAttribute('data-guid'))")) \
                        if is_locator else set()
                except Exception:
                    guids = set()
            if guids & stalled:
                raise PlaywrightTimeout("Timeout exceeded, a stalled read (testkit.stall_reads).")
            return real(self, *args, **kwargs)
        return read
    for name in locator:
        monkeypatch.setattr(Locator, name, stalling(name, getattr(Locator, name), guid_of_locator, True))
    for name in handle:
        monkeypatch.setattr(ElementHandle, name, stalling(name, getattr(ElementHandle, name), guid_of_handle, False))


@dataclass
class Call:
    name: str
    arguments: dict


class StrictDelivery:
    """Stands in for deliver, place and render, held to their signatures.

    `outcome` is what every call reports, delivery.SAVED unless a test
    wants to see what the app does with something else. On SAVED the
    stand-in writes sample_pdf() to the path it was handed."""

    def __init__(self, outcome: str = _delivery.SAVED):
        self.outcome = outcome
        self.calls: list = []

    def install(self, monkeypatch) -> "StrictDelivery":
        for name in NAMES:
            monkeypatch.setattr(_delivery, name, self._fake(name))
        return self

    def _fake(self, name: str):
        signature = inspect.signature(_REAL[name])

        def fake(*args, **kwargs):
            # Raises TypeError for a keyword the real function does not
            # take, which is the whole point.
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            self.calls.append(Call(name, dict(bound.arguments)))
            if name == "deliver" and not isinstance(
                    bound.arguments.get("request"), _delivery.DocumentRequest):
                raise TypeError("deliver() was not handed a DocumentRequest")
            out = Path(bound.arguments["out_path"])
            if self.outcome == _delivery.SAVED:
                out.parent.mkdir(parents=True, exist_ok=True)
                data = bound.arguments.get("data") if name == "place" else None
                out.write_bytes(data if data else sample_pdf())
            return _delivery.Delivery(self.outcome, "stand-in")
        fake.__name__ = name
        return fake


class TabsHeardLate:
    """Playwright told of a new tab late, the way a busy machine tells it.

    A page knows it opened a tab the moment it asks for one, and Playwright
    hears of the tab some time after, once the browser has made it and
    Playwright has set it up. On a machine running three other full suites,
    the tab came only after an app had taken its document and closed the
    tabs its press opened, so it was never closed (2026-10-01). This holds
    back the message that tells Playwright of a new tab until let_through,
    so a test can put the tab's arrival after whichever step of the app it
    likes, the same way every time, however busy the machine is.

    It replaces Playwright's own message dispatch, a private part of it,
    for the test that installs it. `announced` counts the tabs it saw, so a
    test that finds none knows the hold no longer works, rather than
    passing without it."""

    def __init__(self, monkeypatch):
        from playwright._impl._connection import Connection

        self.announced = 0
        self.released = False
        self._held: list = []
        self._scheduled = False
        self._real = Connection.dispatch

        def dispatch(conn, msg):
            if msg.get("method") == "page" and str(msg.get("guid", "")).startswith("browser-context"):
                self.announced += 1
                if not self.released:
                    self._held.append((conn, msg))
                    return None
            return self._real(conn, msg)

        monkeypatch.setattr(Connection, "dispatch", dispatch)

    def let_through(self) -> None:
        """Every tab held so far reaches Playwright now, and a later one as
        it comes."""
        self.released = True
        while self._held:
            conn, msg = self._held.pop(0)
            self._real(conn, msg)

    def let_through_soon(self, page, seconds: float = 0.0) -> None:
        """At Playwright's next turn, the next time anything asks Playwright
        for anything, or `seconds` after. Only the first call counts."""
        if self._scheduled:
            return
        self._scheduled = True
        if seconds:
            page._loop.call_later(seconds, self.let_through)
        else:
            page._loop.call_soon(self.let_through)


class ClosesThatNeverFinish:
    """A tab whose close never finishes, the way #221's Wells Fargo tab never
    finished closing.

    No way is known to make Chromium itself keep a close waiting, so this
    keeps the chosen tab's close from ever reaching the browser, inside
    Playwright's own connection. Page.close() and its runBeforeUnload are
    held, never sent on, so Playwright waits for the tab to go as it waits on
    a browser whose tab never goes. A CDP Target.closeTarget naming the tab is
    never sent on either, and is answered at once with success, as Chromium
    answers it as soon as it has asked the tab to close (0.05 s measured,
    before the tab has gone). Either way the tab really stays open, in the
    browser's own list of tabs as well as Playwright's. No close event and no
    timeout are raised.

    `held` counts what it held, so a test that finds none knows the double no
    longer covers the close its code makes, rather than passing without it.
    Every Page close held is let through `release_after` seconds after the
    first hold of any kind, so code that waits without end finishes a test
    late and fails its time check rather than hanging the suite, and at
    release() in teardown. A Target.closeTarget answered is never sent on.

    It replaces a private part of Playwright, Connection's sending, for the
    test that installs it."""

    def __init__(self, monkeypatch, release_after: float = 90.0):
        from playwright._impl._connection import Connection, ProtocolCallback

        self.held = 0
        self.released = False
        self.release_after = release_after
        self._stuck: dict = {}
        self._pending: list = []
        self._real = Connection._send_message_to_server
        double = self

        def send(conn, obj, method, params, timeout, no_reply=False):
            if not double.released and double._holds(obj, method, params):
                double.held += 1
                holder = ProtocolCallback(conn._loop, "held-%d" % double.held)
                if double.held == 1:
                    conn._loop.call_later(double.release_after, double.release)
                if method == "send":
                    # Chromium answers Target.closeTarget as soon as it has
                    # asked the tab to close, before the tab has gone (0.05 s
                    # measured, the tab gone 0.1 s later). So it is answered
                    # here as Chromium answers it, and never sent on, and the
                    # tab stays open as one that never finishes closing does.
                    holder.future.set_result({"result": {"success": True}})
                    return holder
                double._pending.append((conn, obj, method, params, timeout, no_reply, holder))
                return holder
            return double._real(conn, obj, method, params, timeout, no_reply)

        monkeypatch.setattr(Connection, "_send_message_to_server", send)

    def stick(self, tab) -> None:
        """`tab`'s close is held from now on."""
        session = tab.context.new_cdp_session(tab)
        try:
            self._stuck[tab._impl_obj] = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
        finally:
            session.detach()

    def stick_every_tab_but(self, tabs) -> None:
        """The close of every tab but `tabs` is held from now on, a tab the
        browser has yet to open included."""
        self._kept = {t._impl_obj for t in tabs}
        self._kept_targets = set()
        for tab in tabs:
            session = tab.context.new_cdp_session(tab)
            try:
                self._kept_targets.add(session.send("Target.getTargetInfo")["targetInfo"]["targetId"])
            finally:
                session.detach()

    def _holds(self, obj, method, params) -> bool:
        kept = getattr(self, "_kept", None)
        if method in ("close", "runBeforeUnload") and (
                obj in self._stuck or (kept is not None and type(obj).__name__ == "Page"
                                       and obj not in kept)):
            return True
        if kept is not None and method == "send" and isinstance(params, dict) \
                and params.get("method") in ("Target.closeTarget", "Page.close"):
            target = (params.get("params") or {}).get("targetId")
            if target not in self._kept_targets:
                return True
        if method == "send" and isinstance(params, dict) \
                and params.get("method") in ("Target.closeTarget", "Page.close"):
            target = (params.get("params") or {}).get("targetId")
            return target in self._stuck.values()
        return False

    def release(self) -> None:
        """Every close held so far goes to the browser now, and a later one
        at once."""
        self.released = True
        while self._pending:
            conn, obj, method, params, timeout, no_reply, holder = self._pending.pop(0)
            zone = None
            try:
                if conn._api_zone.get() is None:
                    zone = conn._api_zone.set({"frames": [], "apiName": "", "title": None})
                real = self._real(conn, obj, method, params, timeout, no_reply)
            except Exception as e:
                if not holder.future.done():
                    holder.future.set_exception(e)
                continue
            finally:
                if zone is not None:
                    conn._api_zone.reset(zone)

            def settle(done, holder=holder):
                if holder.future.done():
                    return
                if done.cancelled():
                    holder.future.cancel()
                elif done.exception() is not None:
                    holder.future.set_exception(done.exception())
                else:
                    holder.future.set_result(done.result())

            real.future.add_done_callback(settle)


# -- the waits code takes, counted rather than timed ---------------------------

class Wait(NamedTuple):
    """One wait. `what` is "paused", "slept", or for a wait that ran out the
    first line of Playwright's own word for it, and `ms` how long it was."""
    what: str
    ms: float


_RAN_OUT_MS = re.compile(r"Timeout (\d+)ms exceeded")


class Waits:
    """The waits code takes, counted rather than timed.

    A test that times code counts every stall of the machine it runs on. A
    slow CI runner once stopped for about 53 s in a drive whose one wait was
    500 ms, and a check of its seconds failed with everything the drive did
    right. This counts what the code itself waited for instead. A pause,
    page.wait_for_timeout or time.sleep, is noted with the time it asked
    for, and a wait of Playwright's that ran out, an action waiting for its
    control or a wait for an event, with the time it was given, read from
    the first line of Playwright's own word for it ("Locator.click: Timeout
    500ms exceeded."). A read that answered waited for nothing.

    Every call of Playwright's sync API goes through SyncBase._sync, and
    every wait on an event, expect_download say, through EventInfo.value.
    Both are private parts of Playwright, so a Playwright that renames them
    fails the test that installs this rather than letting it count nothing.
    Only the thread that opened counted() is noted, so a test's own server
    sleeping in a thread of its own is not.

    clock() gives a module a clock that reads the time waited so far, so a
    deadline the module keeps is kept in what it waited, and a stall of the
    machine neither ends a wait early nor makes it long.

        waits = Waits(monkeypatch)
        with waits.counted() as taken:
            site.find_printing_frame(page)
        assert taken == []
    """

    def __init__(self, monkeypatch):
        import time
        from playwright._impl import _sync_base
        from playwright.sync_api import Frame, Page, TimeoutError as PlaywrightTimeout

        self.waited_ms = 0.0
        self._taken = None
        self._thread = None
        own_sync = _sync_base.SyncBase._sync
        own_value = _sync_base.EventInfo.value.fget
        own_sleep = time.sleep

        def _sync(base, coro):
            try:
                return own_sync(base, coro)
            except PlaywrightTimeout as e:
                self._ran_out(e)
                raise

        def value(event):
            try:
                return own_value(event)
            except PlaywrightTimeout as e:
                self._ran_out(e)
                raise

        def sleep(seconds):
            self._note("slept", seconds * 1000)
            return own_sleep(seconds)
        monkeypatch.setattr(_sync_base.SyncBase, "_sync", _sync)
        monkeypatch.setattr(_sync_base.EventInfo, "value", property(value))
        monkeypatch.setattr(time, "sleep", sleep)
        for cls in (Page, Frame):
            def pause(on, timeout, own=cls.wait_for_timeout):
                self._note("paused", timeout)
                return own(on, timeout)
            monkeypatch.setattr(cls, "wait_for_timeout", pause)

    def _note(self, what: str, ms) -> None:
        if self._taken is not None and threading.get_ident() == self._thread:
            self._taken.append(Wait(what, float(ms)))
            self.waited_ms += float(ms)

    def _ran_out(self, error) -> None:
        said = (str(error).splitlines() or [""])[0]
        given = _RAN_OUT_MS.search(said)
        self._note(said, given.group(1) if given else 0)

    @contextmanager
    def counted(self):
        """The waits taken on this thread inside the block, in order."""
        taken: list = []
        self._taken, self._thread = taken, threading.get_ident()
        try:
            yield taken
        finally:
            self._taken = self._thread = None

    def clock(self, monkeypatch, *modules) -> None:
        """Each module's `time` reads the time waited so far as its
        monotonic clock, and everything else from time itself."""
        import time
        waits = self

        class _Clock:
            def monotonic(self):
                return waits.waited_ms / 1000

            def __getattr__(self, name):
                return getattr(time, name)
        for module in modules:
            monkeypatch.setattr(module, "time", _Clock())


# -- a browser to attach to, ready before the app attaches ---------------------

class FreshBrowserError(RuntimeError):
    """A fresh browser that never became ready, and what each start did."""


class NoDebugPort(FreshBrowserError):
    """The browser opened no debugging port at all."""


_READY_TITLE = "drawn before the app attaches"


class _ReadyPage:
    """One small page on a port of its own, for a fresh browser to draw. A
    copy asked for at /drawn/<name> asks for /beacon/<name> once it has
    drawn, so a tab nothing is attached to can be seen to have drawn."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        page = "<!doctype html><html><head><title>%s</title></head><body>ready%s</body></html>"
        body = (page % (_READY_TITLE, "")).encode("utf-8")
        named = (page % (_READY_TITLE, "<script>fetch('/beacon/' + location.pathname.slice(7), "
                         "{cache: 'no-store'}).catch(() => {});</script>")).encode("utf-8")
        drawn = self.drawn = set()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                data, kind = body, "text/html; charset=utf-8"
                if self.path.startswith("/drawn/"):
                    data = named
                elif self.path.startswith("/beacon/"):
                    drawn.add(self.path[len("/beacon/"):])
                    data, kind = b"ok", "text/plain"
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.address = "http://127.0.0.1:%d/" % self.httpd.server_address[1]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _start_fresh_browser(exe, profile, args, window=True):
    """The browser as a program of its own with a debugging port, and its
    address, or None for the address when it opened no port. Started with
    no window, it has no tab until one is opened."""
    import subprocess
    import time

    from .browser import wait_for_debug_port

    proc = subprocess.Popen(
        [str(exe), "--headless=new", "--remote-debugging-port=0",
         "--user-data-dir=%s" % profile, "--no-first-run", "--no-default-browser-check", "--use-mock-keychain",
         *args, "about:blank" if window else "--no-startup-window"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port, deadline = "", time.monotonic() + 30
    while not port and time.monotonic() < deadline and proc.poll() is None:
        try:
            port = (Path(profile) / "DevToolsActivePort").read_text().split()[0]
        except (OSError, IndexError):
            time.sleep(0.1)
    if not port or not wait_for_debug_port(port):
        return proc, None
    return proc, "http://127.0.0.1:%s" % port


def _draws(url, address, tries):
    """Whether a tab opened the way an attaching app opens one, over CDP in
    the browser's own first context, draws the ready page, and what each try
    did. A tab that did not draw is left where it is, since closing a fresh
    browser's tab has hung before. The one that drew stays open on it."""
    from playwright.sync_api import Error as PlaywrightError, sync_playwright

    did = []
    with sync_playwright() as p:
        try:
            context = p.chromium.connect_over_cdp(url).contexts[0]
        except (PlaywrightError, IndexError) as e:
            return False, ["could not attach, %s" % str(e).splitlines()[0]]
        for _try in range(tries):
            try:
                page = context.new_page()
                page.goto(address, wait_until="domcontentloaded", timeout=15000)
                if page.title() == _READY_TITLE:
                    return True, did
                did.append("drew %r instead" % page.title())
            except PlaywrightError as e:
                did.append(str(e).splitlines()[0])
    return False, did


def _page_tabs(url) -> list:
    from .browser import open_local

    with open_local(url + "/json/list", timeout=10) as r:
        return [t for t in json.loads(r.read().decode("utf-8")) if t.get("type") == "page"]


def _within(seconds, done) -> bool:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(0.1)
    return False


_TAB_NAMES = itertools.count(1)


def _draws_alone(url, ready, tries):
    """Whether a tab the browser opens itself, through its debugging address
    as the person's own tab is opened, draws the ready page and is then the
    browser's only tab, and what each try did. Nothing is attached to it, so
    the page says it drew by asking the ready page's server for a beacon.
    The first tab of a browser started with no window sometimes never sends
    a request at all, 11 fresh starts in 60 on 2026-10-03, and the second
    tab drew in every one of them, so a tab that has not drawn in ten
    seconds is closed, and the next one is opened once it is gone or ten
    seconds on. One that never goes leaves the browser with a second tab,
    and that browser is not handed over. A debugging address that answers
    oddly is a browser not worth trying again either."""
    import http.client
    import urllib.request

    from .browser import open_local

    did = []
    for _try in range(tries):
        name = "tab%d" % next(_TAB_NAMES)
        try:
            opened = urllib.request.Request("%s/json/new?%sdrawn/%s" % (url, ready.address, name),
                                            method="PUT")
            with open_local(opened, timeout=10) as r:
                tab = json.loads(r.read().decode("utf-8"))["id"]
            if _within(10, lambda: name in ready.drawn):
                if _within(10, lambda: [t["id"] for t in _page_tabs(url)] == [tab]):
                    return True, did
                did.append("drew, and other tabs stayed open %r"
                           % [t.get("url") for t in _page_tabs(url)])
                return False, did
            did.append("a tab never drew")
            open_local("%s/json/close/%s" % (url, tab), timeout=10).read()
            _within(10, lambda: all(t["id"] != tab for t in _page_tabs(url)))
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
            did.append("the debugging address failed, %s" % e)
            return False, did
    return False, did


def tabs_of(url) -> list:
    """Every tab the browser has, as its own debugging address lists them,
    so nothing has to attach to it to look."""
    return _page_tabs(url)


def open_tab(url, address, title, seconds=15) -> str:
    """A tab the browser opens itself at this address, the way the person's
    own tab is opened at home, once it shows this title. Its id. The
    debugging address lists a title with & written as &amp;, so titles are
    compared as they read. A # in the address would end the request's own
    address there, so it is sent as %23, which the browser reads back as #."""
    import html
    import urllib.request

    from .browser import open_local

    made = json.loads(open_local(urllib.request.Request(
        "%s/json/new?%s" % (url, address.replace("#", "%23")), method="PUT"),
        timeout=15).read().decode("utf-8"))
    if not _within(seconds, lambda: any(
            t.get("id") == made.get("id") and html.unescape(t.get("title") or "") == title
            for t in _page_tabs(url))):
        raise FreshBrowserError("the tab for %s never drew %r" % (address, title))
    return made["id"]


def close_tab(url, tab_id, seconds=10) -> None:
    """Close one tab through the debugging address, and wait for it to go."""
    from .browser import open_local

    open_local("%s/json/close/%s" % (url, tab_id), timeout=10).read()
    _within(seconds, lambda: all(t.get("id") != tab_id for t in _page_tabs(url)))


def keep_only(url, keep) -> None:
    """Close every tab of the browser but these, so a run attaches to a
    browser holding just the tabs a test opened."""
    for tab in _page_tabs(url):
        if tab.get("id") not in keep:
            close_tab(url, tab["id"])


def _close_browser(proc, url) -> None:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.connect_over_cdp(url).new_browser_cdp_session().send("Browser.close")
        proc.wait(timeout=15)
    except Exception:
        proc.kill()
        proc.wait(timeout=15)


@contextmanager
def drawn_browser(exe, make_profile, args=(), starts=3, tries=3, only_tab=False):
    """A browser started as a program of its own with a debugging port, the
    way login.bat starts one, and its address, handed over only once a tab
    has drawn a page. Closed when the block ends.

    At home login.bat opened the browser and the person signed in there,
    well before the app attached. A browser that has only just started is
    not that. On CI a fresh Chrome's first navigation came back
    net::ERR_ABORTED after about five seconds, which is how a browser
    answers when its network service restarts under it, and about one
    fresh start in thirteen loses its first tab. The GitHub, Walmart and
    Best Buy fixtures guard against it one by one (2026-10-01), and this is
    that guard in one place.

    A page of this helper's own, served on a port of its own, is opened in
    a new tab of the browser's first context, which is how an attaching
    app opens its tab, and again in another tab when it does not draw. A
    browser that never draws it is closed and another started. The tab that
    drew stays open on a page that asks for nothing more. make_profile is
    called once per start for an empty profile folder. NoDebugPort means
    the browser opened no port at all, FreshBrowserError that no start got
    there, naming what each one did.

    An app that works in the first tab it finds, as Target did, rather
    than in a tab it opens for itself, needs only_tab. Without it the
    browser's own blank tab stays beside the one that drew, Playwright
    lists the two in no fixed order, and such an app works in the tab that
    drew in some runs and in the blank one in others. With only_tab the
    browser starts with no window and so with no tab of its own, the tab is
    opened by the browser itself, as the person's own tab is, and it is
    handed over as the browser's only tab."""
    ready = _ReadyPage()
    proc, url, tried = None, None, []
    try:
        for _start in range(starts):
            proc, url = _start_fresh_browser(exe, make_profile(), args, window=not only_tab)
            if url is None:
                proc.kill()
                proc.wait(timeout=15)
                proc = None
                raise NoDebugPort("the browser opened no debugging port")
            if only_tab:
                drew, did = _draws_alone(url, ready, tries)
            else:
                drew, did = _draws(url, ready.address, tries)
            if drew:
                break
            tried.append(", then ".join(did) or "nothing drew")
            proc.kill()
            proc.wait(timeout=15)
            proc = None
        else:
            raise FreshBrowserError("%d fresh browsers in a row were not ready. %s"
                                    % (starts, " / ".join(tried)))
        yield url
    finally:
        if proc is not None:
            _close_browser(proc, url)
        ready.close()
