# Municipal Online Payments (utility bills)

**Untested beyond one account.** Built on one residential utility account
with a single service address, at one city's portal.

Downloads your **utility bills** as PDFs from a city's or utility
district's Utility Billing portal on Tyler Technologies' Municipal Online
Services, `<agency>.municipalonlinepayments.com`. Read-only, part of
[PaperPull](../../README.md).

## Your agency's address

Every city or district on the platform has its own address, and the
platform's front page only says to use it. So set it in this account's
`config.json`, the part before the first slash:

```json
"base_url": "https://yourcity.municipalonlinepayments.com"
```

The app takes the agency's name from that address (`yourcity`), and its
Utility Billing pages are under the same name, `/yourcity/utilities`. Until
`base_url` is set, the sign-in window opens the platform's front page and
the other commands say how to set it. On PaperPull Server the address has to
be https on `municipalonlinepayments.com`.

Sign-in itself goes through Tyler's identity service on `tylerportico.com`.
You sign in there yourself, as you always do. The app reads nothing on that
site.

## How it works

- Sign in yourself in the window PaperPull opens, then open **Transactions**
  for your account and leave it open. Then press **Try the newest few first**
  in the panel, or run `paperpull municipalonlinepayments pilot`.
- The app reads that page's table: each **Bill** row's date and the address
  of its own bill page. Payment rows have no bill and are left out. Of the
  account number it keeps only the last four digits, and a short digest that
  tells apart two accounts ending in the same four. Two bills of one date are
  both saved.
- Each bill is fetched inside the page: first the bill's own page, then the
  PDF that page shows. Both must be on your agency's own site, under its own
  name, and the answer must be a PDF. The PDF's address must name the same
  account, bill and transaction as the bill's row.
- A redirect is never followed. That bill is marked failed with the reason,
  and the next one is tried. So is one whose page shows only the PDF of
  another bill. After a redirect the app asks for the open Transactions page
  once more, to tell a session that has ended from a bill that has moved.
- It presses nothing. Pay now, Quick pay, payment methods, AutoPay,
  paperless billing, service requests and account changes are all refused.

## What it reads

Transactions shows the last 365 days, which is what the app reads. Older
bills sit behind the page's date filter, which the app does not use yet.

## What stops a run

- No `base_url`, or one that is not one agency's address.
- A Transactions table that is missing, empty, has a row that is neither a
  bill nor a payment, or has a bill row whose date or bill page is not in the
  form seen so far. The list is never taken as empty or whole.
- A list that changes while a bill is fetched. The run stops and the next
  run reads the list again first.
- A sign-in page in place of a bill, or a session that has ended. Sign in
  again, open Transactions, then run Resume.

Not tried yet: a sign-in with more than one account, and agencies other than
the one this was built on. If you try one, please say how it went on the
provider's issue.
