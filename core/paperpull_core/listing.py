"""Whether the last run that read a provider's list read all of it.

Resume reads no list of its own. It carries on from discovery.json, which
holds what the runs before it listed, and a run that stopped while it was
listing, at a page it could not read, a sign-in or an account the app does
not support, left that list short or empty. Resume then found nothing left
to do, said everything in scope was complete, and the panel reported a
clean run, so a run that never listed the documents read as finished.
PayPal was the first app to be fixed, and every other document app had the
same Resume, as did eight of the fourteen receipt apps.

So each listing notes in last-listing.json, in the output folder, whether
it was read to its end. started() notes it as stopped before anything is
asked of the browser, and only read_whole(), once the app has the whole
list, notes it as complete. Any other way out of a listing, an exception, a
stop for a sign-in or a page that would not open, leaves it noted as
stopped, so an app has to say when a list is whole and never has to
remember to say that it was not.

resume() is Resume itself, for an app whose Resume works from that list.
With nothing known and no listing read whole it says so and stops at once.
After a listing that stopped it says so first, carries on with what is
known, and then stops. Both leave on run_reporting.ListNotRead, a
SystemExit the panel reports as a run that stopped (stopped_early) and
that only a run that lists can carry on from, so the panel offers Get new
documents rather than Continue, which would stop here again (#124). A
Resume that stops in a listing of its own, or for a sign-in, leaves any
other way and is continued as before. A listing read whole,
or an install from before this existed, resumes as it always did.
before_resume() and after_resume() are its two halves, for a Resume that
does more than carry on with the list.

A receipt app's Resume reads the purchase list again after a listing that
did not end whole, before it takes anything (read_again_first), as six of
them did by a mark of their own since Target's review of 0.41.0. The panel
offers Continue after a run that stopped, and a purchase list is a
few pages where the receipts are a page each, so that Resume finishes the
job. When the list does not come this time either, the run stops with it.

A run scoped to part of the history, by --year, --start-date or --end-date
as the panel's Scope row passes them to every run but Login, reads only
that part. Its listing says nothing about the rest, so when it ends whole
it leaves the note as it was before it began. An unscoped run that stopped
stays stopped through any number of scoped ones, until a run reads the
whole list, and someone who always sets a scope is never asked to read
the list again for it.

The note also keeps when a run that was not scoped last read the whole
list, carried on through a listing that stops and through a scoped one, so
the panel can say when a provider was last checked. A Resume reads no list,
and a Verify or a Rename reads none either, so none of them is a check, and
a card that said "checked" after one said something nobody had done (#148).

A site can show its list for a period its holder chooses, so a list read
whole at one year is not the whole list once ten are chosen. An app that can
tell which period its list covered says so with covers() before
read_whole(), and the note keeps it as that of the last whole list, through
a listing that stops and a scoped one. Its Resume compares last_period()
with what the site shows now. An app that never says one notes none (#378).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import string
import textwrap

from .characters import whole_json
from .run_reporting import ListNotRead, under_panel
from .storage import (aliases_on_unaliased_accounts, atomic_write_json, now_iso, spec,
                      unaliased_new_accounts, unmapped_new_accounts,
                      unmatched_account_aliases, unmatched_account_folders)

COMPLETE = "complete"
STOPPED = "stopped"
# When a run that was not scoped last read the whole list.
WHOLE_AT = "whole_at"

# The mark six receipt apps kept beside discovery.json while a Discover ran
# and after one that did not end whole, before this note took its place. An
# install whose listing stopped under an older version still has it, and
# its first Resume reads the list again as that version's would have.
OLD_MARK = ".discovery-unfinished"

# Beside the note, which Resume with a document limit last chose each
# document, so one that cannot finish does not hold the limit's slot (#388).
TURNS_FILE = "resume-turns.json"

# Beside the note, the account names known at the end of the last listing
# read whole, each as a digest salted for this output folder and never as
# the name, and how many listings have said a new one the account map does
# not name (#280 review).
NAMES_FILE = "account-names.json"
# How many listings read whole say such a name before it counts as known.
TIMES_SAID = 3

# In the note, the period the last whole list covered, in the app's own words.
PERIOD = "period"

log = logging.getLogger(__name__)


def _write(app, note: dict) -> bool:
    # Never the reason a listing fails, whatever goes wrong here, as with the
    # journal. A note that cannot be written leaves the last one as it was,
    # which is no worse than before this existed.
    try:
        atomic_write_json(app.paths.last_listing, note)
    except Exception as e:
        log.info("could not note how the list was read: %s", type(e).__name__)
        return False
    return True


def _note(app, whole: bool, **more) -> bool:
    return _write(app, dict({"complete": bool(whole), "at": now_iso()}, **more))


def whole_at(note):
    """When a note says the whole list was last read, or None. A note from
    before it kept that time is taken at its word when it says complete, as
    Resume takes it, and as having no such time when it says stopped.
    tools/status.py reads the note the same way, for the panel."""
    if not isinstance(note, dict):
        return None
    if WHOLE_AT in note:
        got = note[WHOLE_AT]
    else:
        got = note.get("at") if note.get("complete") is True else None
    return got if isinstance(got, str) and got else None


def _whole_at(app):
    try:
        return whole_at(json.loads(app.paths.last_listing.read_text(encoding="utf-8")))
    except Exception:
        return None


def covers(app, period: str) -> None:
    """The list being read covers this period, a fixed word of the app's
    own. Said before read_whole(), which writes it down."""
    app._listing_period = period


def last_period(app) -> str:
    """The period the last whole list covered, or "" when that was never
    noted. A listing that stopped since does not take it away, so a note of
    one still says what its app can compare with."""
    try:
        got = whole_json(json.loads(app.paths.last_listing.read_text(encoding="utf-8")))
    except Exception:
        return ""
    period = got.get(PERIOD) if isinstance(got, dict) else None
    return period if isinstance(period, str) else ""


def _kept_period(app) -> dict:
    """The note's period to carry into the next note, nothing without one."""
    period = last_period(app)
    return {PERIOD: period} if period else {}


