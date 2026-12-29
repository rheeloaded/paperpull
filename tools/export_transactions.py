#!/usr/bin/env python3
"""The transactions inside your statement PDFs, in one spreadsheet.

    python export_transactions.py                        every statement archive
    python export_transactions.py --provider USAA        one provider
    python export_transactions.py --list-accounts        the accounts there are to choose from
    python export_transactions.py --provider USAA --account "Checking 1111"
                                                         one account, or more with --account again
    python export_transactions.py --csv                  a .csv instead of .xlsx
    python export_transactions.py --root "D:\\installs"  where the installs are

A statement archive holds PDFs, and the transactions are inside them. This
opens each PDF the archive's index knows about, reads the text line by
line, and keeps the lines that look like a transaction, a date, a
description and an amount. Every provider lays its statement out its own
way, so nothing here is written for one bank. A line is a transaction by
shape, and the statement's own printed balances are what decide whether
the reading is right.

That check is the point. A statement prints a beginning balance and an
ending balance, and the transactions between them have to add up. Where
the statement carries a running balance column, the sign of every amount
is read off the balance itself, which reconciles to the cent by
construction. Where it prints signed amounts, they are summed as printed.
A statement that adds up is marked reconciled. One that does not is still
exported, with the difference shown, so you know which rows to doubt.

Amounts are the effect on the balance. Money in is positive, money out is
negative, for a bank account and a card alike (a card payment is negative,
a purchase positive, which is how the card prints them). Descriptions and
every other text are written as text, never as a formula, since a merchant
chooses the name a statement prints (paperpull_core.sheets).

With accounts chosen (#404), the file holds the statements PaperPull filed
under those accounts and no others, has a name of its own, and says which
accounts it holds. An account goes by the name account_aliases gives it, or
else the one its site does. A statement is taken whole, so one covering two
accounts brings the other's transactions, and the export says so when
PaperPull recorded both.

Reading a PDF takes a moment, and an archive can hold hundreds, so every
reading is cached beside the installs by file size and modification time.
The second build is instant. Delete the cache file to read everything
again.

Needs `pdfplumber` to read PDFs and `openpyxl` for .xlsx. Without pdfplumber
the tool stops and says so. Without openpyxl it writes a .csv and says so.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import io
import json
import os
import re
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# The core beside this tool comes first, as tools/migrate.py takes it, so
# the rule for what a cell may hold is the one shipped with this copy.
_CORE = Path(__file__).resolve().parents[1] / "core"
if (_CORE / "paperpull_core").is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))
try:
    from paperpull_core import naming, pdf_reader  # noqa: E402
    from paperpull_core import shared_folder  # noqa: E402
    from paperpull_core.characters import whole_json  # noqa: E402
    from paperpull_core.ports import is_example  # noqa: E402
    from paperpull_core.renaming import accounts_of_rows  # noqa: E402
    from paperpull_core.run_reporting import MARK_ENV, marked, one_line  # noqa: E402
    from paperpull_core.sheets import csv_value, keep_text, read_stored_row, xlsx_value  # noqa: E402
    from paperpull_core.storage import sanitize_component, with_home  # noqa: E402
except ImportError as e:
    raise ImportError("export_transactions.py needs PaperPull's core folder beside its tools folder") from e

INDEX_SUFFIX = " Document Index.csv"
CACHE_NAME = ".transactions-cache.json"
CACHE_VERSION = 9      # 2: the index date drives the year, #29. 3: split decimals, empty brackets, #32. 4: sidebar bleed, neighbor descriptions. 5: dates checked against the period. 6: credits signed by their heading, #32. 7: scattered lines rebuilt, #32. 8: rebuilt by touching characters, not bands of height, #32. 9: a longer piece of a scattered row rebuilt with it, #32

# -- shapes -----------------------------------------------------------------------
_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE_RE = re.compile(
    r"(?P<num>\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)"
    r"|(?P<mdy>" + _MON + r"\s+\d{1,2}(?:,?\s+\d{4})?)"
    r"|(?P<dmy>\d{1,2}\s+" + _MON + r"(?:,?\s+\d{4})?)", re.I)
# The same shapes without group names, for embedding in other patterns.
_DATE_ANY = (r"(?:\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|" + _MON + r"\s+\d{1,2}(?:,?\s+\d{4})?|"
             r"\d{1,2}\s+" + _MON + r"(?:,?\s+\d{4})?)")
DATE_AT_START = re.compile(r"^\s*(" + _DATE_ANY + r")(?:\*|\s|$)", re.I)
# An amount as a statement prints one. 1,234.56 with optional $ and any of the
# ways a negative is shown: -1.00, $-1.00, 1.00-, (1.00), 1.00 CR, 1.00CR.
AMOUNT_TOKEN = re.compile(
    r"^(?P<open>\()?(?P<neg1>-)?\$?\s?(?P<neg2>-)?(?P<num>\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})"
    r"(?P<close>\))?(?P<neg3>-)?(?P<cr>\s?CR)?(?P<mark>[⧫*†‡])?$", re.I)
ZERO_TOKEN = re.compile(r"^\$?0(?:\.00)?$")        # a debit/credit column placeholder


def _fuzzy(phrase: str) -> str:
    """A pattern for a phrase that tolerates a stray space inside a word,
    which is how some PDFs come out ("Ending B alance", "Transact ion")."""
    words = [r"\s?".join(re.escape(ch) for ch in w) for w in phrase.split()]
    return r"\s+".join(words)


BALANCE_WORDS = re.compile(
    r"\b(?:" + "|".join(_fuzzy(w) for w in ("beginning", "previous", "opening", "starting", "ending", "new", "closing"))
    + r")\s+" + _fuzzy("balance") + r"\b|\b" + _fuzzy("balance forward") + r"\b", re.I)
# "APR" is the month as often as it is the rate. "FLEX PLAN TRANSFERRED APR
# PURCH" and "NYT DIGITAL APR 2025" are transactions, "PURCHASE APR 24.99%"
# is not, so APR followed by a day, a year or a word is left alone.
_APR = r"apr\b(?!\s*(?:\d{1,2}(?:[,/]|\s|$)|\d{4}\b|[A-Za-z]{3,}))"
NOT_A_TRANSACTION = re.compile(
    r"\b(total|subtotal|" + _fuzzy("balance") + r"|average daily|annual percentage|" + _APR + r"|interest rate|"
    r"minimum payment|payment due|due date|statement period|closing date|page \d)\b", re.I)
PERIOD_RE = re.compile(
    r"(?:statement\s+period|billing\s+period|opening\s*/\s*closing\s+dates?|period|for the period|from)\s*:?\s*"
    r"(" + _DATE_ANY + r")\s*(?:to|-|–|—|through|thru)\s*(" + _DATE_ANY + r")", re.I)
# The labels tolerate a stray space inside a word, which is how a line
# rebuilt from scattered characters reads ("Statement Clos ing Date09/13").
CLOSING_RE = re.compile(r"(?:" + "|".join(_fuzzy(w) for w in ("closing date", "statement date",
                                                              "statement closing date"))
                        + r"|as of)\s*:?\s*(" + _DATE_ANY + r")", re.I)
# A further date in the run that follows a closing date's label, after only
# a space or a range word.
DATE_RUN_RE = re.compile(r"\s*(?:(?:to|through|thru|-|–|—)\s*)?(" + _DATE_ANY + r")", re.I)
# A card statement that prints every amount unsigned tells a payment or a
# refund from a purchase only by the heading it sits under (Navy Federal's
# Visa, #32). The heading is a line of its own, and its section runs until
# its total, the next TRANSACTIONS heading, or another section's heading.
CREDITS_HEADING = re.compile(r"^\s*" + _fuzzy("payments and") + r"(?:\s+" + _fuzzy("other") + r")?\s+"
                             + _fuzzy("credits") + r"\s*$", re.I)
CREDITS_END = re.compile(r"^\s*(?:" + _fuzzy("total") + r"\b|" + _fuzzy("transactions") + r"\s*$|"
                         + "|".join(_fuzzy(w) + r"\b" for w in ("purchases", "fees", "interest charged",
                                                                  "cash advances", "balance transfers"))
                         + r")", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_amount_token(tok: str) -> Optional[float]:
    m = AMOUNT_TOKEN.match(tok.strip())
    if not m:
        return None
    v = float(m.group("num").replace(",", ""))
    neg = bool(m.group("neg1") or m.group("neg2") or m.group("neg3") or m.group("cr")
               or (m.group("open") and m.group("close")))
    return -v if neg else v


def parse_date(text: str, year_hint: Optional[int] = None,
               period_end: Optional[Tuple[int, int]] = None) -> Optional[str]:
    """ISO date from the shapes statements use. A date with no year takes
    the statement's year, and the year before it when the month is later
    than the period's end (a January statement listing December 28)."""
    m = DATE_RE.match(text.strip())
    if not m:
        return None
    try:
        if m.group("num"):
            parts = re.split(r"[/-]", m.group("num"))
            month, day = int(parts[0]), int(parts[1])
            year = int(parts[2]) if len(parts) == 3 else None
        elif m.group("mdy"):
            mon, rest = m.group("mdy").split(None, 1)
            month = _MONTHS[mon[:3].lower()]
            bits = re.findall(r"\d+", rest)
            day, year = int(bits[0]), (int(bits[1]) if len(bits) > 1 else None)
        else:
            day_s, mon, *rest = re.split(r"[\s,]+", m.group("dmy").strip())
            month, day = _MONTHS[mon[:3].lower()], int(day_s)
            year = int(rest[0]) if rest and rest[0].isdigit() else None
    except (KeyError, ValueError, IndexError):
        return None
    if year is not None and year < 100:
        year += 2000
    if year is None:
        if year_hint is None:
            return None
        year = year_hint
        if period_end and month > period_end[1]:
            year -= 1
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def split_trailing_amounts(text: str) -> Tuple[str, List[Optional[float]], List[str]]:
    """'DESC 58.21 0 $4,754.16' -> ('DESC', [58.21, 0.0, 4754.16]).
    Amounts are taken from the right while the tokens look like amounts.
    A bare 0 is a placeholder in a debit/credit column and is kept as 0."""
    tokens = text.split()
    amounts: List[Optional[float]] = []
    raw: List[str] = []
    while tokens:
        tok = tokens[-1]
        v = parse_amount_token(tok)
        if v is None and ZERO_TOKEN.match(tok) and amounts:
            v = 0.0
        if v is None and ZERO_TOKEN.match(tok) and not amounts and len(tokens) > 1 \
                and parse_amount_token(tokens[-2]) is not None:
            v = 0.0
        if v is None:
            # "$1,234.56 CR" and "1,689.00 -" arrive as two tokens
            if tok.upper() in ("CR", "-") and len(tokens) > 1 and parse_amount_token(tokens[-2]) is not None:
                v = -abs(parse_amount_token(tokens[-2]))
                tokens.pop()
            else:
                break
        amounts.insert(0, v)
        raw.insert(0, tokens.pop())
    return " ".join(tokens), amounts, raw


