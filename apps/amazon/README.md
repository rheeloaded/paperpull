# Amazon Receipts Downloader (local, supervised)

Downloads your Amazon order history and saves each order's **printable order
summary** as a PDF, plus two CSV files:

- `Amazon Order History.csv`, one row per purchased item
- `Amazon Receipt Index.csv`, one row per downloaded PDF

Everything runs **locally**. Nothing is sent to any external AI API or
third-party service. You sign in to Amazon **manually**; the tool never
touches your credentials and never bypasses CAPTCHAs or OTP.

## Date range: your full history

By default this downloads **every order in your account**, discovery walks
each year newest-first, back to your first order (it stops automatically once it
reaches a year with no orders). To limit how far back it goes, set
`default_start_date` in `config.json` (e.g. `"2024-01-01"`) or pass
`--start-date 2024-01-01` / `--year 2025` on the command line.

With a start date, no year before it is opened, and in the year it falls in
the paging stops after the first page whose orders are all dated before it.
A page with an order whose date could not be read never stops it. `--end-date`
alone does not shorten the paging within a year, since the newest orders are
listed first.

## Which Amazon: the `marketplace` setting

Amazon is one company with a separate store per country, and an order placed
on one store is only on that store. `marketplace` in `config.json` names the
store this install reads. The default is `amazon.com`.

```json
"marketplace": "amazon.co.uk"
```

Known stores: `amazon.com`, `amazon.ca`, `amazon.co.uk`, `amazon.ie`,
`amazon.com.au`, `amazon.de`, `amazon.fr`, `amazon.it`, `amazon.es`,
`amazon.nl`, `amazon.com.be`, `amazon.se`, `amazon.pl`, `amazon.com.mx`.
Anything else is refused with that list, rather than guessed, because the
setting also decides which host the app is allowed to read.

What changes with the store. The currency (`£12.99`, `12,99 €`) and the date
order (`5 January 2025`, `5. Januar 2025`, `05/01/2025` read day first) are
handled. On a store whose pages are not in English, every URL asks for
English (`language=en_GB`), which Amazon accepts and remembers, so the
labels the parser reads stay the ones it knows. The order-history and
printable-summary pages have the same paths on every store.

What is the same. Where an order's Invoice menu (Rechnung on amazon.de)
offers an invoice PDF, that PDF is what is saved, since on stores such as
amazon.de it is the legal invoice. Orders without one get the printable
order summary instead. An account whose language is set to German gets that
summary in German whatever the URL asks for, so German labels are read too.

