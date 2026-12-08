# BBVA Germany

Downloads existing PDFs from the web Postfach, including account statements
and PDF attachments to bank communications. It follows the Postfach's
pagination across the available history. Requested in
[issue #209](https://github.com/rheeloaded/paperpull/issues/209).

The default CDP port is **9317**. Run setup once with Python 3.11 or later.

```sh
./paperpull --root ./apps bbva setup
```

```sh
cp apps/bbva/config.example.json apps/bbva/config.json
```

```sh
./paperpull --root ./apps bbva login
```

Sign in yourself and leave the BBVA web window open.

```sh
./paperpull --root ./apps bbva discover
```

```sh
./paperpull --root ./apps bbva pilot
```

Use `all` for a full download, `resume` to continue an interrupted run, and
`verify` to check saved PDFs. The local progress file lets later runs skip
documents already downloaded.

**An unread message is never opened.** Asking the bank for a message's
details or its PDF may mark that message read at the bank, and PaperPull
only reads. So a message, or one of the bank's own letters, is asked for
only when its own row in the Postfach list says the bank already shows it
as read. An unread one is counted and said as one to open first in the
Postfach yourself, and the run after you have opened it saves it. A row
that does not say whether it is read is not opened either. Only a field
whose whole name means read or unread counts, such as `isRead`, `read`,
`seen` or `unread`, in any case, with a true or false value, or a `status`
field whose value is exactly `READ`, `SEEN`, `UNREAD`, `NEW`, `UNOPENED` or
`UNSEEN`. A status of `OPENED` or `VIEWED` does not count, since an open
thread is not a read message. Any other value, or two such fields that
disagree, counts as not saying. A document named by more than one row is
opened only when every row naming it says read. A message whose row says
something else on the second read of the list in one run is left for the
next run. A message listed by an earlier run whose row now says unread is
left as it is. Its record is not marked failed, its notes say why once,
and the run does not fail for it. Under Download again a copy saved before
is kept and said as already saved. When no row of the list says whether it
is read, nothing beyond the list is asked for and the run stops with a
failure file that says so.

Diagnose opens no message and shows what the bank calls its flag in two
ways. `list_fields` holds the names of the list rows' fields, each name off
PaperPull's word list written as its shape. `flag_candidates` holds a fixed
list of names a read flag may go by, in English, Spanish and German
(`isRead`, `readFlag`, `state`, `leido`, `visto`, `gelesen` and others),
each written as itself. For each one it holds `absent`, or the JSON type
found under it on the rows (boolean, string, number, object or null) and,
for a boolean, how many rows were true and how many false. No value of any
row is written.

PaperPull uses the signed-in portal client for GET requests to the Postfach
list, message details and PDF endpoints. It leaves the portal's separate
mark-as-read action alone. A message's details are asked for only when a
run needs them, newest first, one at a time with a pause between, never
for a year the run leaves out, never past a Pilot's newest documents, and
never by Diagnose. What they named is kept in `message-attachments.json`
beside `progress.json`, and a message kept there is not asked for again to
list it. A message is asked for again to take a PDF not saved yet, after a
download of one of its PDFs failed, and on every list read while it holds
an attachment that could not be read, since such a message is not kept,
and every time only when its row says it is read. Messages without attachments and attachments that are not PDFs
are counted and said. An attachment that cannot be read is listed and fails
with a note, and the next run asks for it again. The session and request
headers stay in the browser.

The Postfach is read in calendar half-years, newest first, filtered by
sent date and nothing else. Every half-year of BBVA's five-year retention
period is read, an empty one too. The first half-year past those five
years ends the read when it holds no message. When it holds messages the
bank kept more than five years, so every older half-year is read too, an
empty one as well, back 25 years, and an archive that still holds messages
that far back stops the listing. The log says how far back the list was
read. Each older half-year ends on the day the newer one starts, so a
message sent on that day is read however the bank counts an end date, and
a message the bank names in both is listed once. The newest half-year ends
on today's date in central European standard time, so if the bank leaves
out what was sent on an end date, a message sent today is read by the next
run. BBVA refused a request for a second half-year of 184 days and read
first half-years of 181, so a longer half-year (every second half-year, and
a first half-year in a leap year) is read as
two windows, the older ending on the day the newer starts, the way two
half-years meet. A half-year counts as empty only when both its windows
are. The windows are requested one to two seconds apart. An HTTP 204 on
the first page of a dated window means that window is empty. A 204 on any
later page, or on any other request, stops the listing. A message repeated
other than on the day two windows share stops the listing. Each window is
read 20 messages a page using
the bank's next-page cursor, with the same dates on every page. A last
page of exactly 20 with no next page is checked by reading that window
again at 19 per page. The second read must end on a short page and return
the same messages before the list is taken as whole. A half-year that does
not load stops the listing and is never read as empty. A sign-in that
shows more than one customer stops the listing too, since only one has
been seen.

Some Postfach rows are of a kind BBVA calls MARCONI. They may carry no
document id, and no PDF address for them has been seen to work, so
PaperPull never asks for one and never guesses an address. Each run names
every MARCONI document of the years it covers, by date and subject, to be
downloaded from the Postfach by hand. Nothing is saved or recorded for
them, and they never make a run fail.

The portal's client is found among the `/js/icon-*.js` files the page
loaded, and only when exactly one of them exports it. The portal loads more
than the 250 files the browser keeps timings for before it asks for its
list, so when the list request does not show, the signed-in BBVA tab is
reloaded once with a larger timing buffer, raised on web.bbva.de only. A
tab that is not the signed-in portal, or that shows a code prompt, is never
reloaded, and a run reloads its tab at most once. Diagnose never reloads,
and when the list request does not show it says to run Login or Discover
first.

Contributed by @MelleD. The contributed version was run on the contributor's own account on
2026-11-19. Discover found 24 PDFs on two pages with no errors, the first
Pilot saved and verified two new PDFs and skipped three already saved, and
the second saved nothing new, with no failures or stopped runs. All 24
PDFs came inline. The version here, with the changes above, has not been
run against the bank yet. Message attachments sent as links and the bank's
own letters are covered by automated tests, and the linked case still
needs a live example. A full download, other accounts and other product
types have yet to be tested. Which field of a list row says a message is
read has not been seen at the bank yet, so the first run may stop with
nothing opened, and its Diagnose file shows the field names to add.
