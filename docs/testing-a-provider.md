# Testing a provider

[Start with the contributor guide](contribute/README.md) to find the issue
for your provider or request a first version. This page walks through
recording one trip and checking a sample, with no programming required.

**Contents**

1. [Why this works](#why-this-works)
2. [What you need](#what-you-need)
3. [Install PaperPull](#install-paperpull)
4. [Add the provider](#add-the-provider)
5. [Sign in](#sign-in)
6. [Record one trip to a document](#record-one-trip-to-a-document)
7. [Check the recording](#check-the-recording)
8. [Attach the recording to the issue](#attach-the-recording-to-the-issue)
9. [What happens next](#what-happens-next)
10. [If a run fails, send the file it wrote?](#if-a-run-fails-send-the-file-it-wrote)
11. [What Record captures, exactly](#what-record-captures-exactly)
12. [When something goes wrong](#when-something-goes-wrong)

---

## Why this works

A downloader has to know things nobody can guess. Whether last year's bills
are on the same page as this month's or behind a link. What the download
button is called. Whether the site opens a PDF in a new tab or sends a file
straight down. Whether picking a year reloads the page or quietly fetches the
list in the background.

For a long time the only way to find that out was a survey. The app read the
page, wrote down everything it could see, and somebody guessed from that.
AT&T took **nine rounds** of guessing that way. Each round was a day of
waiting on both sides.

**Record steps** writes the path you take to a document. The recording
shows the maintainer which buttons you clicked. It can't show what will
happen when a program tries the same path twice. Expect a few rounds
of checking a small sample after someone builds the app.

---

## What you need

- **An account** with the provider, with at least one statement, bill or
  receipt in it. An account you opened yesterday has nothing to download and
  nothing to record.
- **Windows 10 or 11, a Mac, or Ubuntu 24.04 LTS amd64** for the installer.
  [Instructions for other Linux systems](contribute/alternatives.md#linux) use a local copy.
- **Edge or Chrome** for the sign-in window. PaperPull uses a separate
  profile, a folder for this sign-in. On Ubuntu, use Google Chrome stable.
- **About twenty minutes** for installation and a first try. Posting on
  an issue also needs [a GitHub account](https://docs.github.com/en/get-started/start-your-journey/creating-an-account-on-github)
  (last verified 2026-12-21). You can try the steps without posting.

## Install PaperPull

1. Open the [latest release](https://github.com/rheeloaded/paperpull/releases/latest).
   Find the Windows `-setup.exe`, the Mac `.dmg` or the Ubuntu
   `paperpull_<version>_amd64.deb`. For Ubuntu, follow the
   [Ubuntu installation and Chrome setup guide](install-ubuntu.md). On Mac, About This Mac
   shows Chip for `arm64` or Processor for `x86_64`. If unsure, ask on
   the issue before downloading.
2. Run the Windows installer or open the Mac disk image and drag
   PaperPull to Applications. Expect PaperPull in your apps. Stop at
   any unexpected warning and ask for help. See [signing](code-signing.md).
3. Launch PaperPull. Look for the welcome screen or Accounts. If it
   doesn't open, tell the maintainer which system and installer you used.

## Add the provider

1. On first use, review the terms and choose a private documents folder.
   On Ubuntu, the welcome screen shows Documents/PaperPull Ubuntu instead,
   and you can choose another folder later in Settings. Expect the provider list. From Accounts, choose **Add a provider**
   to see it again. Leave the sample first if you're trying the demo.
2. Choose your provider. Check the country. If missing, return to
   [the request steps](contribute/README.md#help-someone-add-it) and
   wait for a build that includes it.
3. Click **Continue**. Check the choices. If wrong, go back.
4. Press **Set up**. Wait for the provider's row in Accounts. Look
   under **Not started**. If setup stalls, report that step.
5. Click the name. A first version, called a shell, says **Not built yet**
   and offers **Record steps** in place of **Get new documents**.
   It can't save documents yet.

## Sign in

1. On the provider's page choose **More**, then **Get help**. Look for
   **Open sign-in window** in that box. Use this one to avoid starting
   a download after sign-in. If missing, stop and report your version.
2. Press **Open sign-in window**. Check that the browser shows the
   provider you expect at its genuine address. If unsure, close it.
3. Sign in yourself, including every security check. Never share a code
   or password. The panel may check local tab addresses and titles for
   sign-in progress on a built provider. Record hasn't started.
4. Leave the window open on a signed-in page from which you can reach
   a document. If you see a security prompt, finish it before recording.

## Record one trip to a document

1. In the panel choose **Back to** and the provider's name if needed.
   Open **More**, then **Get help** again. Look for **Record steps**.
   If missing, say so on the issue.
2. In Get help, click **Record steps**. Read the notice under
   **Technical details**. If recording doesn't start, see
   [When something goes wrong](#when-something-goes-wrong).
3. Switch to the provider window. Take one familiar path to a document
   you have already opened. Notice the button and whether a file or a
   new tab appears. Skip anything unread or uncertain. Stop immediately
   for a sign-in screen, confirmation or action that could change anything.
4. Return to the panel and click **Stop recording**. Wait for the save
   location of `recording.json` in the provider's `Diagnostics` folder.
   If it says recording may still be running, try **Stop recording**
   again. Don't continue browsing or sign in again while recording.

**If you prefer a terminal**, the same thing is `paperpull <provider> record`
and it ends when you press Enter.

---

## Check the recording

Click **Show the file** or, on PaperPull Server, **Download the file to attach**.
Open the recording in Notepad or TextEdit. Read it through and
look for your name, account numbers, addresses or amounts. PaperPull hides
what it can, but it can miss some. Remove or hide anything private and save
your changes. If you're unsure about anything, ask on the issue without
sharing the file or quoting the details.

The app keeps a word off your page only when it is on PaperPull's fixed list
of words, the ones every site uses for every customer, like Statements,
Download, Billing or a month. Any other word is written as its shape, a for
each letter and 9 for each digit, so a link reading "Statement for Zorvex
0400" comes out as "Statement for aaaaaa 9999". That goes for the names of
buttons and links, the options in a dropdown, the name of a file that
downloaded, the addresses the page went to and the field names in the data
the site loaded. The name of a control you click and an option you pick in a
dropdown are stricter still. They keep only the words that say what kind of
document it is, when, and what part of the page, like Statements, Download or
a month, because a card's tile or an account picker's option is your account
and a card's name is made of ordinary words, so "Custom Cash Card" comes out
as "aaaaaa aaaa aaaa". Email addresses and dollar amounts are written as `<email>`
and `<amount>`, and the account holder's name, where the app knows it, is
shaped even when it is also an ordinary word. Each step also carries a
`structure` block. It is long, and it holds only element kinds like `div`
and `li`, attribute names like `aria-label`, and numbers, so there is
no need to edit it.

The final notice points out possible personal details. Check the whole
file even if there's no warning. A name made of ordinary words can slip
through. Never paste a recording, log or support file into an online chat
unless you've checked what it contains.

## Attach the recording to the issue

Attach the recording you checked to [the provider's issue](contribute/README.md#help-someone-add-it)
on GitHub. A short sentence about what you clicked helps too. Leave out
the address, account, file names, dates, amounts and anything identifying you.

> Older bills are behind a year menu. Download PDF opens a new tab.

## What happens next

1. Wait for a maintainer to point you to a build. Install the agreed
   version from the project. If unsure who supplied it, ask before running.
2. Sign in through **Get help** as above. Return to the provider page.
   If it still says **Not built yet**, report the version and wait.
3. Press **Try the newest few first**. Expect a small sample in your
   documents folder. Stop if you see a warning or nothing arrives.
4. Open these files. Do they belong to the account you selected? Are the
   dates right? Are any missing? If anything looks wrong, stop. Otherwise
   repeat the same small run. Expect already saved files to be skipped.
5. Report the version, system, what worked and any gaps on the issue.
   Say if you couldn't try it. No files or raw messages needed.

## If a run fails, send the file it wrote?

Start with a description. A stopped run may write a report in
`Diagnostics` called `failure-<command>-<timestamp>.json`. This is
separate from a recording. **Attach that file to the issue** only if
a maintainer needs it, you've read it in full and you're sure every
part is safe for anyone to see. If you don't understand it, keep it
private. Never post a log.

**What is in it.** The same kind of thing a support report holds, which is
counts, states, and words written by us rather than by the site.

* how many of the things the app looks for were on the page, and how many
  were visible
* what the app was doing when it stopped, step by step, and how many times it
  had done each step before that
* which of the provider's own web addresses answered, with every part of them
  that is not on PaperPull's fixed list of words written as its shape, a for a
  letter and 9 for a digit, and what kind of answer came back
* the names of the fields in an answer, shaped the same way, never the
  contents of any of them
* whether the window was still where the app left it

**What is not in it.** No text from the page. No document, no name, no
address, no account number, no balance, no amount, no email, no password, no
cookie, no screenshot, no web address of your own. Everything that could be
read off one of your statements is left out by design, and there is a test in
the project that fills a page with fake secrets and fails if any of them
reaches the file.

## What Record captures, exactly

This is the whole list. It is worth reading once even if you trust the
project, because the point of writing it down is that you can check it against
[the code](https://github.com/rheeloaded/paperpull/blob/main/core/paperpull_core/recorder.py).

**It keeps a word off your page only when it is on a fixed list.** The list
is in [the code](https://github.com/rheeloaded/paperpull/blob/main/core/paperpull_core/words.py),
and it holds the words sites use for every customer alike. Any other word is
written as its shape, a for each letter and 9 for each digit, everywhere in
the list below. "The link called Statement for Zorvex 0400" is recorded as
"the link called Statement for aaaaaa 9999".

**It records**

- Each control you click, named the way you read it on the page, keeping only
  the words that say what kind of document and what part of the page. "The
  link called Bill and payment history."
- Which option you picked in a dropdown, keeping only the words that say what
  kind of document and when, so an account picker never names your account.
- Whether a checkbox ended up ticked.
- That the page moved, and where to, every part of the address through the
  word list.
- That a new tab opened, and whether it was still on the provider's site.
- That a file downloaded, and the shape of its name, its kind (`.pdf`) kept as
  it is. Not the name itself, which can carry an account's id. Also the
  address it came from, through the word list, with the names of its
  parameters and never their values, and whether it was on the provider's
  site. A file written into the address itself keeps only its type.
- The addresses of the provider's own data requests and the **shape** of what
  came back, meaning the names of the fields, through the word list, and
  whether each one held a number or some text. Never the contents. When the
  page sends several calls in one request, each call's field names and the
  name of what it asks for, never what it asks with.
- A data request the provider's page sends to another host named by the
  provider's own name (a bank whose site is web.bank.de and whose data comes
  from data.bank.com), the same way, marked as another host,
  with the names of its parameters only. A request to any other host is
  counted and not described.
- The **structure** of the page around each control you used. What kind of
  element it sat in, what was next to it, how many rows a list had, which
  parts were hidden. It reads like `ul 12 children` or
  `button [name type] has text`. Element kinds and attribute names only,
  taken from fixed lists in the source, so never a word from the page, never
  an attribute's value and never an address. This is what the maintainer
  writes the code that finds a button from, and it is the part of the file
  that stops the next build guessing.

**It does not record what you type.** Not the text, not a password, not a
one-time code, not a search term. This is not a filter applied afterwards.
There is no keystroke listener in the recorder at all, so there is nothing for
a password to be captured by. A field you typed in is recorded as having been
typed in, and its value is written as the word `[REDACTED]`, which is a fixed
word in the source and never your text.

**It does not read cookies, headers or browser storage.** The recorder never
calls anything that reads them, so a recording cannot carry your session even
by accident. There is an automated test that fails the build if that code is
ever added.

**Start only after you have signed in.** Record checks that the page is
on the provider's own site, that the app does not think you are signed out,
and that there is no password box on the page. If any of those fail it refuses
and says why. These checks can't prove you're signed in. A first shell
knows very little about its site.

**You decide when to share it.** PaperPull saves the recording for you
to check. You attach it to the provider's issue yourself.

---

## When something goes wrong

**Record refuses and says you are not signed in.** You are on the wrong page,
or the session expired while you were reading this. Click **Open sign-in
window** again, sign in, get to the documents page, and try again.

**Record refuses and says there is a password field on the page.** That is the
check working. Get past the sign-in first.

**Nothing was recorded, the file has no steps.** The page was replaced between
you pressing **Record steps** and your first click, which happens on sites
that reload themselves a moment after loading. Wait for the page to settle,
then press **Record steps** and click straight away.

**Your clicks are recorded but nothing happens on the site.** That is fine.
Record watches, it does not drive. If the site is broken, it is broken for
reasons unrelated to PaperPull.

**The provider's site logs you out constantly.** Record what you can and say
so on the issue. Short sessions are a real property of the site and the app
will have to deal with it, so knowing is useful.

**Windows warns about the installer.** Stop and check the release and
[signing information](code-signing.md). Ask on the issue if unsure.

**Anything else.**
[Open an issue](https://github.com/rheeloaded/paperpull/issues/new/choose) and
say what you did and what happened. A confused report is more useful than no
report.