def transaction_line(line: str) -> Optional[dict]:
    """A date at the start, at least one amount at the end, something in
    between. Returns the raw pieces, or None."""
    m = DATE_AT_START.match(line)
    if not m:
        return None
    rest = line[m.end():].strip()
    # a second date (posting date) right after the first is common on cards
    m2 = DATE_AT_START.match(rest)
    if m2:
        rest = rest[m2.end():].strip()
    rest = _cut_sidebar_bleed(rest)
    desc, amounts, raw = split_trailing_amounts(rest)
    if not amounts:
        return None
    return {"date_text": m.group(1), "description": re.sub(r"\s+", " ", desc).strip(),
            "amounts": amounts, "tokens": raw}


_BARE_NUMBER = re.compile(r"^-?[\d,]+(?:\.\d+)?$")
# The first token of a rewards box: "4%", "purchases ........", "+$17.40".
_BOX_TOKEN = re.compile(r"^\d+%$|\.{4,}|^\+\$?\d")


def _strip_box(text: str) -> str:
    """A line with the rewards box's words glued on, minus the box. Cut at
    the first token that could only come from the box, a percentage on
    its own, dot leaders, or a plus-signed amount."""
    tokens = text.split()
    for i, tok in enumerate(tokens):
        if _BOX_TOKEN.search(tok):
            return " ".join(tokens[:i])
    return text
_AMOUNT_TAIL = re.compile(r"^(CR|-|0|\$?0\.00|[⧫*†‡])$", re.I)


def _cut_sidebar_bleed(rest: str) -> str:
    """A card statement prints a rewards or summary box beside the
    transaction list, and the PDF reader glues that box's words onto the
    transaction line it sits level with. "FLEX PLAN ... -$7,204.56 Earned
    This Period" then has no trailing amount and is dropped, and
    "... -$52.40 Year To Date : $1,106.58" hands over the box's number
    instead of the transaction's. Once an amount has been printed, the
    only things that belong after it on the line are more amounts and the
    marks that qualify them, so the line is cut at the first WORD that is
    neither. A bare number there (a share price, units, a rate) is not a
    bleed but a column this tool does not read, and the line is left as
    it was, which is to say dropped. Citi Costco statements are where the
    bleed was found."""
    tokens = rest.split()
    for i, tok in enumerate(tokens):
        if parse_amount_token(tok) is None:
            continue
        if i == 0:
            # "$120.00 ANNUAL MEMBERSHIP FEE": the amount came first and the
            # words after it are the description, unless they are the box
            # ("$47.30 purchases ........ +$17.40"), in which case the
            # merchant is on a neighboring line and the tail is dropped.
            tail = tokens[1:] if not any(_BOX_TOKEN.search(t) for t in tokens[1:]) else []
            return " ".join(tail + tokens[:1])
        for j in range(i + 1, len(tokens)):
            t = tokens[j]
            if parse_amount_token(t) is None and not _AMOUNT_TAIL.match(t):
                return rest if _BARE_NUMBER.match(t) else " ".join(tokens[:j])
        return rest
    return rest


def balance_line(line: str) -> Optional[Tuple[str, float]]:
    """('beginning'|'ending', value) when the line carries a balance label
    and an amount after it, else None. A card statement prints several of
    each, and a bank statement with two accounts prints a pair per account,
    so the caller decides which ones matter."""
    m = BALANCE_WORDS.search(line)
    if not m:
        return None
    after = line[m.end(): m.end() + 40].replace(":", " ").replace("=", " ")
    # pdfplumber sometimes splits a number across a space, "$1,719.3 3",
    # the same artifact _fuzzy tolerates in words. Left alone, the amount
    # does not parse and the NEXT amount in the window is taken, which on
    # a card summary line is the other balance (#32).
    after = re.sub(r"(\d)\.(\d)\s(\d)(?!\d)", r"\1.\2\3", after)
    for tok in after.split():
        v = parse_amount_token(tok)
        if v is not None:
            word = re.sub(r"\s+", "", m.group(0).lower())
            kind = "beginning" if word.startswith(("beginning", "previous", "opening", "starting", "balanceforward")) else "ending"
            return kind, v
    return None


def _days(iso: str) -> int:
    from datetime import date
    y, m, d = (int(x) for x in iso.split("-"))
    return date(y, m, d).toordinal()


