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
- every profile whose documents and claims both arrived is read and
  downloaded, each profile's documents paired only with its own claims.
  Anything else, a profile with only one of its two lists, an error answer,
  a request still open after the wait, a sign of more pages (a next link, a
  total that differs, a page count above one, a request for another part, two
  differing answers), a document seen under two profiles, or a document of a
  kind this app does not know, never stops what is complete. It means the
  list is not counted as read whole, and the run ends by saying which of these
  happened and that a run that lists again is needed (Get new documents, never
  Resume). The run stops outright only for a session that ended, a tab that
  left ottonova, or no complete profile at all;
- after the first answers the app keeps listening until nothing new has come
  for 5 seconds and no request for a list is still open (15 seconds at the
  most), so a family member's list that loads late is heard. A family member
  the page starts loading after that is the documented limit. When more than
  one person was seen on an earlier run and one did not show up, the run says
  so and asks you to list again;
- a document of a kind this app does not know is named on your screen only.
  The failure and Diagnose files hold counts alone (how many kinds, how many
  documents, whether a kind ends in .pdf), never the kind itself. If the kind
  holds nothing personal, describe it in your own words in a new issue and we
  will say whether it is a settlement;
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
