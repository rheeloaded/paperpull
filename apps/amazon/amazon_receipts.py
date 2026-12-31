"""Amazon purchase-history & receipt downloader (local, supervised).

Usage:
    python amazon_receipts.py --login
    python amazon_receipts.py --discover
    python amazon_receipts.py --pilot            (5 newest orders)
    python amazon_receipts.py --all
    python amazon_receipts.py --resume
    python amazon_receipts.py --verify
    python amazon_receipts.py --review-names
    python amazon_receipts.py --diagnose [--order-number N]
    python amazon_receipts.py --dry-run

Filters: --year YYYY  --start-date YYYY-MM-DD  --end-date YYYY-MM-DD
         --max-purchases N  --order-number N

Everything runs locally. No receipt data leaves this machine.
Authentication is always manual (--login opens a browser and waits for you).
"""
from __future__ import annotations

from paperpull_core import shared_folder
from paperpull_core import intake
from paperpull_core import failure
from paperpull_core import tabs
from paperpull_core import listing
from paperpull_core import not_shown
from paperpull_core import redirects
from paperpull_core import renaming
from paperpull_core import saved_copy
from paperpull_core.characters import whole_json
from paperpull_core.journal import Journal
from paperpull_core.api_census import Requests
from paperpull_core.run_reporting import (NEW_LIST_NOTE, NOTHING_OPENED, NOTHING_RECORDED,
                                          after_sign_in, lists_what_it_saved, not_signed_in, report_run_result,
                                          under_panel)

import argparse
import functools
import json
import logging
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from paperpull_core import classification, receipt_pdf, scope
from paperpull_core import browser as browser_launcher
import amazon_site as site
from paperpull_core.models import (ONLINE, Item, Purchase, State)
from paperpull_core.page_check import NAMES_NONE
from paperpull_core.words import shape_label, shape_tree, words_for, write_shaped
from storage import (CsvFile, JsonStore, ORDER_HISTORY_COLUMNS, Paths,
                     RECEIPT_INDEX_COLUMNS, atomic_write_json, atomic_write_text, build_pdf_filename,
                     load_config, now_iso, unique_path)

from storage import ensure_owner, PROJECT_DIR, set_filename_owner
from paperpull_core.closing_tabs import close_tab
log = logging.getLogger("amazon_receipts")

# An invoice's place among its order's, "2 of 3", as the record keeps it.
_PART = re.compile(r"(\d+) of (\d+)")

# How many pages of one year's order list Discover reads, ten orders a page,
# so 5,000 orders placed in one year. It was 60 pages, and a year of more
# than 600 orders ended there with no word, the rest of that year never
# found and the list noted as read whole. A year that still shows a next
# page at this limit is not read to its end, so the run reads on, downloads
# what it did read and then stops rather than finish (cmd_discover and
# _stop_if_cut_short).
YEAR_PAGES = 500

# How hard a run leans on Amazon (#229). A tester with more than 2,500
# orders was locked out of their Amazon account partway through a first full
# run, which opened every order one after another, two to four and a half
# seconds apart, with no limit on a run or a day. So a run opens at most
# orders_per_day orders a day, counted in the account's own folder
# (DAY_FILE), waits longer between orders, takes a break every
# break_every_orders orders, and after a robot check met once that day has
# opened an order, rests the account for DAY (App._count_an_order,
# _hold_while_the_day_is_spent, _rest_after_a_check). A day starts at the
# first order opened when none is open, and lasts DAY.
DAY = timedelta(hours=24)
DAY_FILE = "daily-limit.json"
ORDERS_PER_DAY = 200
BREAK_EVERY = 25
BREAK_MINUTES = (2.0, 5.0)
# The wait between orders every install had until now, 2.0 to 4.5 seconds
# in its config.json, or 2.0 to 4.0 from the core when the keys are not
# there. Either is read as the new wait, which the template now says. Any
# other value is the person's own and is used as set, so 0 and 0 never wait.
OLD_WAITS = ((2.0, 4.5), (2.0, 4.0))
NEW_WAIT = (5.0, 10.0)
# How often a break says how long it has left. A run under the panel is
# read line by line, and on PaperPull Server a proxy may close a stream
# that stays quiet much longer, which ends the run.
BREAK_TICK_SECONDS = 30
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")

# Every wait of the pace sleeps through this one name.
_sleep = time.sleep


def _now() -> datetime:
    """Now, as an aware time, so a day is always 24 hours of real time."""
    return datetime.now(timezone.utc)


def _moment(text) -> Optional[datetime]:
    """A time as DAY_FILE holds it, or None for anything else. One written
    with no zone is taken as UTC, as this writes them in UTC."""
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _clock(at: datetime) -> str:
    """A moment as this computer's clock shows it, 9:04 PM, rounded up to
    the minute, so the time said is never before the moment itself."""
    local = (at + timedelta(seconds=59, microseconds=999999)).astimezone()
    return "%d:%02d %s" % (local.hour % 12 or 12, local.minute, "AM" if local.hour < 12 else "PM")


def _when(at: datetime) -> str:
    """A moment as this computer's clock and calendar show it, 9:04 PM on
    Monday, November 16."""
    local = (at + timedelta(seconds=59, microseconds=999999)).astimezone()
    return "%s on %s, %s %d" % (_clock(at), _WEEKDAYS[local.weekday()],
                                _MONTHS[local.month - 1], local.day)


def _orders(n: int) -> str:
    return "%d Amazon order%s" % (n, "" if n == 1 else "s")


def _number(x: float) -> str:
    return "%g" % x


def _held_when_run_alone(cmd_discover):
    """Check what's there, run on its own, is held while the account's day
    is spent or it rests (#229), before its listing begins, so a held run
    leaves the listing's note as it was. It is wrapped around cmd_discover
    because a listing notes that it began before it does anything else
    (core test_no_receipt_resume_is_clean_after_a_list_it_did_not_read), and
    a held run has begun nothing. The runs that list first and then
    download are held where they begin, and a Support report, which lists
    too, is never held."""
    @functools.wraps(cmd_discover)
    def held(self, *args, **kwargs):
        if self.stats.get("mode") == "discover":
            self._hold_while_the_day_is_spent()
        return cmd_discover(self, *args, **kwargs)
    return held


def _place(part) -> Optional[tuple]:
    """(2, 3) for "2 of 3", or None for anything a run did not write there."""
    found = _PART.fullmatch(part) if isinstance(part, str) else None
    return (int(found.group(1)), int(found.group(2))) if found else None


def _place_order(entry: dict):
    """An invoice's place among its order's, "2 of 3" coming second."""
    return _place(entry.get("part")) or (99, 99)


def _there(path) -> bool:
    """Whether a file is there, and False for one that cannot be asked
    about, in a folder the person may not read for instance."""
    try:
        return Path(path).exists()
    except OSError:
        return False