def _old_mark(app):
    return app.paths.last_listing.with_name(OLD_MARK)


# The scope flags every app takes.
SCOPE_FLAGS = ("year", "start_date", "end_date")


def scoped(app) -> bool:
    """Whether this run was asked for part of the history only."""
    args = getattr(app, "args", None)
    return any(getattr(args, flag, None) for flag in SCOPE_FLAGS)


def _listing_scoped(app) -> bool:
    # Some apps can also limit what they ask for by account or type.
    args = getattr(app, "args", None)
    return scoped(app) or any(getattr(args, flag, None)
                              for flag in getattr(app, "listing_scope_flags", ()))


def _scope_digest(app) -> str:
    # Recognize the same request on Resume without writing an account
    # number into the note.
    args = getattr(app, "args", None)
    flags = SCOPE_FLAGS + app.listing_scope_flags
    values = [str(getattr(args, flag, None) or "").strip().lower() for flag in flags]
    return hashlib.sha256(json.dumps(values).encode("utf-8")).hexdigest()


_NOT_STARTED = object()


def _before(app):
    """What the note said of the whole list before this listing, True,
    False, or None for no note. A scoped listing that stopped said nothing
    about the rest of the history, so what it kept from before it is
    carried on, or a scope kept set after one stop would stay stopped
    for good (review)."""
    try:
        got = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    except Exception:
        got = None
    if (isinstance(got, dict) and got.get("scoped") is True and got.get("complete") is False
            and got.get("before", "") in (True, False, None)):
        return got["before"]
    try:
        return {COMPLETE: True, STOPPED: False}.get(last(app))
    except Exception:
        return None


def started(app) -> None:
    """A listing begins. Until read_whole() it is a listing that stopped.
    What the note said of the whole list before is kept, in the note for
    the next listing and on the app for this one's end to put back. The
    discovery store notes the account names its records hold, so that the
    end can tell a name this listing gave for the first time (#201, #280).
    A listing that stops never reaches that end, and the next start notes
    the names afresh."""
    discovery = getattr(app, "discovery", None)
    if hasattr(discovery, "start_listing"):
        try:
            discovery.start_listing()
        except Exception as e:
            log.info("could not note the account names before a listing: %s", type(e).__name__)
    before = _before(app)
    # Only a start that was noted may be put back at the end. A note that
    # could not be written leaves an older listing's on disk.
    try:
        app._listing_before = _NOT_STARTED
        app._listing_partial = False
        app._listing_period = ""
    except Exception:
        pass
    if _note(app, False, before=before, scoped=_listing_scoped(app),
             **{WHOLE_AT: _whole_at(app)}, **_kept_period(app)):
        try:
            app._listing_before = before
        except Exception:
            pass
        # The note says from here on what the old mark said, so the mark goes.
        try:
            _old_mark(app).unlink(missing_ok=True)
        except OSError as e:
            log.info("could not take away the old mark of a listing: %s", type(e).__name__)


