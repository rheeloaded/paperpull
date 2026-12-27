# WelcomeLink e-Statements (HOA account statements)

**Untested beyond one account.** Built and run on one FirstService
Residential homeowner account with a single property. It saved that
account's e-Statements, and a second run saved nothing twice.

Downloads your **HOA account e-Statements** as PDFs from WelcomeLink's
e-Statements portal, `estatements.welcomelink.com`. Read-only, part of
[PaperPull](../../README.md).

## Who uses WelcomeLink

WelcomeLink prints and delivers statements for community association
(HOA and condo) management companies, and several of them send homeowners
to its portal for e-Statements. Each company has its own branded address
on the same site, such as `estatements.welcomelink.com/?b=<code>` or
`estatements.welcomelink.com/<name>`. Companies whose own pages point
homeowners there include:

| Management company | Their page |
|---|---|
| FirstService Residential (this app was built on one of its accounts) | [FirstService Residential South, E-Statements](https://southsupport.fsresidential.com/hc/en-us/articles/26491863544091-E-Statements), [FirstService Residential Minnesota, new client info](https://www.fsresidential.com/minnesota/homeowners/new-client-info) |
| Brown Community Management, a RealManage company (Arizona, Nevada) | [Brown Management, HOA payments](https://brownmanagement.com/hoa-payments/) |

If your statements come from an address on `estatements.welcomelink.com`,
this app is the one to try, whoever your management company is. Pages for
companies other than FirstService Residential have not been run yet. If you
try one, please say how it went on the provider's issue.

## Signing in at your management company's address

The sign-in window opens the portal's front page. If your management
company gave you its own WelcomeLink address, such as
`estatements.welcomelink.com/?b=<code>`, you can go there in that window
instead, and sign in as you always do.

## How it works

- Sign in yourself in the window PaperPull opens, and leave the page that
  lists your e-Statements open.
- The app reads the statements in that panel: each row's year and month, and
  the statement's own id. Of the account number it keeps only the last four
  digits.
- Each statement is fetched inside the page the way the page's own link asks
  for it, through the portal's "Generating Document" step, and saved only
  when the answer is a PDF from the portal's statement folder on the same
  site. The session part of the address never leaves the page. A redirect
  is never followed. That statement is marked failed with the reason, and
  the next one is tried. So is one whose PDF is dated in another month than
  the one before the list's. The list names a statement for the month it is
  due, and its PDF for its "As of" date, the month before.
- It presses nothing. Paying (ClickPay), switching to paper, adding an
  account, and the profile, password and security pages are all refused.

## What stops a run

- A sign-in with more than one property. Telling their statements apart has
  not been seen yet, so nothing is listed.
- A statement panel that is missing, empty, or holds a row or link the app
  does not recognize. The list is never taken as empty or whole.
- A list that changes while a statement is fetched. The run stops and the
  next run reads the list again first.
- A sign-in page in place of a statement. Sign in again, then run Resume.
