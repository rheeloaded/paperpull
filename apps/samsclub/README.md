# Sam's Club receipt downloader

Will download your own **Sam's Club receipts** as PDFs, for
your records. Read-only, delete-safe, and part of
[PaperPull](../../README.md).

**NOT BUILT YET.** This is a first shell, made for
[issue #371](https://github.com/rheeloaded/paperpull/issues/371). It opens
Sam's Club's own site in a browser profile of its own so you can sign in, and
it lets Record and Diagnose watch the page you leave open. That is all it
does. Discover, Pilot and Run All say it is not built yet and stop, Resume
says nothing has been listed yet, and nothing is listed or downloaded.
Which page lists your receipts, whether club and online purchases are listed together, and how a receipt's PDF arrives cannot be seen without an account,
so the real app is built from a recording of one trip to one receipt, made
by someone who holds the account.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own.
2. On Accounts, click **Add a provider** and tick **Sam's Club**. Then click its
   row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on Sam's Club's
   site, with a separate profile. Press its own Sign in link, sign in
   yourself, answer any code it sends, and leave the window open.
4. In that window, open the page with your purchases or receipts on it, the way you
   normally would.
5. In PaperPull, open **More**, then **Get help**, and press **Record
   steps**. Go back to the browser and click your way to one receipt, at your normal pace, then come back and press **Stop recording**.
   It writes `Diagnostics/recording.json`, records nothing you type and
   reads no cookies. The whole walkthrough is
   [Testing a provider](../../docs/testing-a-provider.md).
6. Open `recording.json` in TextEdit or Notepad and read it through. If
   anything in it looks personal, delete that line.
7. Attach it to [issue #371](https://github.com/rheeloaded/paperpull/issues/371),
   with a sentence or two about anything the recording cannot show, such
   as how far back the receipts go or whether in-club purchases appear.

**If a run stops early, send the file it wrote.** Once this app is built,
a run that fails leaves a `failure-*.json` in the `Diagnostics` folder and
prints where it put it. It says which step broke and what the page looked
like at the time, as counts and states, with no text from your account in
it. Attach it to the issue the same way. This first build stops before it
reads anything, so a Discover or Pilot that says it is not built yet
writes none.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. The
window opens Sam's Club's front page, and you press its own Sign in link. You
sign in yourself, answer your own code, and leave the window open. The app
never sees your password. Login says what the window shows, a sign-in page
or a check, and since this first build does not read your account it never
says you are signed in. PaperPull starts no run by itself once you have
signed in, since there is nothing to download yet.

The sign-in may be drawn on another address of samsclub.com's own, which only a
recording shows. This first build acts on any address under `samsclub.com` and
on nothing else, and the real build narrows that to the ones the recording
shows.

## Safety

A Sam's Club account can buy, reorder, return and cancel, pay with a card or a gift card, and renew or change a membership, and its pharmacy refills prescriptions. This first build presses nothing on Sam's Club's pages at all.
Login opens the front page in a tab of its own only when no tab of yours
is on the site, and Diagnose reads the page you left open and follows
nothing. Every address it will act on is under `samsclub.com`.

## Commands

```
paperpull samsclub setup
paperpull samsclub login        sign in yourself, leave the window open
paperpull samsclub record       record one trip to one receipt, press Enter to stop
paperpull samsclub diagnose     survey the page you left open, download nothing
```

Discover, Pilot and All say this app is not built yet and stop, and Resume
says nothing has been listed yet.

## Tests

```
python -m pytest tests -q
```