def read_whole(app) -> None:
    """The app has the whole list, everything the provider listed, or for a
    scoped run everything in its part of the history. That part says
    nothing about the rest, so a scoped listing puts back what the note
    said before it began. For an app that can leave out whole accounts,
    keep a first scoped success distinct from an install with no note.
    Only a Resume with the same scope can call that listing complete."""
    _say_unmatched_folders(app)
    _say_unmatched_aliases(app)
    unmapped, unaliased = _new_unnamed(app, _new_account_names(app))
    _say_new_accounts(unmapped)
    _say_new_unaliased(unaliased)
    if not _listing_scoped(app):
        at = now_iso()
        note = {"complete": True, "at": at, WHOLE_AT: at}
        period = getattr(app, "_listing_period", "")
        if period:
            note[PERIOD] = period
        _write(app, note)
        return
    before = getattr(app, "_listing_before", _NOT_STARTED)
    if before is _NOT_STARTED:
        return
    app._listing_before = _NOT_STARTED
    if isinstance(before, bool):
        _note(app, before, **{WHOLE_AT: _whole_at(app)}, **_kept_period(app))
        return
    if getattr(app, "listing_scope_flags", ()):
        _note(app, False, scoped=True, before=None, scope_digest=_scope_digest(app))
        return
    try:
        app.paths.last_listing.unlink(missing_ok=True)
    except OSError as e:
        log.info("could not take away the note of a scoped listing: %s", type(e).__name__)


def _say_unmatched_folders(app) -> None:
    """Say when an entry of the account map (#201) names no account the
    app has listed, the sign of an account the site renamed, whose
    documents would otherwise go quietly to the documents folder again.
    Said by count, never by the account's name. Every app reads its list
    whole through here, so every app says it, and nothing here is ever the
    reason a listing fails."""
    try:
        records = getattr(getattr(app, "discovery", None), "data", None) or {}
        unmatched, entries = unmatched_account_folders(app.paths, records.values())
    except Exception as e:
        log.info("could not compare the account map with the list: %s", type(e).__name__)
        return
    if unmatched:
        which = ("The folder in account_documents_dirs names" if entries == 1 else
                 "%d of the %d folders in account_documents_dirs name" % (unmatched, entries))
        _say("%s no account %s has listed, so the documents of such an account go to the "
             "documents folder. A site that renamed an account is the most likely reason. "
             "Write each name in the map as the Account column of the document index has it."
             % (which, spec().provider))


def _say_unmatched_aliases(app) -> None:
    """Say when an entry of account_aliases (#281) names no account the
    app has listed, the sign of an account the site renamed, whose files
    would otherwise quietly carry the site's new name. By count, never by
    the account's name or its alias, and never the reason a listing
    fails, as _say_unmatched_folders says it of the account map."""
    try:
        records = getattr(getattr(app, "discovery", None), "data", None) or {}
        unmatched, entries = unmatched_account_aliases(records.values())
    except Exception as e:
        log.info("could not compare account_aliases with the list: %s", type(e).__name__)
        return
    if unmatched:
        which = ("The name in account_aliases is for" if entries == 1 else
                 "%d of the %d names in account_aliases are for" % (unmatched, entries))
        _say("%s no account %s has listed, so such an account's files carry the name "
             "the site gives it. A site that renamed an account is the most likely reason. "
             "Write each account in the map as the Account column of the document index "
             "has it." % (which, spec().provider))
    try:
        shared = aliases_on_unaliased_accounts(records.values())
    except Exception as e:
        log.info("could not compare account_aliases with the listed names: %s", type(e).__name__)
        return
    if shared:
        which = ("A name in account_aliases is" if shared == 1 else
                 "%d names in account_aliases are" % shared)
        _say("%s also the name %s gives another account, one the map gives no name, so "
             "the two accounts' files share a folder. Each file keeps a name of its own. "
             "Give that account a name in the map too, or choose another name."
             % (which, spec().provider))


