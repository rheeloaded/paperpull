# American Express Document Downloader (local, supervised, READ-ONLY)

Downloads your American Express **monthly statements**, **year-end summaries**,
and **tax documents** as PDFs and keeps an index CSV.

Everything runs **locally**. Nothing is sent to any external AI API or
third-party service. You sign in **manually**; the tool never touches your
credentials and never bypasses American Express's 2FA / device approval.

## Read-only by design (this is a credit-card account)

The tool only reads the Statements & Activity / documents / tax areas and saves
PDFs American Express already generated. It **never** pays a bill, transfers a
balance, moves money, redeems rewards or points, applies for a card or product,
disputes a charge, books travel, cancels/locks a card, or changes any setting.
A control must pass **two** checks before it can be clicked: it must look like a
document action *and* match nothing in a large money / account blocklist
(`FORBIDDEN_CONTROL_RE` in `amex_site.py`). Covered by tests
(`tests/test_doc_types.py`). There is no code path that submits a form or
confirms a dialog.

## Nothing is pressed under something else

No press is ever forced. Each control is brought to the middle of the
window first, and pressed only when it is the thing on top at the point
the press lands. A chat bubble, an offer or a banner already sitting over
a Download button is never pressed in its place. The run stops instead,
says what is over the button in words from PaperPull's fixed list, and
writes a failure file, and nothing more is pressed. One that comes over the
button at the very moment of the press does not get it when it is part of
the page, since Playwright's own check holds the press back, waits and
tries again, and the run stops only if it is still there when the press's
time runs out. A chat window drawn in a frame of its own is out of that
check's sight and can still take that one press, so the point is looked at
again right after every press, and the run stops there too. Close whatever
covers it in the browser window, then press Resume in the panel or run
`paperpull amex resume`.

A Download is pressed once. When the file type dialog does not open after
a row's Download, or the dialog's Download brings no file, or the page does
not answer a press in time, the run stops there rather than pressing it
again or going on to the next document. The file type dialog is closed
only through its own Cancel or Close, or, when it has neither, with Escape
sent once one of its own controls holds the focus, and only after the
statement is recorded as saved. Nothing is pressed and no key is sent to a
chat window or any other dialog to close it, and when the dialog cannot be
told apart from the rest of the page, nothing in it is pressed and the run
stops.

## How it connects

American Express has strong bot detection (Akamai) and 2FA, so the tool does
not launch its own browser. `login.bat` opens an ordinary Chromium (debugging
port **9227**) that **you** sign into; the tool connects to that
already-signed-in browser and reads the pages you're authorized to see. No
stealth, no evasion.

**The signed-in browser window must stay OPEN while the tool runs.**

Port 9227 keeps this separate from Walmart (9222), Amazon (9223), Wealthfront
(9224), USAA (9225), and Robinhood (9226), so several signed-in browsers can be
open at once.

## Documents captured

