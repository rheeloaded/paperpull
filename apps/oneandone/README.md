# 1&1

**Untested.** Built from one tester's recording and never run on an account.

Downloads your **invoices (Rechnungen)** as PDFs from the invoice archive of the
1&1 Control-Center, a year at a time back to two years in a row with none.
Read-only, part of [PaperPull](../../README.md). Requested in
[issue #306](https://github.com/rheeloaded/paperpull/issues/306) by
[@OberstK](https://github.com/OberstK), who also recorded the way there.

**The mailbox is not read.** The Control-Center's mailbox holds other documents as
attachments to messages, and invoices of the last year. This app opens no message
and takes none of them. A second document some invoices link to is left out too.

## Help test it, no programming needed

1. Install the newest release from [PaperPull releases](https://github.com/rheeloaded/paperpull/releases)
   and open it. This build comes with the release after 0.83.0.
2. On Accounts, click **Add a provider**, tick **1&1** and open its row.
3. Press **Check what's there**. When it asks for a sign-in, press the button on
   that page. It opens [the 1&1 Control-Center](https://control-center.1und1.de)
   in a separate browser profile. Sign in there yourself and leave the window open.
   The run finds your invoices by itself.
4. Compare the number of invoices and the first and last date it says with your
   invoice archive, back to its oldest year. Then press **Try the newest few
   first**, open the files, and check the dates and the invoice numbers.
5. Say how it went on
   [issue #306](https://github.com/rheeloaded/paperpull/issues/306), and whether you
   have more than one contract, leaving out invoice numbers and amounts.

**If a run stops early, send the file it wrote.** A failed run leaves a
`failure-*.json` file in `Diagnostics`. It says which step broke, with
no text from your account. Read it through, then attach it to the issue.

## How it works

- The run sends your signed-in tab to the invoice archive by its address, or opens
  a tab of its own when none is on 1&1's site. A tab already on the archive is
  loaded again.
- It notes the address at which that page asks for its own list, and asks the same
  address again from inside the page, for one year after another. It stops after two
  years in a row with no invoice, and never before the oldest day the page itself
  asked for.
- Each PDF is asked for on the same host, by the invoice number and date in the
  link the list gives. No redirect is followed, and nothing off
  `control-center.1und1.de` is asked for.
- One file given for two invoices is refused, and so is a file that is not a PDF.

## What is not known yet

- Whether a PDF needs more than your signed-in session. If it does, the list reads
  and every download is refused.
- How many years the archive gives. The recorded page asked for two ranges of
  dates. The run asks for earlier ones the same way, and if 1&1 answers one with an
  error the list ends there, as said below.
- An account with more than one contract or customer number. The run lists what the
  archive gives and does not say which contract an invoice is for.
- Whether a tab the run opens itself shares your sign-in.

## What is saved

Every invoice goes to `Rechnungen`, named by its date and number, such as
`2031-06-05 1&1 Rechnung 100000000001.pdf`. An invoice 1&1 lists without a PDF is
counted and left out.

## What stops a run

- A list that is refused, cannot be read, is not the shape it was or is not for the
  dates asked for, in the years the archive page itself asks for. Nothing of it is
  recorded, and Continue reads the whole list again first.
- The same in an older year ends the list there. The run says which year and what
  1&1 answered, downloads the newer invoices it had listed, and then ends as one
  that did not finish. Every later run reads the list again and takes what is new.
- A sign-in page, a security check or a limit on requests.

## Sign-in and safety

PaperPull tries your own Edge or Chrome first. You enter your password and
answer any verification prompt yourself. The run presses nothing at all and acts
only on HTTPS pages at `1und1.de` and its subdomains. It never pays, orders, submits
a form or changes a contract or a setting.

## Commands

```
paperpull oneandone setup
paperpull oneandone login        sign in yourself, leave the window open
paperpull oneandone discover     list what is there, downloads nothing
paperpull oneandone pilot        download the newest few
paperpull oneandone all          download everything in scope
paperpull oneandone resume       carry on after a stop
paperpull oneandone record       record one trip to one document
paperpull oneandone diagnose     survey the page you left open
```

## Tests

```
python -m pytest tests -q
```