def _new_account_names(app):
    """The account names the records held when this listing began and the
    ones they hold now (the discovery store's finish_listing), or None when
    that cannot be told. Asked once, since asking ends the store's note."""
    try:
        discovery = getattr(app, "discovery", None)
        got = discovery.finish_listing() if hasattr(discovery, "finish_listing") else None
    except Exception as e:
        log.info("could not read the new account names: %s", type(e).__name__)
        return None
    return got if isinstance(got, tuple) and len(got) == 2 else None


def _new_unnamed(app, got) -> tuple:
    """How many new account names the account map does not name, and how
    many account_aliases does not, as (unmapped, unaliased), from one
    reading of the names known (_new_unknown). (0, 0) when it cannot be
    told, and never the reason a listing fails."""
    if got is None:
        return 0, 0
    try:
        return _new_unknown(app, *got)
    except Exception as e:
        log.info("could not compare the new account names with the maps: %s", type(e).__name__)
        return 0, 0


def _say_new_unaliased(count: int) -> None:
    """Say when the records hold an account name not known at the end of
    the last listing read whole that account_aliases does not name (#281),
    as _say_new_accounts says it of the account map, from the same names
    known and on as many runs. The records keep every name ever listed, so
    an entry for an account the site renamed goes on matching the old
    records, and only the new name shows the rename. By count, never by
    name."""
    if count:
        which = "An account" if count == 1 else "%d accounts" % count
        _say("%s %s listed for the first time %s no name in account_aliases, so %s files "
             "carry the name the site gives %s. If the site renamed an account the map "
             "names, write its new name in the map as the Account column of the document "
             "index has it. Said on %d runs at most, until the map names it."
             % (which, spec().provider, "has" if count == 1 else "have",
                "its" if count == 1 else "their", "it" if count == 1 else "them", TIMES_SAID))


def _say_new_accounts(count: int) -> None:
    """Say when the records hold an account name that was not known at the
    end of the last listing read whole and that the account map does not
    name (#201, #280). A site that renames an account lists its documents
    under the new name, and the entry for the old name matches the old
    records, so the check above stays quiet. An app that keys a record by
    the document's id keeps the old name in the old records, so only the
    new name shows the rename, and it shows in every app however it keys
    its records. A name known before never draws this, so a closed or quiet
    account says nothing, and neither does a first listing, which has no
    name to compare with.

    The names known are kept from one whole listing to the next
    (_new_unknown), so a name a listing that stopped wrote is still new at
    the next one read whole, and such a name is said on that listing and
    the next ones until TIMES_SAID have said it or the map names it
    (#280 review). By count, never by name."""
    if count:
        which = "An account" if count == 1 else "%d accounts" % count
        _say("%s %s listed for the first time %s not named in account_documents_dirs, so "
             "%s documents go to the documents folder. If the site renamed an account the map "
             "names, write its new name in the map as the Account column of the document "
             "index has it. Said on %d runs at most, until the map names it."
             % (which, spec().provider, "is" if count == 1 else "are",
                "its" if count == 1 else "their", TIMES_SAID))


def _names_path(app):
    return app.paths.last_listing.with_name(NAMES_FILE)


# Salt and digests are small letters only, so no digit, capital or mark of
# a value a test or a person looks for in the output folder ever shows in
# them by chance.
_LETTERS = string.ascii_lowercase


def _salt() -> str:
    return "".join(secrets.choice(_LETTERS) for _ in range(16))


def _digest(salt: str, name: str) -> str:
    raw = hashlib.sha256(("%s\n%s" % (salt, name)).encode("utf-8")).digest()
    return "".join(_LETTERS[b % 26] for b in raw[:20])