| Folder | Contents |
|---|---|
| `Statements\` | Monthly billing / account statements |
| `Year-End Summaries\` | Annual spending / year-end summary |
| `Tax Documents\` | 1099-INT, 1099-MISC, 1099-C, etc. (if your account has them) |
| `Other Documents\` | Anything else (only if you widen `document_types`) |
| `Manual Review\` | Files that failed PDF validation |

Cardmember agreements, disclosures, privacy notices, benefits guides, and other
boilerplate are **skipped by default** (see `skip_patterns` in
`document_rules.json`).

Filenames: `YYYY-MM-DD American Express <Summary>.pdf`, e.g.
`2025-12-31 American Express Monthly Statement.pdf`,
`2025-12-31 American Express Year-End Summary.pdf`,
`2025-12-31 American Express 1099-INT Tax Form.pdf`.
For accounts with more than one card, the card name and last digits are included
in the summary and filename (e.g. `YYYY-MM-DD American Express Monthly Statement Blue Cash Everyday (12345).pdf`),
so statements from different cards on the same date do not collide. Single-card
accounts keep the simple filename with no card name.

## More than one card

With more than one card on a sign-in, the run reads each card in the switcher
on the statements page, one after the other, and waits for every Download that
shows of one card's list to go before it reads the next. If any of them stays,
even under another statement's name, the run stops there, since rows redrawn one
by one cannot be told from the old card's, and the failure file counts how many
stayed, and how many of those were year-end summaries and how many monthly
statements. The one exception is a year-end summary. Its row is named by its
year alone, the same on every card, so the page can keep it when the card
changes, and whose PDF it then brings cannot be told. When only such rows stay,
just as they were, or show again once the switch is done, and a Download of
another document shows, the run reads that card's statements and leaves out
whatever those rows are named. It names them, counts them for review and never
presses their Download for the card on show, whatever the page renames them to
up to the moment of the press. The list is then not noted as whole, so a Resume
takes nothing, since a later run may make no switch to the card left on show
and could not know which rows stayed. Rows of a document type the archive does
not take leave nothing out. Any other row of the old list that shows again once
the switch is done stops the run like one that stayed. A card the site has
turned off in the switcher, a canceled card say, is
not read. The run names it, counts it for review, writes a failure file and goes
on with the other cards. A card the switcher holds but
does not show, in a collapsed group say, cannot be chosen, so the run names it
and stops, and with one card shown it does not go the one-card way.

Each PDF saved for a card has to name that card by its last digits, as a
statement does on its first page and a year-end summary beside its sections. One
that does not is moved to Manual Review, since it may be another card's, and is
not called done. Delete it there to have the next run try again. With one card
nothing is checked, and files stay as they were.

With statements filed by card, a Resume after a list that was not read whole
takes nothing, since the card the switcher shows may not be the list on show.
Run Pilot or Run All instead, which read each card again.

When the switcher itself cannot be read, because it does not show, is turned off,
is covered or offers no card, the run goes on with the card on show, as it always
has for one card, with the same file names. It names that card, or says the card
on show when its name is hidden too, and says any other card was not read, so
with one card nothing is missing, and with several the failure file is worth
sending. An archive already filed by card stops there instead, and at a page with
no switcher, since going on would save its statements again under no card's name.
With one option left in the switcher, such an archive reads that card under its
own name.

### Two cards that end in the same digits (#461)

The switcher shows only a card's last five digits, and two cards, a personal
card and a corporate card say, can end in the same five. Their PDFs both show
that ending, so which card a PDF is of cannot be told, and a run stops at
"two cards share an account ending" before anything is read.

To read the other cards, put the name of one of the two in `leave_out_cards`
in this app's `config.json`, as the switcher shows it, for example
`"leave_out_cards": ["Corporate Card"]`. The whole name has to match, though
letter case, extra spaces and the ® and ™ signs do not matter. A card left out
is never pressed, its statements are not read, any of its records an earlier
list holds are not downloaded, and it is named at the end of the run and in
`run-summary.txt`. Resume reads no list, so it names the cards left out whose
records it passed over. Leaving a card out is your choice, so the list still counts
as whole. Empty, `[]`, leaves no card out, as before. Anything but a list of
names stops the run before the browser is asked anything. The setting can
leave out a card with its own ending too. It is in `config.json` only, and
the panel has no field for it yet.

On an ending two cards share, the run tells the card on show by its whole
label, its name as well as its digits, and chooses a card only by its option's
own id in the switcher. If that id is gone it stops rather than pick a card by
its digits. Two cards that share an ending and are both left in still stop the
run. When every card before it is left out and the card to read shares its
ending with one of them and is already on show, it cannot be reached through a
switch, so the run stops and asks you to choose any other card in the switcher
yourself and run again. A run that stopped partway can leave the card left
out's list under it, and both PDFs name the same digits. A setting that leaves
out every card stops the run too. For anyone whose endings all differ nothing
changes.

## If a site change breaks it

All the site-specific logic lives in `amex_site.py`. If American Express
redesigns its pages and discovery or download stops working, run `paperpull amex diagnose`
after signing in, it dumps the current page structure to `Diagnostics\` so the
selectors in `amex_site.py` can be updated to match.

## Setup / workflow

| Step | Command | What it does |
|------|---------|--------------|
| 1 | `setup.bat` | Creates `.venv`, installs Playwright + pypdf, downloads Chromium |
| 2 | `login.bat` | Opens Chromium (port 9227); sign in, open Statements & Activity, **leave open** |
| 3 | `paperpull amex diagnose` | Read-only look at the page structure; downloads nothing |
| 4 | `paperpull amex pilot` | 5 newest documents, then **stops** for your inspection |
| 5 | inspect the PDFs/CSV | You approve before anything bigger runs |
| 6 | `paperpull amex all` | Everything in scope (asks for `YES`) |
| any time | `paperpull amex resume` | Continue after an interruption; never redoes finished work |
| any time | `paperpull amex verify` | Re-validate every saved PDF |

## Delete-safe (paperless-ngx workflow)

Once a document downloads successfully it is remembered as done for good - you
can delete the PDF (e.g. after importing into paperless-ngx) and it will NOT
be re-downloaded. Each run writes `new-this-run.txt` listing exactly what was
downloaded that run. To rebuild deleted files, add `--redownload`.

## A second account

`paperpull amex add-account spouse` + `login.bat spouse` set up a second Amex login
with its own folders, browser profile, and debugging port - no re-downloading
and no mixing of data.

## Sensitive files

Statements and especially tax forms can contain your SSN and account numbers.
They're saved to the output folder you set as `output_dir` in `config.json`
(the default is this app's own folder). Keep it somewhere safe, and if that
folder syncs to a cloud drive, know these documents go with it. The index CSV
deliberately records **no** account numbers, balances, or SSN, only document
metadata (dates, titles, filenames).

## Tests

```
.venv\Scripts\activate
pytest
```
