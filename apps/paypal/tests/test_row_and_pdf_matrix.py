"""A try to break the matching of a statement's row and its PDF (#284). For
each way a row writes its days (US short and long, German with two and four
digit years) and each form the list sends them in (a string, ISO, structured
data), the wanted statement has neighbors that share its first day, share its
last day and were made on its last day. Only its own row is ever chosen, and
its own PDF is never refused in favor of a neighbor. Every value is invented.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import identity

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_site as site

STYLES = {
    "US short": lambda d: "%02d/%02d/%02d" % (d.month, d.day, d.year % 100),
    "US long": lambda d: "%02d/%02d/%04d" % (d.month, d.day, d.year),
    "German two digit": lambda d: "%02d.%02d.%02d" % (d.day, d.month, d.year % 100),
    "German four digit": lambda d: "%02d.%02d.%04d" % (d.day, d.month, d.year),
}
MADE = {
    "US short": lambda d: STYLES["US short"](d) + " 10:00 AM",
    "US long": lambda d: STYLES["US long"](d),
    "German two digit": lambda d: STYLES["German two digit"](d) + "22:41:32",
    "German four digit": lambda d: STYLES["German four digit"](d) + "22:41:32",
}
# The German made day is run together with a time, so it is written 4 digit.
MADE["German two digit"] = lambda d: STYLES["German four digit"](d) + "22:41:32"

TARGET = (date(2026, 10, 1), date(2026, 10, 31))
SHARES_START = (date(2026, 10, 1), date(2026, 11, 15))
SHARES_END = (date(2026, 9, 15), date(2026, 10, 31))
MADE_ON_END = (date(2026, 8, 1), date(2026, 8, 31))      # made on the target's last day
LATER = (date(2026, 11, 1), date(2026, 11, 30))


def api(form, style, span):
    a, b = span
    if form == "string":
        return "%s - %s" % (STYLES[style](a), STYLES[style](b))
    if form == "ISO":
        return "%s/%s" % (a.isoformat(), b.isoformat())
    if form == "ISO timestamps":
        return "%sT07:00:00Z - %sT23:59:59Z" % (a.isoformat(), b.isoformat())
    return {"startDate": STYLES[style](a), "endDate": STYLES[style](b)}


def row(style, span, made):
    a, b = span
    return "%s %s - %s PDF Ready Download" % (MADE[style](made), STYLES[style](a),
                                              STYLES[style](b))


def pdf_text(style, span):
    a, b = span
    return ("PayPal statement period %s to %s opening balance as of %s activity %s closing "
            "%s " % (STYLES["US long" if style.startswith("US") else "German four digit"](a),
                     STYLES["US long" if style.startswith("US") else "German four digit"](b),
                     STYLES["US long" if style.startswith("US") else "German four digit"](a),
                     "x" * 60, "y" * 10))


@pytest.mark.parametrize("form", ["string", "ISO", "ISO timestamps", "structured"])
@pytest.mark.parametrize("style", list(STYLES))
def test_only_the_wanted_statements_own_row_is_chosen_and_its_pdf_kept(style, form):
    spans = [SHARES_START, TARGET, SHARES_END, MADE_ON_END, LATER]
    made = [date(2026, 11, 16), date(2026, 12, 8), date(2026, 10, 1), date(2026, 10, 31),
            date(2026, 12, 8)]
    rows = [row(style, sp, m) for sp, m in zip(spans, made)]
    # The target's row is the one made on its own last day too.
    periods = [site.period_of({"duration": api(form, style, sp)}) for sp in spans]
    assert all(p is not None for p in periods), (style, form)
    assert [(p.start, p.end) for p in periods] == [(a.isoformat(), b.isoformat())
                                                   for a, b in spans]
    for n, period in enumerate(periods):
        assert site.choose_row(rows, period) == (n, 2, ""), (style, form, n)
        # Any of the rows left alone with the wrong ones presses nothing.
        others = [r for i, r in enumerate(rows) if i != n]
        assert site.choose_row(others, period)[0] == -1, (style, form, n)
    # A report known only by its made day, on the target's last day.
    made_only = site.period_of({"duration": "Monthly", "createdOn": "2026-10-31T09:00:00Z"})
    assert made_only == site.Period(created="2026-10-31")
    target_row = "%s PDF Ready Download" % MADE[style](date(2026, 10, 31))
    fewer = [r for i, r in enumerate(rows) if i != 3]
    if style.startswith("German"):
        # A German row is never chosen by its made day, which is local time.
        assert site.choose_row(rows + [target_row], made_only)[0] == -1
    else:
        # Two rows made that day cannot be told apart, so nothing is pressed.
        assert site.choose_row(rows + [target_row], made_only)[2] == site.MANY_ROWS
        assert site.choose_row(fewer + [target_row], made_only) == (len(fewer), 2, "")
    # No range's last day is taken for it.
    assert site.choose_row(fewer, made_only)[0] == -1
    # And a PDF is its own statement's and never a neighbor's, checked as the
    # run checks it, against the statements ending on its last day and then
    # against the others (PayPalDocs._business_rivals).
    ids = [p.identity() for p in periods]
    for n, mine in enumerate(ids):
        same_day = [i for k, i in enumerate(ids) if k != n and i.date == mine.date]
        near = [i for k, i in enumerate(ids) if k != n and i.date != mine.date]
        for other in range(len(spans)):
            text = pdf_text(style, spans[other])
            first = identity.distinguish(None, mine, same_day or near, text=text)
            told = first
            if first.outcome == identity.VERIFIED and same_day and near:
                told = identity.distinguish(None, mine, near, text=text)
            if other == n:
                assert told.outcome == identity.VERIFIED, (style, form, n, told.outcome)
            else:
                assert told.outcome != identity.VERIFIED, (style, form, n, other)
            assert other == n or told.outcome in (identity.REFUSED, identity.UNCHECKED)