def find_period(lines: List[str]) -> Tuple[Optional[str], Optional[str]]:
    """The statement period. The label and the dates are sometimes on
    separate lines, so each line is also tried joined with the next."""
    joined = [lines[i] + " " + (lines[i + 1] if i + 1 < len(lines) else "") for i in range(len(lines))]
    for line in joined:
        m = PERIOD_RE.search(line)
        if m:
            a, b = parse_date(m.group(1)), parse_date(m.group(2))
            if a and b:
                return a, b
    for line in joined:
        m = CLOSING_RE.search(line)
        if m:
            # The latest date of the run that starts right after the label,
            # not the first. "Opening/Closing Date 07/27/26 - 08/26/26" put
            # the OPENING date here, and every transaction in the closing
            # month was then dated a year early (#29). Nor the latest date
            # anywhere on the line, which took the due date printed on the
            # line after a closing date (#32).
            run, at = [m.group(1)], m.end()
            more = DATE_RUN_RE.match(line, at)
            while more:
                run.append(more.group(1))
                more = DATE_RUN_RE.match(line, more.end())
            dates = [d for d in (parse_date(x) for x in run) if d]
            if dates:
                return None, max(dates)
    return None, None


def _is_summary_line(desc: str) -> bool:
    """A dated line that is a total or a balance, not a transaction. A
    balance word with a merchant's worth of text after it is a merchant:
    "NEW BALANCE *0019 ANNAPOLIS MD" is a shoe store, "Ending balance" and
    "Beginning balance for period" are not."""
    m = NOT_A_TRANSACTION.search(desc)
    if not m:
        return False
    if re.sub(r"\s+", "", m.group(0)).lower() == "balance":
        return len(desc[m.end():].split()) <= 2
    return True


def read_transactions(lines: List[str], year_hint: Optional[int] = None,
                      period_end: Optional[Tuple[int, int]] = None) -> List[dict]:
    """Every line that has the shape of a transaction, with its line index."""
    out = []
    for i, line in enumerate(lines):
        t = transaction_line(line)
        if not t:
            continue
        if not t["description"]:
            # "02/10 02/10 $6.50" with the merchant on the line before or
            # after, where the PDF reader put a wrapped or offset name. A
            # neighbor that is itself a transaction, blank, a total, or
            # begins with a number is not it: an insurance summary
            # interleaves "10/20/25 212.40" with the insured street address.
            for j in (i - 1, i + 1):
                if not (0 <= j < len(lines)):
                    continue
                cand = _strip_box(re.sub(r"\s+", " ", lines[j]).strip())
                if not cand or cand[0].isdigit() or transaction_line(lines[j]) \
                        or DATE_AT_START.match(cand) or _is_summary_line(cand):
                    continue
                t["description"] = cand
                break
            if not t["description"]:
                continue
        if _is_summary_line(t["description"]):
            continue
        d = parse_date(t["date_text"], year_hint, period_end)
        if not d:
            continue
        t["date"] = d
        t["line"] = i
        out.append(t)
    return out


def _signs_from_balance(txns: List[dict], beginning: Optional[float]) -> Optional[List[float]]:
    """When the last amount on every line is a running balance, each
    transaction's signed amount is the change in that balance. Returns the
    signed amounts, or None when the column does not behave like a balance,
    which is decided by every delta matching an amount printed on its line."""
    if not txns or any(len(t["amounts"]) < 2 for t in txns):
        return None
    prev = beginning
    signed = []
    for t in txns:
        bal = t["amounts"][-1]
        others = [abs(a) for a in t["amounts"][:-1] if a is not None and abs(a) > 0]
        if prev is None:
            if not others:
                return None
            amt = others[0]
        else:
            amt = round(bal - prev, 2)
            printed_zero = any(a == 0 for a in t["amounts"][:-1])
            if amt == 0 and printed_zero:
                pass                                    # a $0.00 line, a prenote say
            elif not others or not any(abs(abs(amt) - o) < 0.005 for o in others):
                return None
        signed.append(amt)
        prev = bal
    return signed


def _one_amount(amounts: List[Optional[float]], tokens: Optional[List[str]] = None) -> float:
    """Several amounts and no balance column. A debit/credit pair with a 0
    placeholder is the non-zero one, with the debit made negative when it
    is the first of the two. A last amount that carries the currency sign
    or a minus is the amount and the earlier ones are part of the
    description (a foreign charge prints "1,642.45 -$1,642.45"). With three
    or more, quantity and price come before the amount. Otherwise the first."""
    real = [a for a in amounts if a]
    first_two = amounts[:2]
    if len(amounts) >= 2 and sum(1 for a in first_two if a) == 1 and any(a == 0 for a in first_two):
        v = next(a for a in first_two if a)
        return -abs(v) if first_two[0] else abs(v)
    if tokens and len(tokens) >= 2 and re.search(r"[$(-]|CR$", tokens[-1], re.I)             and not re.search(r"[$(-]|CR$", tokens[0], re.I):
        return amounts[-1] or 0.0
    if tokens and len(tokens) >= 2 and all("$" in tok for tok in tokens):
        return amounts[-1] or 0.0       # price and amount both in dollars, the amount is last
    if len(amounts) >= 3:
        return amounts[-1] or 0.0
    return real[0] if real else 0.0


def credit_rows(lines: List[str]) -> set:
    """The indexes of the lines that sit under a PAYMENTS AND CREDITS
    heading, from the heading to its total or the next heading. A section
    the page break cut carries on when the heading is printed again."""
    out, inside = set(), False
    for i, line in enumerate(lines):
        if CREDITS_HEADING.match(line):
            inside = True
            continue
        if inside and CREDITS_END.match(line):
            inside = False
            continue
        if inside:
            out.add(i)
    return out


def _signs_from_headings(txns: List[dict]) -> Optional[List[float]]:
    """Signed amounts for a card statement that prints none, a row under a
    PAYMENTS AND CREDITS heading taken off the balance and every other row
    added to it. None unless the statement is that kind, every amount
    printed unsigned and at least one row under the heading."""
    if not any(t.get("under_credits") for t in txns):
        return None
    if any(a is not None and a < 0 for t in txns for a in t["amounts"]):
        return None
    printed = [t["amounts"][0] if len(t["amounts"]) == 1 else _one_amount(t["amounts"], t.get("tokens"))
               for t in txns]
    return [-abs(a) if t.get("under_credits") else abs(a) for t, a in zip(txns, printed)]


def _reconcile(txns: List[dict], begins: List[float], ends: List[float]) -> dict:
    """Signed amounts for these transactions and whether they add up, from
    the candidate balances. Tries a running balance column first, then the
    amounts as printed against every begin/end pair, then, for a card that
    prints no signs, the signs its headings give (_signs_from_headings),
    which count only when they add up to the cent."""
    if not txns:
        if begins and ends and any(abs(b - e) < 0.005 for b in begins for e in ends):
            return {"signed": [], "beginning": begins[0], "ending": ends[-1], "balances": [],
                    "status": "reconciled, no transactions"}
        return {"signed": [], "beginning": begins[0] if begins else None,
                "ending": ends[-1] if ends else None, "balances": [],
                "status": "no transactions found" if (begins or ends) else "no balances printed"}
    for b in (begins or [None]):
        s = _signs_from_balance(txns, b)
        if s is not None:
            last = txns[-1]["amounts"][-1]
            if not ends or any(abs(last - e) < 0.005 for e in ends):
                return {"signed": s, "beginning": b, "ending": last,
                        "balances": [t["amounts"][-1] for t in txns], "status": "reconciled, balance column"}
    printed = [t["amounts"][0] if len(t["amounts"]) == 1 else _one_amount(t["amounts"], t.get("tokens")) for t in txns]
    total = round(sum(printed), 2)
    for b in begins:
        for e in ends:
            if abs(round(b + total, 2) - e) < 0.005:
                return {"signed": printed, "beginning": b, "ending": e, "balances": [],
                        "status": "reconciled, signed amounts"}
    headed = _signs_from_headings(txns)
    if headed is not None:
        headed_total = round(sum(headed), 2)
        for b in begins:
            for e in ends:
                if abs(round(b + headed_total, 2) - e) < 0.005:
                    return {"signed": headed, "beginning": b, "ending": e, "balances": [],
                            "status": "reconciled, signs from the statement's headings"}
    out = {"signed": printed, "beginning": None, "ending": None, "balances": []}
    if begins and ends:
        out["beginning"], out["ending"] = begins[-1], ends[-1]
        out["status"] = "not reconciled, off by %s" % format(round(ends[-1] - (begins[-1] + total), 2), ",.2f")
    elif ends:
        out["ending"], out["status"] = ends[-1], "no beginning balance printed"
    elif begins:
        out["beginning"], out["status"] = begins[0], "no ending balance printed"
    else:
        out["status"] = "no balances printed"
    return out


