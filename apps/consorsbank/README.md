# Consorsbank document downloader

Downloads your own **Consorsbank documents** from the Online-Archiv as
PDFs, for your records. Read-only, delete-safe, and part of
[PaperPull](../../README.md).

**UNTESTED.** Built on 2026-12-07 from a recording
[@MelleD](https://github.com/MelleD) made of the Online-Archiv and one
direct download ([issue #178](https://github.com/rheeloaded/paperpull/issues/178)),
without an account here. No run has met the bank yet, so the first Pilot is
the first time any of it does. See below for what to check.

## How it reads the site

Sign in, open **Mein Konto**, then the **Online-Archiv**, and leave that tab
open. While it loads, the archive page asks the bank for the account's
documents itself. PaperPull reads that request from the browser's own
record of what the page asked for, and asks the bank the same thing from
inside your signed-in tab, one page of the list at a time, changing nothing
but the page number. Every filter the archive page set is kept, its date
range too, so the dates read are the dates the archive shows. Each PDF is
then asked for through the archive's own direct download, by the
document's id. Nothing on the page is clicked, typed or opened, a redirect
is never followed, and only `www.consorsbank.de` is ever asked.

**One account at a time, as you open it.** The archive asks for one
account's documents at a time. Every account whose Online-Archiv the tab
has shown since it loaded is read, so to save more than one, open each
account's archive in that tab before you run. The run says which accounts
(by their last four digits) and which dates it read. Whether opening a
second account's archive keeps the first one's has not been seen yet. If
the run names fewer accounts than you opened, run once for each account
with its own archive open.

**Unread documents wait for you.** Consorsbank keeps when each document
was first and last read. PaperPull saves a document only when the bank
shows it as read, and never opens an unread one, since that may mark it
read. An unread document is listed and said as waiting. Open it yourself in
the Online-Archiv, then run again, and it is saved.

**Each PDF is checked.** A document's account is the one the archive asked
for, its date is the archive's own. The bank's answer must be a PDF, and
when it names a file, the file the list named. A saved PDF that does not
print its account's number goes to Manual Review rather than being filed.

**Not covered yet.** The Persönliche and Kostenausweise tabs of the
archive, whose requests nobody has recorded, and any account whose archive
you have not opened in the tab.

## What to check on your first Pilot

1. Does Login say **Success** once the Online-Archiv is open? If it says
   the list did not answer, the bank may want something this app does not
   send yet, and a failure file says what came back.
2. Does the Pilot save a PDF, and is it the document the list named? If it
   says it could not capture one, attach the failure file.
3. Did the files land in Kontoauszuege, Wertpapierdokumente and the
   others, or in Manual Review? Review means the PDF did not print the
   account number the archive asked for.
4. Are the dates the run says it read (from, to) the whole history you
   expect? If not, widen the archive's date filter and run again.
5. With a new unread document, after the run, is it still unread in the
   Online-Archiv? It should be, since PaperPull never opens one.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own.
2. On Accounts, click **Add a provider** and tick **Consorsbank**. Then click
   its row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on
   Consorsbank's sign-in form, with a separate profile. Sign in yourself,
   answer any code it sends, open **Mein Konto** and then the
   **Online-Archiv**, and leave the window open.
4. Click **Try the newest few first**. It saves up to five of the newest
   documents the bank shows as read, and says which wait for you.
5. Open the files it saved and check them against the list above.
6. If anything went wrong, attach the `failure-*.json` it wrote in the
   `Diagnostics` folder to [issue #178](https://github.com/rheeloaded/paperpull/issues/178),
   with a sentence on what the run said. Read it through first.

**If a run stops early, send the file it wrote.** A run that fails leaves
a `failure-*.json` in the `Diagnostics` folder and prints where it put it.
It says which step broke and what the page looked like at the time, as
counts and states, with no text from your account in it. No account
number, document id or title is written to it.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. You
sign in yourself, answer your own code, and leave the window open. The app
never sees your password. Login says Success only when the Online-Archiv's
own list answers in your tab.

## Safety

Consorsbank moves money, through transfers, standing orders and direct
debits, and buys and sells in its depot. This app presses nothing on the
bank's pages at all. Every request it makes is a read of the archive list
or of one document's PDF, on `www.consorsbank.de`, from inside your tab.
Login opens the sign-in form in a tab of its own only when no tab of yours
is on the site, and Diagnose reads the page you left open and follows
nothing.

## Commands

```
paperpull consorsbank setup
paperpull consorsbank login        sign in yourself, open the Online-Archiv, leave the window open
paperpull consorsbank pilot        the newest few documents shown as read
paperpull consorsbank all          everything the open archive lists
paperpull consorsbank resume       carry on after a run that stopped
paperpull consorsbank diagnose     survey the page you left open, download nothing
paperpull consorsbank record       record one trip to a document, press Enter to stop
```

## Tests

```
python -m pytest tests -q
```
