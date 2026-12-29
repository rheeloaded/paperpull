# Express Scripts (prescription claims)

**Untested beyond one account.** Built and run on one person's account
with one person on it. A supervised pilot saved two claims' details, which
the account holder opened and checked against the site, and a second run
saved nothing twice. A run signed out, or with the tab on another site,
stopped and said so. A full run of every claim has not been done yet.

Saves your **prescription claims** from the Express Scripts member site,
`www.express-scripts.com`. Read-only, part of [PaperPull](../../README.md).
Express Scripts is a pharmacy benefit manager, so its claims have no
explanation of benefits.

Each claim on the site's Claim History gives one document:

- **Claim Details**, the claim's details as the site answered them: status
  and type, date of service, medication, Rx number, quantity and days supply,
  pharmacy, prescriber, and the cost summary as the site shows it (total,
  plan paid and any discounts in brackets, you paid, the discount program,
  deductible and out-of-pocket applied), with the claim's notes. Drawn into
  a one-page PDF and saved to `Claim Details`.

Each file name carries the claim's id.

## How it works

- Sign in yourself in the window PaperPull opens, and leave it on any page
  of your account, your dashboard for one.
- The app opens **Claim History** by its own address on the site, and reads
  the list from the answers the page itself is given by Express Scripts'
  data host, `p-esrx.digitaledge.express-scripts.com`, ten claims a page.
  It never asks that host anything itself and never handles your sign-in.
- It turns the pages with the page numbers under the list. It checks that
  each page holds as many claims as the site counts, that no claim is listed
  twice, that all of them add up to the site's total, and that the page on
  screen is the page it was answered for before it presses anything there.
- For each claim it presses the claim's own **View claim details**, which
  opens its details on the same tab. Those and the page numbers are the only
  things it ever presses. It keeps the details only when the page asked for
  that claim and the answer carries the list row's Rx number and date of
  service. They are drawn into a PDF with nothing able to run. Only retail
  claims have been seen; the details also carry a mail-order and a pharmacy
  Rx number, and a match on any of them is accepted.
- Going back from a claim's details shows the first page of the list again,
  so each claim is found again from the first page.
- Refills, orders, the cart, printing, the assistant, and the profile and
  password pages are all refused.

## What stops a run

- A claims list that does not answer, answers in a form the app does not
  recognize, or does not add up. The list is never taken as empty or whole.
- Claim History filtered to fewer than its 18 months, a custom range, or a
  medication search, or a date filter that does not show at all. Set it
  back to 18 months and run again. Older claims than the site's 18 months
  are not read.
- An account that lists more than one person's claims, told by the person
  number on each claim in the list as well as by the account's member
  list. Not seen yet, so not read until it has been.
- A sign-in page or the site's signed-out page, or the site refusing the page's own request as signed out.
  Sign in again, then run Resume.
