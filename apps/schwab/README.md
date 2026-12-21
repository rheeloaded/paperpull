# Charles Schwab brokerage and bank statements, tax forms, letters and trade confirmations

This provider reads documents from a browser where you sign in yourself.
Passwords and verification codes are never handled by the downloader.

## Setup and use

1. Run `setup.command` (macOS) or `setup.bat` (Windows).
2. Copy `config.example.json` to `config.json` and set your local output folder.
3. Run `login.command` / `login.bat` and sign in yourself.
4. Run `paperpull schwab diagnose`, then `paperpull schwab pilot`.
5. Check the downloaded documents before using `paperpull schwab all`.

Existing download history is retained in the provider's local state files.
Deleting a downloaded file does not reset that history.

## Validation status

Uses current upstream core, standard launchers, a provider-local Python
environment, and a separate browser profile on port 9245.
Automated tests cover parsing, filing, document identity, browser configuration,
and request/control guards. Start with a small pilot and inspect its results.

## How it reads the site

Nothing on the page is clicked to find or fetch a document. Accounts and the
document list come from Schwab's statements gateway, the same JSON calls the
page itself makes, and each PDF is fetched from the gateway's download
endpoint with the session already in the browser. The statements page shares
its shell with a trade ticket, which is why the app stays off the page's
controls entirely. The one click it ever makes is on a "Continue session" or
"I'm still here" button when Schwab's timeout prompt appears.

Brokerage accounts come from the brokerage and view-only lists in that answer,
and an account in both is read once. Schwab Bank checking and savings accounts
are read from the banking lists, and each bank account's statements and tax forms
are asked for separately from other accounts, using the banking document
endpoint and the same account-id header. The bank document viewer uses the
same download endpoint, with the document types `BankStatements` and
`BankTaxForms`. No account-switching request is made.
A live checking account pilot successfully discovered its statements and saved
one verified PDF. The bank tax form list and download request have been observed
on the site, but a downloader pilot for tax forms is pending. Savings account
discovery is covered by synthetic tests but has not been tested live.

An accounts or documents answer
the app cannot read stops a Discover with nothing recorded, rather than read as
an empty list. During downloads a day's list that will not answer leaves the id
the record keeps to try, and a document that will not come goes to Manual
Review by itself. A Discover has been run on a view-only account, and a download
from one has not been seen yet, so start one with a pilot.

Download identifiers are opaque and not stable, so a document is identified by
what it is (type, name, date, account) plus its position among identical
descriptors on the same day. Before each download the list for that day is
fetched again, and the document taken is the one listed under the id its
record keeps, never whichever stands in its position, since a list in another
order puts another one there. When the ids no longer say which of two alike
was saved before, the one not yet saved is marked for manual review, to be
downloaded from Schwab's site by hand. If the account nickname on
Schwab changes, the labels change with it and history for that account starts
over, so pick a nickname and keep it.


## Maintenance

Provider behavior is in `schwab_site.py`; the command orchestration is in
`schwab_docs.py`. The storage specification and document rules define naming
and filing. Keep configuration, diagnostics, downloaded documents and browser
profiles private. Test fixtures must use synthetic names and identifiers.
