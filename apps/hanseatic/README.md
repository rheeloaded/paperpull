# Hanseatic Bank document downloader

PaperPull can open Hanseatic Bank's sign-in page in a dedicated browser
profile and use Record and Diagnose on the tab you leave open. This initial
provider is for [issue #176](https://github.com/rheeloaded/paperpull/issues/176).
Document discovery and downloads will need a recording that shows the
Postbox, older entries and any switches between accounts or products.

## Help test it, no programming needed

1. Run PaperPull from this checkout following the
   [source setup instructions](../../CONTRIBUTING.md#run-paperpull-from-the-source).
   On macOS, run `APPS_ROOT="$PWD/apps" ./gui/run_gui.command` from the checkout
   to open the panel with these providers.
2. On Accounts, click **Add a provider** and tick **Hanseatic Bank**. Then click
   its row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on
   Hanseatic Bank's sign-in form, with a separate profile. Sign in yourself,
   answer any code it sends, and leave the window open.
4. In that window, open the page with your documents on it, the way you
   normally would.
5. In PaperPull, open **More**, then **Get help**, and press **Record
   steps**. Go back to the browser and click your way to one document's
   PDF, at your normal pace, then come back and press **Stop recording**.
   It writes `Diagnostics/recording.json`, records nothing you type and
   reads no cookies. The whole walkthrough is
   [Testing a provider](../../docs/testing-a-provider.md).
6. Open `recording.json` in TextEdit or Notepad and read it through. If
   anything in it looks personal, delete that line.
7. Attach it to [issue #176](https://github.com/rheeloaded/paperpull/issues/176),
   with a sentence or two about anything the recording cannot show, such
   as how far back the documents go. If you have multiple products, make a
   second recording that switches products and opens one document. If older
   statements are behind **Mehr anzeigen**, include that action in a recording.
   Save each recording under a different name before starting another one.

**If a run stops early, send the file it wrote.** Once this app is built,
a run that fails leaves a `failure-*.json` in the `Diagnostics` folder and
prints where it put it. It says which step broke and what the page looked
like at the time, as counts and states, with no text from your account in
it. Attach it to the issue the same way. This first build stops before it
reads anything, so a Discover or Pilot that says it is not built yet
writes none.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. You
sign in yourself, answer your own code, and leave the window open. The app
never sees your password. Login says what the window shows, a sign-in page
or a check, and since this first build does not read your accounts it
never says you are signed in. PaperPull starts no run by itself once you
have signed in, since there is nothing to download yet.

If the Postbox asks for another verification before Record starts, use the
bank's prompt to complete it yourself. PaperPull waits up to three minutes
for the Postbox to return. You can start Record again if the wait expires.

## Safety

PaperPull leaves transfers, card controls and account settings to you.
Login opens the sign-in form in a tab of its own only when no tab of yours
is on the site. Diagnose reads the page you left open and follows nothing.
PaperPull restricts its page handling to HTTPS on `hanseaticbank.de` and
its subdomains.

## Commands

```
paperpull --root apps hanseatic setup
paperpull --root apps hanseatic login        sign in yourself, leave the window open
paperpull --root apps hanseatic record       record one trip to a document, press Enter to stop
paperpull --root apps hanseatic diagnose     survey the page you left open, download nothing
```

Discover, Pilot and All say this app is not built yet and stop, and Resume
says nothing has been listed yet.

## Tests

```
python -m pytest tests -q
```
