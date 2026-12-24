# Rocket Mortgage

**NOT BUILT YET.** This first shell for
[issue #387](https://github.com/rheeloaded/paperpull/issues/387) opens Rocket
Mortgage's site so you can sign in and use Record steps. A recording of one
trip to a document will help build the downloader. The documents requested
are monthly statements, escrow statements, annual 1098 tax forms and loan
details. This shell lists and downloads nothing.

## Help test it, no programming needed

1. Install [PaperPull](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it.
2. On Accounts, click **Add a provider**, tick **Rocket Mortgage** and open
   its row.
3. Click **Open sign-in window**. It opens [rocket.com](https://www.rocket.com)
   in a separate browser profile. Use the site's own Sign in link, sign in
   yourself and leave the window open.
4. Make sure the account page shows a **Sign out** control. Open your account
   menu if needed. In PaperPull, open **More**, then **Get help**, and press
   **Record steps**. Go back to the browser and click your way to one document,
   then come back and press **Stop recording**. The recording is saved in
   `Diagnostics/recording.json`. For the full walkthrough, see
   [Testing a provider](../../docs/testing-a-provider.md).
5. Read `recording.json` and remove anything that looks personal before
   attaching it to [issue #387](https://github.com/rheeloaded/paperpull/issues/387).

**If a run stops early, send the file it wrote.** Once the downloader is
built, a failed run leaves a `failure-*.json` file in `Diagnostics`. It
says which step broke, with no text from your account. Attach it to the
issue the same way. This shell stops before reading the list, so a Discover
or Pilot that says the app is still a shell writes no failure file.

## Sign-in and safety

PaperPull tries your own Edge or Chrome first. You enter your password and
answer any verification prompt yourself. The shell presses nothing and acts
only on HTTPS pages at `rocket.com`, `rocketmortgage.com` and their
subdomains. Diagnose surveys the page you leave open and leaves response
bodies unread.

## Commands

```
paperpull rocketmortgage setup
paperpull rocketmortgage login        sign in yourself, leave the window open
paperpull rocketmortgage record       record one trip to one document, press Enter to stop
paperpull rocketmortgage diagnose     survey the page you left open
```

Discover, Pilot and All say the app is still a shell and stop. Resume says
there is nothing listed yet.

## Tests

```
python -m pytest tests -q
```
