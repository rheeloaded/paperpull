# Santander Bank (United States)

PaperPull downloads the statement PDFs on Santander Bank's statements pages,
after you sign in at `rolb.santanderbank.com`. Read-only, delete-safe, and
part of [PaperPull](../../README.md). For the German Santander 1Plus Visa
Card, use `santander`.

**Run on the contributor's own account.** All 40 documents listed, 14
mortgage statements, two tax forms and 24 checking and savings statements,
were saved, and a second run skipped them all. One account so far, so a login with several mortgages,
a credit card or an auto loan has not been seen. The automated tests run
against invented pages.

## Two pages, one run

Santander shows a mortgage's documents on one page and checking and savings
statements on another. A run opens each by its address, in the tab you
signed in with, and reads both. Checking and savings come first and the
mortgage last, since a mortgage's documents come from another Santander
address and a run that opened a page after taking them was once signed out.
A Resume takes what is left on one page before it opens the other. With only one of the two, take the other out
of `"statement_pages"` in config.json. `--only mortgage` or `--only bank`
runs one of them once.

- **Mortgage.** The table headed STATUS, STATEMENT ID and STATEMENT DATE.
  PaperPull presses a row's own ID, once the page has been still for a
  little over a second, or after ten seconds if it never is.
- **Checking and savings.** The table headed DOCUMENTS, ACCOUNT, DATE SENT
  and ACTIONS, with its filter at All. PaperPull turns its pages with the
  arrow at the bottom and presses a row's own PDF icon, never the TXT one.
  Santander opens that PDF in a new tab. PaperPull cancels that
  tab's request, asks for the same address once from the list, and closes
  the tab, so each statement shows as a tab that opens and closes again.
  Only a tab the browser says the statements page opened is read or closed.
  Your other tabs are let alone. A form that the press sends is not let
  through when its address names an action, a payment say, nor, in the one
  new tab, when the name of one of its fields does. Santander asks for a PDF
  with such a form. Two of its field names read like an action and are let
  pass, and in their place the two fields that say what the form does are
  looked at, and the form is refused when one names moving money or changing
  a setting. Nothing
  else a form holds is looked at and none of it is kept. What the statements
  tab itself sends is not read. A press that opens two tabs stops the run.
  The date in a file's name is the DATE SENT. A combined statement holds
  both accounts in one PDF, so they are filed together, as Checking and
  Savings.

A download is kept only when it comes from Santander and was asked for after
the statement was pressed. The run stops and saves nothing for that statement
when a second download comes with it, one you began yourself say, or when it
cannot tell that the one that came is its own. Leave the window alone while a
statement is taken. A press or an Enter or Space key of your own in the
statements tab meanwhile stops the run the same way. The session seems to
belong to the tab you signed in with, so keep that tab open. A run stops when
it is closed and never goes on in another, which may be signed in as somebody
else. Give each person a config of their own, since a run cannot tell from
the page who is signed in.

A run opens both pages unless `statement_pages` in config.json names one.
When one of them opens and shows no list, as it may when you have no such
account, the run goes on with the other, saves what it can read, and says at
its end which page showed no list. It ends as a run that did not read the
whole list, every time, until you take that page out of `statement_pages`.
What was found on that page earlier and not saved yet stays pending. A page
that answers with an error, or whose list does, asks you to sign in or shows a security prompt
still stops the run. What Santander really shows somebody without a mortgage,
or without a checking or savings account, has not been seen.

The run stops, rather than guess, when no page shows a list, when the filter is not
at All, when it cannot tell the PDF icon for certain, when a row does not
read as expected or changes as it is pressed, when a control would submit a
form, when a press does not begin exactly one download, or when two
statements claim one place in what PaperPull has written down.

When only a part of the list cannot be read, the run saves the rest and says
at its end that the list was not read whole. That is so when it cannot tell
the page arrow for certain, when a full last page has no next arrow and no
count says the list ends there, when the list's own count says there are
other statements or does not go on from the page before, when a show-more control stands by the list, when it has
numbered pages or page controls PaperPull does not know, when it has a filter
that does not stand at All, when a mortgage row in the dates you asked for
still shows no STATUS after a wait of some seconds, and when the mortgage
page has a control that chooses what it lists, one of several loans say. With
such a control the mortgage documents are left out, since a row does not say
which loan it belongs to. `--only` reads one page, so it does not clear the note of an earlier run that stopped,
and a Resume does not call the job complete after nothing but `--only` runs.
A later run of another year or other dates can clear that note, so read every
list once without them before you rely on a Resume.
When you add a list to `statement_pages` later, use Pilot or Run All first,
since a Resume reads no list and does not know of it.
A Resume that saves what a stopped run left says so and still ends as a run
that did not read the list, since it reads none. A Run All then confirms the
list.

A statement found earlier and not saved yet is never forgotten. When the list
no longer shows it, the run says how many are missing, saves the others and
ends with the list noted as not read whole, since a page may have been passed
over. That goes on for as long as the list does not show it, also when
Santander has taken it away for good. When the list shows two statements that
cannot be told apart, the run stops, and Resume passes over that one until a
list read to its end shows it as one again. A Resume that passes over any says
how many and does not call the job complete. If Santander then takes away the
one that was saved, the other is not saved, since it looks the same as the one
PaperPull has, so download that one by hand. A document that is not a
statement or a tax form is left for you to download by hand, and each run
says so. Downloading may mark a document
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

`paperpull santanderus diagnose` reads the page that shows and presses
nothing, so of a long list it counts the first page alone.

A run that fails leaves a `failure-*.json` in `Diagnostics`, as counts and
states. Read it through before you send it to anybody.

## Tests

```
python -m pytest tests -q
```