def _kept_names(app):
    """The salt, the known digests and the times each pending one was said,
    as the last listing read whole kept them, or None when there is no such
    file or it cannot be read as one."""
    try:
        got = whole_json(json.loads(_names_path(app).read_text(encoding="utf-8")))
    except Exception:
        return None
    if not isinstance(got, dict):
        return None
    salt, known, told = got.get("salt"), got.get("known"), got.get("told")
    if not (isinstance(salt, str) and salt and isinstance(known, list)
            and isinstance(told, dict)):
        return None
    if not all(isinstance(d, str) for d in known):
        return None
    if not all(isinstance(d, str) and isinstance(n, int) and not isinstance(n, bool)
               for d, n in told.items()):
        return None
    return salt, set(known), dict(told)


def _new_unknown(app, before: set, now: set) -> tuple:
    """How many of the account names `now` the records hold were not known
    at the end of the last listing read whole and are not in the account
    map, and how many of them account_aliases does not name, as (unmapped,
    unaliased). The names known are written down for the next listing.
    Without a kept file (an install from before it was kept, or one that
    cannot be read) the names known are those `before` the records held as
    this listing started. A first listing, with no name before, says none.
    A name is said until TIMES_SAID listings have said it, or both maps
    name it (or have no entries), and is known after that."""
    if not before and not now:
        # No account name to keep, as for a receipt app.
        return 0, 0
    kept = _kept_names(app)
    salt = kept[0] if kept else _salt()
    unmapped = unaliased = 0
    if not before:
        known, told = {_digest(salt, n) for n in now}, {}
    else:
        if kept:
            known, told = kept[1], kept[2]
        else:
            known, told = {_digest(salt, n) for n in before}, {}
        pending = {}
        for name in now:
            d = _digest(salt, name)
            if d in known:
                continue
            no_folder = bool(unmapped_new_accounts(app.paths, {name}))
            no_alias = bool(unaliased_new_accounts({name}))
            if not (no_folder or no_alias):
                # Both maps name it, or neither has entries to name it.
                known.add(d)
                continue
            unmapped += no_folder
            unaliased += no_alias
            times = told.get(d, 0) + 1
            if times >= TIMES_SAID:
                known.add(d)
            else:
                pending[d] = times
        told = pending
    try:
        atomic_write_json(_names_path(app), {"salt": salt, "known": sorted(known),
                                             "told": told})
    except Exception as e:
        log.info("could not keep the account names known: %s", type(e).__name__)
    return unmapped, unaliased


def last(app) -> str:
    """COMPLETE or STOPPED for the last listing, or "" when none was noted,
    as in an install from before this existed. With no note, the old mark a
    receipt app left is a listing that stopped."""
    try:
        got = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    if isinstance(got, dict) and isinstance(got.get("complete"), bool):
        if (got.get("scope_digest") and getattr(app, "listing_scope_flags", ())
                and got["scope_digest"] == _scope_digest(app)):
            return COMPLETE
        return COMPLETE if got["complete"] else STOPPED
    try:
        if _old_mark(app).exists():
            return STOPPED
    except OSError:
        pass
    return ""


def _say(text: str) -> None:
    print(textwrap.fill(text, width=72), flush=True)


def _whose(provider: str) -> str:
    """The provider's name as an owner, Lowe's for Lowe's, not Lowe's's."""
    return provider if provider.endswith("'s") else provider + "'s"


def _whole_run(app) -> str:
    """Pilot or Run All, and for a scoped run, that it has to be unscoped,
    since the same scope would read the same part again, in the names the
    panel's buttons have under the panel."""
    if under_panel():
        return "Get new documents or Try the newest few%s" % (", with All dates chosen" if scoped(app) else "")
    return "Pilot or Run All%s" % (" with no year or dates set" if scoped(app) else "")


def _nothing_listed(app, noun: str) -> None:
    provider = spec().provider
    _say("Nothing to %s. No %s %s have been listed yet, because no run "
         "has read %s list to its end. Run %s, which read the list first."
         % ("continue" if under_panel() else "resume", provider, noun, _whose(provider), _whole_run(app)))
    raise ListNotRead(_whole_run(app))


