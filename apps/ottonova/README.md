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

Nothing is clicked and no request is made by the app. While it drives the tab,
anything the page tries to write under your profile (a read mark, a feedback
rating, an upload) is cut off before it leaves the browser.

```bash
python paperpull.py ottonova login
python paperpull.py ottonova pilot
python paperpull.py ottonova all
```
