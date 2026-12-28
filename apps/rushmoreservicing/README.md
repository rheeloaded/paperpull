# Rushmore Servicing (mortgage statements)

**Untested beyond one account.** Built and run on one homeowner's account
with one loan. It saved that account's documents from all four tabs, and a
repeated full run saved nothing twice.

Downloads your documents as PDFs from Rushmore Servicing's own site,
`www.rushmoreservicing.com`. Read-only, part of
[PaperPull](../../README.md).

## What it downloads

The Statements page has four tabs, and the app reads every year each one
offers.

| Tab | Saved in |
|---|---|
| Monthly | Statements |
| Escrow | Escrow Statements |
| Tax (1098/1099) | Tax Documents |
| Miscellaneous, letters and notices | Other Documents |

To leave a kind out, remove it from `document_types` in `config.json`. The
Escrow page in the site's left menu lists the Escrow tab's statements again,
so the app never opens it.

## How it works

- Sign in yourself in the window PaperPull opens, and leave it open. The
  sign-in is on `account.rushmoreservicing.com` and comes back to the site.
- The app opens the four tabs by their addresses, chooses each year in the
  **Statement Period** menu and reads the rows.
- For each document it presses that row's **View** link once. The site opens
  the PDF in a new tab, and the app saves it and closes that tab.
- **View** is the only thing it presses. It never opens Payments, and paying,
  messages, settings and every other control are refused.
- The site lists a statement under the day it was posted, some days after the
  statement date its PDF prints. A PDF whose statement date belongs to another
  listed statement goes to Manual Review. Tax forms and letters print no
  statement date, so they are saved without that check.

## What stops a run

- A sign-in with more than one loan. Telling their documents apart has not
  been seen yet. The app looks for a **My Loans** heading, which is a guess, so
  check the first few files if you have several.
- A tab or a year with no documents, or a row the app does not recognize. What
  an empty tab says has not been seen, so it is never taken as empty.
- Anything drawn over a **View** link, such as the chat window. Close it and
  run again.
- A sign-in page in place of a document. Sign in again, then run Resume.

Two documents with one title and date are told apart only by their order on
the page. When a new one appears beside one already saved, the app says so and
leaves it to you.

## Tests

```
python -m pytest tests -q
```
