# TD Bank (checking, savings and mortgage)

**Untested beyond one sign-in.** Built and run on one person's account, with one
checking account and one mortgage. It saved every checking statement and
mortgage document listed there, and a repeated full run saved nothing twice.
Each checking statement's printed period ended on the date it was saved under.
Savings and money market accounts were not seen, and are taken to look the same.
The mortgage's Tax and Escrow tabs were empty there.

Downloads your statements as PDFs from TD Bank in the United States, not TD
Canada Trust. The Target card TD Bank issues has an app of its own,
[`redcard`](../redcard). Read-only, part of [PaperPull](../../README.md).

## What it downloads

| Where | Saved in |
|---|---|
| Checking, savings and money market statements | Statements |
| Mortgage, Monthly tab | Statements, and letters in Other Documents |
| Mortgage, Escrow tab | Escrow Statements |
| Mortgage, Tax (1098/1099) tab | Tax Documents |
| Mortgage, Miscellaneous tab | Other Documents |

It reads every year each page offers. To leave a kind out, remove it from
`document_types` in `config.json`.

Not covered yet are the bank's own tax forms (View tax documents), notices, and
accounts of other kinds. The run says how many such accounts it passed over.

## How it works

- Sign in to TD Bank yourself in the window PaperPull opens, and stay on the
  page that lists your accounts. TD Bank signs an idle window out soon, so start
  the run right away.
- For each checking or savings account the app presses the account's name, then
  **Statements & Notices**, and chooses each year. The bank tells its own page
  how many statements a year has, and the rows have to be as many.
- It then presses your **Mortgage** on the accounts page, and **Continue** if TD
  Bank asks. The mortgage site opens in a tab of its own, at
  `my.homeloanservicing.td.com`, and the app reads its four Statements tabs.
- For each document it presses that row's **View** once and saves the PDF.
- It presses nothing else. Paying, transfers, messages, paperless settings and
  every other control are refused.
- A PDF whose printed date belongs to another listed statement goes to Manual
  Review. One that prints none is saved without that check.

## What stops a run, or leaves a list not whole

- The bank's accounts page does not show, usually because TD Bank signed you
  out. Sign in and run again. With a mortgage tab still open, the mortgage's
  documents are taken and the run says the accounts were not read.
- More than one mortgage. Telling their documents apart has not been seen yet.
- A row the app does not recognize, a year whose rows do not match the bank's
  count, or anything drawn over a control it has to press.

A mortgage tab that says your new statements will be available there later is
taken as empty. One that shows nothing and does not say so is named, the rest is
saved, and the run says the list may not be whole.

Two documents with one title, date and account are told apart only by their order
on the page. When a new one appears beside one already saved, the app says so and
leaves it to you.

## Tests

```
python -m pytest tests -q
```
