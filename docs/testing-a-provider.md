# Testing a provider

**You do not need to be a programmer to read this page.** You need an account
with a company PaperPull does not support yet, or one it supports badly, and
about twenty minutes. Nothing here involves writing code or installing
anything but PaperPull itself.

If that is you, you are the most useful person in this project. Nobody can
write a downloader for a bank they do not bank with, because the pages behind
a sign-in cannot be seen from outside. Every provider in PaperPull exists
because somebody with an account did what this page describes.

**Contents**

1. [Why this works](#why-this-works)
2. [What you need](#what-you-need)
3. [Install PaperPull](#install-paperpull)
4. [Add the provider](#add-the-provider)
5. [Sign in](#sign-in)
6. [Record one trip to a document](#record-one-trip-to-a-document)
7. [Read the file before you send it](#read-the-file-before-you-send-it)
8. [Send it](#send-it)
9. [What happens next](#what-happens-next)
10. [If a run fails, send the file it wrote](#if-a-run-fails-send-the-file-it-wrote)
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

**Record removes the guessing about the shape of the site.** You click your
way to a document once, the way you always do, and the app writes down the
path you took. The maintainer reads the path and writes the app to take the
same one.

That is worth several rounds on its own. It is **not** the whole job, and it
would be unfair to tell you otherwise. A recording says what a person did. It
cannot say what happens when a program tries to do the same thing twice, and
that is where most of the work turns out to be. Expect to press **Try the
newest few first** a few times after the first build and to say what came
out wrong. Costco took one
recording and then several rounds of exactly that.

---

## What you need

- **An account** with the provider, with at least one statement, bill or
  receipt in it. An account you opened yesterday has nothing to download and
  nothing to record.
- **Windows 10 or 11, macOS, or Ubuntu 24.04 LTS amd64.** The installers are
  on the releases page. The Mac has one for Apple silicon and one for Intel.
- **Edge or Chrome.** Whichever you already have. PaperPull opens it with a
  separate profile so your normal browsing is untouched. On Ubuntu, use Google Chrome stable.
- **Twenty minutes.** Ten of it is the install.

You do **not** need a GitHub account to install and run this. You need one to
send the file back, and making one takes two minutes. If you would rather not,
say so on the issue and the maintainer will find another way.

---

## Install PaperPull

Download the installer for your machine from the
[latest release](https://github.com/rheeloaded/paperpull/releases/latest).

**Windows.** Run the `-setup.exe` file. Windows will show a blue box saying
**Windows protected your PC**, because the installer is not signed by a paid
certificate. Click **More info**, then **Run anyway**. If you would rather
not, that is a reasonable position and you can stop here.

**Ubuntu.** Choose `paperpull_<version>_amd64.deb` and follow the
[Ubuntu installation and Chrome setup guide](install-ubuntu.md).

**Mac.** Open the `.dmg` for your Mac and drag PaperPull to Applications.
That is `-arm64` when About This Mac shows a Chip line (Apple silicon) and
`-x86_64` when it shows a Processor line (Intel). Both Mac builds
**are** signed and notarized by Apple, so they open without a warning.

Launch PaperPull. The control panel opens in your browser on Windows and in a
window of its own on a Mac. Everything from here happens in that panel.

---

## Add the provider

1. Click **Add a provider** on the Accounts page. The first time you open
   PaperPull it shows its terms and asks which folder your documents go in,
   then shows the same list by itself.
2. Click the one you are testing, then **Continue**, then the **Set up**
   button, which says how many you chose. If it is not in the list, it does
   not exist yet, so
   [open an issue](https://github.com/rheeloaded/paperpull/issues/new/choose)
   asking for it and somebody will build the shell for you to test.
3. PaperPull goes back to Accounts, where the provider now has a row of its
   own. Click its name to open its page. If other providers there have run
   already, it is under **Not started**, which opens with a click.

PaperPull makes a folder for it, downloads the browser pieces it needs, and
tells you when it is ready. The first provider takes a few minutes. Every one
after that takes seconds.

A provider that is only a shell so far says **Not built yet**. Its page
offers **Record steps** where a finished provider offers **Get new
documents**, and recording is exactly what this page is about.

---

## Sign in

On the provider's page, click **Open sign-in window**. Your Edge or Chrome
opens on the provider's site, in a profile of its own.

Sign in the way you normally would. Type your password yourself, answer the
text message or the authenticator code yourself, tick **remember this device**
if it offers. PaperPull is not watching this part. It cannot be, and the next
section explains why that is enforced rather than promised.

Then navigate to wherever your documents live and **leave that window open**.
Do not close it and do not go back to the control panel yet.

---

## Record one trip to a document

1. Back in the control panel, the sign-in left it on a page of its own.
   Click **Back to** and the provider's name to return to the provider's
   page, then click **More**, then **Get help**. A provider that is not
   built yet also has a **Record steps** button on both of those pages,
   which opens the same place.
2. In Get help, click **Record steps**.
3. The panel prints a short notice saying what is being recorded, under
   **Technical details**. Read it.
4. Go back to the browser window and **click your way to one document**, the
   way you always do. Pick the year, open the bill history, click the
   download link, whatever your provider asks for. Do it once, at your normal
   pace. You can download the document if that is the last step. The file is
   yours and it stays on your machine.
5. Come back to the panel and click **Stop recording**.

That is the whole thing. It writes one file, `recording.json`, in the
provider's `Diagnostics` folder. The panel prints where.

**Record one path, not five.** A recording of you clicking around exploring is
harder to read than one clean trip. If you take a wrong turn, stop, and record
it again.

**If you prefer a terminal**, the same thing is `paperpull <provider> record`
and it ends when you press Enter.

---

## Read the file before you send it

**Open `recording.json` in Notepad or TextEdit and read it through.** This is
the step people skip and it is the one that matters, because the file is going
onto a public issue where anyone can read it.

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
nothing in it to edit. If you ever see a word in there that came off your
page and is not an ordinary word a site would use, that is a bug, and say so
on the issue instead of sending the file.

**The app points at what to check.** When the recording ends it prints a short
list of things worth a look, quoting each one so you can find it. That list is
not a verdict and it is not complete, but it puts you in the right place. The
first item below is what it looks for, because it is the one thing the word
list cannot do on your behalf. The second one is you.

- **A name made of ordinary words.** A name like June Price is two words on
  the list, so it can come through as it is, on a profile button say, when the
  app was not told the account holder's name. Replace it.
- **Anything else you would not want public.** It is your file. Delete any
  line you do not like the look of. A recording with three lines missing is
  still useful. Nobody will ask you why.

Save it when you are done.

---

## Send it

Go to the issue for your provider. Every untested provider has one, and the
[provider table](https://github.com/rheeloaded/paperpull#paperpull) in the
README links to it from that provider's row. If there is no issue,
[open one](https://github.com/rheeloaded/paperpull/issues/new/choose).

Drag `recording.json` into the comment box. GitHub attaches it. Add a sentence
or two in your own words about anything the recording cannot show. Something
like this is plenty.

> Older bills are behind the year dropdown, and it only goes back three years.
> The PDF opened in a new tab rather than downloading.

Post it.

---

## What happens next

The maintainer reads the recording, writes the site layer, and posts a new
build, usually within a few days. You update PaperPull, click **Try the
newest few first** on the provider's page, and say whether the documents
landed in the provider's folder.

If they did, you get a line in the README under Thanks, with your GitHub
username, and the provider stops being marked untested. If they did not, say
what came out wrong and the next build will fix it.

**Copy any lines that begin with `Waited for`.** A build written without an
account often has to guess how long a page takes to be ready, so it tries a
few ways of waiting and prints which one worked, like this.

```
Waited for order rows, ready after count_reached in 1520 ms (tried loaded, network_idle, count_reached)
```

Paste those lines into your comment even when the run worked. A run that
worked writes no file, so this line is the only place the answer turns up,
and the next build keeps that one way of waiting and drops the guesses. The
line holds the app's own name for the wait, a few fixed words, and a number
of milliseconds, never anything from the page.

**Expect a few of those.** The recording gets the provider written in one go,
which used to take three rounds on a good site and eight on a bad one. Making
it work is a separate job, because a recording cannot show what happens when
a program tries the same path twice, and that is where the awkward bugs live.
Costco took one recording and then several tries of the newest few.

The next section is how to make those rounds short.

---

## If a run fails, send the file it wrote

**This is the single most useful thing you can do after the first recording.**

When a run stops early, PaperPull writes a file about why before it gives up,
and prints where it put it. You will see something like this at the end of the
run.

```
  This run wrote a file about what went wrong:
    ...\Costco Receipts\Diagnostics\failure-pilot-20260922-174903.json
  It holds counts and states and no text from your account, so
  there is nothing in it from your statements or receipts.
  What it noticed:
    - The page has 0 of the 4 things this app looks for.
    - open_item ran 12 time(s) and render_item ran 0, so it stopped
      between opening a document and rendering it.
  Read it through, then attach it to this provider's issue on
  GitHub. It is the one thing that saves a round of guessing.
```

**Attach that file to the issue.** You do not have to understand it. It is the
difference between a maintainer knowing which step broke and a maintainer
guessing, and guessing is what turns two rounds into six.

**It is written whether or not you ask.** There is no button and no setting.
Every run that fails leaves one in the provider's `Diagnostics` folder, named
after the command that failed and the time it failed.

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

You can open it in Notepad and read the whole thing before you send it. If
anything in there looks like it came from your account rather than from the
program, that is a bug worth reporting on its own, and say so instead of
attaching it.

---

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

**It will not start before you are signed in.** Record checks that the page is
on the provider's own site, that the app does not think you are signed out,
and that there is no password box on the page. If any of those fail it refuses
and says why. A recorder you could switch on at a sign-in screen would be a
keylogger with good intentions, so this one cannot be.

**Nothing leaves your machine.** The file is written to your own disk. You
read it, you edit it, and you decide whether to send it.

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

**Windows warns about the installer.** The installer is signed, and the
publisher it names is the project's maintainer, but SmartScreen can still
show its prompt while the certificate is new. If you would rather not run
it, say so on the issue. A
[support report](../CONTRIBUTING.md#fixing-a-provider-that-broke) from an
existing install is less complete but still helps, and the signing is
explained in [docs/code-signing.md](code-signing.md).

**Anything else.**
[Open an issue](https://github.com/rheeloaded/paperpull/issues/new/choose) and
say what you did and what happened. A confused report is more useful than no
report.