def before_resume(app, noun: str = "documents") -> bool:
    """What Resume says before it starts.

    With no document known and no listing read whole there is nothing to
    carry on from, so it says so and stops at once, before the browser is
    asked for anything. After a listing that stopped it says that, before
    anything else runs, and answers True. Otherwise it answers False."""
    provider = spec().provider
    said = last(app)
    if not app.discovery.data and said != COMPLETE:
        _nothing_listed(app, noun)
    if said == STOPPED:
        _say("The last run stopped before it read %s whole list, so there may "
             "be %s this app has not seen." % (_whose(provider), noun))
        return True
    return False


def after_resume(app) -> None:
    """The end of a Resume. When the last listing, read again here since a
    Resume may list again, still stopped before its end, the run stops as
    one that did not finish."""
    if last(app) == STOPPED:
        _say("This run stops here, because %s list was not read to its end. "
             "Run %s to read it again." % (_whose(spec().provider), _whole_run(app)))
        raise ListNotRead(_whole_run(app))


def resume_batch(app, pending=None, *, select=None):
    """The documents to take this run and how many the limit leaves waiting.

    Most selectors can give their whole list in order with limit=0. Those
    that choose or group differently with a limit filter through pending_for
    before applying their own limit. A selector that already leaves out
    finished documents can pass its unbounded list as pending.

    With a limit, documents an earlier limited Resume already chose go
    behind the others, the longest ago first (#388). None is left out, so a
    run with no limit takes and reports every one as before.
    """
    limit = app.args.max_docs
    turns = _turns(app) if limit and limit > 0 else {}
    first = []

    def in_turn(docs):
        ordered = sorted(docs, key=lambda d: turns.get(_turn_key(d), 0))
        first[:] = docs[:limit] if turns else []
        return ordered

    if select is not None:
        count = 0

        def pending_for(docs):
            nonlocal count
            docs = [d for d in docs if not app._already_done(d)]
            count = len(docs)
            return in_turn(docs)

        batch = select(pending_for=pending_for)
    else:
        if pending is None:
            pending = [d for d in app._select(limit=0) if not app._already_done(d)]
        count = len(pending)
        pending = in_turn(pending)
        batch = pending[:limit] if limit else pending
    if limit and limit > 0:
        _take_turns(app, turns, first, batch)
    return batch, count - len(batch)


def _turn_key(doc) -> str:
    return str(getattr(doc, "key", doc))


def _turns(app) -> dict:
    """Each document's last turn, as it was before this run. Read once, so
    an app that chooses its batch again after reading its lists again gets
    the same order."""
    got = getattr(app, "_resume_turns", None)
    if got is None:
        try:
            read = json.loads(app.paths.last_listing.with_name(TURNS_FILE)
                              .read_text(encoding="utf-8"))
            got = {k: v for k, v in read.items() if type(v) is int}
        except Exception:
            got = {}
        app._resume_turns = got
    return got


def _named(doc) -> str:
    """A document's date and short name, never its key, which can hold part
    of an account number."""
    def text(field):
        got = getattr(doc, field, "")
        return got if isinstance(got, str) else ""

    name = text("summary") or text("title") or text("category")
    return " ".join(filter(None, (text("date"), name))) or "an undated document"


def _take_turns(app, turns: dict, first: list, batch: list) -> None:
    """Say which documents gave up their place, and keep this batch's turn."""
    taken = {_turn_key(d) for d in batch}
    passed = [d for d in first if _turn_key(d) in turns and _turn_key(d) not in taken]
    if passed and not getattr(app, "_said_passed", False):
        app._said_passed = True
        if getattr(app, "NAMES_IN_RUN_OUTPUT", True):
            names = [_named(d) for d in passed[:5]]
            if len(passed) > 5:
                names.append("%d more" % (len(passed) - 5))
            names = "; ".join(names)
        else:
            # An app whose run output holds only counts and fixed words
            # (ottonova's settlements) is told only how many (review).
            names = "%d document%s" % (len(passed), "" if len(passed) == 1 else "s")
        _say("Passed over this time, so that others get a turn: %s. An earlier "
             "%s with a document limit already chose %s. A run with no limit "
             "takes everything." % (
                 names, "Continue" if under_panel() else "Resume",
                 "it" if len(passed) == 1 else "them"))
    if getattr(app.args, "dry_run", False) or not taken:
        return
    turn = max(turns.values(), default=0) + 1
    try:
        atomic_write_json(app.paths.last_listing.with_name(TURNS_FILE),
                          dict(turns, **dict.fromkeys(taken, turn)))
    except Exception as e:
        log.info("could not note which documents had a turn: %s", type(e).__name__)


