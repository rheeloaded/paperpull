# Atruvia (Volksbanken & Raiffeisenbanken)

Downloads account and card statements, securities and tax documents,
confirmations, other Postfach PDFs and PDF attachments of messages from
Atruvia OnlineBanking portals of German cooperative banks.

Based on the [Renault Bank direkt adapter](../renaultbank/README.md) by
[@MelleD](https://github.com/MelleD) and the PaperPull contributors
([#212](https://github.com/rheeloaded/paperpull/pull/212), AGPL-3.0).
The CDP example port is 9348.

**Tested at one bank on the contributor's own account.** A full run saved
several hundred PDFs across multiple customer mailboxes, including message
attachments; a repeat run saved nothing new. The direct customer-name
association was confirmed in a live Discover. The bank may not show the
names in every view, in which case the app uses stable mailbox labels.

Other banks using Atruvia have not been tested. Compatibility across all
Volksbanken and Raiffeisenbanken is not claimed. A Windows source-checkout
run was tested; packaged builds, Linux and PaperPull Server have not had a
live run.

## Set up your bank

In the panel, search for Atruvia, Volksbank or Raiffeisenbank and add Atruvia.
Complete the setup and check the selected data folder. If the provider folder
has not been created, complete setup before editing its configuration.
Before signing in, edit the `Atruvia Statements/config.json` in that data
folder. Set `base_url` to your own bank's genuine HTTPS origin, for example:

```json
"base_url": "https://www.example-bank.de"
```

Replace the example with your bank's actual origin. Do not copy sign-in
parameters, credentials or session tokens. The default is intentionally
empty. The adapter stops with configuration instructions if the address is
missing or invalid; it does not guess the bank. Verify the address yourself.
The API guard accepts only the configured exact origin, not sibling banks.

Open the sign-in window, sign in yourself, answer any two-factor prompt and
open the Postfach. Leave that window open. Try the newest few documents first
and check their PDFs; then choose the desired date range.

One sign-in that already exposes several holders needs only one configuration.
For a separate bank or login, use **More > Add another person** and edit
`base_url` in that new account's `config.<label>.json` before signing in.
Clear inherited `mailbox_names` in that new file. PaperPull assigns a separate
output folder, browser profile and CDP port. Keep the original account's
configuration and history unchanged; the app refuses histories belonging
to a different or unconfirmed bank. History import is not a way to switch
banks. Start with a clean archive for experimental histories that cannot
prove their bank identity. A native history moved with PaperPull's minimal
export is checked against its original bank key. The explicitly marked
pre-release false-success records are retried; no saved PDF is moved.

On PaperPull Server, the reviewed domain allowlist in the AppSpec currently
permits only the single bank domain listed in [storage.py](storage.py).
Another domain requires review before it can be enabled on Server. Other desktop banks do not need a code change if
their portal uses the same API.

## Commands in a checkout

Set up the shared Python environment and copy `config.example.json` to
`config.json` in this provider's folder, then set the bank URL as above.

```sh
./paperpull --root ./apps atruvia login
./paperpull --root ./apps atruvia discover
./paperpull --root ./apps atruvia pilot
./paperpull --root ./apps atruvia all
```

On Windows use the repository's `paperpull.py` with the shared environment's
Python. Resume carries on after a stopped run. Verify checks saved PDFs.
Rename previews a change unless you explicitly apply it; review the planned
names and paths first. An explicit Download again keeps the earlier saved
paths under the same native document identity using the core's multi-file
record, so Rename keeps those copies in their mailbox. Old extra copies
made by experimental versions have no reliable new history link; do not
infer their ownership from their names or refile them automatically.

## How it reads documents

The portal's own security service prepares its access cookie in the signed-in
page, as for Renault Bank direkt. The document API is called only from that
page, on its exact configured origin, with a fixed endpoint/method
allowlist and redirect refusal. The app lists all permitted customers,
Posteingang and Archiv, and message threads/attachments to their declared
totals. It does not save text-only messages or known non-PDF attachments.
Missing identities, counts, pages or contradictory lists stop the listing.

The bank's document-staging operation prepares an existing PDF; it uploads no
local file. Download tickets, access cookies and document tokens stay in the
page. Only document metadata and the requested PDF bytes leave the page.
The app presses no controls and does not call transfer, payment, account
setting, mark-read, archive or delete endpoints. Whether listing messages or
fetching their PDFs changes their read status as a side effect at the bank
has not been verified. A security prompt, sign-out or rate limit stops the run.

The persistent identity combines the bank origin, customer context and native
document or attachment ID (including its parent message). These IDs survived
the tested repeated scans. IDs from other banks are never treated as equal.
Names are associated only with an exact one-to-one customer-ID match from
visible DOM fields. If the match is incomplete or ambiguous, the app uses
the stable mailbox tag instead; optional local `mailbox_names` can label
confirmed tags. No PDF-content hash deduplication is performed. The established
PaperPull progress/index and naming mechanisms are used.

When one PDF cannot be fetched, the list is checked again. If the list is
complete and the session still valid, the single document fails; a session
failure or unreadable list stops further requests. A completed document is
remembered even if the PDF is later removed, unless explicitly downloading
again. Date filtering is local. Resume uses PaperPull's discovery history,
not a separate scan snapshot. The bank's category decides the document
folder; names use fixed wording from the document rules or category.
The core's delivery helper refuses a file that takes the chosen name
before delivery. A saved PDF that fails further validation is put aside
using the core's safe Manual Review move. If that move fails or is not
available on an older core, the file is flagged for manual review in place.
Use the current PaperPull core for the safe move.

## Help test it

Users of other banks are welcome to test with a Pilot and confirm the mailbox
and PDF counts. Do not share PDFs, configuration, progress, index files,
bank/customer IDs, tokens, browser profiles or raw page/network output.
A failed run writes a shaped `failure-*.json` report in Diagnostics, designed
to contain no text from your account. Read it through before attaching it to
an issue. Review the shaped Diagnose file before sharing it too.

## Development checks

```sh
python -m pytest apps/atruvia/tests -q
```

Run the repository-wide suites separately, as described in CONTRIBUTING.md.
The adapter tests use synthetic customer IDs, names, API responses and PDFs;
no bank connection is required. The JavaScript bridge is tested by Node and,
when installed, Playwright Chromium.