def _discard(path) -> None:
    """Remove a staging file, if it is still there."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _sha256(path) -> str:
    """The SHA-256 of a file this run just downloaded, and "" for one past
    the largest a document may be, which matches nothing. Read through
    intake.plain_sha256, a plain file only, so on PaperPull Server a pipe
    put at the staging name after the download cannot hold the run (a
    release review of 2026-11-15)."""
    return intake.plain_sha256(path) or ""


def ask(prompt: str) -> str:
    """input() that stops cleanly (progress already saved by callers) when
    no interactive console is attached, instead of corrupting the run."""
    try:
        return input(prompt)
    except EOFError:
        print("\nNo interactive console available to answer a required prompt.")
        print("Run this command from a real console window (use the .bat files).")
        raise SystemExit(3)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class App:
    _journal = None
    _requests = None

    def __init__(self, args):
        self.args = args
        # --config lets one copy of the code serve several people/accounts:
        # each config points at its own output_dir, profile_dir and port, so
        # progress.json, the CSVs, the PDFs and the browser session are all
        # kept separate. Nothing is ever re-downloaded across accounts.
        cfg_path = Path(args.config) if getattr(args, "config", None) \
            else (PROJECT_DIR / "config.json")
        self.config = load_config(cfg_path)
        ensure_owner(self.config, cfg_path)
        # Which Amazon store this install reads. Refused, with the list of
        # known stores, rather than guessed, since it sets the host allowlist.
        site.set_marketplace(self.config.get("marketplace"))
        set_filename_owner(self.config.get("owner", "") if self.config.get("owner_in_filename") else "")
        self.paths = Paths(Path(self.config["output_dir"]))
        self.paths.ensure()
        self._setup_logging()

        self.progress = JsonStore(self.paths.progress_json, self.paths.backups)
        self.discovery = JsonStore(self.paths.discovery_json, self.paths.backups)
        self.progress.load()
        self.discovery.load()

        self.order_csv = CsvFile(self.paths.order_history_csv,
                                 ORDER_HISTORY_COLUMNS, self.paths.backups)
        self.index_csv = CsvFile(self.paths.receipt_index_csv,
                                 RECEIPT_INDEX_COLUMNS, self.paths.backups)
        self.rules = classification.load_rules()

        self._pw = None
        self._context = None
        self._browser = None
        self._work_page = None
        self._cdp_mode = False
        # Set when a year's order list ran past YEAR_PAGES, with the years
        # it was. The run goes on with what it read and stops at its end
        # rather than finish (see _stop_if_cut_short).
        self._list_cut_short = False
        self._years_cut_short = []
        # Years whose list showed fewer orders than its count (#207).
        self._years_short = []
        self.stats = {
            "mode": "", "started": now_iso(), "ended": "",
            "online_discovered": 0,
            "receipts_downloaded": 0,
            "skipped_completed": 0, "canceled": 0, "no_receipt": 0,
            "manual_review": 0, "failed": 0, "duplicate_filenames": 0,
            "validation_failures": 0, "dates_processed": [], "new_files": [],
        }

    # -- infrastructure -----------------------------------------------------

    def _setup_logging(self):
        logfile = self.paths.logs / f"run-{datetime.now():%Y%m%d-%H%M%S}.log"
        fmt = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
        logging.basicConfig(level=logging.INFO, format=fmt,
                            handlers=[logging.FileHandler(logfile, encoding="utf-8"),
                                      logging.StreamHandler(sys.stdout)])
        logging.getLogger("pypdf").setLevel(logging.ERROR)

    # -- how hard a run leans on Amazon (#229) --------------------------------

    def _setting(self, key: str, default: float) -> float:
        """A count or a length of time from the config, never below 0, or its
        default when it is not a number."""
        value = self.config.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return default
        return max(value, 0)

    def _limit(self) -> int:
        """How many orders a day this account opens at most, 0 for no limit."""
        return int(self._setting("orders_per_day", ORDERS_PER_DAY))

    def _break_minutes(self) -> tuple:
        lo = self._setting("break_min_minutes", BREAK_MINUTES[0])
        hi = self._setting("break_max_minutes", BREAK_MINUTES[1])
        return (lo, hi) if lo <= hi else (hi, lo)

    def _wait_between_orders(self) -> tuple:
        """The seconds between orders, low and high, as set, with the old
        defaults read as the new (OLD_WAITS)."""
        lo = float(self.config["delay_min_seconds"])
        hi = float(self.config["delay_max_seconds"])
        return NEW_WAIT if (lo, hi) in OLD_WAITS else (lo, hi)

    def _delay(self, factor: float = 1.0):
        lo, hi = self._wait_between_orders()
        _sleep(random.uniform(lo * factor, hi * factor))

    def _day_file(self) -> Path:
        return self.paths.root / DAY_FILE

    def _read_day(self) -> dict:
        """This account's day as DAY_FILE holds it, when it started, how many
        orders it has opened and when a rest after a check ends. A file that
        is not there is no day open. One this cannot read is said, and is no
        day open either, rather than a hold nobody can clear."""
        day = {"started": None, "opened": 0, "rest_until": None}
        try:
            got = whole_json(json.loads(self._day_file().read_text(encoding="utf-8")))
        except FileNotFoundError:
            return day
        except (OSError, ValueError):
            got = None
        if isinstance(got, dict):
            started, opened, rest = (_moment(got.get("day_started")), got.get("orders_opened"),
                                     got.get("rest_until"))
            counted = isinstance(opened, int) and not isinstance(opened, bool) and opened >= 0
            # A day open with its count, or no day open (after one ended
            # while a rest goes on), and a rest that is a time or none.
            if ((started is not None and counted)
                    or (got.get("day_started") is None and opened == 0)) \
                    and (rest is None or _moment(rest) is not None):
                day.update(started=started, opened=opened if started else 0,
                           rest_until=_moment(rest))
                return day
        print(f"The file counting this account's Amazon orders, {DAY_FILE}, could not be "
              "read, so a new day starts.")
        return day

    def _write_day(self, day: dict) -> None:
        atomic_write_json(self._day_file(), {
            "day_started": day["started"].isoformat() if day["started"] else None,
            "orders_opened": day["opened"],
            "rest_until": day["rest_until"].isoformat() if day["rest_until"] else None,
        })

    def _day_now(self):
        """Now, and this account's day as of now. A day DAY old is over, and
        so is a rest that has ended. A day that began after now, or a rest
        that ends more than DAY from now, is a clock that went back, and is
        taken as beginning now, or ending DAY from now, so no hold outlasts
        a day. What changed is written back."""
        now = _now()
        day = self._read_day()
        was = dict(day)
        if day["started"] and day["started"] > now:
            day["started"] = now
        if day["started"] and now - day["started"] >= DAY:
            day.update(started=None, opened=0)
        if day["rest_until"] and day["rest_until"] - now > DAY:
            day["rest_until"] = now + DAY
        if day["rest_until"] and day["rest_until"] <= now:
            day["rest_until"] = None
        if day != was and self._day_file().exists():
            # Only a tidying, which the next write makes anyway, so a write
            # that fails here stops nothing. It is called from inside the
            # check of a page, whose callers take an exception as a page
            # that would not open (#229).
            try:
                self._write_day(day)
            except OSError as e:
                log.warning("%s could not be written (%s)", DAY_FILE, type(e).__name__)
        return now, day

    def _held_until(self, day: dict) -> Optional[datetime]:
        """When this account may open an order again, or None when it may
        now. The later of a rest after a check and the end of a spent day."""
        times = [day["rest_until"]] if day["rest_until"] else []
        limit = self._limit()
        if limit and day["started"] and day["opened"] >= limit:
            times.append(day["started"] + DAY)
        return max(times) if times else None

    def _again(self) -> str:
        """What carries on after a stop for the day, in the words the core's
        own last line uses for this run (run_reporting.report_run_result)
        and the panel's button. Check what's there downloads nothing, so it
        is run again rather than continued. Every other run is continued."""
        if self.stats.get("mode") == "discover":
            return "Check what's there" if under_panel() else "Discover"
        return "Continue" if under_panel() else "Resume"

    @staticmethod
    def _resting(day: dict, until: datetime) -> bool:
        """Whether what holds the account until `until` is a rest after a
        check, rather than the day's limit."""
        return bool(day["rest_until"] and day["rest_until"] >= until)

    def _say_why_held(self, day: dict, until: datetime) -> None:
        """Why the account may open no order until `until`, a rest after a
        check or the day's limit, whichever ends later."""
        if self._resting(day, until):
            print("\n!! Amazon asked for a check after this account's orders were opened,")
            print(f"   so this app rests the account until after {_when(until)}.")
        else:
            print(f"\n!! This app opens at most {_orders(self._limit())} a day, to go easy on")
            print(f"   your account, and {day['opened']} {'has' if day['opened'] == 1 else 'have'} "
                  f"been opened since {_when(day['started'])}.")

    @staticmethod
    def _say_which_runs_wait() -> None:
        """Which runs a spent day or a rest holds, by the names of where the
        run was started, the panel's buttons or the flags."""
        if under_panel():
            print("   Get new documents, Continue, Try the newest few and Check what's")
            print("   there stop at once until then, while Sign in and Support report")
            print("   still work.")
        else:
            print("   --all, --resume, --pilot, --dry-run and --discover stop at once")
            print("   until then, while --login and --diagnose still work.")

    def _saved_progress(self) -> bool:
        """Save the run's progress as a stop does, and whether that worked.
        A stop says its progress is saved only when it is, and goes on as a
        stop either way."""
        try:
            self.progress.save(backup=True)
            return True
        except OSError:
            return False

    def _hold_while_the_day_is_spent(self) -> None:
        """Stop a run that lists or opens orders, before it asks the browser
        for anything, while this account's day has opened all it may or it
        rests after a check. The run's summary keeps the list of new files
        as the last download run wrote it."""
        now, day = self._day_now()
        until = self._held_until(day)
        if until is None:
            return
        self._say_why_held(day, until)
        print("   Nothing was asked of Amazon.")
        self._say_which_runs_wait()
        print(f"   {self._again()} after {_when(until)} carries on.")
        self.stats["held"] = 1
        raise SystemExit(0)

    def _count_an_order(self, remaining: List[Purchase]) -> None:
        """Count the order about to be opened in this account's day, saved
        before its page opens, so a run that stops or fails on it has used
        it. Or stop the run here, with the order unopened, when the day has
        opened all it may or the account rests after a check. `remaining` is
        this order and those after it in the run."""
        now, day = self._day_now()
        until = self._held_until(day)
        if until is not None:
            waiting = sum(1 for p in remaining if not self._already_done(p))
            saved = self._saved_progress()
            self._say_why_held(day, until)
            print(f"   So this run stops here. {waiting} {'order waits' if waiting == 1 else 'orders wait'}, "
                  f"and {self._again()} after")
            print(f"   {_when(until)} carries on with {'it' if waiting == 1 else 'them'}. "
                  "Before then it stops at once.")
            if saved:
                print("   Progress is saved.")
            if not self._resting(day, until):
                print("   The limit is orders_per_day in this account's config.json, 0 for none.")
            raise SystemExit(0)
        if day["started"] is None:
            day["started"] = now
        day["opened"] += 1
        try:
            self._write_day(day)
        except OSError as e:
            saved = self._saved_progress()
            print(f"\n!! This account's count of Amazon orders could not be saved in {DAY_FILE}")
            print(f"   ({type(e).__name__}), so this run stops rather than open an order it")
            print("   cannot count." + (" Progress is saved." if saved else ""))
            raise SystemExit(0)

    def _rest_after_a_check(self) -> None:
        """After a robot check or a rate limit page met once this account's
        day has opened an order, stop with no prompt and rest the account for
        DAY from now. Going on right after one is how an account gets locked
        (#229). A check before the day's first order, or in a run that opens
        no order at all, is answered as it always was."""
        if self.stats.get("mode") not in ("discover", "pilot", "all", "resume", "dry-run"):
            return
        now, day = self._day_now()
        if not day["opened"]:
            return
        day["rest_until"] = now + DAY
        # The stop never waits on a save. A write that fails here would
        # otherwise reach process_one as a page that would not open, and
        # the run would go on to the next orders.
        try:
            self._write_day(day)
            kept = True
        except OSError:
            kept = False
        saved = self._saved_progress()
        print(f"   Amazon asked for this with {_orders(day['opened'])} opened since")
        print(f"   {_when(day['started'])}. Answer it in the browser window yourself,")
        print("   as this app will NOT attempt to bypass it. Then give Amazon a rest.")
        print("   Going on right after a check is how an account gets locked, so this")
        print(f"   app rests this account until after {_when(day['rest_until'])}.")
        if kept:
            self._say_which_runs_wait()
        else:
            print(f"   That could not be saved in {DAY_FILE}, so this app cannot hold the")
            print("   next run. Please leave Amazon alone until then yourself.")
        print(f"   {self._again()} after that carries on." + (" Progress is saved." if saved else ""))
        raise SystemExit(0)

    def _say_the_pace(self) -> None:
        lo, hi = self._wait_between_orders()
        every = int(self._setting("break_every_orders", BREAK_EVERY))
        blo, bhi = self._break_minutes()
        limit = self._limit()
        wait = ("%s to %s seconds between orders" % (_number(lo), _number(hi))
                if hi > 0 else "no wait between orders")
        rest = ("a %s to %s minute break every %d orders" % (_number(blo), _number(bhi), every)
                if every and bhi > 0 else "no breaks")
        cap = "at most %s a day" % _orders(limit) if limit else "no daily limit"
        print(f"\nThis run's pace is {wait}, {rest}, and {cap}.")

    def _take_a_break(self, opened: int) -> None:
        """A break of break_min_minutes to break_max_minutes, saying how long
        it has left every BREAK_TICK_SECONDS."""
        lo, hi = self._break_minutes()
        seconds = random.uniform(lo, hi) * 60
        if seconds <= 0:
            return
        back = _now() + timedelta(seconds=seconds)
        minutes = max(1, round(seconds / 60))
        print(f"\nA break of about {minutes} minute{'s' if minutes != 1 else ''} after "
              f"{opened} orders, to go easy on Amazon. It carries on by itself at "
              f"{_clock(back)}.", flush=True)
        left = seconds
        while left > 0:
            step = min(BREAK_TICK_SECONDS, left)
            _sleep(step)
            left -= step
            if left > 0:
                print(f"  On a break, {int(left // 60)}:{int(left % 60):02d} left.", flush=True)

    def browser(self):
        """Return the supervised browser context.

        Amazon's site does not work reliably in the browser Playwright
        launches itself. So the default mode here is CDP-attach. The user
        runs `login.bat`, which opens their own ordinary browser, and signs
        in there, answering any check Amazon shows themselves. This tool
        then connects to that already-open browser over the DevTools
        protocol and reads the pages the user is authorized to see. No
        stealth or evasion is used. Set "cdp_url" to "" in config.json to
        fall back to launching a dedicated browser instead.
        """
        if self._context is not None:
            return self._context
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()

        cdp_url = self.config.get("cdp_url")
        if cdp_url:
            try:
                self._browser = self._pw.chromium.connect_over_cdp(cdp_url)
            except Exception as e:
                self._pw.stop()
                self._pw = None
                raise not_signed_in(cdp_url, e)
            if not self._browser.contexts:
                raise SystemExit("Connected browser has no context; open a tab and retry.")
            self._context = self._browser.contexts[0]
            self._cdp_mode = True
            # Install the print-suppression hook at context level so any popup
            # window Amazon opens to print also has window.print() intercepted
            # (prevents the modal native print dialog from freezing the browser).
            try:
                self._context.add_init_script(receipt_pdf.PRINT_SUPPRESS_INIT_SCRIPT)
            except Exception:
                pass
        else:
            profile = Path(self.config["profile_dir"])
            profile.mkdir(parents=True, exist_ok=True)
            self._context = browser_launcher.launch_own_browser(self._pw.chromium, 
                str(profile), headless=False, accept_downloads=True,
                viewport={"width": 1400, "height": 950})
            self._cdp_mode = False
        self._context.set_default_timeout(30000)
        return self._context

    def page(self):
        """A dedicated work page carrying the print-suppression hook.

        In CDP mode a fresh page in the existing (authenticated) context
        shares the user's session AND receives our init script, existing
        human-opened tabs are left untouched."""
        ctx = self.browser()
        if self._work_page is not None and not self._work_page.is_closed():
            return self._work_page
        if self._cdp_mode:
            self._work_page = ctx.new_page()
        else:
            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            self._work_page.add_init_script(receipt_pdf.PRINT_SUPPRESS_INIT_SCRIPT)
        except Exception:
            pass
        self.requests
        return self._work_page

    def close(self):
        # In CDP mode the browser belongs to the user: close only our own
        # work page and disconnect; never close the user's browser.
        try:
            if self._cdp_mode:
                if self._work_page is not None and not self._work_page.is_closed():
                    close_tab(self._work_page)
            elif self._context:
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._context = None
        self._browser = None
        self._work_page = None
        self._pw = None

    # -- session safety -----------------------------------------------------

    def check_session(self, page) -> bool:
        """Raise/pause on sign-out or security challenges.

        True when the person was asked to sign in again and the page was
        left on the order list, so a caller that had opened something
        else has to open it again before it reads anything. False
        otherwise."""
        # Both of these used to wait at a prompt. Under the panel there is
        # nobody to answer, and waiting there took the run down with an
        # end-of-file rather than saying what had happened, so when there
        # is no console the run stops on its own terms and says what to do
        # about it. Progress is already saved either way (#48).
        challenge = site.detect_security_challenge(page)
        if challenge:
            print(f"\n!! {challenge}")
            # Once the day has opened an order, a robot check stops the run
            # with no prompt and rests the account (#229). Before the save
            # below, which may fail, since this runs inside process_one,
            # which takes an exception as a page that would not open.
            if site.is_robot_check(challenge):
                self._rest_after_a_check()
            self.progress.save(backup=True)
            print("Processing stopped. Please resolve the challenge yourself in the")
            print("browser window. I will NOT attempt to bypass it.")
            if browser_launcher.ask_or_none(
                    "Press Enter once the page looks normal again (or Ctrl+C to quit)... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
        if site.looks_signed_out(page):
            self.progress.save(backup=True)
            print("\n!! Amazon appears to have signed you out.")
            print("Please sign in manually in the open browser window.")
            if browser_launcher.ask_or_none(
                    "Press Enter after you are signed in again... ") is None:
                print("Then press Resume here to carry on from where this stopped.")
                raise SystemExit(0)
            site.goto_orders(page)
            return True
        return False

    # -- commands -----------------------------------------------------------

    def cmd_open_browser(self):
        """Open a sign-in window on THIS config's own port and profile.

        A second account opens its own browser, on its own port, with its own
        saved session - so nothing is duplicated in the launcher scripts. You
        sign in; the tool attaches afterwards.
        """
        port = browser_launcher.port_from_cdp_url(self.config.get("cdp_url", ""), "9223")
        profile = self.config["profile_dir"]
        url = site.URLS.get("orders") or site.URLS.get("login") or site.URLS["home"]
        name = browser_launcher.open_signin_browser(profile, port, url,
            prefer_real=False,
            mode=self.config.get("browser", "auto"))
        if not name:
            raise SystemExit(NOTHING_OPENED)
        print(f"Opened a sign-in browser on port {port} ({name}).")
        print(f"Profile: {profile}")
        print(f"Sign in, keep the window OPEN, then {after_sign_in()}.")

    def _look_at_orders(self, page, year: Optional[int] = None, start_index: int = 0):
        """Open the order list, or one year's page of it, and say what is
        there, as (listed, challenge).

        Only the list shows a signed-in session, its orders or Amazon's own
        count saying there are none. When it does not come the page is
        looked at again for a little while, because a bot check can leave a
        page blank and a moment later turn it into the check, and one look
        at the blank page finds nothing to name. That one look is how
        --login said Success on a page with no list on it."""
        if year is None:
            listed = site.goto_orders(page)
        else:
            listed = site.goto_year_page(page, year, start_index)
        if listed:
            return True, site.detect_security_challenge(page)
        challenge = site.challenge_after_a_moment(page, start_index=start_index, year=year)
        return site.orders_listed(page, start_index, year), challenge

    def _open_orders(self, page, year: int, start_index: int = 0) -> None:
        """Open one year's page of the order list and go on only once it is
        there.

        Discovery used to go on from a page the list never came to, find no
        orders on it and take the year as empty. On the first year that
        meant no orders at all, and on a later one the scan stopped there as
        though the history had ended, so a run read as clean with purchases
        missed."""
        while True:
            listed, challenge = self._look_at_orders(page, year, start_index)
            if listed:
                # Checked once more, as it always was. A sign-in at a console
                # leaves the page on the order list's first page, which would
                # be read as this page of this year and its orders never
                # found, so this year's page is opened and looked at again
                # for as long as the check had to ask.
                while self.check_session(page):
                    listed, challenge = self._look_at_orders(page, year, start_index)
                if listed:
                    break
            if challenge or site.looks_signed_out(page):
                # Asked about, or under the panel the run stops there. A
                # sign-in at the console moves the page, so it is opened again
                # before anything on it is read.
                while self.check_session(page):
                    listed, challenge = self._look_at_orders(page, year, start_index)
                continue
            self.progress.save(backup=True)
            print("\n!! Your Amazon orders did not load, so this cannot find any of")
            print("them. Look at the browser window. If Amazon is asking you to type")
            print("characters or solve a puzzle, or asking you to sign in, answer it")
            print("there yourself. I will NOT attempt to bypass it.")
            # Which year it was and what Amazon's own count showed, as yes
            # or no and counts, which #207's files could not say.
            try:
                counted = {"order_count": site.order_count_facts(page, year)}
            except Exception:
                counted = None
            self.write_failure("open the order list", "the order list did not appear",
                               extra=counted)
            if browser_launcher.ask_or_none(
                    "Press Enter once the page shows your orders (or Ctrl+C to quit)... ") is None:
                print("Once it shows your orders, run this again.")
                raise SystemExit(0)

    def cmd_login(self):
        if self.config.get("cdp_url"):
            # CDP mode: the browser is launched by login.bat (not here). This
            # just verifies we can connect and that you are signed in.
            print("Checking the connection to your signed-in Amazon browser...\n")
            page = self.page()
            listed, challenge = self._look_at_orders(page)
            if challenge:
                print(f"!! {challenge}")
                print("Resolve it yourself in the browser window, then re-run --login.")
            elif site.looks_signed_out(page):
                print("Connected, but Amazon shows the signed-out page.")
                print("Sign in in the open browser window (keep it OPEN), then re-run --login.")
            elif listed:
                print("Success: connected to your signed-in Amazon session.")
                print("Keep that browser window OPEN, then run the diagnostics or pilot.")
            else:
                print("Connected, but your Amazon orders did not load, so this cannot")
                print("say whether you are signed in. Look at the browser window. If")
                print("Amazon asks you to type characters or solve a puzzle, or asks you")
                print("to sign in, answer it there yourself, keep the window OPEN, then")
                print("re-run --login.")
            self.close()
            return
        print("Opening Amazon.com in a dedicated supervised browser profile.")
        print("Sign in manually (username, password, any verification codes).")
        print("This tool never touches your credentials.\n")
        page = self.page()
        if not redirects.open_sign_in(page, site.URLS["home"], site.is_safe_url):
            raise SystemExit("The sign-in page did not open. Check the connection, then run "
                             "--login again.")
        # Under the panel there is no console to press Enter at, and this
        # used to read end-of-file and stop the run before it could check
        # anything, with a message about .bat files (#48). Nothing is
        # checked in that case because there is nothing to check yet, and
        # the browser is deliberately left open.
        if not browser_launcher.pause_for_sign_in():
            return
        listed, challenge = self._look_at_orders(page)
        if challenge:
            print(f"!! {challenge}")
            print("Resolve it yourself in the browser window, then run --login again.")
        elif site.looks_signed_out(page):
            print("It still looks like you are signed out; the orders page bounced to login.")
            print("Sign in in the browser, then run:  python amazon_receipts.py --login")
        elif listed:
            print("Signed-in session detected.")
        else:
            print("Your Amazon orders did not load, so this cannot say whether you")
            print("are signed in. Look at the browser window, answer anything Amazon")
            print("asks there yourself, then run --login again.")
        self.close()

    def _discover_years(self) -> List[int]:
        """Years to scan, newest first. Each year is its own page load, so a
        scoped run only visits the years inside its window. --year is one
        year, --start-date (or default_start_date in the config) sets the
        floor, and --end-date the ceiling. Unscoped, this goes all the way back
        to Amazon's first year, and the year loop stops early once it hits an
        order-less year."""
        first, last = scope.year_window(self.args, self.config)
        this_year = datetime.now().year
        newest = min(last, this_year) if last is not None else this_year
        oldest = first if first is not None else 1995  # Amazon launched 1995
        years = list(range(newest, oldest - 1, -1))
        if (first, last) != (None, None):
            log.info("scoped to %s, %d year(s) to visit",
                     scope.describe((first, last)), len(years))
        return years

    @_held_when_run_alone
    def cmd_discover(self, types: Optional[List[str]] = None, quiet: bool = False,
                     finish: bool = True) -> dict:
        """Discovery pass. Amazon paginates by year + startIndex (10/page).

        A run that downloads after it passes finish=False and stops on a
        list cut short itself, once it has downloaded what was read."""
        # A listing that stops on the way, however it stops, is noted as one
        # that stopped, so Resume reads the list again (paperpull_core.listing).
        listing.started(self)
        page = self.page()
        n_new = 0
        floor = self.args.start_date or self.config.get("default_start_date")

        found_any = False
        # The oldest year Amazon's period menu offers, the account's first,
        # learned from the first year's page whose menu can be read, whatever
        # that year held (#282). Once it is known no older year is opened, and
        # a year with none never ends the walk, which ends once that oldest
        # year is read. While it is not known the walk ends as it always did.
        menu_oldest = None
        # Whether the menu was found to offer fewer years than the history
        # holds, and the orders read of each year.
        menu_short = False
        cards_of = {}
        for year in self._discover_years():
            if menu_oldest is not None and year < menu_oldest:
                # A menu oldest year with orders could be a menu that leaves
                # older years out, so the year below is looked at once, and
                # only an order placed before that oldest year shows it does
                # (#282 review).
                if (year == menu_oldest - 1 and cards_of.get(menu_oldest)
                        and self._orders_before(page, year, menu_oldest)):
                    print(f"\n!! Amazon's period menu offers no year before {menu_oldest}, but")
                    print("   older orders are listed, so the older years are read too.")
                    menu_short = True
                    menu_oldest = None
                else:
                    log.info("Year %s is older than any the period menu offers, "
                             "ending the year scan", year)
                    break
            start_index = 0
            seen_ids_this_year = set()
            year_cards = 0
            for _ in range(YEAR_PAGES):
                self._open_orders(page, year, start_index)
                if start_index == 0 and not menu_short:
                    # How this year's first page was taken, as it was taken,
                    # never from a look of its own made now.
                    taken = dict(site.last_listed)
                    said_none = taken.get("how") == "words"
                    learned = taken.get("oldest") if said_none else site.oldest_year_offered(page)
                    if learned is not None:
                        menu_oldest = (learned if menu_oldest is None
                                       else min(menu_oldest, learned))
                cards = site.collect_cards(page, ONLINE)
                log.info("Year %s startIndex=%s: %d order cards",
                         year, start_index, len(cards))
                if not cards:
                    break
                # Amazon keeps serving the last page when startIndex runs past
                # the end; stop as soon as a page brings nothing new.
                page_ids = {c.order_id for c in cards if c.order_id}
                if page_ids and page_ids <= seen_ids_this_year:
                    log.info("Year %s: page repeated, ending pagination", year)
                    break
                seen_ids_this_year |= page_ids
                year_cards += len(cards)
                # A list drawn without cards that showed fewer orders than
                # its own count says this page holds. What was read is kept,
                # and the run stops once it has downloaded it rather than
                # take the year as read whole (#207).
                short_page = site.fewer_than_counted(page, start_index, len(cards))
                if short_page and year not in self._years_short:
                    self._list_cut_short = True
                    self._years_short.append(year)
                    print(f"\n!! Your {year} order list showed fewer orders than Amazon's")
                    print("   own count, so some were not read. What was read is kept,")
                    print("   and your list is not taken as read whole.")
                    self.write_failure("read the order list",
                                       "the order list showed less than its count")
                # How many of this page's orders are dated before the cutoff.
                before_floor = 0
                for card in cards:
                    purchase = site.card_to_purchase(card, ONLINE)
                    if not purchase:
                        continue
                    if floor and purchase.purchase_date and purchase.purchase_date < floor:
                        before_floor += 1
                        continue  # before the cutoff: never record or download
                    key = purchase.key
                    if self.discovery.get(key) is None:
                        rec = purchase.to_dict()
                        rec["state"] = State.DISCOVERED.value
                        self.discovery.update(key, rec, save=False)
                        n_new += 1
                    else:
                        self.discovery.update(key, {
                            "details_url": purchase.details_url,
                            "receipt_url": purchase.receipt_url,
                            "total": purchase.total or self.discovery.get(key).get("total", ""),
                            "status": purchase.status or self.discovery.get(key).get("status", ""),
                        }, save=False)
                self.discovery.save()
                if not site.has_next_page(page):
                    break
                # The list runs newest first, so once every order on a page
                # is dated before the start date, the pages after it hold
                # only older ones and are not opened (#497). Every order the
                # run asks for has been read, so this is no list cut short.
                # An order with no date read, or one the page counts and did
                # not show, is not known to be before it, and the paging
                # goes on.
                if floor and before_floor == len(cards) and not short_page:
                    log.info("Year %s: every order at startIndex=%s is before the "
                             "start date, ending pagination", year, start_index)
                    break
                start_index += 10
                self._delay(0.5)
            else:
                # Every page up to the limit still showed a next one, and
                # none of them ended the paging at the start date above, so
                # this year's list did not end. The run is marked, the
                # page is kept for whoever repairs this while it is still on
                # screen, and the walk goes on to the older years. The run
                # downloads what was read and then stops rather than finish
                # clean with the rest of this year never looked for, and the
                # list stays noted as one that stopped, so a Resume reads it
                # again first.
                self._list_cut_short = True
                self._years_cut_short.append(year)
                print(f"\n!! Your {year} order list ran past {YEAR_PAGES} pages, more")
                print("   than this app reads of one year, so the rest of that year was")
                print("   not read. What was read is kept, and your list is not taken")
                print("   as read whole.")
                self.write_failure("read the order list",
                                   "the order list ran past the page limit")
            # Amazon order history is contiguous; once we pass the account's
            # first year (an order-less year), all older years are empty too.
            # Only while the menu's oldest year is not known, since a year
            # with none can sit inside a history.
            if year_cards == 0 and found_any and not self.args.year and menu_oldest is None:
                log.info("Year %s has no orders; stopping older-year scan", year)
                break
            cards_of[year] = year_cards
            if year_cards:
                found_any = True
            self._delay(0.5)

        # The whole list is in, and only now may a Resume carry on from it
        # without reading it again (paperpull_core.listing). A list cut
        # short stays noted as one that stopped.
        if not self._list_cut_short:
            listing.read_whole(self)

        all_recs = list(self.discovery.data.values())
        self.stats["online_discovered"] = len(all_recs)

        if not quiet:
            said = ("Discovery read part of your order history." if self._list_cut_short
                    else "Discovery complete.")
            print(f"\n{said} Purchases known: {len(all_recs)}")
            by_year = {}
            for r in all_recs:
                y = (r.get("purchase_date") or "?")[:4]
                by_year[y] = by_year.get(y, 0) + 1
            summary = ", ".join(f"{y}: {c}" for y, c in sorted(by_year.items(), reverse=True))
            print(f"  ({summary or 'none'})")
            dates = sorted(r.get("purchase_date") for r in all_recs if r.get("purchase_date"))
            if dates:
                print(f"  Date range: {dates[0]} .. {dates[-1]}")
        if finish:
            self._stop_if_cut_short()
        return {ONLINE: n_new}

    def _orders_before(self, page, year: int, oldest: int) -> bool:
        """Whether the page for `year`, the year below the oldest the period
        menu offers, lists an order placed before that oldest year. Only
        looked at, never a stop. A page that does not draw, or that falls
        back to another period and shows newer orders, shows no such order,
        and nothing on it is recorded."""
        try:
            site.goto_year_page(page, year)
            challenge = site.detect_security_challenge(page)
            if challenge:
                # Said, never answered here, and the walk ends as it did
                # before this look (#282 review).
                print(f"\n!! {challenge} The year below the period menu's oldest was not looked at.")
                return False
            for card in site.collect_cards(page, ONLINE):
                purchase = site.card_to_purchase(card, ONLINE)
                placed = (purchase.purchase_date or "")[:4] if purchase else ""
                if placed.isdigit() and int(placed) < oldest:
                    return True
        except Exception as e:
            log.info("the year below the period menu's oldest could not be looked at: %s",
                     type(e).__name__)
        return False

    def _stop_if_cut_short(self) -> None:
        """Stop a run whose order list was not read to its end, once it has
        done what it can with what was read (cmd_discover marks it). It
        leaves on a SystemExit raised while a site.ListStopped is handled, so
        the core reports a stop at a page (paperpull_core.run_reporting) and
        the panel offers a support report beside Continue or Check again."""
        if self._list_cut_short:
            try:
                raise site.ListStopped("the order list was not read to its end")
            except site.ListStopped:
                print("\n!! Not all of your order history was read.")
                if self._years_cut_short:
                    years = " and ".join(str(y) for y in self._years_cut_short)
                    print(f"   The order list of {years} ran past {YEAR_PAGES} pages, more")
                    print("   than this app reads of one year.")
                if self._years_short:
                    years = " and ".join(str(y) for y in self._years_short)
                    print(f"   The order list of {years} showed fewer orders than Amazon's")
                    print("   own count.")
                print("   So this run stops rather than finish. What was read is kept.")
                # Only Run All and Resume, Get new included, take every order
                # they read. Pilot takes a few, a dry run saves nothing, alone
                # or with --all or --resume, and Discover downloads nothing.
                if self.stats.get("mode") in ("all", "resume") and not self.args.dry_run:
                    print("   Running it again reads the list again, downloads anything new")
                    print("   and stops at the same place.")
                else:
                    print("   Running it again stops at the same place.")
                print("   Please report it on GitHub with the failure file from the")
                print("   Diagnostics folder, whose name starts with failure-.")
                raise SystemExit(0)

    # -- selection ----------------------------------------------------------

    def _select_purchases(self, ptype: Optional[str] = None,
                          limit: Optional[int] = None,
                          newest_first: bool = True) -> List[Purchase]:
        args = self.args
        records = list(self.discovery.data.values())
        purchases = [Purchase.from_dict(r) for r in records
                     if isinstance(r, dict) and r.get("order_number")]
        if ptype:
            purchases = [p for p in purchases if p.purchase_type == ptype]
        if args.order_number:
            purchases = [p for p in purchases if p.order_number == args.order_number]
        if args.year:
            purchases = [p for p in purchases if p.purchase_date.startswith(str(args.year))]
        # Hard floor: never process orders before the configured start date
        # (You already has 2024-and-earlier Amazon receipts).
        floor = args.start_date or self.config.get("default_start_date")
        if floor:
            purchases = [p for p in purchases
                         if p.purchase_date and p.purchase_date >= floor]
        if args.start_date:
            purchases = [p for p in purchases if p.purchase_date and p.purchase_date >= args.start_date]
        if args.end_date:
            purchases = [p for p in purchases if p.purchase_date and p.purchase_date <= args.end_date]
        purchases.sort(key=lambda p: p.purchase_date or "0000", reverse=newest_first)
        limit = limit if limit is not None else args.max_purchases
        if limit:
            purchases = purchases[:limit]
        return purchases

    def _already_done(self, purchase: Purchase) -> bool:
        """Skip purchases already handled. A receipt that was successfully
        downloaded once is done FOR GOOD - it is not re-downloaded even if you
        later delete the PDF (e.g. after importing it into paperless-ngx). Use
        --redownload to override and fetch everything in scope again."""
        if getattr(self.args, "redownload", False):
            return False
        rec = self.progress.get(purchase.key)
        if not rec:
            return False
        if rec.get("downloaded_ok"):
            return True
        state = rec.get("state")
        # An older version recorded this final when the receipt page did not
        # show the receipt, which says nothing about whether there is one,
        # so it is asked for again (#70).
        if not_shown.asked_again(rec):
            return False
        # terminal / already-completed (incl. records made before the
        # downloaded_ok marker existed): done, do not re-download.
        if state in (State.COMPLETED.value, State.PDF_VERIFIED.value,
                     State.NO_RECEIPT_AVAILABLE.value, State.CANCELED.value):
            return True
        # a review copy counts only if its PDF is still present and valid;
        # a quarantined / failed one should be retried.
        if state == State.NEEDS_MANUAL_REVIEW.value:
            pdf_path = rec.get("pdf_path", "")
            return receipt_pdf.copy_still_valid(pdf_path, self.config["min_pdf_bytes"])
        return False

    # -- processing core ----------------------------------------------------

    def process_purchases(self, purchases: List[Purchase], dry_run: bool = False):
        page = self.page()
        every = int(self._setting("break_every_orders", BREAK_EVERY))
        opened = 0
        if any(not self._already_done(p) for p in purchases):
            self._say_the_pace()
        for i, purchase in enumerate(purchases, 1):
            print(f"\n[{i}/{len(purchases)}] {purchase.purchase_type} "
                  f"{purchase.purchase_date or '(date unknown)'} "
                  f"#{purchase.order_number}")
            if self._already_done(purchase):
                print(not_shown.skipped(self.progress.get(purchase.key),
                                        "  Already completed and PDF verified - skipping."))
                self.stats["skipped_completed"] += 1
                continue
            # Counted before its page opens, or the run stops here (#229).
            self._count_an_order(purchases[i - 1:])
            opened += 1
            # Which document the run is on, so a failure file says how far
            # it got and whether it ever reached a second one.
            try:
                self.journal.op("next_item" if i > 1 else "open_item",
                                "take a document", ordinal=i)
            except Exception:
                pass
            try:
                self.process_one(page, purchase, dry_run=dry_run)
            except KeyboardInterrupt:
                print("\nInterrupted. Progress is saved; run --resume to continue.")
                raise
            except Exception as e:
                log.error("Purchase download failed: %s", type(e).__name__)
                self._record_state(purchase, State.FAILED, notes=f"Unhandled error: {e}")
                self.stats["failed"] += 1
            self._delay()
            # A break every so many orders this run opened, none after the
            # last and none just before the day's limit stops the run.
            if every and opened % every == 0 \
                    and any(not self._already_done(p) for p in purchases[i:]) \
                    and self._held_until(self._day_now()[1]) is None:
                self._take_a_break(opened)

    def process_one(self, page, purchase: Purchase, dry_run: bool = False):
        self._note_done_before(purchase)
        # ---- open details (retry once, per spec 22) ----
        for attempt in (1, 2):
            try:
                site.goto_details(page, purchase)
                # Signing in again at a console leaves the page on the order
                # list, and the list was read as this purchase. So the
                # purchase is opened again for as long as the check had to
                # ask.
                while self.check_session(page):
                    site.goto_details(page, purchase)
                break
            except Exception as e:
                log.warning("Details page failed (attempt %d): %s", attempt, type(e).__name__)
                if attempt == 2:
                    self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                       notes="Details page failed to load twice")
                    self.stats["manual_review"] += 1
                    self.write_failure("open the document",
                                       "it would not open twice")
                    return
                time.sleep(5)
                site.goto_orders(page)

        # ---- extract ----
        purchase = site.extract_details(page, purchase)
        self._record_state(purchase, State.DETAILS_EXTRACTED)
        if purchase.purchase_date:
            self.stats["dates_processed"].append(purchase.purchase_date)

        # ---- classify (local, deterministic) ----
        cls = classification.classify_items(purchase.items, self.rules)
        purchase.summary = cls.summary
        purchase.confidence = cls.confidence
        review_needed = cls.confidence == classification.LOW
        notes_extra = f"Items: {'; '.join(i.name for i in purchase.items[:12])}" \
            if review_needed and purchase.items else ""
        print(f"  {len(purchase.items)} item(s); summary: {cls.summary} "
              f"[{cls.confidence}] ({cls.notes})")

        # ---- canceled orders: record, no receipt expected ----
        # Decided here, before the summary is asked whether it rendered,
        # since a canceled order's summary prints no total and would be
        # tried again on every run (#114).
        if self._canceled(page, purchase):
            if not re.search(r"cancell?ed", purchase.status or "", re.I):
                purchase.status = "Canceled"
            self._record_state(purchase, State.CANCELED,
                               notes="Order canceled; no receipt downloaded")
            self._write_csv_rows(purchase, receipt_status="Canceled",
                                 processing_status=State.CANCELED.value,
                                 notes_extra=notes_extra)
            self.stats["canceled"] += 1
            print("  Canceled order - recorded, no receipt.")
            return

        if dry_run:
            filename = build_pdf_filename(purchase.purchase_date, purchase.summary, record=purchase)
            print(f"  DRY RUN - would save: {filename}")
            return

        # ---- locate + save receipt ----
        saved = self._save_receipt(page, purchase)
        if not saved:
            return  # state already recorded inside

        # ---- CSVs + progress ----
        receipt_status = "Downloaded"
        self._write_csv_rows(purchase, receipt_status=receipt_status,
                             processing_status="Review Needed" if review_needed else "Completed",
                             notes_extra=notes_extra)
        final_state = State.NEEDS_MANUAL_REVIEW if review_needed else State.COMPLETED
        self._record_state(purchase, final_state,
                           notes=("Low classification confidence" if review_needed else ""))
        if review_needed:
            self.stats["manual_review"] += 1
            # Saved under a name it was unsure of, which Review Names
            # puts right, not set aside in Manual Review.
            self.stats["name_review"] = self.stats.get("name_review", 0) + 1
        self.journal.checkpoint('a document is saved')
        self.stats["receipts_downloaded"] += 1
        print(f"  Saved: {purchase.pdf_filename}")

    def _canceled(self, page, purchase: Purchase) -> bool:
        """Whether this order's own summary says it was canceled.

        Read only off a page at this order's address that names no other
        order, since another order's summary or the order list would hand
        this order that one's status, and a Canceled is final. A summary
        that prints no order number at all may still say it, as a canceled
        one can. What the page has to say is site.reads_canceled's.

        An order whose invoice menu offers a PDF has a document to save
        whatever its summary says, an invoice issued before the order was
        canceled, and _save_receipt saves it as it always did. A menu that
        could not be read offers nothing here, as it offers nothing there."""
        why = site.not_this_purchase(page, purchase.order_number)
        if why and why != NAMES_NONE:
            return False
        if not site.order_canceled(page, purchase.status):
            return False
        return not site.find_invoice_pdf_links(page, purchase.order_number)

    # -- receipt saving -----------------------------------------------------

    def _save_receipt(self, page, purchase: Purchase) -> bool:
        """Save Amazon's printable order summary as a verified PDF.

        Amazon exposes a dedicated printable invoice at
        /gp/css/summary/print.html?orderID=<id>. process_one already navigated
        there to extract the details, so the receipt is on screen; CDP
        printToPDF renders it directly. No buttons are clicked and the native
        print dialog is never involved.
        """
        if site.looks_signed_out(page):
            print("  Amazon is asking you to verify your sign-in.")
            print("  Complete it in the browser window (password/OTP).")
            self.check_session(page)
            site.goto_details(page, purchase)
            if site.looks_signed_out(page):
                self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                                   notes="Could not pass re-authentication")
                self.stats["manual_review"] += 1
                return False

        # Prefer the invoice PDF(s) behind the order's Invoice / Rechnung menu:
        # on stores such as amazon.de that is the legal invoice, where the
        # printable summary is not. Orders without one fall through to the
        # summary below.
        invoices = site.find_invoice_pdf_links(page, purchase.order_number)
        if invoices:
            return self._save_invoices(page, purchase, invoices)

        # Make sure we are on the printable summary (not a details page).
        if "summary/print.html" not in (page.url or ""):
            page.goto(site.print_invoice_url(purchase.order_number),
                      wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
        site.scroll_full_page(page)

        # The page has to be this order's summary before anything is taken
        # from it. The order list shows each order's id and total, which the
        # check on the saved file would find, and a page that is not this
        # order's says nothing about whether it has a summary, so it is not
        # recorded as having none, which is final. One that names no order
        # at all is left to that question. The id is the one the order was
        # listed under, since extract_details only fills in a missing one.
        why = site.not_this_purchase(page, purchase.order_number)
        if why and why != NAMES_NONE:
            return self._refuse_page(purchase, why)

        # A summary that did not render says nothing about whether the order
        # has one, so the next run asks for it again (#70).
        if not site.receipt_is_present(page):
            return not_shown.tried_again(
                self, purchase, "The printable order summary did not render")
        if why:
            return self._refuse_page(purchase, why)

        purchase.document_type = "Receipt"
        folder = self.paths.online
        filename = build_pdf_filename(purchase.purchase_date, purchase.summary,
                                      purchase.document_type, record=purchase)
        out_path = unique_path(folder, filename, self.config["max_path_length"],
                               distinguisher=purchase.order_number)
        if out_path.name != filename:
            self.stats["duplicate_filenames"] += 1

        self._record_state(purchase, State.RECEIPT_LOCATED)
        purchase.receipt_url = page.url
        try:
            self._capture_document(page, purchase, out_path)
            ok = self._finish_pdf(page, purchase, out_path, source_page=page)
            return ok
        except Exception as e:
            log.error("PDF generation failed: %s", type(e).__name__)
            self._record_state(purchase, State.FAILED,
                               notes=f"PDF generation failed: {e}")
            self.stats["failed"] += 1
            return False

    def _save_invoices(self, page, purchase: Purchase, invoices: list) -> bool:
        """Download the order's invoice PDF(s) as Amazon issued them, each
        checked on its own. An order split across sellers has more than one,
        and each is saved beside the first as "(2 of 3)" and so on.

        The order is done only once every invoice its menu lists is on file.
        The first was marked done for good the moment it was saved, and one
        after it that did not come was passed over, so the order was never
        asked for again and its other invoices were never saved. A run
        stopped between two invoices left it the same. Now each invoice is
        written into the record as it is saved, and an order with one still
        to come is tried again on the next run, which fetches only what is
        missing. A saved invoice counts as saved after its file is deleted,
        the promise every download here makes (_invoices_on_file).

        Amazon makes its invoice links afresh for each request, so a link
        says nothing on the next run. An invoice is known by its place in
        the menu and by the SHA-256 of its bytes, which the record keeps, so
        none is kept twice whatever its place. When one comes at a place
        other than the one it was saved at, the menu has moved, and every
        place is asked so the one still missing is found (_take_invoices).
        True when the order is done, and process_one then writes it down
        and counts it, as it does a receipt."""
        purchase.document_type = "Invoice"
        self._record_state(purchase, State.RECEIPT_LOCATED)
        purchase.receipt_url = site.invoice_popover_url(purchase.order_number)
        n = len(invoices)
        walk = {"n": n, "saved": self._invoices_on_file(purchase), "lacking": [],
                "moved": False, "refused": False, "reason": "",
                "tokens": receipt_pdf.expected_tokens_for(purchase)}
        every = list(range(1, n + 1))
        held = {e["part"] for e in walk["saved"]}
        recorded = max((_place(part)[1] for part in held), default=0)
        # A menu that lists as many as were recorded is asked only for the
        # places not on file. One that lists another number is asked for
        # every place, and only what matches nothing on file is kept.
        places = ([k for k in every if "%d of %d" % (k, n) not in held]
                  if walk["saved"] and recorded == n else every)
        self._take_invoices(page, purchase, invoices, places, walk)
        if walk["moved"] and not walk["refused"] and len(places) < n:
            self._take_invoices(page, purchase, invoices,
                                [k for k in every if k not in places], walk)
        return self._file_invoices(purchase, walk)

    def _done_before(self, purchase: Purchase) -> bool:
        """Whether the order was done before this run, as process_one found
        it. Any write of the attempt after that can take the record and say
        it is not, a Download again whose purchase names the saved file
        (saved_copy._names_its_copy), so it is read once, as the attempt
        begins (_note_done_before)."""
        found = getattr(self, "_done_as_found", {})
        if purchase.key in found:
            return found[purchase.key]
        return (self.progress.get(purchase.key) or {}).get("downloaded_ok") is True

    def _note_done_before(self, purchase: Purchase) -> None:
        if not hasattr(self, "_done_as_found"):
            self._done_as_found = {}
        self._done_as_found[purchase.key] = (
            (self.progress.get(purchase.key) or {}).get("downloaded_ok") is True)

    def _invoices_on_file(self, purchase: Purchase) -> list:
        """The order's invoices saved on an earlier run, as its record lists
        them, so none is saved twice.

        One kept counts after its file is deleted, unless --redownload asks
        for missing files again. One put aside in Manual Review counts only
        while its copy is there and passes the check _already_done gives a
        copy put aside, as Target's do, since that copy is all there is of
        it. An entry a hand edit or a damaged file left without a file or a
        place names no invoice, and that invoice is fetched again."""
        rec = self.progress.get(purchase.key) or {}
        listed = rec.get("invoices")
        again = getattr(self.args, "redownload", False)
        out = []
        for entry in listed if isinstance(listed, list) else ():
            if not (isinstance(entry, dict) and isinstance(entry.get("file"), str)
                    and entry["file"].strip() and _place(entry.get("part"))):
                continue
            path = Path(entry["file"])
            if entry.get("kept", True):
                on_file = not again or _there(path)
            else:
                on_file = _there(path) and receipt_pdf.validate_pdf(
                    path, self.config["min_pdf_bytes"]).ok
            if on_file:
                out.append(dict(entry, kept=bool(entry.get("kept", True))))
        return out

    def _take_invoices(self, page, purchase: Purchase, invoices: list, places: list,
                       walk: dict) -> None:
        """Fetch the invoice at each of `places` in the menu to a staging
        file, and put each one in place whose bytes match nothing on file.

        What did not come goes in walk["lacking"], and the order is tried
        again for it. A refusal before anything of the order has come stops
        the walk, as the first invoice's refusal always did, since Amazon is
        then refusing them all. An invoice whose bytes match one on file is
        on file already, and walk["moved"] says when it came at a place other
        than the one it was saved at."""
        n = walk["n"]
        for k in places:
            _label, url = invoices[k - 1]
            staged = self.paths.online / (".%s-%d.pdf.delivering" % (purchase.order_number, k))
            try:
                if not site.download_invoice_pdf(page, url, staged):
                    if not walk["saved"]:
                        walk["refused"] = True
                        break
                    log.warning("Invoice %d of %d did not come for %s", k, n, purchase.key)
                    walk["lacking"].append("invoice %d of %d" % (k, n))
                    continue
                digest = _sha256(staged)
                same = next((e for e in walk["saved"]
                             if digest and e.get("sha256") == digest), None)
                if same is not None:
                    walk["moved"] = walk["moved"] or same["part"] != "%d of %d" % (k, n)
                    continue
                result = receipt_pdf.validate_pdf(staged, self.config["min_pdf_bytes"],
                                                  walk["tokens"])
                if not self._place_invoice(staged, purchase, self._free_place(walk, k),
                                           digest, result, walk):
                    walk["lacking"].append("invoice %d of %d, which could not be put in place"
                                           % (k, n))
            except Exception as e:
                log.warning("Invoice %d of %d of %s could not be saved: %s", k, n,
                            purchase.key, failure.error_kind(e))
                walk["lacking"].append("invoice %d of %d (%s)" % (k, n, type(e).__name__))
            finally:
                _discard(staged)

    @staticmethod
    def _free_place(walk: dict, k: int) -> tuple:
        """The place an invoice that came at place k is saved under. Its own,
        unless an invoice on file holds that place, as when the menu moved,
        and then the first place no invoice holds."""
        n = walk["n"]
        held = {e["part"] for e in walk["saved"]}
        if "%d of %d" % (k, n) not in held:
            return k, n
        free = next((i for i in range(1, n + 1) if "%d of %d" % (i, n) not in held), k)
        return free, n

    def _place_invoice(self, staged: Path, purchase: Purchase, part: tuple, digest: str,
                       result, walk: dict) -> bool:
        """Move a checked invoice into place and write it down at once, so a
        run stopped before the next invoice does not save this one again.
        One that passed its check goes beside the order's others, one that
        did not goes to Manual Review, counted, never thrown away. False,
        with nothing moved, when it could not be put in place, and the next
        run fetches it again."""
        kept = result.ok
        folder = self.paths.online if kept else self.paths.manual_review
        name = build_pdf_filename(purchase.purchase_date, purchase.summary,
                                  purchase.document_type, part=part, record=purchase)
        out = unique_path(folder, name, self.config["max_path_length"],
                          distinguisher=purchase.order_number)
        if out.name != name:
            self.stats["duplicate_filenames"] += 1
        try:
            # On PaperPull Server a link or a second name put at the staging
            # name is never carried into place (a release review of
            # 2026-11-15), and the invoice is fetched again next run.
            if kept:
                shared_folder.move(staged, out)
            else:
                out = receipt_pdf.move_to_review(
                    staged, out, self.config["max_path_length"], filename=name,
                    distinguisher=purchase.order_number)
        except OSError as e:
            log.warning("Invoice %d of %d of %s could not be put in place: %s",
                        part[0], part[1], purchase.key, failure.error_kind(e))
            if not kept:
                print("  !! Invoice %d of %d did not pass its check (%s), and Manual Review "
                      "would not take it. It is fetched again next run." % (part + (result.reason,)))
            return False
        if kept:
            self.stats["new_files"].append(str(out))
        else:
            self.stats["validation_failures"] += 1
            self.stats["manual_review"] += 1
            walk["reason"] = walk["reason"] or result.reason
            if walk["n"] > 1:
                print("  !! Invoice %d of %d did not pass its check (%s). Put aside in Manual "
                      "Review." % (part + (result.reason,)))
        walk["saved"].append({"file": str(out), "part": "%d of %d" % part, "kept": kept,
                              "sha256": digest, "size": result.size_bytes,
                              "pages": result.page_count})
        walk["saved"].sort(key=_place_order)
        self._record_state(purchase, State.PDF_SAVED, extra={"invoices": walk["saved"]})
        return True

    def _file_invoices(self, purchase: Purchase, walk: dict) -> bool:
        """What the walk came to. True when every invoice the menu lists is
        on file, with at least one that passed its check, and the order is
        then recorded as saved, its other invoices named in its notes as
        they always were, since Rename and Review Names read them there."""
        if walk["refused"]:
            self._record_state(purchase, State.FAILED, notes="Invoice PDF download failed")
            self.stats["failed"] += 1
            print("  Invoice PDF download failed.")
            return False
        if walk["lacking"]:
            what = ", ".join(walk["lacking"])
            # Written False, since a write merges into the record and a
            # True an earlier write left would stay.
            self._record_state(purchase, State.FAILED,
                               notes="Not every invoice is saved yet (%s), tried again next run"
                               % what,
                               extra={"invoices": walk["saved"], "downloaded_ok": False})
            self.stats["failed"] += 1
            print("  !! Not every invoice of this order could be saved (%s). "
                  "It is tried again next run." % what)
            return False
        kept = [e for e in walk["saved"] if e["kept"]]
        aside = [e for e in walk["saved"] if not e["kept"]]
        if not kept:
            # Every one put aside, as a lone invoice that failed its check
            # always was, rows and all.
            reason = walk["reason"] or "no invoice of the order passed its check"
            purchase.pdf_path = aside[0]["file"]
            purchase.pdf_filename = Path(aside[0]["file"]).name
            self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                               notes=f"PDF validation failed: {reason}",
                               extra={"invoices": walk["saved"]})
            self._write_csv_rows(purchase, receipt_status="Validation Failed",
                                 processing_status=State.NEEDS_MANUAL_REVIEW.value,
                                 notes_extra=f"Validation: {reason}")
            print(f"  !! Validation failed ({reason}); moved to Manual Review.")
            return False
        doc = kept[0]
        purchase.pdf_path = doc["file"]
        purchase.pdf_filename = Path(doc["file"]).name
        purchase.receipt_count = len(kept)
        notes = []
        if kept[1:]:
            notes.append("Also saved: " + ", ".join(Path(e["file"]).name for e in kept[1:]))
        if aside:
            notes.append("Put aside in Manual Review: "
                         + ", ".join(Path(e["file"]).name for e in aside))
        # Done for good, so it is not downloaded again even after its files
        # are deleted.
        self._record_state(purchase, State.PDF_VERIFIED, notes="; ".join(notes), extra={
            "pdf_size": doc.get("size", ""), "pdf_pages": doc.get("pages", ""),
            "downloaded_ok": True, "receipt_count": purchase.receipt_count,
            "invoices": walk["saved"]})
        # Every invoice kept is new to the run that completes the order,
        # those an earlier run saved included. Each is filed now, and
        # new-this-run.txt is what the panel's Move after a run takes, so an
        # order finished over two runs moved its last invoice alone and left
        # the rest behind (a review of 2026-11-15). A Download again of an
        # order done before lists only what it fetched, as before.
        listed = set(self.stats["new_files"])
        if not self._done_before(purchase):
            for e in kept:
                if e["file"] not in listed:
                    listed.add(e["file"])
                    self.stats["new_files"].append(e["file"])
        return True

    def _refuse_page(self, purchase: Purchase, why: str) -> bool:
        """Leave a page that is not this order's unprinted, as Best Buy
        does. A receipt filed under another order's name is worse than
        none, because nobody looks for it. Nothing is saved and the order
        is asked for again on the next run. `why` is fixed words from
        paperpull_core.page_check, never the page's."""
        said = why[:1].upper() + why[1:]
        self._record_state(purchase, State.NEEDS_MANUAL_REVIEW, notes=said)
        self.stats["wrong_document"] = self.stats.get("wrong_document", 0) + 1
        self.stats["manual_review"] += 1
        self.write_failure("check the receipt", why)
        print(f"  {said}, so nothing was saved.")
        return False

    def _capture_document(self, target_page, purchase: Purchase,
                          out_path: Path, content_kind: str = "") -> None:
        """Render the receipt/invoice Amazon presents, to PDF.

        Amazon renders the receipt with PRINT-ONLY CSS on the live details
        page: on screen it is hidden, but print media reveals a clean receipt
        (Amazon logo, items, barcode) and hides the site chrome. CDP
        Page.printToPDF emulates print media, so rendering the LIVE page
        reproduces exactly what Amazon's own print output would be. This is
        the primary path. (Re-rendering a saved HTML snapshot loses the print
        stylesheet, so it is only a last resort.)
        """
        # Primary: print the live page (print media -> receipt only).
        try:
            log.info("Capture path: live page printToPDF (print media)")
            receipt_pdf.print_page_to_pdf(target_page, out_path)
            return
        except Exception as e:
            log.warning("Live printToPDF failed (%s); trying fallbacks", type(e).__name__)
        # Fallback: a print iframe still in the DOM.
        frame = site.find_printing_frame(target_page, wait_ms=2000)
        if frame is not None:
            try:
                log.info("Capture path: live print iframe")
                receipt_pdf.print_frame_to_pdf(target_page, frame, out_path)
                return
            except Exception as e:
                log.warning("Print-iframe capture failed (%s); falling back", type(e).__name__)
        # Last resort: the HTML snapshot captured at print() time.
        snapshot = receipt_pdf.get_print_snapshot(target_page)
        if snapshot:
            log.info("Capture path: print-call HTML snapshot (%d chars)", len(snapshot))
            receipt_pdf.print_html_to_pdf(target_page, snapshot, out_path)
            return
        log.info("Capture path: plain page print")
        receipt_pdf.print_page_to_pdf(target_page, out_path)

    def _finish_pdf(self, page, purchase: Purchase, out_path: Path,
                    popup=None, source_page=None, reprint: bool = True) -> bool:
        purchase.pdf_path = str(out_path)
        purchase.pdf_filename = out_path.name
        self._record_state(purchase, State.PDF_SAVED)

        tokens = receipt_pdf.expected_tokens_for(purchase)
        result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"], tokens)
        # A downloaded invoice is not re-printed: printing the page on screen
        # would replace Amazon's PDF with a different document.
        if not result.ok:
            self.stats["validation_failures"] += 1
        if not result.ok and reprint:
            log.warning("Validation failed (%s); retrying once", result.reason)
            try:
                retry_page = source_page or page
                receipt_pdf.print_page_to_pdf(retry_page, out_path)
                result = receipt_pdf.validate_pdf(out_path, self.config["min_pdf_bytes"], tokens)
            except Exception as e:
                log.warning("Retry failed: %s", type(e).__name__)
        if not result.ok:
            # Quarantine the questionable file; never mark Completed.
            quarantine = unique_path(self.paths.manual_review, out_path.name,
                                     self.config["max_path_length"])
            try:
                quarantine = receipt_pdf.move_to_review(
                    out_path, quarantine, self.config["max_path_length"])
            except OSError:
                quarantine = out_path
            purchase.pdf_path = str(quarantine)
            purchase.pdf_filename = quarantine.name
            self._record_state(purchase, State.NEEDS_MANUAL_REVIEW,
                               notes=f"PDF validation failed: {result.reason}")
            self._write_csv_rows(purchase, receipt_status="Validation Failed",
                                 processing_status=State.NEEDS_MANUAL_REVIEW.value,
                                 notes_extra=f"Validation: {result.reason}")
            self.stats["manual_review"] += 1
            print(f"  !! Validation failed ({result.reason}); moved to Manual Review.")
            return False

        purchase.receipt_count = 1
        # Sticky marker: a valid PDF was produced, so this purchase is done for
        # good and will not be re-downloaded even if the file is later deleted.
        self._record_state(purchase, State.PDF_VERIFIED, extra={
            "pdf_size": result.size_bytes, "pdf_pages": result.page_count,
            "downloaded_ok": True})
        self.stats["new_files"].append(str(out_path))
        return True


    # -- records ------------------------------------------------------------

    def _record_state(self, purchase: Purchase, state: State,
                      notes: str = "", extra: Optional[dict] = None):
        purchase.state = state.value
        if notes:
            purchase.notes = (purchase.notes + "; " if purchase.notes else "") + notes
        rec = purchase.to_dict()
        if extra:
            rec.update(extra)
        not_shown.let_go_on_save(self, purchase, state, rec)
        # A receipt saved before keeps its record while a Download again
        # saves no copy of its own (paperpull_core.saved_copy). The list of
        # the invoices the attempt put on disk is written all the same, so
        # none of them is saved twice.
        if saved_copy.holds(self, purchase.key, rec, also=("invoices",)):
            return
        self.progress.update(purchase.key, rec)  # atomic save on every update
        self.discovery.update(purchase.key, {"state": state.value})

    def _write_csv_rows(self, purchase: Purchase, receipt_status: str,
                        processing_status: str, notes_extra: str = ""):
        notes = "; ".join(x for x in (purchase.notes, notes_extra) if x)
        items = purchase.items or [Item(name="")]
        self.order_csv.append_rows([{
            "Account Holder": self.config.get("owner", ""),
            "Purchase Date": purchase.purchase_date,
            "Purchase Type": purchase.purchase_type,
            "Order or Receipt Number": purchase.order_number,
            "Order Status": purchase.status,
            "Item Name": it.name,
            "Quantity": it.quantity,
            "Unit Price": it.unit_price,
            "Line Item Total": it.line_total,
            "Order Total": purchase.total,
            "Fulfillment Method": it.fulfillment or purchase.fulfillment,
            "Return Status": it.return_status,
            "Purchase Summary": purchase.summary,
            "PDF Filename": purchase.pdf_filename,
            "Purchase Details URL": purchase.details_url,
            "Receipt URL": purchase.receipt_url,
            "Processing Status": processing_status,
            "Notes": notes,
        } for it in items])

        if purchase.pdf_filename or receipt_status != "Downloaded":
            prog = self.progress.get(purchase.key) or {}
            self.index_csv.append_rows([{
                "Account Holder": self.config.get("owner", ""),
                "Purchase Date": purchase.purchase_date,
                "Purchase Type": purchase.purchase_type,
                "Order or Receipt Number": purchase.order_number,
                "Order Total": purchase.total,
                "Purchase Summary": purchase.summary,
                "PDF Filename": purchase.pdf_filename,
                "PDF Full Path": purchase.pdf_path,
                "Document Type": purchase.document_type,
                "Receipt Status": receipt_status,
                "Receipt Count": purchase.receipt_count,
                "Classification Confidence": purchase.confidence,
                "Receipt URL": purchase.receipt_url,
                "PDF File Size": prog.get("pdf_size", ""),
                "PDF Page Count": prog.get("pdf_pages", ""),
                "Downloaded At": now_iso() if purchase.pdf_filename else "",
                "Verified At": now_iso() if prog.get("pdf_pages") else "",
                "Processing Status": processing_status,
                "Notes": notes,
            }])

    # -- modes --------------------------------------------------------------

    def cmd_pilot(self):
        self.stats["mode"] = "pilot"
        self._hold_while_the_day_is_spent()
        print("PILOT MODE - limited supervised test run.")
        self.cmd_discover(types=[ONLINE], quiet=False, finish=False)
        selected: List[Purchase] = self._select_purchases(
            ONLINE, limit=self.config["pilot_online"])
        if not selected:
            print("\nNo purchases discovered to pilot. Run --diagnose to inspect pages.")
            self._stop_if_cut_short()
            return
        print(f"\nProcessing {len(selected)} pilot purchase(s)...")
        try:
            self.process_purchases(selected, dry_run=self.args.dry_run)
        except not_shown.STOPS:
            # Five receipt pages in a row showed nothing, and the run stops.
            # The table of what the pilot did comes first all the same.
            not_shown.report_anyway(self._pilot_report, selected)
            raise
        self._pilot_report(selected)
        self._stop_if_cut_short()

    def _pilot_report(self, selected: List[Purchase]):
        print("\n" + "=" * 70)
        print("PILOT RESULTS - please inspect these files before approving a full run")
        print("=" * 70)
        problems = []
        for p in selected:
            rec = self.progress.get(p.key) or {}
            state = rec.get("state", "?")
            fn = rec.get("pdf_filename", "")
            print(f"\n  {p.purchase_type}  {rec.get('purchase_date', p.purchase_date)}  "
                  f"#{rec.get('order_number', p.order_number)}")
            print(f"    State:      {state}")
            print(f"    Summary:    {rec.get('summary','')} "
                  f"[confidence: {rec.get('confidence','')}]")
            print(f"    PDF:        {fn or '(none)'}")
            if fn:
                path = Path(shared_folder.path_text(rec.get("pdf_path")))
                exists = shared_folder.file_there(path)
                print(f"    PDF exists: {exists}  "
                      f"({rec.get('pdf_size','?')} bytes, {rec.get('pdf_pages','?')} pages)")
                if not exists:
                    problems.append(f"{p.key}: PDF missing")
            # A Download again that saved nothing kept the saved copy's
            # record as it was, so it is said here (paperpull_core.saved_copy).
            if saved_copy.tried(self, p.key):
                problems.append(f"{p.key}: {saved_copy.tried(self, p.key)}")
            if state in (State.NEEDS_MANUAL_REVIEW.value, State.FAILED.value,
                         State.NO_RECEIPT_AVAILABLE.value):
                problems.append(f"{p.key}: {state} - {rec.get('notes','')}")
        print("\n" + "-" * 70)
        if problems:
            print("Needs attention:")
            for pr in problems:
                print(f"  ! {pr}")
        else:
            print("No problems detected in the pilot.")
        print("\nPilot finished. Inspect the PDFs and CSVs in:")
        print(f"  {self.paths.root}")
        print("Nothing further will run until you explicitly start a full command,")
        print("e.g.:  python amazon_receipts.py --all")

    def cmd_run(self, types: List[str], mode_name: str):
        self.stats["mode"] = mode_name
        self._hold_while_the_day_is_spent()
        if mode_name == "all" and not self.args.yes:
            # The check above reports a held run. A declined prompt has
            # no run to report.
            self.stats["mode"] = ""
            print("This will download your FULL available Amazon purchase history")
            print(f"({', '.join(types)}). Type YES to continue:")
            if ask("> ").strip().upper() != "YES":
                print("Aborted. (Run the pilot first if you haven't: --pilot)")
                return
            self.stats["mode"] = mode_name
        self.cmd_discover(types=types, quiet=False, finish=False)
        selected: List[Purchase] = []
        for t in types:
            selected += self._select_purchases(t)
        print(f"\nProcessing {len(selected)} purchase(s)...")
        self.process_purchases(selected, dry_run=self.args.dry_run)
        self._stop_if_cut_short()

    def cmd_resume(self):
        self.stats["mode"] = "resume"
        self._hold_while_the_day_is_spent()
        # Resume works from the purchases a Discover found. After one that
        # stopped before the list was read whole, that is some of them or none,
        # and Resume finished clean with the rest never looked for. So the list
        # is read before anything else, and a listing that stops again stops
        # the run (paperpull_core.listing).
        if listing.read_again_first(self):
            self.cmd_discover(quiet=True, finish=False)
        # Only the purchases inside the run's scope, chosen as Pilot and Run
        # All choose them, so a Resume with a year chosen takes that year
        # alone. The limit waits until the done ones are left out.
        pend = self._select_purchases(None, limit=0)
        pend = [p for p in pend if not self._already_done(p)]
        pend.sort(key=lambda p: p.purchase_date or "0000", reverse=True)
        if self.args.max_purchases:
            pend = pend[:self.args.max_purchases]
        if not pend:
            # A scoped Resume knows only that its own part is done.
            print("Nothing to resume - everything in scope is complete."
                  if listing.scoped(self) else
                  "Nothing to resume - all discovered purchases are complete.")
            self._stop_if_cut_short()
            return
        print(f"Resuming: {len(pend)} incomplete purchase(s).")
        self.process_purchases(pend, dry_run=self.args.dry_run)
        self._stop_if_cut_short()


    def cmd_rename(self):
        """Rename what is already downloaded, without downloading it again.

        A naming scheme improves and the files on disk keep the old one.
        Nothing about them needs fetching, only their names are wrong, so
        nothing is asked of the provider here (#43, #49). A preview
        unless --apply is given."""
        self.stats["mode"] = "rename"
        renaming.run_for(self, apply_changes=bool(getattr(self.args, "apply", False)))

    def cmd_verify(self):
        self.stats["mode"] = "verify"
        rows = self.index_csv.read_all()
        if not rows:
            print("Receipt index is empty - nothing to verify.")
            return
        bad = 0
        seen_keys = {}
        for row in rows:
            path = row.get("PDF Full Path", "")
            key = f"{row.get('Purchase Type')}:{row.get('Order or Receipt Number')}"
            seen_keys[key] = seen_keys.get(key, 0) + 1
            if not path:
                continue
            result = receipt_pdf.validate_pdf(Path(path), self.config["min_pdf_bytes"])
            mark = "OK " if result.ok else "BAD"
            if not result.ok:
                bad += 1
                print(f"  {mark} {row.get('PDF Filename','')}: {result.reason}")
            row["Verified At"] = now_iso() if result.ok else row.get("Verified At", "")
        dups = {k: c for k, c in seen_keys.items() if c > 1}
        self.index_csv.rewrite(rows)
        print(f"\nVerified {len(rows)} index rows; {bad} problem(s).")
        if dups:
            print("Note: multiple index rows for these purchases (may be legitimate "
                  "multi-document orders):")
            for k, c in dups.items():
                print(f"  {k}: {c} rows")

    def cmd_reparse_items(self):
        """Re-read the item lines from receipts already on disk, offline.

        The parser learned the Whole Foods layout after many receipts had been
        saved with item names but no prices. This walks the receipt index,
        pulls the text out of each PDF, and where the saved record has items
        without prices and the fresh parse has them, updates the record and
        the order history. A parse is only trusted when its line totals add up
        to the item subtotal printed on the receipt, so a layout the parser
        does not really understand cannot overwrite what is there. No browser,
        no network, nothing downloaded."""
        self.stats["mode"] = "reparse-items"
        rows = self.index_csv.read_all()
        if not rows:
            print("Receipt index is empty - nothing to reparse.")
            return
        history = self.order_csv.read_all()
        updated = skipped = unchanged = missing = 0
        for row in rows:
            key = f"{row.get('Purchase Type')}:{row.get('Order or Receipt Number')}"
            if self.args.order_number and row.get("Order or Receipt Number") != self.args.order_number:
                continue
            path = Path(row.get("PDF Full Path") or "")
            if not shared_folder.file_there(path):
                missing += 1
                continue
            rec = self.progress.data.get(key)
            if not rec:
                continue
            purchase = Purchase.from_dict(rec)
            if purchase.items and all(i.unit_price for i in purchase.items):
                unchanged += 1
                continue
            text = receipt_pdf.pdf_text(path)
            items = site._parse_items_from_summary_text(text)
            priced = [i for i in items if i.unit_price]
            if not priced:
                skipped += 1
                continue
            subtotal = site.parse_subtotal(text)
            total = round(sum(site.money_value(i.line_total) for i in priced), 2)
            note = ""
            if subtotal is not None and abs(total - subtotal) > 0.01:
                # Amazon's printable summary sometimes leaves a line or two
                # out (a bag fee, or a page that stopped short). A parse that
                # accounts for nearly all of the subtotal is kept and says so
                # in Notes. One that overshoots, or falls well short, is not
                # a parse of this receipt and is refused.
                short = subtotal - total
                if short < 0 or short > 0.05 * subtotal:
                    print(f"  SKIP {row.get('PDF Filename','')}: items add to ${total:,.2f}, "
                          f"receipt says ${subtotal:,.2f}")
                    skipped += 1
                    continue
                note = f"items add to ${total:,.2f}, receipt subtotal ${subtotal:,.2f}"
            purchase.items = priced
            if note:
                purchase.notes = "; ".join(x for x in (purchase.notes, note) if x)
                rec["notes"] = purchase.notes
            rec["items"] = [i.to_dict() for i in priced]
            self.progress.update(key, rec)
            history = self._replace_history_rows(history, purchase)
            updated += 1
            print(f"  {row.get('PDF Filename','')}: {len(priced)} item(s) priced")
        if updated:
            self.order_csv.rewrite(history)
        print(f"\nReparsed: {updated} updated, {unchanged} already priced, "
              f"{skipped} skipped, {missing} PDF(s) not on disk.")

    def _replace_history_rows(self, history: List[dict], purchase: Purchase) -> List[dict]:
        """The order history has one row per item. Swap this order's rows for
        fresh ones, keeping every column the old rows carried that an item
        does not decide (status, summary, filename, URLs, notes)."""
        old = [r for r in history if r.get("Order or Receipt Number") == purchase.order_number
               and r.get("Purchase Type") == purchase.purchase_type]
        if not old:
            return history
        base = dict(old[0])
        fresh = []
        for it in purchase.items:
            r = dict(base)
            r.update({"Item Name": it.name, "Quantity": it.quantity,
                      "Unit Price": it.unit_price, "Line Item Total": it.line_total,
                      "Notes": purchase.notes})
            fresh.append(r)
        keep = [r for r in history if r not in old]
        at = history.index(old[0])
        return keep[:at] + fresh + keep[at:]

    def cmd_review_names(self):
        renaming.review_names(self, ask)

    @property
    def requests(self):
        """Which of the provider's own calls happened, and what came back.

        Made on first use like the journal, and started at once, because
        it only sees what arrives after it starts listening. An app that
        drives an API rather than a page has no selectors for the census
        to count, and this is what it has instead."""
        if self._requests is None:
            self._requests = Requests(getattr(self, "_work_page", None),
                                      getattr(site, "is_safe_url", None))
            self._requests.start()
        return self._requests

    @property
    def journal(self):
        """The run's journal, made the first time anything writes to it.

        Lazy, because a run that never opens a page has nothing to say
        and an app that fails before the browser is up must not fail
        differently because of this. It watches every selector the app
        declares, since choosing between them is a decision nobody can
        make before the first failure."""
        if self._journal is None:
            self._journal = Journal(getattr(self, "_work_page", None),
                                    getattr(site, "FALLBACK", None),
                                    is_safe_url=site.is_safe_url)
        return self._journal

    def write_failure(self, step: str, reason: str, text: str = "",
                      postmortem: dict = None, extra: dict = None) -> None:
        """What the page looked like when this went wrong, to a file.

        Written without anybody having to know to ask for it, because a
        tester who has to be told to run a second command is a tester who
        sends one file and waits a day for the request for the other.

        One per run. A run where thirty documents fail for one reason
        does not need thirty files, and the first is taken while the page
        is still sitting on the thing that broke."""
        if self.stats.get("failure_files"):
            return
        # `extra` is a stop's facts, as not_shown hands them on.
        extra = dict(extra or {}, **({"postmortem": postmortem} if postmortem else {})) or None
        # A checkpoint at the moment it gave up. It is also what makes the
        # journal when nothing had written to it yet, and every tester file
        # sent in on 2026-09-25 came back without one for that reason.
        try:
            if getattr(self, "_work_page", None) is not None:
                self.journal.checkpoint("when the run gave up")
        except Exception:
            pass
        path = failure.write_failure(
            self.paths.diagnostics,
            command=self.stats.get("mode") or "run",
            step=step, reason=reason,
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            is_safe_url=site.is_safe_url,
            provider='Amazon', text=text, extra=extra)
        if not path:
            return
        self.stats["failure_files"] = 1
        try:
            import json as _failure_json
            said = failure.summarize(_failure_json.loads(
                Path(path).read_text(encoding="utf-8")))
        except Exception:
            said = []
        if said:
            print("  What it noticed:")
            for line in said[:6]:
                print("    - %s" % line)
        print("  Read it through, then attach it to this provider's issue on")
        print("  GitHub. It is the one thing that saves a round of guessing.")

    def write_survey(self) -> None:
        """The survey Diagnose is safe to send.

        Diagnose writes a detailed file for repairing this provider, and
        that file holds the page's own title, the URL with its query
        string, the text of the rows it found and the labels of the
        controls. The panel said to attach it to an issue, which is not
        something that file is for.

        So this is written beside it, on the same list of what may leave
        that the failure file uses, and it is the one to send.
        """
        failure.write_survey(
            self.paths.diagnostics,
            page=getattr(self, "_work_page", None),
            selectors=getattr(site, "FALLBACK", None),
            journal=self._journal,
            requests=self._requests,
            provider='Amazon')

    def cmd_diagnose(self):
        """Inspect one purchase per type and record local diagnostics."""
        self.stats["mode"] = "diagnose"
        words = words_for('Amazon', site)
        page = self.page()
        if not self.discovery.data:
            # A support report never stops at a list cut short. Its own
            # report is what is wanted then, and the failure file is written.
            self.cmd_discover(quiet=True, finish=False)
        for ptype in (ONLINE,):
            candidates = self._select_purchases(ptype, limit=1)
            if self.args.order_number:
                candidates = [p for p in
                              self._select_purchases(None, limit=None)
                              if p.order_number == self.args.order_number]
            if not candidates:
                print(f"No {ptype} purchase available to diagnose.")
                continue
            p = candidates[0]
            print(f"\nDiagnosing {ptype} purchase #{shape_label(p.order_number, words)} ...")
            # Each file is a look of its own (tabs.TabReads).
            tab = tabs.TabReads(page, site.is_safe_url)
            info = {"purchase": p.key, "timestamp": now_iso()}
            try:
                site.goto_details(page, p)
                tab.sure()
                info["url"] = page.url
                info["title"] = page.title()
                info["signed_out"] = site.looks_signed_out(page)
                info["challenge"] = site.detect_security_challenge(page)
                buttons = []
                for role in ("button", "link", "tab"):
                    try:
                        loc = page.get_by_role(role)
                        for i in range(min(loc.count(), 80)):
                            t = (loc.nth(i).inner_text(timeout=800) or "").strip()
                            if t and len(t) < 80:
                                buttons.append({"role": role, "name": t})
                    except Exception:
                        continue
                info["controls"] = buttons
                info["receipt_section_found"] = site.open_receipt_section(page)
                controls = site.find_print_receipt_controls(page)
                info["print_receipt_controls"] = len(controls)
                info["invoice_controls"] = len(site.find_invoice_controls(page))
                info["iframe_receipt"] = site.find_receipt_iframe(page) is not None
                info["items_extracted"] = [i.name for i in site.extract_items(page)][:20]
                shot = self.paths.diagnostics / f"diagnose-{ptype}.png"
                tab.screenshot(shot)
                info["screenshot"] = str(shot)
            except Exception as e:
                info["error"] = str(e)
            out = self.paths.diagnostics / f"diagnose-{ptype}.json"
            tab.keep(info)
            write_shaped(out, info, words)
            print(f"  Wrote {out}")
            print("  That is the detailed file, for repairing this provider. Any word")
            print("  in it that is not on PaperPull's fixed list is written as its")
            print("  shape, a for a letter and 9 for a digit, so it can be attached")
            print("  too. Read it through first.")
            if tab.shot:
                print("  The screenshot beside it shows the page as it is, so it stays")
                print("  on this machine.")
            if not tab.skipped:
                print(f"  Print-receipt controls found: "
                      f"{shape_tree(info.get('print_receipt_controls', '?'), words)}; "
                      f"receipt section: {shape_tree(info.get('receipt_section_found', '?'), words)}")

    # -- run summary --------------------------------------------------------

    def cmd_record(self):
        """Record the path a person takes to a receipt, so this app can be
        written or repaired to take the same one. Downloads nothing, and
        captures no keystroke. The whole thing is in the core."""
        self.stats["mode"] = "record"
        from paperpull_core.recorder import record_session
        if record_session(self.page(), site, self.paths.diagnostics,
                          provider='Amazon',
                          owner=self.config.get("owner", "")) is None:
            raise SystemExit(NOTHING_RECORDED)

    def write_run_summary(self):
        s = self.stats
        s["ended"] = now_iso()
        dates = sorted(d for d in s["dates_processed"] if d)
        new_files = s.get("new_files", [])
        lines = [
            "Amazon Receipts - run summary",
            "=" * 40,
            f"Run start:                 {s['started']}",
            f"Run end:                   {s['ended']}",
            f"Mode:                      {s['mode'] or '(none)'}",
            f"Purchases known:           {s['online_discovered']}",
            f"NEW files this run:        {len(new_files)}",
            f"Receipts downloaded:       {s['receipts_downloaded']}",
            f"Skipped (already done):    {s['skipped_completed']}",
            f"Canceled purchases:        {s['canceled']}",
            f"No printable receipt:      {s['no_receipt']}",
            f"Needs manual review:       {s['manual_review']}",
            f"Failed:                    {s['failed']}",
            f"Duplicate filenames (#'d): {s['duplicate_filenames']}",
            f"PDF validation failures:   {s['validation_failures']}",
            f"Earliest date processed:   {dates[0] if dates else '-'}",
            f"Latest date processed:     {dates[-1] if dates else '-'}",
            "",
        ]
        atomic_write_text(self.paths.run_summary, "\n".join(lines))
        # A plain list of exactly the files downloaded THIS run (all new, since
        # already-downloaded items are skipped). Handy for knowing what to
        # import into paperless-ngx, and safe to ignore/delete afterward.
        # Not for Verify or a dry run, which save nothing and leave the
        # list as the last download run wrote it (lists_what_it_saved).
        # Nor for a run held for the day before it opened anything (#229).
        if lists_what_it_saved(s, self.args) and not s.get("held"):
            atomic_write_text(
                self.paths.root / "new-this-run.txt",
                f"# {len(new_files)} file(s) downloaded on this run "
                f"({s['ended']}):\n" + NEW_LIST_NOTE
                + "\n".join(sorted(new_files)) + "\n")
            if new_files:
                print(f"\n{len(new_files)} NEW file(s) downloaded this run "
                      f"(listed in new-this-run.txt).")
        report_run_result(s)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Local supervised Amazon receipt downloader")
    modes = [
        ("login", "open browser for manual Amazon sign-in"),
        ("discover", "discovery pass only; writes discovery.json"),
        ("pilot", "pilot: 5 newest orders"),
        ("all", "process every order (asks for confirmation)"),
        ("resume", "resume incomplete purchases"),
        ("verify", "re-validate every indexed PDF"),
        ("rename", "rename downloaded files to this app's current naming"),
        ("review-names", "interactively fix low-confidence names"),
        ("reparse-items", "re-read item prices from saved receipt PDFs, offline"),
        ("diagnose", "inspect one order, write diagnostics"),
        ("record", "record your own path to a receipt, so this app can be repaired"),
    ]
    for name, help_text in modes:
        ap.add_argument(f"--{name}", action="store_true", help=help_text)
    ap.add_argument("--apply", action="store_true",
                    help="with --rename, actually rename (default is a preview)")
    ap.add_argument("--dry-run", action="store_true",
                    help="extract and plan filenames but save no PDFs/CSVs")
    ap.add_argument("--year", type=int)
    ap.add_argument("--start-date")
    ap.add_argument("--end-date")
    ap.add_argument("--max-purchases", type=int)
    ap.add_argument("--order-number")
    ap.add_argument("--yes", action="store_true", help="skip the --all confirmation prompt")
    ap.add_argument("--redownload", action="store_true",
                    help="re-download everything in scope, ignoring the "
                         "'already downloaded' memory (rebuilds deleted files)")
    ap.add_argument("--config", help="use an alternate config file, e.g. "
                                     "config.spouse.json (separate account)")
    ap.add_argument("--open-browser", action="store_true",
                    help="launch a sign-in browser using this config's profile/port")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, "order_number", None):
        # Kept with ASCII hyphens, as every order id the app records is.
        args.order_number = site.order_id_of(args.order_number.strip())
    for d in (args.start_date, args.end_date):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            print(f"Bad date '{d}': use YYYY-MM-DD")
            return 2

    app = App(args)
    try:
        if getattr(args, "open_browser", False):
            app.cmd_open_browser()
        elif args.login:
            app.cmd_login()
        elif args.discover:
            app.stats["mode"] = "discover"
            app.cmd_discover()
        elif args.pilot:
            app.cmd_pilot()
        elif args.all:
            app.cmd_run([ONLINE], "all")
        elif args.resume:
            app.cmd_resume()
        elif args.verify:
            app.cmd_verify()
        elif args.rename:
            app.cmd_rename()
        elif getattr(args, "review_names"):
            app.cmd_review_names()
        elif getattr(args, "reparse_items"):
            app.cmd_reparse_items()
        elif args.record:
            app.cmd_record()
        elif args.diagnose:
            app.cmd_diagnose()
            app.write_survey()
        elif args.dry_run:
            app.cmd_run([ONLINE], "dry-run")
        else:
            build_parser().print_help()
            return 0
    except KeyboardInterrupt:
        print("\nStopped by user. Progress saved.")
        return 130
    finally:
        app.progress.save(leaving=True)
        app.discovery.save(leaving=True)
        # A run that only looked at the page writes no summary. The
        # summary rewrites new-this-run.txt, and for a mode that
        # downloads nothing that means replacing the real list from
        # the last download run with an empty one.
        if app.stats["mode"] in ("discover", "rename"):
            # Discover and Rename download nothing, so the run summary
            # and new-this-run.txt stay as the last download run wrote
            # them, and only the panel is told how it ended. The panel
            # moves what a run saved into a documents folder with a
            # Rename, and its empty list made that run read as one that
            # saved nothing (#103).
            report_run_result(app.stats)
        elif app.stats["mode"] not in ("", "diagnose", "record"):
            app.write_run_summary()
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