def say_waiting(waiting: int) -> None:
    if waiting:
        noun = "document" if waiting == 1 else "documents"
        print(f"{waiting} {noun} left for another run because of the document limit.")


def resume(app, remaining, process, noun: str = "documents", *, waiting: int = 0,
           cut_short=None) -> None:
    """Resume, carrying on with `remaining`, the documents in scope that the
    last lists hold and that are not done, by handing them to `process`.
    `waiting` counts the documents left out by this run's limit.
    `cut_short` is what before_resume() answered, from an app that asked it
    itself and has read no list since, so that it is not said twice."""
    if cut_short is None:
        cut_short = before_resume(app, noun)
    if not remaining and not cut_short and not waiting:
        # Not "saved", since a document done with may be one set aside for a
        # look or one the provider had no file for.
        print("Nothing to continue, since nothing listed is left to download." if under_panel()
              else "Nothing to resume - everything in scope is complete.")
        return
    say_waiting(waiting)
    if remaining:
        n = len(remaining)
        print(f"Continuing with {n} {'document' if n == 1 else 'documents'} left." if under_panel()
              else f"Resuming: {n} document(s) remaining.")
        process(remaining)
    elif cut_short and not waiting:
        print(f"Nothing left to {'continue' if under_panel() else 'resume'} from the {noun} listed so far.")
    after_resume(app)


def read_again_stopped(app, said: str = "") -> None:
    """Stop a run whose list, read again while it took the documents, could
    not be read. `said` is the app's own first line, which names the list.
    An app that has said its own lines already passes none.

    Many apps read their list again for each document and take it only when
    the list still holds it once. When that list stops, every document after
    it would read the same list, so the run stops at the first. The listing
    is noted as one that stopped, so neither this run nor a Resume calls it
    whole, and the run leaves on ListNotRead, as a Resume with nothing left
    to carry on with does. A Resume reads no list of its own, so it would
    read the same list again for its first document and stop there again,
    and the panel offers a run that lists first instead of Continue (#124)."""
    started(app)
    try:
        app.progress.save(backup=True)
    except Exception:
        pass
    if said:
        print()
        print("!! " + said)
    raise say_unread(app)


def say_unread(app) -> ListNotRead:
    """The last words of a list stop, after the app has named the cause
    and started() has noted the listing as one that stopped. Returns the
    ListNotRead to leave on and says which run reads the list first.
    pressing.stop_run says them for a stop made with list_unread."""
    whole_run = _whole_run(app)
    print("   Everything saved so far is kept. Look at the browser window, then run")
    print("   %s, either of which reads the list first." % whole_run)
    return ListNotRead(whole_run)


def read_partial(app, *, finish: bool) -> None:
    """Keep the listing stopped after saving the rows that came in.

    Discover stops here. A command that will use the rows calls
    finish_partial after processing them.
    """
    app._listing_partial = True
    if finish:
        finish_partial(app)


def finish_partial(app) -> None:
    """Report a partial listing made in this run, even after downloads."""
    if getattr(app, "_listing_partial", False):
        raise say_unread(app)


def read_again_first(app, noun: str = "purchases") -> bool:
    """Whether a receipt app's Resume reads the list before it takes
    anything, answered before the browser is asked for anything.

    After a listing that did not end whole it says so and answers True, and
    the caller reads the list, which stops the run when it stops. With
    nothing known and no listing ever begun, a new install, it says nothing
    has been listed and stops at once, since a whole history read that
    nobody asked for is Run All's. Otherwise, after a listing read whole or
    on an install from before this existed, it answers False and Resume
    carries on from what is known, as it always did."""
    said = last(app)
    if said == STOPPED:
        _say("The last run did not read %s whole list, so Resume reads it "
             "before anything else.%s" % (
                 _whose(spec().provider),
                 " Only a run with no year or dates set reads all of it."
                 if scoped(app) else ""))
        return True
    if not app.discovery.data and said != COMPLETE:
        _nothing_listed(app, noun)
    return False
