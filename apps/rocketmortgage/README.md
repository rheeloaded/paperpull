# Rocket Mortgage

**Untested beyond one account.** Built and run on one account with one loan.
A sign-in with several loans has not been
seen, so it stops there.

Downloads your **monthly mortgage statements, escrow analyses and 1098 tax
forms** as PDFs from Rocket Mortgage's Documents page. Read-only, part of
[PaperPull](../../README.md). Requested in
[issue #387](https://github.com/rheeloaded/paperpull/issues/387).

## Help test it, no programming needed

1. Install [PaperPull](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it.
2. On Accounts, click **Add a provider**, tick **Rocket Mortgage** and open
   its row.
3. Press **Check what's there**. When it asks for a sign-in, press the button
   on that page. It opens [rocket.com](https://www.rocket.com) in a separate
   browser profile. Use the site's own Sign in link, sign in yourself and leave
   the window open. The run finds Documents by itself.
4. Compare the number it lists with the total on your Documents page. Then
   press **Try the newest few first**, open the files, and check the loan and
   the dates.
5. Say how it went on
   [issue #387](https://github.com/rheeloaded/paperpull/issues/387), leaving
   out loan numbers and amounts.

**If a run stops early, send the file it wrote.** A failed run leaves a
`failure-*.json` file in `Diagnostics`. It says which step broke, with
no text from your account. Attach it to the issue. When a row of the list could
not be read, the run says which rows and what kind of trouble, with every name,
number and address masked.

## How it works

- When your tab is not on Documents, the run reads the address of the page's
  own Documents link and opens it in a tab of its own, which it closes at the
  end. Your tab is never moved.
- It reads the table's Name, Category and Date added, page by page, and counts
  the rows against the total the page shows.
- Each PDF is asked for at the address its own link gives, in the signed-in
  browser. No redirect is followed. Newer and older documents have two forms of
  address, and any other form stops the run.
- A PDF that prints another loan's number is refused, and so is one file given
  for two statements.
- The date in a file's name is the site's **Date added**, which can differ from
  the date printed on the statement.

## What is saved

| Documents | Folder | By default |
|---|---|---|
| Monthly statements, escrow analyses | `Statements` | Yes |
| 1098 tax forms | `Tax Documents` | Yes |
| Notices, closing packages | `Other Documents` | No, add `Other Document` to `document_types` |

## What stops a run

- A second loan in the list. Telling their documents apart has not been seen.
- A list that is empty, changes while it is read, or does not add up.
- A sign-in page, a security check or a limit on downloads.

## Sign-in and safety

PaperPull tries your own Edge or Chrome first. You enter your password and
answer any verification prompt yourself. The run presses nothing but the
Documents table's next and previous arrows, and acts only on HTTPS pages at
`rocket.com`, `rocketmortgage.com` and their subdomains. It never pays,
submits a form or changes a setting. The addresses of your PDFs hold the loan
number, so they are never saved, logged or shown. A file's record keeps only
the loan's last four digits.

## Commands

```
paperpull rocketmortgage setup
paperpull rocketmortgage login        sign in yourself, leave the window open
paperpull rocketmortgage discover     list what is there, downloads nothing
paperpull rocketmortgage pilot        download the newest few
paperpull rocketmortgage all          download everything in scope
paperpull rocketmortgage resume       carry on after a stop
paperpull rocketmortgage record       record one trip to one document
paperpull rocketmortgage diagnose     survey the page you left open
```

## Tests

```
python -m pytest tests -q
```
