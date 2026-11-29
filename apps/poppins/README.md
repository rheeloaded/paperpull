# Poppins Payroll Documents Downloader (local, supervised)

For **household employers** who pay a nanny or another household employee
through [Poppins Payroll](https://www.poppinspayroll.com). Signed in as the
employer, it saves these.

- **Pay stubs**, one per completed payroll, Poppins' own PDF, into `Pay Stubs`
- **Tax forms** from Documents, the employee's W-2 and overtime premium
  report, your W-3 and Schedule H, and the setup forms (SS-4, 2848,
  IL-2848, the Illinois unemployment insurance power of attorney), into
  `Tax Forms`
- **Tax payment history**. Poppins keeps no document for the quarterly
  federal and state withdrawals it makes, only a Payment History table on
  Taxes, Federal and Taxes, State. This app saves each table as a PDF of
  its own, headed as transcribed from Poppins on the day it was made, into
  `Tax Payment History`. A new one is made when a new payment appears or a
  payment's status changes.

It also writes `Poppins Document Index.csv`, one row per downloaded PDF.

Everything runs **locally**. Nothing is sent to any external AI API or
third-party service. You sign in to Poppins **yourself**, and the tool never
touches your password or any verification prompt.

> ⚠️ **Pay stubs carry your employee's name, address, pay and tax
> withholding.** The index CSV deliberately records none of that, only what
> is needed to find and verify a file locally. Never commit the PDFs, the
> CSV, or your `config.json`.

## Read-only, and how

A Poppins sign-in can run payroll, move money and change bank accounts, so
this app **presses nothing**. It opens the Payroll list in your tab to see
that you are signed in, and asks for every other list and document by its
address with your session, each address checked against a short allowlist
first. A payroll's own page is refused outright, since it is the form that
edits hours and pay even for a payroll already paid, and so are Settings,
Employees and Generate FSA receipt. A pay stub is taken only from a row
marked Complete, and the payroll still open for editing is passed by.

## What it does not cover yet

- **FSA reimbursement receipts.** Poppins makes one only when you fill in
  and submit its Generate FSA receipt form, and this app never submits a
  form.
- **Payment history of earlier years, perhaps.** The Taxes pages were read
  on one account, and their Payment History may show only the current year
  unless another year is chosen there. If it does, the history PDFs hold
  only that year's withdrawals, and earlier years are not saved. Your
  Schedule H for each year is still saved from Documents.
- **A brand new account.** The app knows you are signed in by the payroll
  history on the Payroll list. An account that has never run a payroll has
  none yet, so it reads as a list that did not load. Run it after the first
  payroll.
- **Several employees** were never tried on a real account. Each payroll
  row is taken as its own pay stub. If Poppins ever lists one payroll for
  two employees, the run stops and says so rather than guess which stub is
  whose.

## Using it

From the control panel, add Poppins and press Login, or from this folder.

```
./login.command          # opens a sign-in window on port 9331, sign in and leave it open
paperpull poppins discover
paperpull poppins pilot  # the newest three, then stops for you to look
paperpull poppins all
```

Run it every few months. Nothing Poppins lists ages out once it has been
seen, and a run catches the year's W-2, W-3 and Schedule H once Poppins
makes them in January.

## How it works

See the top of `poppins_site.py` for the pages, the addresses and what each
answers, as surveyed on a real employer account on 2026-11-27.
