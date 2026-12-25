# Contributing to PaperPull

**Want to help with a provider?** [Start here](docs/contribute/README.md).
You can record and help test, or build in your own copy. This page covers
the manual development workflow and [the rules](#the-rules) for everyone.

**Contents**

1. [Ways to help that need no code](#ways-to-help-that-need-no-code)
2. [What you need](#what-you-need)
3. [One-time setup](#one-time-setup)
4. [Run PaperPull from the source](#run-paperpull-from-the-source)
5. [Make a change and send it in](#make-a-change-and-send-it-in)
6. [Adding a provider](#adding-a-provider)
7. [Fixing a provider that broke](#fixing-a-provider-that-broke)
8. [The rules](#the-rules)
9. [What happens after you send it](#what-happens-after-you-send-it)
10. [When something goes wrong](#when-something-goes-wrong)
11. [For maintainers, cutting a release](#for-maintainers-cutting-a-release)

---

## Ways to help that need no code

**You have an account with a provider nobody has tested.** Follow
[Testing a provider](docs/testing-a-provider.md) to install PaperPull,
sign in through Get help and record a trip to a document. Open the recording
and look for your name, account numbers, addresses or amounts. PaperPull
hides what it can, but it can miss some. Remove or hide anything private.
Then attach it to the provider's issue on GitHub. A short sentence about
what you clicked helps too.

Never paste a recording, log or support file into an online chat unless
you've checked what it contains.

**A provider stopped working.** Go to
[New issue](https://github.com/rheeloaded/paperpull/issues/new/choose) and
pick **A supported app stopped working**. Say which provider, what you ran,
and what it did. Leave out account numbers, balances and anything with your
name in it. A report that says "Chase, tried the newest few first, it found
zero statements where last month it found twelve" is exactly enough.

**You want a provider that does not exist.** Same page, pick **Request a
provider**. Say who the provider is and what documents they offer. Someone
with an account there may build it, and if you have the account yourself,
read on, because you are the person best placed to.

**You tried the installer.** Tell us how it went, good or bad. Open an issue
and say which operating system, what you expected, and what happened. The
installer is new and the only way it gets better is people other than the
author using it.

**The docs are wrong or confusing.** Every page on GitHub has a pencil icon
at the top right when you are signed in. Click it, fix the words, and GitHub
walks you through sending the fix. That is a real contribution and it goes
through the same review as code.

---

## What you need

For code changes, all of the following. Each is free.

- **A GitHub account.** [github.com/signup](https://github.com/signup). Pick
  a username you are happy to have on the internet, since it appears next
  to everything you contribute. Turn on two-factor authentication under
  Settings, Password and authentication. GitHub requires it for
  contributors and it protects the account that will have your changes
  under its name.
- **Git**, the program that moves code between your computer and GitHub.
  Windows, install [Git for Windows](https://git-scm.com/download/win) and
  accept every default. macOS, open Terminal, type `git`, and if it is not
  there macOS offers to install it.
- **Python 3.11 or newer.** Windows, install from
  [python.org/downloads](https://www.python.org/downloads/) and tick **Add
  python.exe to PATH** on the first screen of the installer, the one box
  people miss. macOS, [python.org/downloads](https://www.python.org/downloads/)
  as well, the one Apple ships is too old.
- **A Chromium-based browser.** Chrome, Edge, Brave, Vivaldi or Opera. Edge
  is already on every Windows machine. Safari and Firefox cannot be driven
  this way.
- **An account with the provider** you want to work on. A shell
  can be built without one. Only a real account can confirm the parts of a downloader that were tried.

A note on the terminal. Several steps below say "in a terminal". On Windows
that means PowerShell, found by pressing the Windows key and typing
`powershell`. On macOS it is Terminal, in Applications, Utilities. You type a
line, press Enter, and read what comes back. Nothing here needs you to be
comfortable there beyond that.

---

## One-time setup

You do this once. Afterwards every change follows the shorter loop in the
next sections.

### 1. Fork the repository

A fork is your own copy of PaperPull on GitHub, under your username. You
can change it freely, and later you ask for your changes to be pulled into
the main copy. That request is a "pull request", and it is how every
contribution arrives.

Go to [github.com/rheeloaded/paperpull](https://github.com/rheeloaded/paperpull)
and click **Fork** at the top right. Accept the defaults and click **Create
fork**. You land on `github.com/YOUR-USERNAME/paperpull`.

### 2. Clone your fork to your computer

Cloning downloads your fork to a folder on your machine. In a terminal, go to
where you want the folder, then run this with your username in place of
`YOUR-USERNAME`:

```bash
git clone https://github.com/YOUR-USERNAME/paperpull.git
cd paperpull
```

The first line creates a `paperpull` folder holding the whole project. The
second moves your terminal into it. Every command from here on is run from
inside that folder unless it says otherwise.

### 3. Tell Git who you are

Git stamps every change with a name and an email. Use the username you chose
and the private email GitHub gives you, so your real address is not in the
public history. Find the private address under Settings, Emails, it looks
like `12345678+YOUR-USERNAME@users.noreply.github.com`.

```bash
git config user.name "YOUR-USERNAME"
git config user.email "12345678+YOUR-USERNAME@users.noreply.github.com"
```

### 4. Connect your clone to the main copy

Your clone knows about your fork. It should also know about the original,
so you can pick up changes other people make. By convention the original is
called `upstream`.

```bash
git remote add upstream https://github.com/rheeloaded/paperpull.git
```

That is the whole setup. To check it, `git remote -v` should list `origin`
(your fork) and `upstream` (the original), each twice.

---

## Run PaperPull from the source

Before changing anything, make sure the code runs on your machine as it is.
Then when something breaks later you know it was your change.

Every provider app runs on one shared Python environment, `gui/.venv`, which
also runs the control panel. Build it once, by double-clicking
`setup-all.bat` in the repository folder, or from a terminal there.

```bash
.\setup-all.bat
```

In Git Bash that is `./setup-all.bat`. On macOS it is `./setup-all.command`,
also used on Linux. Run the commands below on the Python in
`gui/.venv`, which setup builds. It installs what every app needs, the same few packages for
all of them, and the shared core. It takes a few minutes the first time.

If you use [uv](https://docs.astral.sh/uv/), it can build the same
`gui/.venv` instead, from `gui/pyproject.toml`. This is optional, and
setup-all stays the way everyone else does it.

```bash
cd gui
uv sync                               # the environment setup-all builds
uv run pytest ../core/tests           # the core's tests
```

`uv sync` removes whatever `gui/pyproject.toml` does not list, so a package
added to any `requirements.txt` goes in `gui/pyproject.toml` as well.
`gui/tests/test_uv_matches_requirements.py` fails until it does. The Windows
and Mac packages and the server image install from pinned lists of their
own, `packaging/requirements.in` and `server/requirements.in`, and the same
test fails until both pin the new package too.

Check the setup without signing in. From the checkout use
`gui\.venv\Scripts\python paperpull.py --root apps list` on Windows or
`gui/.venv/bin/python paperpull.py --root apps list` on Mac or Linux.
Expect the list of apps in this checkout. Keep `--root apps` for local
runs so a setting from an installed copy cannot select another folder.

To open the panel, use [the checkout launch commands](docs/contribute/assistant.md#run-the-checkout-panel)
from the repository root. They keep settings and apps separate from your
usual installation so the checkout cannot refresh its providers.

For a real account, see [the local pilot](docs/contribute/assistant.md#a-supervised-pilot).
Keep the config, profile, documents and progress outside the checkout.
Sign in yourself. Check the list before trying a sample.

---

## Make a change and send it in

This is the loop for any change, a one-line fix or a whole provider.

### 1. Start from the latest code

Other people's changes land in the original all the time. Before you start,
pull them into your copy so you are not working on stale code.

```bash
git checkout main
git pull upstream main
git push origin main
```

### 2. Make a branch

A branch is a named line of work. Every change you send in lives on its own
branch, so it can be reviewed and merged on its own. Name it for what it
does.

```bash
git checkout -b fix-chase-year-picker
```

### 3. Make the change

Edit files with any editor. [VS Code](https://code.visualstudio.com/) is
free and knows Python and Git. Notepad works too.

Which file to edit depends on what you are doing. For a provider that
changed its site, it is almost always that app's `*_site.py`, which holds
every selector, URL and page behavior for that provider and nothing else.
For a new provider, see [adding a provider](#adding-a-provider). For docs,
the `.md` file you are reading.

### 4. Run the tests

Every app has tests in its `tests/` folder, and there are repo-wide tests
that every app must pass. Run both, on the environment setup-all built. From
inside the app's folder.

```bash
cd apps/chase
..\..\gui\.venv\Scripts\python -m pytest tests
cd ../..
```

On macOS and Linux the middle line is `../../gui/.venv/bin/python -m pytest tests`.
Then the repo-wide ones, from the repository folder.

```bash
gui\.venv\Scripts\python -m pytest core\tests
```

On macOS and Linux use `gui/.venv/bin/python -m pytest core/tests`.
Run the panel suite too for changes to the panel, including provider
cards, with `gui/tests` in place of `core/tests`. Report skips separately.
A failure prints the test's name
and what it expected. The repo-wide tests are the ones that check every app
is read-only, refuses controls that pay or change settings, and will not
click whatever a loose selector happens to find. If one of those fails on
your change, it is telling you something the review would have said.

### 5. Check what you are about to send

This is the step that matters most, and it takes ten seconds.

```bash
git status
```

It lists every file that changed. Read the list. It should hold only source
files, the `.py`, `.md`, `.json` and `.bat` files you meant to touch. If you
see `config.json`, anything ending in `-browser-profile`, a `.pdf`, a `.csv`,
`progress.json`, `discovery.json`, or a `Logs` or `Diagnostics` folder,
stop. Those are yours and must never go out. They are gitignored, so seeing
one means something unusual happened. Ask on the issue rather than guessing.

Then look at the actual changes:

```bash
git diff
```

Read through it once for anything personal. An account number in a test
fixture, your name in a comment, a path with your username in it. The repo
has had exactly this happen and it is far easier to catch here than to
scrub out of history afterwards.

### 6. Commit

A commit is a saved set of changes with a message. Stage the files you
changed, then commit with a message that says what and why in a sentence.

```bash
git add apps/chase/chase_site.py apps/chase/tests/test_doc_types.py
git commit -m "chase, the year picker moved inside the accordion, follow it there"
```

Name the files rather than using `git add .`, so you cannot stage something
you did not mean to. A commit message written as a sentence about the
change is the style here. Look at `git log` for examples.

### 7. Push the branch to your fork

```bash
git push -u origin fix-chase-year-picker
```

The first push of a branch needs `-u origin BRANCH`. After that, `git push`
on its own is enough.

### 8. Open the pull request

Go to your fork on GitHub. A yellow banner says your branch had recent
pushes, with a **Compare & pull request** button. Click it. If the banner is
gone, the Pull requests tab has a **New pull request** button, and you pick
your branch on the right-hand side.

The page shows a template. Fill it in, all of it. The checklist is not
decoration. Each box is something the review will check, and ticking it
means you did. Give the pull request a title that says what it does, and in
the description say what was wrong, what you changed, and how you tested
it, including the tested commit, live status and limits. Say when you could
not run something. Leave any boxes you cannot confirm unchecked.

For a provider choose **Create Draft Pull Request** from the arrow next
to **Create pull request**. See [the submission steps](docs/contribute/README.md#send-only-what-you-approve)
and [GitHub's instructions](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request-from-a-fork)
(last verified 2026-12-21). Once submitted, your change is visible to the
maintainer and to anyone else, with a page of its own where the
conversation happens.

### 9. Respond to review

The maintainer reads the change and either merges it or asks for something.
Questions and requests appear as comments on the pull request page, and you
get an email. To change something in response, edit the files, run the
tests, and commit and push again on the same branch. Check that the pull request
shows the new commit. There is no need to open a new one.

It is normal for a first contribution to go a round or two. Every provider
so far has needed at least one small fix on the way in, usually the same
one, and none of that reflects on the contributor.

### 10. After it merges

Your branch's work is now in the original. Bring your copy up to date and
delete the branch, which has done its job.

```bash
git checkout main
git pull upstream main
git push origin main
git branch -d fix-chase-year-picker
```

---

## Adding a provider

[The contributor guide](docs/contribute/README.md) covers requests, claims,
recording and submission. [Adding a provider](docs/adding-a-provider.md)
covers implementation. Budget a few evenings.

Use [the decision guide](docs/contribute/decision-guide.md) to start a
disabled shell. Never copy a working folder with personal state. Check
the example ports afresh and keep the local config, profile, observations
and output private. Review the actual engine, site, storage and test
changes. A shell opens the site for sign-in, Record and Diagnose, and
cannot list or download. Mark it as such.

For a built app run the complete app, core and affected panel suites.
With permission, check the list on the intended account, verify a small
pilot and repeat it to check for skips. A full download needs separate
agreement. Report what was actually tried on the tested commit. Update
both provider tables, the panel card and the safety notes together.
See [final checks](docs/contribute/assistant.md#review-submission-or-help).

---

## Fixing a provider that broke

Sites change. When a provider's app stops finding documents, the fix is
almost always in that app's `*_site.py`, and the process is the loop above
with one extra step at the start. Run `python paperpull.py <slug> diagnose`
and read what it wrote to the app's `Diagnostics` folder. It shows what the
app found on the page, which controls it saw, and which the guard would
allow, so you can see where the site moved. Then fix the selector or the
navigation, run the tests, run `pilot` against your account, and send it.

After sign-in, run `python paperpull.py --root apps <slug> record` and open
an already read document yourself. That writes `Diagnostics/recording.json`, the path a person
actually takes, rather than the app's guess at it.
`python tools/read_recording.py <that file>` reads it back as what was clicked,
what the site answered, and the locator lines to start from. The tester's half
of this is [Testing a provider](docs/testing-a-provider.md).

A run that stops early has already done half of this for you. Before it
gives up it writes `Diagnostics/failure-<command>-<timestamp>.json`, which
carries the selector census, the journal of what the app did and how many
times, the census of which of the provider's calls answered and what shape
came back, a page state, and the restoration check. Read that first. It
usually names the step, and `summarize` at the bottom of each of those
modules says in sentences what a reader should notice. The design and what is
deliberately left out of it is
[docs/failure-diagnostics.md](docs/failure-diagnostics.md).

If you cannot fix it but can see what changed, that alone is worth an issue.
Describe the step that stopped in your own words. If you made a recording,
check it for private details and remove or hide them before attaching it
to the provider's issue. Keep logs and raw output private.

---

## The rules

Three of them. A pull request that breaks one cannot be merged, no matter
how good the rest is.

**Read-only, always.** An app may navigate, read a document list, and
download PDFs the provider already generated. It must never click anything
that pays, transfers, redeems, enrolls, disputes, submits a form, confirms a
dialog or changes a setting. For new work, check the context and pass every
press through the app's guard, a blocklist of words that must never be clicked and an
allowlist of words a document action has. A control must pass both. Existing differences are documented in
[SECURITY.md](SECURITY.md). Don't copy an exception.

**Never handle credentials.** The user signs in themselves in a real browser
window. The app attaches to that already-signed-in session. Code never sees
a password, never types into a login field, and never touches a two-factor
prompt.

**Never send private data.** No real `config.json`, no browser profile, no
PDFs, logs, CSVs or history files. No real names, account numbers, balances
or personal file paths in code, comments, tests or fixtures. `git status`
and `git diff` before every commit, and read them. This repository has had
private data reach the public history once, from a test fixture, and it
took a history rewrite to remove. See [SECURITY.md](SECURITY.md).

Two smaller things that make review faster. Keep a pull request to one
change, so a fix and a new provider are two pull requests, not one. And
keep the tests green, both the app's own and the repo-wide ones, before
you push.

**Your license.** PaperPull is under the GNU Affero General Public License,
version 3, and a contribution is made under that same license. There is no
separate agreement to sign. Opening a pull request is the statement that
you wrote the change, or have the right to contribute it, and that it may be
distributed under the AGPL. Code you paste in from elsewhere has to be
compatible with that, so no snippets from a proprietary tool and no code of
unknown origin. See [NOTICE.md](NOTICE.md).

---

## What happens after you send it

The maintainer merges the latest main into your branch, runs every test
suite on the result, and reads the change. For a provider, that means every
click, the guard, the download path, and the fixtures. Fixes the review
finds are usually applied on top of your work in a commit that says so,
and your commits stay yours. The pull request page shows what was changed
and why.

Merged work goes out with the next release, which is built by GitHub
Actions from a tag, on clean machines, for Windows and macOS. Your name
appears in the commit history and in the release notes for a new provider.

---

## When something goes wrong

**`git push` says permission denied to rheeloaded/paperpull.** You are
pushing to the original instead of your fork. `git remote -v` should show
`origin` as `YOUR-USERNAME/paperpull`. If it shows `rheeloaded`, you cloned
the original rather than your fork. Run
`git remote set-url origin https://github.com/YOUR-USERNAME/paperpull.git`.

**Git asks for a password or token.** Cancel. Use browser sign-in through
[the contributor guide](docs/contribute/README.md) or ask for setup help.
Never paste a token into a chat.
[Account safety](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
(last verified 2026-12-21).

**`python` is not recognized.** On Windows, Python was installed without the
PATH box ticked. Reinstall and tick it, or use `py` instead of `python`. On
macOS use `python3`.

**`git status` shows my config.json or browser profile.** Do not commit.
Something removed those lines from `.gitignore` or the file is somewhere
unexpected. Open an issue describing what you see, without pasting the
file.

**The tests fail before I changed anything.** Pull the latest code first
(`git pull upstream main`). If they still fail, that is worth an issue on
its own, with the test name and a private-data-free description.

**I made a mess of my branch.** Keep your folder and branch. Ask for
help on the issue. Say which step stopped. Leave private files out.

**I'm stuck and none of this covers it.** Open an issue or ask on your
pull request. Saying where you are stuck is a fine contribution in itself.

---

## For maintainers, cutting a release

Versions follow [SemVer](https://semver.org). PATCH for fixes and site
repairs, MINOR for a new provider or a cross-app feature, MAJOR for a
breaking change to layout or config.

1. Bump `VERSION` and write the `CHANGELOG.md` entry.
2. Commit, push, then tag and push the tag:
   `git tag v0.20.0 -m "PaperPull 0.20.0" && git push origin v0.20.0`
3. The tag starts the Windows, macOS and Ubuntu build workflows for a
   regular release. The Windows workflow produces the unsigned input for
   the signing PC.
4. Sign the Windows files on the signing PC,
   `python tools/windows_sign.py sign 0.20.0`, which leaves them and their
   signing record in `.release/windows-signing/0.20.0/final`. See
   [Signing on the signing PC](docs/code-signing.md#signing-on-the-signing-pc).
5. Run `bash tools/release.sh 0.20.0`. It takes the Windows files from the
   signing record for the tag's commit and the Mac and Ubuntu files from
   the tag's runs. It checks the checksums, verifies the Ubuntu uploads in
   the draft, then publishes. Suffixed prereleases carry Mac and Server
   only. See the [Ubuntu build guide](docs/ubuntu-deb-build.md). Release
   assets come from the build runs and the Windows signing record.
