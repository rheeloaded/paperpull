# Republic Services invoice downloader

Downloads your own **Republic Services invoices** as PDFs, for your
records. Read-only, delete-safe, and part of [PaperPull](../../README.md).

**UNTESTED.** Built on 2026-12-08 from a recording
[@crazyhorse90210](https://github.com/crazyhorse90210) made of the
invoice list and one invoice
([issue #286](https://github.com/rheeloaded/paperpull/issues/286)), without
an account here. No run has met Republic Services yet, so the first Pilot
is the first time any of it does. See below for what to check.

## How it reads the site

Sign in, open the page that lists your invoices, and leave it showing.
PaperPull reads the invoice table that tab shows, one row per invoice, each
named by its invoice number with its date and amount. Nothing is opened by
its address, so the tab has to be on that page when a run starts.

Each invoice's PDF is the one its own invoice number link opens in a new
tab. PaperPull finds the invoice on the list again, presses that one link
once, and takes the PDF from the tab it opens, only when the tab goes to
an Amazon S3 address of the shape the recording showed for Republic
Services' document storage, whose file name names that same invoice
number. The storage is matched by its shape, not its exact name, which the
recording hid, and will be pinned once a run on an account shows it. That
the digits in the file name are the invoice number is read from the
recording's shape too, and the first Pilot confirms it. It makes no
difference whether your browser downloads PDFs or shows them in its own
PDF viewer. When the file name does not carry the invoice number and
Republic's own payment service names both the invoice and that exact
address, PaperPull takes the PDF from the browser's copy, or when the
browser holds none it can read, asks that one address once more without
following a redirect and keeps only a body that starts as a PDF (the
saved file is checked again when it is delivered). When ten seconds pass
and the payment service was neither asked nor answered at all, the file
name decides as a last resort. The PDF has to be in the four folders seen
in a tester's recording, where only the first word or the month may be
written another way. Its name has to be digits, _ and - alone before .pdf,
with the invoice number whole in it once, with its dash or as its thirteen
digits. The folders may hold nothing like an invoice number, nor the address
another listed invoice's, and a name the storage gives the download has to
keep the same rule if it holds as many digits as an invoice number has, and
may not call it a credit, a reversal or the like. A
letter can mark a reversal or a credit, so a file name with one, or such a
download name with one, is left alone and the run stops. The viewer's frames inside the tab are not where the tab went,
so only the tab's own address is weighed. The tab is closed
again, and a download the browser starts with it is canceled. The file the
browser wrote for it in PaperPull's own download folder is deleted, whether
the invoice was saved or not, so nothing lands in your own Downloads
folder. Nothing of it is kept. Only a file of the same size as the PDF
taken is read, to tell whether it is a copy of it. If the invoice is no longer on the list as it was
listed, nothing is pressed and the run stops, so run Pilot or Run All to
read the list again. A link the page has turned off is not pressed, and
that invoice waits for the next run.

**Each PDF is checked.** It must be a PDF, and it is checked against every
invoice on the list, so a PDF that shows another invoice's number is never
filed under this one. It goes to Manual Review instead.

**Not covered yet.**
- A list of invoices across several pages. If the page shows a control for
  more or older invoices, PaperPull does not press it. It saves the
  invoices on the page it can see and says the rest are not read yet.
- More than one service account. Nothing on an invoice row says which
  account it is for. Every invoice is kept apart by its own number, so two
  accounts never mix up, but the files are not sorted by account. Only the
  account the page shows is read.
- A row whose date is written in a form PaperPull does not read. The run
  stops and saves nothing rather than guess, and says so.

## What to check on your first Pilot

1. Does Login say **Success** with your invoices showing? If not, say what
   the page shows.
2. Does Discover say how many invoices it read, and is that the number the
   page shows? If it stopped saying the list could not be read whole,
   attach the failure file it wrote.
3. Does the Pilot save PDFs, and is each the invoice it is named for?
4. Did the files land in Bills, or in Manual Review?
5. Does your browser's own Downloads folder stay empty?

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own. On PaperPull
   Server, pull the new image and restart the container instead.
2. On Accounts, click **Add a provider** and tick **Republic Services**.
   Then click its row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on
   Republic Services' site, with a separate profile. On PaperPull Server
   the sign-in window opens inside the panel instead. Sign in yourself,
   answer any code it sends, open the page with your invoices, and leave
   the window open.
4. Click **Try the newest few first**. It saves up to five of the newest
   invoices the page shows.
5. Open the files it saved and check them against the list above.
6. If anything went wrong, attach the `failure-*.json` it wrote in the
   `Diagnostics` folder to [issue #286](https://github.com/rheeloaded/paperpull/issues/286),
   with a sentence on what the run said. Read it through first.

**If a run stops early, send the file it wrote.** A run that fails leaves
a `failure-*.json` in the `Diagnostics` folder and prints where it put it.
It says which step broke and what the page looked like at the time, as
counts and states, with no text from your account in it. No invoice
number, amount or address is written to it.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. The
window opens `www.republicservices.com`, the address the request names, and
you go to sign in from there. You sign in yourself, answer your own code,
and leave the window open. The app never sees your password. Login says
Success only when the tab shows your invoices.

## Safety

A Republic Services account takes bill payments and autopay, keeps saved
cards and bank accounts, and its pages can schedule a pickup, order a
container and start, change or stop service. The one control PaperPull
ever presses is an invoice's own link, whose words must be exactly that
invoice's number. Nothing is typed, chosen or submitted. Pages are read
only on `republicservices.com`, and a PDF is taken only from an Amazon S3
address of the recorded shape that names its invoice. Two exceptions. When
the file name does not carry the invoice number, an address is taken only if
Republic's own payment service, answering that press, names both that
invoice (as shown on the page, or its digits alone) and that exact address,
and the tab opened by the press went there. When that service was neither
asked nor answered, an address is taken only if its file name is digits, _
and - alone and holds that invoice's number, as told above. That service,
or the press that led there, is trusted for the address: PaperPull cannot
tell by itself that the storage belongs to Republic Services. The one
request PaperPull then makes to that address
follows no redirect and carries none of your Republic Services cookies. Login
opens the site in a tab of its own only when no tab of yours is on it, and
Diagnose reads the page you left open and follows nothing.

## Commands

```
paperpull republicservices setup
paperpull republicservices login        sign in yourself, open your invoices, leave the window open
paperpull republicservices discover     list the invoices the open page shows
paperpull republicservices pilot        the newest few invoices
paperpull republicservices all          every invoice listed
paperpull republicservices resume       carry on after a run that stopped
paperpull republicservices diagnose     survey the page you left open, download nothing
paperpull republicservices record       record one trip to an invoice, press Enter to stop
```

## Tests

```
python -m pytest tests -q
```