def parse_statement(lines: List[str], doc_date: Optional[str] = None) -> dict:
    """Everything the export needs from one statement's text lines.

    `doc_date` is the statement date the app recorded in its index when it
    downloaded the file, and when given it is what the year of an undated
    transaction line is taken from. The period read off the text is kept
    for the sheet, and a disagreement between the two is said in the
    status rather than trusted silently.

    A statement is read as sections first. A bank statement that covers a
    checking and a savings account prints a beginning balance, the
    transactions, and an ending balance for each in turn, and each has to
    add up on its own. When the balance lines do not bracket the
    transactions that way, which is how a card statement prints its
    summary up front, the whole statement is one section and every printed
    balance is a candidate.
    """
    start, end = find_period(lines)
    note = ""
    anchor = end
    if doc_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc_date):
        if end and abs(_days(doc_date) - _days(end)) > 45:
            note = f", the text's period end {end} disagrees with the index date {doc_date}, the index date was used"
        anchor = doc_date
    year_hint = int(anchor[:4]) if anchor else None
    end_ym = (int(anchor[:4]), int(anchor[5:7])) if anchor else None
    txns = read_transactions(lines, year_hint, end_ym)
    credits = credit_rows(lines)
    for t in txns:
        t["under_credits"] = t["line"] in credits
    marks = []                               # (line index, kind, value)
    read = {t["line"] for t in txns}
    for i, line in enumerate(lines):
        if i in read:
            # "11/20 NEW BALANCE *4410 $31.48" is a shoe store, and it was
            # taken as the statement's ending balance.
            continue
        b = balance_line(line)
        if b:
            marks.append((i, b[0], b[1]))

    sections = _bracketed_sections(txns, marks)
    if sections is None:
        begins = [v for _, k, v in marks if k == "beginning"]
        ends = [v for _, k, v in marks if k == "ending"]
        sections = [dict(_reconcile(txns, begins, ends), txns=txns)]

    all_txns = []
    for n, sec in enumerate(sections, start=1):
        for t, amt in zip(sec["txns"], sec["signed"]):
            t["amount"] = amt
            t["section"] = n
        for t, bal in zip(sec["txns"], sec.get("balances") or []):
            t["balance"] = bal
        for t in sec["txns"]:
            t.setdefault("balance", None)
            all_txns.append(t)
    statuses = [s["status"] for s in sections]
    outside = [s for s in statuses if s.endswith("outside the balance brackets")]
    proper = [s for s in statuses if not s.endswith("outside the balance brackets")]
    if len(sections) == 1:
        status = statuses[0]
    elif all(s.startswith("reconciled") for s in proper):
        status = "reconciled, %d section%s" % (len(proper), "" if len(proper) == 1 else "s")
        if outside:
            status += ", " + outside[0]
    else:
        bad = [f"section {i}: {s}" for i, s in enumerate(statuses, start=1) if not s.startswith("reconciled")]
        status = "; ".join(bad)
    # A bracket that closed around nothing while every real transaction sat
    # outside it "reconciled" trivially, and the word led the status. That
    # is the one case the quality signal must be loudest (#32).
    bracketed = sum(len(s["txns"]) for s in sections if not s["status"].endswith("outside the balance brackets"))
    leftover = sum(len(s["txns"]) for s in sections if s["status"].endswith("outside the balance brackets"))
    if bracketed == 0 and leftover:
        status = "not reconciled, %d transaction(s) outside the balance brackets" % leftover
    # Whether these transactions are even dated inside this statement.
    # Reconciliation cannot tell, because it only weighs amounts against
    # balances, and five statements once read "reconciled, signed amounts"
    # with every date a year out (#29).
    astray = dates_outside_period(all_txns, start, end)
    if astray:
        if len(astray) == len(all_txns):
            status = ("not reconciled, every transaction is dated outside "
                      "%s to %s" % (start, end))
        else:
            status += ", %d transaction(s) dated outside %s to %s" % (
                len(astray), start, end)
    status += note
    return {"period_start": start, "period_end": end,
            "outside_period": len(astray),
            "beginning": next((s["beginning"] for s in sections if s["beginning"] is not None), None),
            "ending": next((s["ending"] for s in reversed(sections) if s["ending"] is not None), None),
            "sections": [{"beginning": s["beginning"], "ending": s["ending"], "status": s["status"],
                          "transactions": len(s["txns"]),
                          "sum": round(sum(s["signed"]), 2)} for s in sections],
            "transactions": all_txns, "status": status,
            "sum": round(sum(t["amount"] for t in all_txns), 2)}


# How far outside its own period a transaction may be dated before it is
# worth saying so. A card posts a purchase a day or two after the close,
# and a statement sometimes carries the previous payment, so a few days
# either side is ordinary. A year is not.
PERIOD_SLACK_DAYS = 5


def dates_outside_period(txns, start, end):
    """The transactions dated outside this statement's own period.

    Reconciliation says whether the amounts add up. It has nothing to say
    about the dates, so five Chase statements once reported "reconciled,
    signed amounts" with every transaction dated a year early (#29). This
    is the question nobody was asking.
    """
    if not (start and end) or not txns:
        return []
    try:
        from datetime import date, timedelta
        first = date.fromisoformat(start) - timedelta(days=PERIOD_SLACK_DAYS)
        last = date.fromisoformat(end) + timedelta(days=PERIOD_SLACK_DAYS)
    except ValueError:
        return []
    out = []
    for t in txns:
        try:
            when = date.fromisoformat(t.get("date") or "")
        except ValueError:
            continue
        if when < first or when > last:
            out.append(t)
    return out


def _bracketed_sections(txns: List[dict], marks: List[tuple]) -> Optional[List[dict]]:
    """Sections where a beginning balance line comes before the transactions
    and an ending balance line after them. None when the statement is not
    laid out that way, or when any section fails to reconcile on its own,
    since a wrong split is worse than no split."""
    begins = [(i, v) for i, k, v in marks if k == "beginning"]
    if not begins:
        return None
    ends = [(i, v) for i, k, v in marks if k == "ending"]
    sections = []
    for n, (bi, bv) in enumerate(begins):
        next_b = begins[n + 1][0] if n + 1 < len(begins) else float("inf")
        e = next(((ei, ev) for ei, ev in ends if bi < ei < next_b), None)
        if e is None:
            return None
        inside = [t for t in txns if bi < t["line"] < e[0]]
        r = _reconcile(inside, [bv], [e[1]])
        if not r["status"].startswith("reconciled"):
            return None
        sections.append(dict(r, txns=inside))
    placed = {id(t) for s in sections for t in s["txns"]}
    leftovers = [t for t in txns if id(t) not in placed]
    if leftovers:
        # A dated line between the sections, a check-image caption or a
        # note, is kept as a row but takes no part in any reconciliation.
        r = _reconcile(leftovers, [], [])
        r["status"] = "%d line(s) outside the balance brackets" % len(leftovers)
        sections.append(dict(r, txns=leftovers))
    return sections


# -- PDFs, the index, the cache --------------------------------------------------

