# Santander Bank (United States)

PaperPull downloads the statement PDFs on Santander Bank's statements pages,
after you sign in at `rolb.santanderbank.com`. Read-only, delete-safe, and
part of [PaperPull](../../README.md). For the German Santander 1Plus Visa
Card, use `santander`.

**Run on the contributor's own account.** Every mortgage statement and tax
form and every checking and savings statement listed was saved, and a second
run skipped them all. One account so far, so a login with several mortgages,
a credit card or an auto loan has not been seen. The automated tests run
against invented pages.

## Two pages, one run

Santander shows a mortgage's documents on one page and checking and savings
statements on another. A run opens each by its address, in the tab you
signed in with, and reads both. With only one of the two, take the other out
of `"statement_pages"` in config.json. `--only mortgage` or `--only bank`
runs one of them once.

- **Mortgage.** The table headed STATUS, STATEMENT ID and STATEMENT DATE.
  PaperPull presses a row's own ID.
- **Checking and savings.** The table headed DOCUMENTS, ACCOUNT, DATE SENT
  and ACTIONS, with its filter at All. PaperPull turns its pages with the
  arrow at the bottom and presses a row's own PDF icon, never the TXT one.
  Santander opens that PDF in a new tab. PaperPull cancels that
  tab's request, asks for the same address once from the list, and closes
  the tab, so each statement shows as a tab that opens and closes again.
  The date in a file's name is the DATE SENT. A combined statement holds
  both accounts in one PDF, so they are filed together, as Checking and
  Savings.

A download is kept only when it comes from Santander. The session seems to
belong to the tab you signed in with, so keep that tab open.

The run stops, rather than guess, when no list shows, when the filter is not
at All, when it cannot tell the page arrow or the PDF icon for certain, when
a row does not read as expected, or when a press does not begin exactly one
download. A document that is not a statement or a tax form is left for you
to download by hand, and each run says so. Downloading may mark a document
read at the bank.

## Running it

1. `paperpull santanderus login`. Sign in yourself and leave the window
   open. It uses port 9343.
2. `paperpull santanderus discover` lists what it found and downloads
   nothing.
3. `paperpull santanderus pilot --max-docs 1` saves the newest one. Open it
   and check it is the right one.
4. `paperpull santanderus all` saves the rest.

The run moves the signed-in tab to the statements pages, so leave nothing
unfinished in it.

A run that fails leaves a `failure-*.json` in `Diagnostics`, as counts and
states. Read it through before you send it to anybody.

## Tests

```
python -m pytest tests -q
```
