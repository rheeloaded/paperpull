# FirstService Residential

**Untested by a second account holder.** Built and run on one account with a
single property. It saved that account's HOA e-Statements, and a second run
saved nothing twice.

Downloads your FirstService Residential **HOA account e-Statements** as PDFs
from the e-Statements portal (estatements.welcomelink.com). Read-only, part
of [PaperPull](../../README.md).

## How it works

- Sign in yourself in the window PaperPull opens, and leave the page that
  lists your e-Statements open.
- The app reads the statements in that panel: each row's year and month, and
  the statement's own id. Of the account number it keeps only the last four
  digits.
- Each statement is fetched inside the page the way the page's own link asks
  for it, through the portal's "Generating Document" step, and saved only
  when the answer is a PDF from the portal's statement folder on the same
  site. The session part of the address never leaves the page.
- It presses nothing. Paying (ClickPay), switching to paper, adding an
  account, and the profile, password and security pages are all refused.

## What stops a run

- A sign-in with more than one property. Telling their statements apart has
  not been seen yet, so nothing is listed.
- A statement panel that is missing, empty, or holds a row or link the app
  does not recognize. The list is never taken as empty or whole.
- A list that changes while a statement is fetched. The run stops and the
  next run reads the list again first.