# A page that comes out with this many lines of one or two characters has
# a block whose characters sit at jittered heights, and pdfplumber breaks
# each of its lines into a column of single characters. A Navy Federal Visa
# statement's summary box did, and its closing date was lost with it (#32).
SCATTER_MIN = 20
# A character continues a rebuilt line when it starts no further right of
# the line's last character than this many of that last character's
# widths, a word space and some.
JOIN_WIDTHS = 3.0
# Nor when it overlaps that last character by more than this many of the
# last character's widths, since two letters of one line hardly overlap,
# and a letter of the line below set under it does.
JOIN_OVERLAP = 0.25
# Nor when it sits further than this many of its own heights from the
# line's average height. Of the lines it could continue, it takes the one
# nearest its height. Bands of height alone cut the closing date's label in
# two when its characters drifted more than 4pt apart (#32).
JOIN_HEIGHTS = 0.75
# Pieces of one row, such as a label and a value printed well to its
# right, are read as one line when their average heights are within this
# many of a character's heights.
ROW_HEIGHTS = 0.5
# A piece of fewer characters has no average height to trust. The start of
# a line is one, when its second character drifted nearer the line below,
# and its characters go to the row nearest their height instead.
SURE_CHARS = 3
# A character's height when pdfplumber gives none.
CHAR_HEIGHT_PT = 8.0
# A longer piece is rebuilt with the scattered ones when it sits within this
# many points of at least this many of them, so it is one of their row.
ROW_JOIN_PT = 1.0
ROW_JOIN_MIN = 2


def _height(c: dict) -> float:
    h = c.get("size") or c.get("height") or 0.0
    return float(h) if h > 0 else CHAR_HEIGHT_PT


def _mean_top(piece: List[dict]) -> float:
    return sum(c["top"] for c in piece) / len(piece)


def _rows(pieces: List[List[dict]]) -> List[List[dict]]:
    """Pieces whose average heights are close, read as one row. A piece
    joins the highest row begun within reach above it."""
    rows: List[List[dict]] = []
    firsts: List[float] = []  # the average height of each row's first piece, rising
    for piece in sorted(pieces, key=_mean_top):
        top = _mean_top(piece)
        n = bisect.bisect_left(firsts, top - ROW_HEIGHTS * _height(piece[0]))
        if n < len(rows):
            rows[n].extend(piece)
        else:
            rows.append(list(piece))
            firsts.append(top)
    return rows


def _band_lines(chars: List[dict]) -> List[Tuple[float, str]]:
    """Characters put back into lines, each read left to right, a space
    where the gap is wider than a quarter of a character. Taken left to
    right, each character continues the line it touches that sits nearest
    its height, so a line holds together while each of its characters sits
    within three quarters of a character's height of the line's average.
    A column whose lines fall between the rows of the one beside it stays
    apart. Pieces of one row are then read as one line, a column at the
    same height included, as pdfplumber reads it. Returns (top, text) for
    each line."""
    pieces: List[List[dict]] = []
    tops: List[float] = []  # each piece's tops summed, for its average
    open_: List[int] = []  # the pieces a later character may still reach
    for c in sorted(chars, key=lambda c: (c["x0"], c["top"])):
        best, best_d, still = None, None, []
        for n in open_:
            last = pieces[n][-1]
            width = max(last["x1"] - last["x0"], 1.0)
            gap = c["x0"] - last["x1"]
            if gap > JOIN_WIDTHS * width:
                # Characters come left to right, so none later reaches it.
                continue
            still.append(n)
            if gap < -JOIN_OVERLAP * width:
                continue
            d = abs(c["top"] - tops[n] / len(pieces[n]))
            if d <= JOIN_HEIGHTS * _height(c) and (best_d is None or d < best_d):
                best, best_d = n, d
        open_ = still
        if best is None:
            pieces.append([c])
            tops.append(c["top"])
            open_.append(len(pieces) - 1)
        else:
            pieces[best].append(c)
            tops[best] += c["top"]
    rows = _rows([p for p in pieces if len(p) >= SURE_CHARS])
    centers = [_mean_top(row) for row in rows]
    loose: List[List[dict]] = []
    for c in (c for p in pieces if len(p) < SURE_CHARS for c in p):
        d, n = min(((abs(c["top"] - top), n) for n, top in enumerate(centers)), default=(None, None))
        if d is not None and d <= JOIN_HEIGHTS * _height(c):
            rows[n].append(c)
        else:
            loose.append([c])
    return [_band_text(row) for row in rows + _rows(loose)]


def _band_text(band: List[dict]) -> Tuple[float, str]:
    text, prev = "", None
    for c in sorted(band, key=lambda c: c["x0"]):
        if prev is not None and c["x0"] - prev["x1"] > max(1.0, 0.25 * (prev["x1"] - prev["x0"])):
            text += " "
        text += c.get("text", "")
        prev = c
    return min(c["top"] for c in band), re.sub(r"\s+", " ", text).strip()


def page_lines(text_lines: List[dict]) -> List[str]:
    """A page's lines as pdfplumber read them, with any block it scattered
    into single characters rebuilt from those characters. Every line it
    read whole is kept exactly as it was, and the rebuilt ones are put
    back in their place by height."""
    short = {i for i, tl in enumerate(text_lines) if len((tl.get("text") or "").strip()) <= 2}
    if len(short) < SCATTER_MIN:
        return [tl["text"] for tl in text_lines]
    # A longer piece cut from a scattered row sits at the very height of the
    # single characters beside it. Kept as a line of its own, it sorted ahead
    # of the row it was cut from, as "i ng Date" did on a Navy Federal Visa,
    # and the label lost its date (#32, found by @dertbv). It is rebuilt with
    # them.
    tops = [text_lines[i]["top"] for i in short]
    joined = {i for i, tl in enumerate(text_lines) if i not in short
              and sum(1 for t in tops if abs(tl["top"] - t) <= ROW_JOIN_PT) >= ROW_JOIN_MIN}
    group = short | joined
    chars = [c for i in sorted(group) for c in (text_lines[i].get("chars") or [])]
    if not chars:
        # Its characters did not come, so nothing can be rebuilt, and every
        # line is kept as read rather than lost.
        return [tl["text"] for tl in text_lines]
    kept = [(tl["top"], n, tl["text"]) for n, tl in enumerate(text_lines) if n not in group]
    rebuilt = [(top, len(text_lines) + n, txt) for n, (top, txt) in enumerate(_band_lines(chars))]
    return [txt for _, _, txt in sorted(kept + rebuilt)]


def pdf_lines(path: Path) -> List[str]:
    """A statement's lines, every page's, as pdfplumber reads them.

    pdfplumber reads the PDF in PaperPull's PDF reader process and not here,
    held to the time and memory a PDF is given (paperpull_core.pdf_reader),
    since a PDF can be made to keep a reader busy for good or to fill the
    memory, and pdfplumber bounds neither. A page's characters come back
    only where they may be needed, on a page with enough lines of one or two
    characters to be a scattered block (page_lines). Raises pdf_reader.Unread
    when the PDF could not be read or was refused for a limit."""
    lines: List[str] = []
    for page in pdf_reader.plumbed(path, chars_when=SCATTER_MIN):
        if "lines" not in page:
            # pdfplumber could not read this page's lines, and gave its text.
            lines.extend((page.get("text") or "").splitlines())
            continue
        try:
            lines.extend(whole_json(page_lines(page["lines"])))
        except Exception:
            lines.extend(tl.get("text") or "" for tl in page["lines"])
    return [l for l in lines if l.strip()]


def find_indexes(root: Path) -> List[Tuple[str, Path]]:
    found = []
    if not root.is_dir():
        return found
    for folder in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        for f in sorted(folder.glob("*" + INDEX_SUFFIX)):
            found.append((f.name[:-len(INDEX_SUFFIX)], f))
    return found


def pdf_path(index: Path, row: dict) -> Path:
    """Where the row's PDF is. An install whose output_dir is "." (every
    one the control panel creates) records the path relative to its own
    folder, and this tool runs from somewhere else, so a relative path is
    taken from the index's folder, never from the working directory."""
    p = Path(row.get("PDF Full Path") or "")
    if p.is_absolute() or not str(p):
        return p
    return index.parent / p


