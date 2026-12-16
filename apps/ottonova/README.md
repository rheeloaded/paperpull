# ottonova settlement downloader

Downloads your own **ottonova settlements** (Leistungsabrechnungen, shown as
"Service settlement"), the record of what the insurer paid for each invoice,
with their corrections and cancellations. Policies, endorsements, premium
letters and your own uploads are not downloaded. Read-only, delete-safe, and
part of [PaperPull](../../README.md).

**Status: built and run on the contributor's own account.**

## What lands on disk

`Leistungsabrechnungen/2026_01_02-Service settlement 2026-001.pdf`, the day of
the settlement and ottonova's own number, read off its first page. A
correction or cancellation says so in the name.

`ottonova Settlement Index.csv` has one row for each settlement and claim: the
claim, its status, the invoice, refund and payout amounts in euros, and the
invoice you uploaded. A settlement that no claim names gets one
row with those columns empty. It stays beside the PDFs, on your computer.

The first run takes the whole history the site lists. Later runs take only
what `progress.json` does not have, newest first. A file deleted after import
is not downloaded again.

ottonova can print one number on two different settlements. Both are saved,
the second with part of its id after the number. A cancellation has no number,
so its name ends in part of its id.

## Sign-in, and how long it lasts

`login.command` (or **Open sign-in window** in the panel) opens your own
Chrome or Edge on `www.ottonova.de/web-app`, in a profile of its own. You sign
in yourself, two-factor step included. The app never sees your password and
never reads a token or a cookie.

The site keeps the session in cookies in that profile. Seen on 2026-12-13, the
access cookie is good for 24 hours and the renewal cookie for 30 days, and the
site renews them itself when a page opens. A run each day should therefore stay
signed in; a gap of 30 days, a sign-out or a password change will not.

**When it has ended**, the site sends the page to
`/auth-app/auth/login`, the run stops with "ottonova shows no signed-in page",
exits with code 2 and saves nothing. Run `login.command`, sign in, and run
again.

## How it reads the site

The web app is one page that reads its own JSON API. This app opens the pages
you would open and keeps the answers the page itself receives:

- the documents page, whose answers list every document and every claim;
- one page per settlement, whose answer is its PDF.

Nothing is clicked and no request is made by the app. While it drives the tab:

- every write the page tries to send to ottonova (a read mark, a feedback
  rating, an upload) is cut off before it leaves the browser, bar the one
  renewal of your session, and the cut-off is in place before the tab's first
  page is opened;
- only `www.ottonova.de` and `app.ottonova.de` are the site's. A host under
  them is not, and a tab sent to any other site, by its first address or by a
  redirect on the way, is never read. The run stops as a signed-out session
  and keeps nothing the page was answered before it left;
- a list is taken only when it is whole: the site's answer does not say there
  is a next page or more records than it holds, no part of a list is asked
  for separately, and no two answers to one list differ. After the first
  answers the app keeps listening until nothing new has come for 3 seconds
  (15 seconds at the most), so a family member's list that loads late is
  heard, and an answer later than that is not. Each profile's documents are
  paired with its own claims, and a profile with only one of the two lists
  stops the run. Otherwise nothing is recorded and the run says in plain
  words what happened;
- a document from the insurer of a kind this app does not know is never
  skipped quietly. The settlements it does know are taken, the list is not
  counted as read whole, and the run ends by naming the unknown kinds and how
  many documents of each were left, on your own screen only (the failure file
  holds a count). Tell us a kind in an issue if it is a settlement;
- the web app's own sign-in can send the first tab through ottonova's
  sign-in service and back to ottonova. That is the site's own sign-in and the
  app does not mind it. While the app waits for you to sign in or clear a
  check, its guard is off so your own sign-in works, and a document page is
  left for the documents list first. When a run ends, a tab it opened is
  closed and your own tab is left on the documents list.

What Diagnose and the pilot print, and what the panel's log holds, is counts,
yes-or-no answers and fixed words. No heading, title, name, id or folder of
yours is written, since a family member's name can be on any page.

One limit: this stops what the page sends through the browser's ordinary
requests. A script on the page that used a socket it already had open, or a
service worker, is outside it. The page is ottonova's own, the same one you
use, so the app trusts its scripts as you do.

```bash
python paperpull.py ottonova login
python paperpull.py ottonova pilot
python paperpull.py ottonova all
```
