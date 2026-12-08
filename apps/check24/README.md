# CHECK24 document downloader

Will download your own **CHECK24 documents** as PDFs, contracts, insurance
policies, invoices and confirmations, for your records. Read-only,
delete-safe, and part of [PaperPull](../../README.md).

**NOT BUILT YET.** This is a first shell, made for
[issue #290](https://github.com/rheeloaded/paperpull/issues/290). It opens
CHECK24's Kundenbereich in a browser profile of its own so you can sign
in, and it lets Record and Diagnose watch the page you leave open. That is
all it does. Discover, Pilot and Run All say it is not built yet and stop,
Resume says nothing has been listed yet, and nothing is listed or
downloaded. Which page lists your documents, whether each contract keeps
its own, how an insurance, an energy and a mobile contract are told apart,
and how a document's PDF arrives cannot be seen without an account, so the
real app is built from a recording of one trip to a document, made by
someone who holds an account.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own. On PaperPull
   Server, pull the new image and restart the container instead.
2. On Accounts, click **Add a provider** and tick **CHECK24**. Then click
   its row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on
   kundenbereich.check24.de, with a separate profile. On PaperPull Server
   the sign-in window opens inside the panel instead. Sign in yourself,
   answer any code it sends, and leave the window open. Use the site in
   German, as you always do. Record keeps only the words on PaperPull's
   list, and most German words are not on it, so a German label is written
   as its shape, each letter as a and each digit as 9. That is expected.
4. In that window, open the page with your documents on it, the way you
   normally would.
5. In PaperPull, open **More**, then **Get help**, and press **Record
   steps**. Go back to the browser and click your way to one document's
   PDF, at your normal pace, then come back and press **Stop recording**.
   It writes `Diagnostics/recording.json`, records nothing you type and
   reads no cookies. The whole walkthrough is
   [Testing a provider](../../docs/testing-a-provider.md).
6. Open `recording.json` in TextEdit or Notepad and read it through. If
   anything in it looks personal, delete that line. On PaperPull Server the
   file is on the server, so press **Download the file to attach** once the
   recording has stopped, then read the downloaded copy.
7. Attach it to [issue #290](https://github.com/rheeloaded/paperpull/issues/290),
   with a sentence or two about anything the recording cannot show. Since
   the labels come out as shapes, name the menu entries you clicked, in
   German as the site wrote them, and say whether one page lists every
   document or each contract has its own.

**If a run stops early, send the file it wrote.** Once this app is built,
a run that fails leaves a `failure-*.json` in the `Diagnostics` folder and
prints where it put it. It says which step broke and what the page looked
like at the time, as counts and states, with no text from your account in
it. Attach it to the issue the same way. This first build stops before it
reads anything, so a Discover or Pilot that says it is not built yet
writes none.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. The
window opens `kundenbereich.check24.de`, the address the request names, and
you sign in from there. You sign in yourself, answer your own code, and
leave the window open. The app never sees your password. Login says what
the window shows, a sign-in page or a check, and since this first build
does not read your contracts it never says you are signed in. PaperPull
starts no run by itself once you have signed in, since there is nothing to
download yet.

## Safety

CHECK24 holds contracts that a press can cancel, switch to another tariff
or provider, renew or take out new, and it keeps how each one is paid.
This first build presses nothing on CHECK24's pages at all. Login opens
the Kundenbereich in a tab of its own only when no tab of yours is on the
site, and Diagnose reads the page you left open and follows nothing. Every
address it will act on is under `check24.de`.

## Commands

```
paperpull check24 setup
paperpull check24 login        sign in yourself, leave the window open
paperpull check24 record       record one trip to a document, press Enter to stop
paperpull check24 diagnose     survey the page you left open, download nothing
```

Discover, Pilot and All say this app is not built yet and stop, and Resume
says nothing has been listed yet.

## Tests

```
python -m pytest tests -q
```