def statement_name(index: Path, pdf: Path) -> str:
    """A statement as the spreadsheet names it. Its file is read by the full
    path its index row gives (pdf_path), and a person reads it by its name,
    with the folders a naming pattern filed it in inside the folder of its
    kind, "Chase/2026/2026-01-31 Chase Statement.pdf" (#101), since a
    pattern's folders can hold two files of one name. A file in the folder
    of its kind is its name alone, as it always was. A statement moved to
    the account's documents folder (#102) is named from inside that folder
    the same way, each documents folder its documents went to being
    written down beside the index, in documents-folders.json. One the Move
    filed without kind folders (#201), written down in
    documents-folders-flat.json, has a pattern's folders at its first
    level, so each of them is kept in the name."""
    def listed(name: str) -> List[Path]:
        try:
            items = json.loads(shared_folder.read_text(index.parent / name))
            return [Path(p) for p in items if isinstance(p, str) and Path(p).is_absolute()]
        except (OSError, ValueError, TypeError):
            return []

    roots = [index.parent] + listed("documents-folders.json")
    flat = {os.path.normcase(str(p)) for p in listed("documents-folders-flat.json")}
    for root in sorted(roots, key=lambda p: len(str(p)), reverse=True):
        try:
            parts = pdf.relative_to(root).parts
        except ValueError:
            continue
        if os.path.normcase(str(root)) in flat:
            return "/".join(parts)
        return "/".join(parts[1:]) if len(parts) > 2 else pdf.name
    return pdf.name


def providers(root: Path) -> List[dict]:
    """Statement archives with at least one PDF on disk."""
    out: "OrderedDict[str, dict]" = OrderedDict()
    for prov, f in find_indexes(root):
        rows = _index_rows(f)
        on_disk = sum(1 for r in rows if shared_folder.file_there(pdf_path(f, r)))
        if not on_disk:
            continue
        e = out.setdefault(prov, {"provider": prov, "folders": [], "pdfs": 0})
        e["folders"].append(f.parent.name)
        e["pdfs"] += on_disk
    return list(out.values())


def _index_rows(path: Path) -> List[dict]:
    """The document index's rows as the app wrote them, each quote it put in
    front of a value that starts like a formula taken off again, so a file
    name reads as the file is named."""
    # A plain file of its own, never a pipe, and on PaperPull Server never
    # read through a link, whose file would land in the spreadsheet.
    with io.StringIO(shared_folder.read_text(path, "utf-8-sig"), newline="") as fh:
        return [read_stored_row(r) for r in csv.DictReader(fh)]


# -- the accounts of a provider (#404) --------------------------------------------

# What the statements with no account recorded go by, so they can be chosen
# too, and are never left out unsaid.
NOT_RECORDED = "No account recorded"