Tested by the maintainer on `amazon.com` only. `amazon.co.uk` was confirmed
working by a user, and `amazon.de` by another, over ten years of orders
(#24). The rest follow the same rules and are expected to work, and a
`--diagnose` run is the way to show what a store does differently.

## How it connects (important)

Amazon challenges automation-launched browsers, so this tool does **not**
launch its own browser. `login.bat` opens an ordinary Chromium (debugging
port **9223**) that **you** sign into; the tool then connects to that
already-signed-in browser and reads the pages you're authorized to see. No
stealth, no evasion, a real human signs in to a real browser.

**The signed-in browser window must stay OPEN while the tool runs.**

Port 9223 keeps this separate from the Walmart project (9222), so both
signed-in browsers can be open at once.

## Setup / workflow

| Step | Command | What it does |
|------|---------|--------------|
| 1 | `setup.bat` | Creates `.venv`, installs Playwright + pypdf, downloads Chromium |
| 2 | `login.bat` | Opens Chromium; sign in, go to Your Orders, **leave it open** |
| 3 | `paperpull amazon pilot` | 5 newest orders, then **stops** for your inspection |
| 4 | inspect the PDFs/CSVs | You approve before anything bigger runs |
| 5 | `paperpull amazon all` | Your entire order history (asks for `yes`) |
| any time | `paperpull amazon resume` | Continue after an interruption; never redoes finished work |
| any time | `paperpull amazon verify` | Re-validate every indexed PDF |
| any time | `review_names.bat`, `./review_names.command` on a Mac, or `paperpull amazon review-names` | Fix low-confidence filenames interactively |
| any time | `paperpull amazon reparse-items` | Re-read item prices from the saved receipt PDFs, offline. For receipts saved before the parser knew a layout (Whole Foods, September 2026). A parse is only kept when its lines add up to the receipt's subtotal, or come within 5% of it, and the shortfall is written to Notes. |

Useful for splitting a large run:

```
python amazon_receipts.py --all --year 2025
python amazon_receipts.py --all --year 2026
python amazon_receipts.py --all --start-date 2024-01-01 --max-purchases 100
```

## How receipts are captured

The tool reads each order's Invoice menu (`/your-orders/invoice/popover?orderId=<id>`)
and downloads any invoice PDF it links (`/documents/download/<id>/invoice.pdf`)
as Amazon issued it, saved as `YYYY-MM-DD Amazon <Category> Invoice.pdf`. An
order split across sellers can have several, saved as `(1 of 2)`, `(2 of 2)`.
Review names and Rename give them a new name together, each keeping its part.

Orders with no invoice PDF fall back to Amazon's printable order summary at
`/gp/css/summary/print.html?orderID=<id>`, rendered with Chromium's
`printToPDF` and saved as `YYYY-MM-DD Amazon <Category> Receipt.pdf`.

Either way no buttons are clicked and the native print dialog is never
involved. Files land in `Online\`. Nothing on Amazon's pages is pressed,
hovered or typed into at all, and tests/test_amazon_presses_nothing.py
fails on any press added to the app.

Where a store draws its order list without the order cards this app knows
(seen on amazon.de in 2026-11, #207), each order is found by its own
Invoice menu, whose data names `/your-orders/invoice/popover?orderId=<id>`,
or by its order-details link. The ship-to name beside it opens a card of
the same shape, and it is never taken for an order or an invoice.

Canceled orders are recorded in the CSVs with no PDF (nothing to print).

## When Amazon changes its website

All Amazon selectors/URLs live in **`amazon_site.py`** only. Run
`python amazon_receipts.py --diagnose` to capture the current page structure
into `Diagnostics\`, then repair that one file.

## How hard it leans on Amazon

A tester with more than 2,500 orders was locked out of their Amazon account
partway through a first full run (#229), which opened every order one after
another. So the app goes easier on Amazon now, though it cannot promise that
Amazon will never mind.

- **At most 200 orders a day** (`orders_per_day`, 0 for no limit). The count
  covers every run of this account that opens orders, Continue, Pilot (Try
  the newest few) and dry runs included, and is kept in `daily-limit.json`
  in its folder. An order already downloaded costs nothing, and so does the
  one order a Support report looks at. A day starts with the first order
  opened and lasts 24 hours. At the limit a run stops before the next order
  and says when it can carry on, and until then every run that opens
  orders, and Check what's there, stops at once. Sign in and Support report
  are never held. A first full run of 2,500 orders takes about two weeks of
  daily runs.
- **5 to 10 seconds between orders** (`delay_min_seconds` and
  `delay_max_seconds`), half that between pages of the order list. An
  install still on the old 2 to 4.5 seconds is read as 5 to 10.
- **A break of 2 to 5 minutes every 25 orders** (`break_every_orders`,
  `break_min_minutes` and `break_max_minutes`).
- **A rest after a robot check.** A check met once that day has opened an
  order stops a run that opens orders, or Check what's there, with no
  prompt. Answer it in the browser window yourself, and the app rests the
  account for 24 hours from the check. A check before the day's first order
  is handled as it always was, and a Support report is never stopped this
  way.

## Safety

- Read-only on Amazon: never reorders, returns, cancels, reviews, or changes
  account settings. Forbidden controls are blocked by an explicit regex.
- Stops and hands control to you on CAPTCHA/OTP, sign-out, or rate limiting.
- Sequential processing, at most 200 orders a day with breaks between them
  (see above).
- Progress written atomically after every order; CSV/JSON backed up before
  rewrites; interrupted runs continue with `paperpull amazon resume`.
- Existing PDFs are never overwritten (collisions get ` (2)`, ` (3)`, …).

## Tests

```
.venv\Scripts\activate
pytest
```
