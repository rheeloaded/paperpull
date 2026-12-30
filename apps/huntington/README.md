# Huntington Bank

**Untested beyond one sign-in.** Built and run on one sign-in with a checking
account and a mortgage. Savings, card and business accounts have not been seen.

Downloads your **account and mortgage statements, escrow analyses, tax forms and
letters** as PDFs from Huntington's View Statements and Documents page. Read-only,
part of [PaperPull](../../README.md). Requested in
[issue #421](https://github.com/rheeloaded/paperpull/issues/421) by
[@sullivan190-dev](https://github.com/sullivan190-dev).

## Help test it, no programming needed

1. Install the newest release from [PaperPull releases](https://github.com/rheeloaded/paperpull/releases)
   and open it.
2. On Accounts, click **Add a provider**, tick **Huntington Bank** and open
   its row.
3. Press **Check what's there**. When it asks for a sign-in, press the button
   on that page. It opens [huntington.com](https://www.huntington.com) in a
   separate browser profile. Sign in there yourself and leave the window open.
   The run finds your documents by itself.
4. Compare the number it lists with your Service Center's **View Statements and
   Documents** page. Then press **Try the newest few first**, open the files, and
   check the account and the dates.
5. Say how it went on
   [issue #421](https://github.com/rheeloaded/paperpull/issues/421), with the
   kinds of account you have, leaving out account numbers and amounts.

**If a run stops early, send the file it wrote.** A failed run leaves a
`failure-*.json` file in `Diagnostics`. It says which step broke, with
no text from your account. Read it through, then attach it to the issue.

## How it works

- The run sends your signed-in tab to View Statements and Documents by its
  address, or opens a tab of its own when none is on Huntington's site.
- From inside that page it asks for the accounts, and then for each account's
  records, at the addresses the page itself asks. The answers hold everything the
  page has, with no pages to turn.
- Each PDF is asked for at the address the page's own button uses. No redirect is
  followed, and nothing off `onlinebanking.huntington.com` is asked for.
- Huntington says what kind each record is, and the app files by that.
- One file given for two statements is refused, also when an earlier run saved the
  first.

## What is saved

| Documents | Folder | Date in the file's name |
|---|---|---|
| Statements | `Statements` | The day the period closes |
| Escrow analyses | `Escrow Analyses` | The day in its title |
| Tax forms | `Tax Documents` | The end of the tax year |
| Letters | `Correspondence` | The day in its title |

All four are downloaded by default. Take a kind out of `document_types` in
`config.json` to leave it out. A record of any other kind is counted and left out
unless you add `Other Document`. No letter is left out for its title. To leave
some out, add a pattern to `skip_patterns` in `document_rules.json`.

## What stops a run

- A list that is refused, cannot be read or is not the shape it was, for any one
  account. Nothing of it is recorded, and Continue reads the whole list again first.
- Two accounts with the same name and last four digits.
- A sign-in page or a security check.
- A limit on requests. Continue later carries on with what is left.

## Sign-in and safety

PaperPull tries your own Edge or Chrome first. You enter your password and
answer any verification prompt yourself. The run presses nothing at all and acts
only on HTTPS pages at `huntington.com` and its subdomains. It never pays,
transfers, submits a form or changes a setting. Huntington's own id for an account
is never saved, logged or shown. A file's record keeps the account's name and last
four digits.

## Commands

```
paperpull huntington setup
paperpull huntington login        sign in yourself, leave the window open
paperpull huntington discover     list what is there, downloads nothing
paperpull huntington pilot        download the newest few
paperpull huntington all          download everything in scope
paperpull huntington resume       carry on after a stop
paperpull huntington record       record one trip to one document
paperpull huntington diagnose     survey the page you left open
```

## Tests

```
python -m pytest tests -q
```