def _records(path: Path) -> dict:
    """One of an app's record files, {} when it is not there or cannot be
    read, whose statements then have no account recorded."""
    try:
        data = whole_json(json.loads(shared_folder.read_text(path, "utf-8-sig")))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _same_folder_key(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _aliases(root: Path) -> Dict[str, dict]:
    """The account_aliases of each folder of records under root. A second
    person's config is beside the first's and names their folder in its
    output_dir, so every config is read for the folder it names. A map a
    run would refuse is not used here either."""
    out: Dict[str, dict] = {}
    for folder in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        for config in [folder / "config.json"] + sorted(folder.glob("config.*.json")):
            if is_example(config):
                continue
            settings = _records(config)
            where = settings.get("output_dir")
            if not isinstance(where, str) or not where:
                continue
            aliases, _, _ = naming.read_account_aliases(settings.get(naming.ALIASES_KEY))
            out.setdefault(_same_folder_key(folder / with_home(where)), aliases)
    return out


def _filed(root: Path, indexes: List[Tuple[str, Path]]) -> Tuple[List[dict], Dict[Path, list]]:
    """The accounts one provider's statements on disk belong to, and each
    index's rows, each with the accounts it belongs to.

    An account is told by the folder its records are in and the name its
    site gives it, so two people's accounts of one name are two. Its label
    is the name PaperPull shows, with the folder added when the provider has
    more than one, and with the site's name when an alias alone would read
    like another account. No two labels are the same."""
    aliases = _aliases(root)
    accounts: Dict[tuple, dict] = {}
    filed: Dict[Path, list] = {}
    folders = {index.parent for _, index in indexes}
    for _, index in indexes:
        home = index.parent
        rows = _index_rows(index)

        def placed(raw) -> str:
            return str(pdf_path(index, {"PDF Full Path": raw})) if isinstance(raw, str) and raw else ""

        stores = []
        for name in ("progress.json", "discovery.json"):
            stores.append({k: dict(r, pdf_path=placed(r.get("pdf_path")))
                           for k, r in _records(home / name).items() if isinstance(r, dict)})
        named = accounts_of_rows(stores[0], stores[1], [
            dict(row, **{"PDF Full Path": placed(row.get("PDF Full Path"))}) for row in rows])
        filed[index] = []
        for row, sites in zip(rows, named):
            keys = [(home, site) for site in sorted(sites or {""})]
            filed[index].append((row, keys))
            if not shared_folder.file_there(pdf_path(index, row)):
                continue
            for key in keys:
                site = key[1]
                shown = naming.alias_of(site, aliases.get(_same_folder_key(home), {}))
                entry = accounts.setdefault(key, {
                    "key": key, "site": site, "shown": one_line(shown or NOT_RECORDED), "pdfs": 0})
                entry["pdfs"] += 1
    listed = sorted(accounts.values(), key=lambda a: (
        not a["site"], a["shown"].casefold(), a["site"], str(a["key"][0])))
    for a in listed:
        a["label"] = a["shown"] + (", " + one_line(a["key"][0].name) if len(folders) > 1 else "")
    said = [a["label"] for a in listed]
    for a in listed:
        if said.count(a["label"]) > 1 and a["site"] and one_line(a["site"]) != a["shown"]:
            a["label"] += " (%s)" % one_line(a["site"])
    taken: set = set()
    for a in listed:
        label, n = a["label"], 2
        while a["label"] in taken:
            a["label"], n = "%s (%d)" % (label, n), n + 1
        taken.add(a["label"])
    return listed, filed


def provider_accounts(root: Path, provider: str) -> List[dict]:
    """The accounts of a provider an export can be made for, by label, each
    with how many of its statement PDFs are on disk."""
    indexes = [(p, f) for p, f in find_indexes(root) if p.lower() == provider.lower()]
    return [{"account": a["label"], "pdfs": a["pdfs"], "recorded": bool(a["site"])}
            for a in _filed(root, indexes)[0]]


def choose(names: List[str], accounts: List[dict], provider: str) -> List[dict]:
    """The accounts `names` name, by label, or by the name shown or the
    site's where that is one account alone, capitals as typed first. A name
    that is none of them, or more than one, is refused, so no account is
    ever left out of a file, or put in one, by a guess."""
    if not accounts:
        raise RuntimeError("No statement PDFs are on disk for %s, so there is no account to choose."
                           % one_line(provider))
    there = "Accounts at %s: %s." % (one_line(provider), "; ".join(a["label"] for a in accounts))
    chosen = []
    for name in names:
        found: List[dict] = []
        for fold in (str, str.casefold):
            for field in ("label", "shown", "site"):
                found = found or [a for a in accounts if a[field]
                                  and fold(a[field]) == fold(name.strip())]
        if len(found) != 1:
            raise RuntimeError("%s is %s. Nothing was written. %s" % (
                one_line(name.strip()) or "An empty name",
                "more than one account, so name one as it is listed here" if found
                else "not an account with statements on disk", there))
        if found[0] not in chosen:
            chosen.append(found[0])
    return [a for a in accounts if a in chosen]


def _many(n: int, one: str) -> str:
    return "%d %s%s" % (n, one, "" if n == 1 else "s")


def _holds(provider: str, accounts: List[dict], chosen: List[dict], counted: Dict[tuple, dict],
           others: Dict[tuple, int], missing: int) -> List[str]:
    """What a file of chosen accounts holds and leaves out, a sentence each."""
    known = sum(1 for a in chosen if a["site"])
    said = ["This file holds %d of %s at %s." % (
        known, _many(sum(1 for a in accounts if a["site"]), "account"), one_line(provider)) if known
        else "This file holds only the statements at %s with no account recorded." % one_line(provider)]
    for a in chosen:
        c = counted[a["key"]]
        line = "%s: %s from %s" % (a["label"], _many(c["transactions"], "transaction"),
                                   _many(c["statements"], "statement"))
        if c["unread"]:
            line += ", %d of which could not be read" % c["unread"]
        said.append(line + ".")
    left = [a for a in accounts if a not in chosen]
    for a in left:
        if others.get(a["key"]):
            said.append("%s of these also cover%s %s, so its transactions there are in this file too." % (
                _many(others[a["key"]], "statement"), "s" if others[a["key"]] == 1 else "", a["label"]))
    if missing:
        said.append("%s of these accounts %s not on disk, so not in this file." % (
            _many(missing, "statement"), "is" if missing == 1 else "are"))
    named = [a["label"] for a in left if a["site"]]
    if named:
        said.append("Left out: %s." % "; ".join(named))
    unknown = sum(a["pdfs"] for a in left if not a["site"])
    if unknown:
        said.append("Also left out: %s with no account recorded, which may belong to any of them."
                    % _many(unknown, "statement"))
    return said


def _named_for(chosen: List[dict], accounts: List[dict]) -> str:
    """The chosen accounts as a file name says them, so a file of some
    accounts never replaces the one of them all, nor one of other accounts.

    A name that does not say the choice in full, or that another choice
    could read as, ends in a short hash of the accounts themselves. That is
    a name cut to fit or with a character no file name holds, a label with
    a comma of its own, and one that differs from another account's only in
    its capitals, which Windows and a Mac take for one file. The hash is of
    each account's folder and its site's name for it, so the same choice
    has the same name each time."""
    names = ", ".join(a["label"] for a in chosen)
    said = sanitize_component(names, 80)
    folded = [a["label"].casefold() for a in accounts]
    if said == names and not any(", " in a["label"] or folded.count(a["label"].casefold()) > 1 for a in chosen):
        return said
    if len(chosen) > 1 and len(names) > 80:
        said = "%s and %d more" % (sanitize_component(chosen[0]["label"], 50), len(chosen) - 1)
    keys = json.dumps(sorted([a["key"][0].name, a["key"][1]] for a in chosen))
    return "%s %s" % (sanitize_component(said, 69), hashlib.sha256(keys.encode("ascii")).hexdigest()[:10])


class Cache:
    def __init__(self, root: Path):
        self.path = root / CACHE_NAME
        self.data: dict = {}
        try:
            raw = json.loads(shared_folder.read_text(self.path))
            if raw.get("version") == CACHE_VERSION:
                # Each file's path is kept exactly as the disk gave it, and
                # what was read from it is made whole, as pdf_lines reads it.
                self.data = {k: whole_json(v) for k, v in raw.get("files", {}).items()}
        except Exception:
            self.data = {}
        self.dirty = False

    def key(self, p: Path) -> str:
        st = p.stat()
        return f"{p}|{st.st_size}|{int(st.st_mtime)}"

    def get(self, p: Path):
        return self.data.get(self.key(p))

    def put(self, p: Path, value) -> None:
        self.data[self.key(p)] = value
        self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        # A new file of its own moved into place, where a fixed .tmp name
        # was one someone on the share could leave a link at.
        shared_folder.write_whole(self.path, json.dumps({"version": CACHE_VERSION,
                                                         "files": self.data}))


# -- the export -------------------------------------------------------------------

TXN_COLUMNS = ["Provider", "Account", "Date", "Description", "Amount", "Balance",
               "Statement Date", "Statement", "Reconciled"]
STMT_COLUMNS = ["Provider", "Account", "Statement Date", "Statement", "Period Start", "Period End",
                "Beginning Balance", "Ending Balance", "Transactions", "Sum of Amounts", "Status"]
ACCOUNT_COLUMNS = ["Provider", "Account", "In This File", "Statements", "Statements On Disk"]


def export(root: Path, out: Optional[Path] = None, provider: Optional[str] = None,
           as_csv: bool = False, log=print, accounts: Optional[List[str]] = None) -> dict:
    """Every statement's transactions in one file, of one provider when it
    is named, and of `accounts` of that provider alone when any are."""
    if accounts and not provider:
        raise RuntimeError("Accounts are chosen at one provider, so name the provider too.")
    try:
        import pdfplumber  # noqa: F401
    except ImportError:
        raise RuntimeError("pdfplumber is not installed. `pip install pdfplumber` in the panel's "
                           "environment, then build again.")
    indexes = find_indexes(root)
    if provider:
        indexes = [(p, f) for p, f in indexes if p.lower() == provider.lower()]
        if indexes:
            provider = indexes[0][0]
    there: List[dict] = []
    chosen: List[dict] = []
    filed: Dict[Path, list] = {}
    if accounts:
        there, filed = _filed(root, indexes)
        chosen = choose(accounts, there, provider)
    picked = {a["key"] for a in chosen}
    label_of = {a["key"]: a["label"] for a in there}
    counted = {key: {"statements": 0, "transactions": 0, "unread": 0} for key in picked}
    others: Dict[tuple, int] = {}
    cache = Cache(root)
    txn_rows: List[dict] = []
    stmt_rows: List[dict] = []
    per_provider: Dict[str, int] = {}
    read = missing = 0
    for prov, index in indexes:
        for row, keys in filed.get(index) or [(r, []) for r in _index_rows(index)]:
            if picked and not picked.intersection(keys):
                continue
            p = pdf_path(index, row)
            if not shared_folder.file_there(p):
                missing += 1
                continue
            parsed = cache.get(p)
            refused = False
            if parsed is None:
                try:
                    parsed = parse_statement(pdf_lines(p), (row.get("Document Date") or "").strip() or None)
                except Exception as e:
                    # A PDF refused for a limit is said in full, since its
                    # words name the limit, and is read again by the next
                    # export rather than kept, so raising the limit is
                    # enough to have it read.
                    refused = getattr(e, "kind", "") == pdf_reader.OVER_LIMIT
                    said = (str(e) if refused else
                            "could not read, %s" % (str(e).splitlines() or [""])[0][:80])
                    parsed = {"period_start": None, "period_end": None, "beginning": None, "ending": None,
                              "transactions": [], "status": said, "sum": 0.0}
                if not refused:
                    cache.put(p, parsed)
                read += 1
                if read % 25 == 0:
                    log(f"  read {read} statement(s)...")
            # The summary is what names the file, "Statement - FREEDOM
            # (...1234)", "Costco Anywhere Visa Monthly Statement", and is
            # the one of the two that says which account. The title is
            # often just "Statement" or carries the date.
            account = row.get("Document Summary") or row.get("Document Title") or ""
            if row.get("Account Holder"):
                account = f"{row['Account Holder']}, {account}" if account else row["Account Holder"]
            stmt_date = row.get("Document Date") or parsed.get("period_end") or ""
            name = statement_name(index, p)
            reconciled = parsed["status"].startswith("reconciled")
            filed_under = {"Account Name": "; ".join(label_of.get(k) or one_line(k[1]) for k in keys)} if picked else {}
            for key in keys:
                if key in picked:
                    counted[key]["statements"] += 1
                    counted[key]["transactions"] += len(parsed["transactions"])
                    counted[key]["unread"] += bool(refused or parsed["status"].startswith("could not read"))
                else:
                    others[key] = others.get(key, 0) + 1
            for t in parsed["transactions"]:
                txn_rows.append({"Provider": prov, "Account": account, **filed_under, "Date": t["date"],
                                 "Description": t["description"], "Amount": t.get("amount"),
                                 "Balance": t.get("balance"), "Statement Date": stmt_date,
                                 "Statement": name, "Reconciled": "yes" if reconciled else "no"})
            stmt_rows.append({"Provider": prov, "Account": account, **filed_under, "Statement Date": stmt_date,
                              "Statement": name, "Period Start": parsed.get("period_start"),
                              "Period End": parsed.get("period_end"),
                              "Beginning Balance": parsed.get("beginning"), "Ending Balance": parsed.get("ending"),
                              "Transactions": len(parsed["transactions"]), "Sum of Amounts": parsed.get("sum"),
                              "Status": parsed["status"]})
            per_provider[prov] = per_provider.get(prov, 0) + len(parsed["transactions"])
    cache.save()
    txn_rows.sort(key=lambda r: (r["Date"] or "", r["Provider"], r["Statement"]), reverse=True)
    stmt_rows.sort(key=lambda r: (r["Statement Date"] or "", r["Provider"]), reverse=True)

    have_openpyxl = True
    if not as_csv:
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            have_openpyxl = False
            as_csv = True
    stem = (provider or "All") + (" - " + _named_for(chosen, there) if chosen else "") + " Transactions"
    if out is None:
        out = root / (stem + (".csv" if as_csv else ".xlsx"))
    elif as_csv and out.suffix.lower() == ".xlsx":
        out = out.with_suffix(".csv")
    # With no statement on disk there is nothing to build, so nothing is
    # written. An empty workbook was left behind every time the answer was
    # that there was nothing to export, in place of the last one built.
    written = None
    if stmt_rows:
        try:
            if as_csv:
                _write_csv(out, txn_rows, bool(chosen))
            else:
                _write_xlsx(out, txn_rows, stmt_rows, [
                    {"Provider": provider, "Account": a["label"],
                     "In This File": "yes" if a in chosen else "in part" if a["key"] in others else "no",
                     "Statements": counted[a["key"]]["statements"] if a in chosen else others.get(a["key"], 0),
                     "Statements On Disk": a["pdfs"]}
                    for a in (there if chosen else [])])
        except PermissionError:
            raise PermissionError(f"{out.name} is open in another program, Excel most likely. "
                                  "Close it and build again.") from None
        written = str(out)
    reconciled = sum(1 for s in stmt_rows if s["Status"].startswith("reconciled"))
    return {"path": written, "format": "csv" if as_csv else "xlsx", "transactions": len(txn_rows),
            "statements": len(stmt_rows), "reconciled": reconciled, "providers": per_provider,
            "read": read, "cached": len(stmt_rows) - read, "missing": missing,
            "openpyxl_missing": not have_openpyxl,
            "accounts": [a["label"] for a in chosen],
            "holds": _holds(provider, there, chosen, counted, others, missing) if chosen and written else [],
            "written_at": datetime.now().isoformat(timespec="seconds")}


def _with_account_name(columns: List[str]) -> List[str]:
    """The columns of a file of chosen accounts, each row naming the
    account it was filed under after the statement's own words for it."""
    at = columns.index("Account") + 1
    return columns[:at] + ["Account Name"] + columns[at:]


def _write_csv(path: Path, rows: List[dict], chosen: bool = False) -> None:
    """Descriptions, accounts and the rest are written as text a spreadsheet
    will not take for a formula (paperpull_core.sheets). Amounts are numbers."""
    # On PaperPull Server never written through a link left at its name.
    with shared_folder.open_to_write(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=_with_account_name(TXN_COLUMNS) if chosen else TXN_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: csv_value(v) for k, v in r.items()})


def _write_xlsx(path: Path, txns: List[dict], stmts: List[dict], accounts: Optional[List[dict]] = None) -> None:
    """`accounts`, given when some were chosen, is a sheet saying which."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    def sheet(ws, columns, rows, widths, money):
        ws.append(columns)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([xlsx_value(r.get(c)) for c in columns])
        # Every text cell a string cell, never a formula, on every sheet.
        for line in ws.iter_rows():
            for cell in line:
                keep_text(cell)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, col in enumerate(columns, start=1):
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = widths.get(col, 14)
            if col in money:
                for cell in ws[letter][1:]:
                    cell.number_format = "#,##0.00;[Red]-#,##0.00"

    named = _with_account_name if accounts else list
    sheet(wb.active, named(TXN_COLUMNS), txns,
          {"Description": 58, "Account": 34, "Account Name": 34, "Statement": 60, "Provider": 16, "Date": 11},
          {"Amount", "Balance"})
    wb.active.title = "Transactions"
    sheet(wb.create_sheet("Statements"), named(STMT_COLUMNS), stmts,
          {"Account": 34, "Account Name": 34, "Statement": 60, "Status": 34, "Provider": 16},
          {"Beginning Balance", "Ending Balance", "Sum of Amounts"})
    if accounts:
        sheet(wb.create_sheet("Accounts"), ACCOUNT_COLUMNS, accounts,
              {"Account": 44, "Provider": 16, "Statements On Disk": 20}, set())
    with shared_folder.open_to_write(path, "wb") as fh:
        wb.save(fh)


def _list_accounts(root: Path, provider: Optional[str]) -> int:
    names = [p["provider"] for p in providers(root)
             if not provider or p["provider"].lower() == provider.lower()]
    if not names:
        print("No statement PDFs found under", one_line(root))
        return 1
    for name in names:
        print(one_line(name))
        for a in provider_accounts(root, name):
            print("  %s (%s)" % (a["account"], _many(a["pdfs"], "PDF")))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The transactions inside your statement PDFs, in one spreadsheet.")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent),
                    help="folder holding the installs (default: this file's folder)")
    ap.add_argument("--out", help="where to write (default: '<root>/All Transactions.xlsx')")
    ap.add_argument("--provider", help="one provider only, e.g. USAA")
    ap.add_argument("--account", action="append", metavar="NAME",
                    help="only this account of the provider, as --list-accounts names it. "
                         "Give it again for more. Left out, every account is taken")
    ap.add_argument("--list-accounts", action="store_true",
                    help="list the accounts there are to choose from, and write nothing")
    ap.add_argument("--csv", action="store_true", help="write a .csv instead of .xlsx")
    args = ap.parse_args(argv)
    if args.account and not args.provider:
        ap.error("--account needs --provider, since accounts are chosen at one provider")
    root = Path(args.root).expanduser()
    # A provider's name is its index file's name, and that and the folders
    # above it are names from the disk, which on Linux and macOS may hold a
    # line break. Each is printed as one line (run_reporting.one_line), so
    # none starts a line of its own in what the control panel reads.
    if not root.is_dir():
        print(f"Not a folder: {one_line(root)}", file=sys.stderr)
        return 2
    if args.list_accounts:
        return _list_accounts(root, args.provider)
    try:
        r = export(root, Path(args.out) if args.out else None, args.provider, args.csv,
                   accounts=args.account)
    except (PermissionError, RuntimeError) as e:
        print(one_line(e), file=sys.stderr)
        return 2
    if not r["statements"]:
        print("No statement PDFs found under", one_line(root))
        print("A statement archive's PDFs have to be on disk to read. Receipt archives are not part of this.")
        return 1
    for prov, n in sorted(r["providers"].items()):
        print(f"  {one_line(prov):28} {n:6} transactions")
    print(f"\n{r['transactions']} transactions from {r['statements']} statements, "
          f"{r['reconciled']} of which reconcile to the cent. "
          f"{r['read']} read now, {r['cached']} from the cache, {r['missing']} PDF(s) not on disk.")
    if r["openpyxl_missing"]:
        print("openpyxl is not installed, so this is a .csv. `pip install openpyxl` for .xlsx.")
    for said in r.get("holds") or []:
        print(said)
    print("Wrote", one_line(r["path"]))
    # For the control panel, which takes the file it offers from this line
    # alone, the one carrying the mark it gave this run.
    if os.environ.get(MARK_ENV):
        payload = {"path": r["path"]}
        if r.get("holds"):
            payload["holds"] = r["holds"]
        print(marked("PAPERPULL_EXPORT_RESULT ", payload), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
