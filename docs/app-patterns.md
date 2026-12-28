# How PaperPull apps find and save documents

**The same operations recur across businesses. Very few whole routes match.**
For example, 13 apps use a JSON list and fetch files inside the page. They
include DKB, UPS and myPay. DKB walks folders and offsets, UPS reads invoices,
and myPay starts on the open page. A shared function can check returned bytes.
Which request identifies one document and what proves a complete list still
belong to the provider.

Audited commit `005e40f8d13355f6d81ec245e2fd7cd0070571fd`. Rocket Mortgage
is the only app added or changed since the original survey at
`e5423dc547f0b0a7ac4b860671474c801f8cf633`. Line numbers refer to that
original commit. This is a local source review as of 2026-12-22.
[The inventory](app-patterns.json) gives the allowed answers, evidence in
tag order, app lists for each pattern and the exact dimensions compared
here. No providers were contacted.

## Findings

There are **125 apps** across seven panel groups. The two provider tables
and `gui/providers.json` agree on the set. There are 102 supported apps,
18 waiting for a tester and five shells. The comparisons exclude the
shells because they have no document route. Each app counts once,
with the full set of alternatives on each axis. A fallback adds a tag
even when another way usually works. Two apps match only when all their
tags match.

| Comparison across 120 built routes | Distinct combinations | Seen once | Apps in recurring combinations |
| --- | ---: | ---: | ---: |
| List sources and delivery methods | 60 | 41 | 79 |
| Also include session recovery, navigation and history | 112 | 106 | 14 |
| All 28 dimensions including dependencies and test support | 120 | 120 | 0 |

Eight source and delivery combinations occur at least four times each.
They account for 54 apps. There are 19 recurring combinations altogether
on these two axes. Using just `mixed` would hide differences such as Venmo
combining GraphQL with the visible page and embedded layout data, while
Bank of America cross-checks a list response against page links. Unknowns
can hide further differences. The last comparison also distinguishes
implementation choices, such as whether an app uses a shared test helper.

Business category is a poor predictor of the route. Among the built
apps, the 40 in banks, cards and payments have 38 combinations on the
second comparison. All 27 bills and utilities apps differ on that
comparison, as do all 16 shopping apps within their group.

- All 125 engines can attach to a sign-in browser with its own profile.
  Of the 119 built routes, 69 can reopen the provider through a callback,
  33 require a provider tab and 17 manage recovery locally. A direct URL
  says little about whether a session survives opening another tab.
- HTML participates in 72 lists, JSON in 51, GraphQL in nine, embedded
  data in two and calculated periods in two. Fifteen apps mix sources.
  History by date (39), pages (40) and multiple accounts (39) overlap.
- **21 use shared delivery**. Six call `deliver`, 14 call `place` and two
  call `render`. PayPal uses two of these. For the question in #362, 104 apps
  lack these calls. Of those, 98 have local delivery and six have no route.
  Lower-level capture, printing and PDF checks are shared more widely.
  All 21 use `StrictDelivery` in tests.
- Every built app uses progress, an index and list checkpoints. Keeping a
  successful key even when the file is gone prevents an import followed
  by deletion from triggering another download. An account, document
  kind, date or occurrence can change which records a key must separate.
- **20,872 tests collected** in the 125 app suites. A shell alone can have
  292 tests. Account evidence is a separate reading of the two tables,
  provider READMEs and `CHANGELOG.md`. There are 65 reported runs or
  confirmations, 28 limited reports, three attempts, two accounts without
  target documents, one archive-only report, two fresh pilots pending,
  14 explicitly untested and ten unknown. Historical evidence covers only
  the scope described there. For example, BW-Bank reports batch results
  while its panel route still awaits testing.

## What is still copied

Ranked by number of apps, then total lines. These are matching Python
functions and methods in `apps/*/*.py`. Compare syntax trees including
names, signatures and bodies after removing the leading docstring.
Comments and positions do not affect equality. Count physical lines from
`def` through the last statement, including internal comments and blanks.
The last numeric column sets aside one longest copy. It measures repeated
text, before any cost of interfaces, exceptions or tests.

| Function | Apps | Lines | Repeated lines | Work |
| --- | --- | --- | --- | --- |
| `journal()` | 123 | 1,422 | 1,410 | Create the journal on demand |
| `requests()` | 118 | 1,373 | 1,361 | Start observing calls on first use |
| `cmd_verify()` | 107 | 2,033 | 2,014 | Check indexed files |
| `_record()` | 106 | 1,166 | 1,155 | Store a processing result |
| `_already_done()` | 103 | 2,437 | 2,413 | Honor progress and redownload policy |
| `close()` | 102 | 1,486 | 1,469 | Release only owned resources |
| `_in_scope()` | 101 | 1,525 | 1,509 | Filter kind and date |
| `browser()` | 98 | 2,548 | 2,522 | Attach or open a browser context |
| `_pilot_report()` | 95 | 2,660 | 2,632 | Summarize the pilot |
| `_write_row()` | 82 | 1,683 | 1,660 | Append the document index row |

This table shows groups spanning at least 80 apps and 1,100 lines, taking
the most widespread match per function name. These ten groups total 18,333
lines, of which 18,145 repeat. Smaller repeated functions include
`ask` in 111 apps (777 lines). Even a large local capture routine
can be less uniform. One identical `_catch_pdf` group spans four apps and
764 lines. Similar logic with different selectors or order will not match.

**Start with composable helpers** around the existing
journal, request census, browser lifetime, progress and verification code.
The biggest matches by line count are pilot reporting, browser setup and
duplicate checks. A fix in any of those should reach the other copies.
Use configuration for stable facts already represented by `AppSpec`,
folders, columns and document rules. The starter sets up a disabled
shell and its tests. The 111 distinct routes give little support to
a generator that chooses a complete template based on business category.
Leave evidence for empty pages, allowed destinations, safe actions,
account boundaries and file identity with the person mapping the provider.

## Where the guides need context

These locations refer to the original survey. Several documents preserve
earlier designs and measurements. The safety requirements for new work
still apply.

| Original location | What to check in the tree |
| --- | --- |
| `CONTRIBUTING.md` line 418 | The example next port 9248 is taken in `apps/fidelity/config.example.json` line 6. Sam's Club already uses 9345. Check all example ports as the pull request checklist says on line 31. |
| `README.md` line 1070, `CONTRIBUTING.md` lines 424 to 426, `docs/adding-a-provider.md` lines 40 to 52 | “One file” understates the work. See `apps/strike/strike_docs.py` in `_take_month_csv` and `_take_year_csv`, `apps/kaiser/kaiser_medical.py` in `_capture_inline_pdf` and `apps/bwbank/bwbank_batch.py` in `check_zip`. |
| `CONTRIBUTING.md` lines 428 to 430 and 494 to 500, `docs/adding-a-provider.md` lines 23 to 26, `.github/PULL_REQUEST_TEMPLATE.md` lines 15 to 18 | Two regexes do not describe every existing press. See `core/tests/test_every_app_guard.py` lines 414 to 435, including eight apps with a guard for Diagnose only. `SECURITY.md` lines 33 to 43 documents one disclosure exception in `apps/aafmaa/aafmaa_site.py`, `is_view_disclosure`. Do not generalize it. |
| `docs/adding-a-provider.md` lines 88 to 103 | The three easy examples each have history logic in their site modules. See Redcard `_year_buttons`, T-Mobile `expand_all` and Dominion `_next_page`. The same guide flags Redcard session expiry on line 99. |
| `docs/adding-a-provider.md` lines 181 to 193 | The example Boolean downloader is only one interface. `apps/marcus/marcus_site.py` line 813 builds a request in `statement_request`. `apps/marcus/marcus_docs.py` line 599 passes it to `delivery.deliver`. |
| `docs/adding-a-provider.md` lines 330 to 340 | The `tabs.on_its_site` recipe covers 102 built engines. Some manage tabs separately. See `apps/uber/uber_receipts.py` in `_on_its_site` for two services and `apps/wealthfront/wealthfront_docs.py` in `page` for a new tab on attachment. |
| `CONTRIBUTING.md` lines 83 to 84 and 431 to 451 and `.github/PULL_REQUEST_TEMPLATE.md` lines 33 to 35 | A real pilot and repeat run describe a finished contribution. There are also accepted shells that cannot list yet. See `apps/progressive/progressive_site.py` in `collect_documents` and `gui/tests/test_a_first_shell_in_the_panel.py`. |
| `PROVIDERS.md` line 18 | ADP says nothing clicked. Its tax route uses `pressing.press_once` in `apps/adp/adp_site.py` line 855. `README.md` line 108 describes this identity check. |
| `docs/delivery-architecture.md` lines 4, 104 to 116, 131 to 152 and 215 | The 48 and 61 app snapshots and the Discover example predate the current routes. See `apps/discovercard/discovercard_site.py` in `statement_links` and `discovercard_collect_via_api` for HTML, and `apps/discoverbank/discoverbank_site.py` in `discoverbank_collect` for JSON. The attachment count is now 125. |
| `docs/delivery-architecture.md` lines 234 to 255 | Compare the proposed request with `core/paperpull_core/delivery.py` lines 115, 486, 617 and 663. A trigger, existing bytes and drawing now have separate entry points. |
| `docs/failure-diagnostics.md` lines 289, 425 and 438 to 442 | The 48 app count and pending request census are historical. All 125 engines call `failure.write_failure` and 122 construct `api_census.Requests`, defined in `core/paperpull_core/api_census.py` line 158. |
| `docs/file-naming.md` lines 3, 386 and 461 | The design and its sample predate `naming.render_path` and `storage.build_pdf_filename` in core. Amex now supplies the card label when switching and preserves an empty field for one card in `apps/amex/amex_docs.py` lines 480 to 512. |
| `docs/testing-a-provider.md` lines 124 to 129 | Separate the recorder from the panel's sign-in watch. `core/paperpull_core/signin_watch.py` reads local tab addresses and titles for eligible providers without reading sign-in fields. See `plan_for` and the `NOT_MAPPED` check. |
| `docs/testing-a-provider.md` lines 80 to 83 and 410 to 413 | The Windows signing descriptions differ. `tools/windows_sign.py` in `check_signed_files` checks signed artifacts. This audit did not inspect a released installer. |

## Reading the patterns

The 95 patterns below use all 125 directories, including dormant
infrastructure in shells. Rows overlap. `Local` means the provider supplies the operation or
policy. A local operation can call a lower-level module in the same table.
Core names refer to `core/paperpull_core/`. The inventory distinguishes
a direct call from recognizing a word, declaring a kind or naming a host.
A source pointer is a place to inspect, never proof that a live site still
behaves that way. For `unknown` the pointer identifies the relevant code
or provider entry where the question remains open.

### Session and navigation

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| Attach and keep a profile | 125/125 | `browser.open_signin_browser` | Open the configured profile, then attach to the signed-in window. |
| Watch for sign-in | 109/125 | `signin_watch.plan_for` | Panel only. The application still checks the page. |
| Reopen on the provider | 70/125 | `tabs.on_its_site` | Supply a provider-specific way back. |
| Require an existing tab | 33/125 | `tabs.on_its_site` | Stop without the required session. |
| Local tab handling | 17/125 | Local | Check page ownership in the app. |
| Address navigation | 101/125 | Local | Includes direct fallbacks and routes followed by a press. |
| Control navigation | 26/125 | Local | The site supplies the labels, order and page checks. |
| Start on the open page | 15/125 | Local | The person or a prior step has reached the right page. |

### Discovery and history

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| HTML list | 73/125 | Local | Read rows, links or choices. A virtualized table may show only part of a list. |
| JSON list | 51/125 | Local | Hear a list answer or ask for it from a known endpoint. |
| GraphQL | 9/125 | Local | Check the operation and response shape, including continuation signals. |
| Embedded page data | 2/125 | Local | Apple Store order data and Venmo layout evidence have different jobs. |
| Calculated periods | 2/125 | Local | Enumerate possible statements by period and verify what exists. |
| Multiple list sources | 15/125 | Local | Consult the individual source tags before choosing an example. |
| Next page or offset | 41/125 | Local | Follow the pager or page number and check for repeated or missing rows. |
| Continuation token | 8/125 | Local | Use the returned cursor. Detect loops or incomplete replies. |
| Year or date bounds | 39/125 | Local | Include each applicable period. A date in a title alone does not count. |
| Expand history | 23/125 | Local | Press a control for additional rows. |
| Scrolling history | 5/125 | Local | Look for rows loaded by scrolling. |
| Mailbox folders | 7/125 | Local | Cover the separate archive or message folders. |
| Refuse unhandled pages | 18/125 | Local | Detect a page or continuation the reader cannot safely follow. |
| Several accounts or cards | 39/125 | Local | Includes account groups and employers returned together. |
| Switch account or group | 11/125 | Local | Choose or expand an account in the interface. |
| Single account scope | 21/125 | Local | The route is limited to a selected or verified account. |

### Delivery

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| File URL | 44/125 | Local | Use a file address from a row, response or validated route. |
| Inside the page | 57/125 | Local | Use a page request or its own client. |
| Separate request | 42/125 | Local | Request the bytes outside the page. Check destination and redirects. |
| Capture an answer | 20/125 | Local | Keep document data from an answer associated with the action. |
| Blob | 21/125 | Local | Take bytes from an in-memory object or a blob download. |
| New tab or popup | 25/125 | Local | Correlate the tab with the action. Opening an ordinary navigation tab does not count. |
| Browser download | 38/125 | Local | Arm before pressing and distinguish the event from its saved copy. |
| Download directory | 21/125 | Local | Inspect a snapshot or use a capture that checks the folder. |
| Print a page | 26/125 | `receipt_pdf` | Render a page, frame or prepared HTML as a PDF. |
| Provider CSV | 2/125 | Local | A provider file, separate from the local index. |
| Separate ZIP export | 1/125 | `receipt_pdf.list_zip` | BW-Bank batch commands run outside normal progress tracking. |
| ZIP opening branch | 64/125 | `receipt_pdf.open_zip` | Code path only. Vanguard has a known earlier PDF gate. |
| Shared delivery | 21/125 | `delivery` | Union of the following three calls. |
| Call deliver | 6/125 | `delivery.deliver` | Arm and run a trigger. |
| Call place | 14/125 | `delivery.place` | Check and file bytes supplied by a route. |
| Call render | 2/125 | `delivery.render` | Check the result of a drawing function. |
| Local delivery | 99/125 | Local | A built route without these three calls may use capture or receipt_pdf. |

### Filing and identity

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| Progress and index | 120/125 | `storage` | JsonStore and CsvFile hold the records. The app decides when a key is done. |
| Purchase record | 14/125 | `models.Purchase` | Classify purchases and file receipts. |
| Document record | 111/125 | `doc_types` | Read document rules and configured kinds, including shell declarations. |
| Record-based name | 125/125 | `storage.build_pdf_filename` | Set the record fields before rendering a name. |
| Occurrence key | 26/125 | Local | A position among alike documents is part of the key. |
| Shared occurrence numbering | 26/125 | `keys` | Use stable_occurrences or told_apart. |
| Validate a PDF | 120/125 | `receipt_pdf.validate_pdf` | An engine call is independent of which identity facts are checked. |
| Declare expected facts | 20/125 | `identity.Identity` | Supply the facts that should identify this row. |
| Compare rivals | 13/125 | `identity` | Build rivals or compare candidate rows explicitly. |
| Check a receipt page | 6/125 | `page_check` | Check the address or page text before rendering. |

### Completeness and safety

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| List checkpoints | 120/125 | `listing.read_whole` | Record the start first. A stopped list stays distinct from a whole one. |
| Recheck before resuming | 23/125 | `listing.read_again_first` | A partial history may need a fresh listing. |
| Resume saved work | 97/125 | `listing` | Honor an incomplete listing even after finishing known documents. |
| Stop on a failed reread | 62/125 | `listing.read_again_stopped` | A list failure while taking a document can stop the run. |
| Stop after known rows | 21/125 | Local | The app has its own _stop_if_cut_short check. |
| Raise ListNotRead directly | 2/125 | `run_reporting.ListNotRead` | Other apps can reach the same signal in core. |
| Explicit expiry exception | 66/125 | Local | Provider-specific detection can distinguish a session failure from one refused document. |
| No provider presses | 58/125 | Local | No run presses in the census or the documented no-press route. |
| Shared press checks | 41/125 | `pressing` | Direct calls only. The provider still defines acceptable actions. |
| Defer unread messages | 6/125 | Local | Require evidence of prior reading or leave an unread item for the person. |
| Avoid a marking call | 4/125 | Local | Keep away from a separate action that changes read status. |
| CAPTCHA | 114/125 | Local | Vocabulary or documented check only. |
| MFA | 113/125 | Local | Vocabulary or documented check only. |
| TAN | 13/125 | Local | Vocabulary or documented check only. |
| Throttling | 125/125 | Local | Vocabulary or documented check only. |
| Documented read effect | 2/125 | Local | The provider can count a downloaded message as read. |
| Unresolved read effect | 6/125 | Local | Check the provider notes before including unread entries. |
| Positive empty result | 29/125 | Local | An empty answer or explicit empty state can finish discovery. |
| Empty list stops | 17/125 | Local | An empty or absent list can stop this run. |
| Conditional empty result | 41/125 | Local | The evidence applies to a particular account, period, answer or screen. |
| Warn and finish empty | 2/125 | Local | A warning can accompany a whole list with nothing to save. |
| Signed-out check | 54/125 | Local | Signed-out detection without an explicit SessionExpired raise in app code. |

### Other shared calls and test support

| Pattern | Apps | Core or local | Interpretation |
| --- | --- | --- | --- |
| Use api_census | 122/125 | `api_census` | Collect the shapes and outcomes of requests. |
| Use blob_capture | 3/125 | `blob_capture` | Arm the page to keep bytes from an object URL. |
| Use capture | 26/125 | `capture` | Take a download, tab, folder file or response, or fetch a file. |
| Use failure | 125/125 | `failure` | Write a failure report at a stop. |
| Use intake | 96/125 | `intake` | Read an answer or file under size or time limits. |
| Use journal | 125/125 | `journal` | Create a journal for run steps and selector counts. |
| Use not_shown | 15/125 | `not_shown` | Remember missing receipts across separate days. |
| Use ready | 2/125 | `ready` | Wait until a page condition holds. |
| Use recorder | 125/125 | `recorder` | Record steps after sign-in. |
| Use redact | 73/125 | `redact` | Set private words or mask text directly. |
| Use redirects | 18/125 | `redirects` | Check the destination on each redirect. |
| Use refused | 33/125 | `refused` | Check a refused document against a new list. |
| Use renaming | 125/125 | `renaming` | Review names or apply a rename. |
| Use restore | 1/125 | `restore` | Preserve the page across a print operation. |
| Use run_reporting | 125/125 | `run_reporting` | Report the run result to the panel. |
| Use saved_copy | 125/125 | `saved_copy` | Protect a saved record when trying again. |
| Use scope | 38/125 | `scope` | Pass a period filter to listing. |
| Use tabs | 108/125 | `tabs` | Check the tab with on_its_site before taking a file. |
| Use urls | 119/125 | `urls` | Check a destination through is_safe_url. |
| Use words | 125/125 | `words` | Get the provider vocabulary for shaped diagnostics. |
| Test support | 81/125 | `testkit` | Tests reference shared fixtures or helpers. |
| Exercise shared delivery | 21/125 | `testkit.StrictDelivery` | Test with a stand-in that checks the delivery contract. |

### Where a route needs judgment

**How to reach and read the list.** A single-page application can lose
its session on a fresh navigation. Amex navigates by pressing controls
through `goto_documents`, while Citi can read a JSON list. “Address”
covers reaching the page by URL even if the history then needs controls.
A browser that can attach to a profile may still need the original tab.
A sign-in plan uses address and title evidence only. Eleven built routes
lack a plan. The five shells suppress it with `NOT_MAPPED`.
Check the actual list input. Costco's `fetch_history` reads HTML rows.
Apple's `read_init_data` and Venmo's `window.__NEXT_DATA__` contribute
different evidence. In Venmo the layout helps interpret the page.

**Deciding when to stop.** Successful navigation alone cannot establish
an empty account. The inventory finds 29 acceptances, 16 stops,
41 conditional cases, two whole lists with warnings (American Family and
Apple Card) and 31 unresolved cases. A zero in one year can coexist with
statements in another. A repeated cursor, a missing next page or a lost
account means the rest of the list can be unknown. Eighteen routes detect
history they cannot walk. Two have no clear history classification.

Every built engine marks the start and has a way to mark a whole list.
Scalable and Strike raise `ListNotRead` directly. The other 117 reach
the signal through `listing`. There is no `finish_partial` symbol at this
commit. Check `listing.read_again_stopped`, `_stop_if_cut_short` and
`pressing.Stop` with `list_unread` for related behavior. Of the built
engines, 23 check whether to list again before resuming and 96 use saved
work. A run can finish the known documents while the list is incomplete.
A signed-out page and one refused document need separate handling.
See `refused.list_again` for a second check against the list.

**What arrives.** A direct URL describes where to find a file. The page
client and a separate request describe how to get it. An event, a folder
copy, a response and a popup can be alternative observations of one
action. Count only the paths selected by the app, including explicit
fallbacks. Passing a download directory to `deliver` counts as enabling folder
capture. Its `_order` makes download, response and tab handling available
even when the app hints at only one. Those implicit alternatives are
excluded from the app tags. A ZIP branch in 64 engines is a separate
measure. The earlier PDF gate for Vanguard
is recorded in `core/tests/test_every_app_opens_a_zipped_download.py`
lines 516 to 517. BW-Bank's separate batch command checks the ZIP and
can save the batch again outside ordinary progress. Anthem and Strike
take provider CSVs. No provider XLS or XLSX retrieval was identified.
Local CSV indexes and spreadsheet exports serve a different purpose.

**What to file.** The 14 purchase engines use `Purchase.key`. Among the
other built engines 74 have an ID or field branch, 26 include an occurrence,
three use other field combinations and two use a digest. Even a valid PDF
can be the wrong statement. Only 20 apps construct `identity.Identity`
directly. Review rival rows, repeated dates, legacy keys, the document's
account and the record fed to storage. The inventory lists each example
configuration's `document_types` under `configured_kinds`. A declared kind
can be reserved for future use. The two store shells already declare
receipts using document engines.

**What a read can change.** The TSP and Hanseatic READMEs describe a read
status change. BW-Bank, Fidelity Direct, ING, Renault Bank, Santander and
Sparkasse PC describe a possible or unresolved effect. Six apps defer
unread items. Four avoid a separate marking action. For example, DKB skips
that call and Anthem gets letter bodies from the list. Unknown also covers
providers with no apparent postbox. Do not assume that an unseen item is
safe to open. A refusal tag is one example from the blocklist, such as a
transfer or a renewal. Review the entire guard, the control context and
destination. A shared press check alone cannot decide which action is
appropriate. CAPTCHA, MFA, TAN and throttling counts include inherited
detection text. They measure recognition code or documentation, without
establishing which challenges a person will see. Leave sign-in and
challenges to the person.

Provider code also explains local constraints. In
`apps/mypay/mypay_site.py` the consent banner belongs to the person.
`apps/adp/adp_site.py` uses `PAY_DATES_TO_ASK` for a bounded pay history.
`apps/ukg/ukg_site.py` walks employers with `company_ids`. In
`apps/costco/costco_site.py` the receipt dialog holds a Print Receipt
link that would open a system dialog. Costco renders the contents itself.
Amazon's `daily-limit.json` in `apps/amazon/amazon_receipts.py` reflects
a daily order limit, so reaching a limit can leave work for another day.

**Portal names are code evidence only.** The site modules for NW Natural
and Marin Water both name Paymentus. One uses `ipn2.paymentus.com` and
fetches inside the page. The other checks the merchant on
`ipn4.paymentus.com` and fetches from a separate Dataprose viewer without
the portal cookies. UPS names Paymentus too and reads JSON. Bilt and
Coinbase mention `cardless.com` but use different lists. A common sign-in
service, host or product name is a lead for reading code. It establishes
neither a common operator nor permission to reuse a host allowlist.

## What core already provides

Every module in [paperpull_core](../core/paperpull_core) is listed here.
The direct-use counts above cover selected calls. An app can also benefit
through another module.

| Modules | What an app can reuse |
| --- | --- |
| `__init__`, `spec` | Public exports and `AppSpec`, `Folder`, `CsvSpec`, document and receipt defaults. |
| `countries`, `ports` | Validate and format country and store declarations. Detect conflicting browser ports across account configs. |
| `browser`, `host_sandbox` | Open the sign-in browser with its profile and debugging port. Check host support for browser isolation. |
| `signin_watch`, `tabs`, `closing_tabs` | Derive a sign-in plan, choose a provider tab, track tabs opened for a run and bound cleanup time. |
| `urls`, `redirects` | Parse and check destinations and check each redirect before following it. |
| `controls`, `pressing` | Read control labels and context, filter selectors, identify overlays and pagers, check what is on top and stop on an unsafe or unanswered press. |
| `ready`, `restore` | Wait for a page condition under a time budget. Save and restore page changes around printing. |
| `session_prompt` | Stop the run, pressing nothing, while a provider asks whether anybody is still there. |
| `scope`, `dates` | Limit periods to the requested window and interpret dates, years and period text. |
| `listing`, `refused`, `run_reporting` | Track incomplete listings, resume, check a refusal against a new list and report counts and stops to the panel. |
| `intake`, `characters` | Bound incoming data, downloads and waits. Keep JSON and text valid across character boundaries. |
| `capture`, `blob_capture` | Take a download, check a folder, inspect a PDF tab, fetch bytes or capture a short-lived object URL. |
| `delivery` | Use `DocumentRequest` and `deliver` for an action, `place` for supplied bytes and `render` for a drawing function. Stage and check before filing. |
| `receipt_pdf`, `pdf_reader` | Print pages, frames or inert HTML, inspect ZIPs and validate PDFs. Extract PDF text in a bounded process. |
| `identity`, `page_check` | Compare expected facts and rivals. Check the address or text of a receipt page. |
| `keys`, `saved_copy`, `not_shown` | Migrate account keys, number occurrences, preserve the previous save on a failed retry and track receipts missing across days. |
| `models`, `doc_types`, `classification`, `meijer_items` | Shared purchase, item and processing states, document rules and filters, purchase categories and significant items, and a Meijer receipt parser. |
| `storage`, `naming`, `renaming` | Bind a provider's paths, records and index. Render patterns, aliases and folders. Plan, review and apply renames with their ledger changes. |
| `shared_folder`, `sheets` | Keep writes inside server data folders and handle spreadsheet text safely in CSV and XLSX. |
| `words`, `redact` | Keep fixed words, shape labels, URLs and structures and mask private text. Use shaped writes for diagnostics. |
| `failure`, `journal`, `api_census` | Build a failure report from approved data, track steps and selector counts and describe request shapes and outcomes. |
| `recorder` | Observe a person's steps on the intended tab, check what can be recorded and stop via the recording stop file. |
| `testkit` | Supply synthetic files, assertions about capture calls, simulated delays and isolated browser fixtures. |

### Existing starting pieces

- `paperpull.py` dispatches commands. In [tools](../tools),
  `make_unix_launchers.py` derives command launchers from batch files.
  `add_account.py` prepares another account's config, profile and port.
  `make_sample.py` produces invented archive trees and PDFs.
  None generates a provider implementation.
- Each engine has Diagnose and Record. See `recorder.record_session`,
  the provider's `survey` and `words.words_for`. `read_recording.py`
  outlines recorded structure, steps, effects and requests and suggests
  locator code. Such a suggestion still needs a safety review. A report
  must keep document content out of logs, failure files and errors.
- `naming_fields.py` measures field availability, `identity_fit.py`
  checks matching against an existing archive and `delivery_census.py`
  searches source for delivery mechanisms. Text matches can include
  unused branches. `rounds.py` measures repair history.
- `export_purchases.py` and `export_transactions.py` build local
  spreadsheets. `status.py` and `status.bat` report archive freshness.
  `check_installs.py` compares installed code. `migrate.py` and
  `upgrade.py` support existing installations.
- `changed_callers.py`, `worktree.py`, `run_all_tests.py`,
  `suite_times.json` and `pytest_plugins/core_part.py` and
  `where_it_failed.py` support change review, isolated suites, timing
  and failure reporting. `release.sh`, `release_assets.py`,
  `release_runs.py`, `release_windows.py`, `windows_sign.py` and
  `authenticode.py` handle packaging and signing. `snapshot_traffic.py`
  records repository traffic.
- Root `conftest.py` keeps suites separate. Core's `tests/conftest.py`
  has `make_spec`, `bound_spec` and a guard against using a real browser
  port. `testkit` supplies `sample_pdf`, `text_pdf`, `receipt_app`,
  `Filed` and `file_a_receipt`. Use `StrictDelivery` and `Call` for the
  delivery contract. `stall_reads`, `TabsHeardLate`, `ClosesThatNeverFinish`,
  `Wait` and `Waits` exercise timing. `drawn_browser`, `FreshBrowserError`,
  `NoDebugPort`, `tabs_of`, `open_tab`, `close_tab` and `keep_only` cover
  fresh browser and tab setup.
- The 60 [core census files](../core/tests) named `test_every_app_*`
  check shared rules across apps. Start with `guard` and `url_guard` for
  allowed actions and destinations, `opens_its_own_pages` for tab ownership,
  `calls_delivery_right` for arguments, `numbers_documents_the_same_way`
  for keys, `stops_when_its_list_stops_while_it_downloads` for partial
  lists and `reports_failure` for diagnostics. Other groups cover accounts,
  calendars, naming, renames, retries, index rows, file boundaries,
  safe waits, packaging and countries. Several have explicit app sets.
  Check the relevant sets when adding an app.

### How the first shells were made

The Progressive, Office Depot and Sam's Club change cloned CIBC and MBNA.
See the history of [Progressive](../apps/progressive) in `aeb188be`.
The three use separate front pages, profiles and ports 9343 through 9345.
Each limits observation to its own domain while the sign-in hosts are
unmapped. The insurance guard refuses claims actions, quotes and renewals.
The store guards refuse checkout, returns and membership changes. Their
declared kinds and local folders already differ.

In `progressive_site.py`, `NOT_MAPPED` stops automatic sign-in detection.
`survey` and Record work on the page a person leaves open.
`collect_documents` and `download_document` raise `NotBuilt`. The engine
does not mark the list whole. Resume has no list. The three shells each
carry roughly 950 lines of engine code. Their suites include
`test_a_shell_reads_nothing.py`, `test_diagnose_and_record_agree_in_a_browser.py`,
`test_doc_types.py` and `test_spec.py`.

The change also touched both tables, `gui/providers.json`, `SECURITY.md`,
the guard and stopped-list sets, `test_every_diagnose_lists_as_its_discover_does.py`,
`test_signin_watch.py`, `gui/tests/test_a_first_shell_in_the_panel.py` and
suite timings. The issue forms distinguish requests, work in progress,
breakage and features. The new-provider checklist in the pull request
template describes a finished route.

### When Record must wait

[Rocket Mortgage](../apps/rocketmortgage) adds a preflight check. A page
can still show **Sign out** while asking for a verification code. In
`rocketmortgage_docs.py`, `cmd_record` selects the provider tab with
`page_to_watch` and calls `recording_refusal` before `record_session`.

In `rocketmortgage_site.py`, `recording_refusal` requires a sign-out
control and checks the whole page. It calls `_verification_in_view` to
check frames. Record refuses to start if the page or a provider frame
shows a sign-in or verification prompt or cannot be read. Blank frames
inherit the parent's site. For another site's frame, Record checks only
the host and path. A sign-in or CAPTCHA address stops Record without
reading the frame's contents.

## Representative starting points

The first eight rows cover every source and delivery combination found
in at least four built apps. The rest illustrate harder cases or shared
entry points. Matches count the two axes only. The core column describes
the chosen app. All are supported and have tests for the behavior worth
studying. Prefer a small example of the part needed. Review its limits
before borrowing a whole route.

| App | Matches | List sources | Delivery | Core delivery | Why start here |
| --- | --- | --- | --- | --- | --- |
| [dkb](../apps/dkb) | 13 | json | page-fetch | local | Separate offset walks for documents and messages. Uses shared numbering and refuses broken list answers. 162 tests collected. |
| [starlink](../apps/starlink) | 9 | html | direct-url, request | local | Checks the invoice grid total, each page change and the PDF number and dates. Keeps requests on the same origin. 41 tests collected. |
| [costco](../apps/costco) | 8 | html | print | render | Quarter and tab selection before isolated receipt capture. Uses delivery.render and compares competing receipts. 204 tests collected. |
| [amazonvisa](../apps/amazonvisa) | 6 | json | direct-url, page-fetch | local | Several contracts and categories through one page client. Checks the ticket and uses shared occurrence numbering. 164 tests collected. |
| [marcus](../apps/marcus) | 5 | html | download-event | deliver | Year picker with a positive empty state. Combines a guarded press, expected identity and delivery.deliver. 80 tests collected. |
| [wellsfargo](../apps/wellsfargo) | 5 | html | download-event, folder, new-tab, page-fetch, request, response | local | Account picker plus ordered capture fallbacks. Covers ZIPs and folder delivery. Study the checks before reusing this long local capture. 392 tests collected. |
| [cloudflare](../apps/cloudflare) | 4 | json | direct-url, request | local | Verifies the selected account and page number, then checks the invoice contents on repeated dates. 131 tests collected. |
| [ing](../apps/ing) | 4 | html | direct-url, page-fetch | local | Follows account tabs by address, rereads the row and checks links without pressing a message control. 621 tests collected. |
| [chasebusiness](../apps/chasebusiness) | 2 | html, json | download-event, folder | local | Matches menu selection, list response and row before the guarded download. Tests both account shapes. 239 tests collected. |
| [ziply](../apps/ziply) | 2 | graphql | direct-url, page-fetch | local | A GraphQL billing list with a selected account and an explicit stop on a failed or empty answer. 135 tests collected. |
| [venmo](../apps/venmo) | 1 | embedded, graphql, html | print | local | Combines page layout, GraphQL completeness and visible transactions before printing a month. 150 tests collected. |
| [paypal](../apps/paypal) | 1 | html, json | blob, direct-url, download-event, folder, page-fetch, request | deliver, place | Personal and business paths exercise both deliver and place. Handles same-period rivals and a stopped reread. The business route awaits a live run. 559 tests collected. |
| [strike](../apps/strike) | 1 | json | csv, page-fetch | place | Checks CSV periods separately from PDF identity. Uses place and preserves an incomplete tax listing. The original account had no tax forms. 230 tests collected. |
| [bofa](../apps/bofa) | 1 | html, json | direct-url, page-fetch | place | Compares account and year replies with page links, checks competing documents and uses place. 478 tests collected. |
| [amazon](../apps/amazon) | 2 | html | direct-url, print, request | local | Covers a per-year purchase history, daily limits, direct invoices and a print fallback. 578 tests collected. |

## All apps

Tests are collected in a separate process per app with
`python -m pytest -p no:cacheprovider -q --collect-only tests` from that
app's directory. They are counts of cases, without a pass or fail result.
Live evidence describes a statement in repository documentation.
`Unknown` means no clear confirmation was located. For a source, follow
the app's `live_validation.evidence` in [the inventory](app-patterns.json).
Each other classification has its own evidence. The panel group is
independent of the technical columns.

| App | Tests | Name | Group | State | Live evidence | List sources | History | Delivery | Core delivery |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `aafmaa` | 59 | AAFMAA (Armed Forces Mutual) | insurance | supported | reported | html | pages | download-event, new-tab, request, response | local |
| `adp` | 40 | ADP Workforce Now | pay | supported | reported | json | periods | direct-url, page-fetch, response | local |
| `affirm` | 33 | Affirm | loans | supported | reported | json | cursor | print | local |
| `aliexpress` | 67 | AliExpress | shopping | supported | reported | json | load-more, pages | print, response | local |
| `ally` | 142 | Ally Bank | banks | supported | reported | json | multiple-accounts, periods | blob, download-event, new-tab, page-fetch, response | local |
| `alpaca` | 204 | Alpaca (Live brokerage account) | investing | supported | reported | html, json | pages | download-event, folder | local |
| `amazon` | 578 | Amazon | shopping | supported | limited | html | pages, periods | direct-url, print, request | local |
| `amazonvisa` | 164 | Amazon Visa (Openbank Pay) | banks | supported | reported | json | multiple-accounts | direct-url, page-fetch | local |
| `amex` | 203 | American Express | banks | supported | attempt | html | multiple-accounts, switcher | download-event | local |
| `amexbanking` | 122 | American Express Banking (deposits) | banks | supported | limited | json | selected-account | page-fetch | local |
| `amfam` | 447 | American Family Insurance | insurance | waiting | attempt | html | load-more | blob, download-event, folder, new-tab, page-fetch, request, response | local |
| `anthem` | 378 | Anthem BCBS (Elevance, 14 Blue states) | insurance | supported | limited | json | pages, periods | csv, page-fetch, print | local |
| `aok` | 898 | AOK (Meine AOK, every regional AOK) | insurance | waiting | untested | json | stop-if-more | direct-url, request | place |
| `apple` | 186 | Apple (App Store and Apple Store) | shopping | supported | reported | embedded, json | cursor, multiple-accounts | print | render |
| `applecard` | 80 | Apple Card and Apple Savings | banks | supported | reported | html | load-more, multiple-accounts | blob, download-event, folder, new-tab, page-fetch, request, response | local |
| `att` | 133 | AT&T (Mobility, Fiber, Internet) | bills | supported | reported | html, json | load-more, pages, selected-account | blob, download-event, folder, new-tab, page-fetch, request, response | local |
| `bbva` | 325 | BBVA Germany | banks | supported | limited | json | cursor, periods | blob, direct-url, page-fetch | local |
| `bestbuy` | 118 | Best Buy | shopping | supported | reported | graphql | pages, periods | print | local |
| `bilt` | 194 | Bilt Card (Bilt Card 2.0, serviced by Cardless) | banks | supported | reported | html, json | selected-account, stop-if-more | direct-url, new-tab, request | local |
| `bofa` | 478 | Bank of America | banks | supported | limited | html, json | multiple-accounts, periods | direct-url, page-fetch | place |
| `bwbank` | 59 | BW-Bank (LBBW) | banks | waiting | limited | html | folders, pages | batch-zip, direct-url, download-event, page-fetch | local |
| `capitalone` | 44 | Capital One | banks | supported | pending | json | multiple-accounts, periods | direct-url, page-fetch | local |
| `cetera` | 51 | Cetera (AdviceWorks) | investing | supported | reported | json | multiple-accounts, pages | direct-url, page-fetch | local |
| `chase` | 436 | Chase (credit cards) | banks | supported | reported | html | load-more, multiple-accounts, pages, periods, switcher | blob, download-event, new-tab, page-fetch | local |
| `chasebusiness` | 239 | Chase Business (business document center) | banks | supported | limited | html, json | multiple-accounts, periods, switcher | download-event, folder | local |
| `check24` | 520 | CHECK24 (Kundenbereich) | bills | waiting | untested | json | stop-if-more | direct-url, request | place |
| `cibc` | 292 | CIBC (Canadian Imperial Bank of Commerce, CIBC Online Banking) | banks | shell | untested | shell | shell | shell | shell |
| `citi` | 57 | Citi (credit cards) | banks | supported | reported | json | multiple-accounts | page-fetch | local |
| `cloudflare` | 131 | Cloudflare | bills | supported | reported | json | pages, selected-account | direct-url, request | local |
| `coinbase` | 198 | Coinbase | investing | supported | reported | graphql, html, json | cursor, load-more, multiple-accounts, periods | direct-url, download-event, folder, request | local |
| `comdirect` | 618 | comdirect | banks | waiting | untested | html | stop-if-more | direct-url, request | place |
| `consorsbank` | 309 | Consorsbank | banks | waiting | untested | json | multiple-accounts, pages, periods, selected-account | direct-url, page-fetch | local |
| `costco` | 204 | Costco Wholesale | shopping | supported | reported | html | periods | print | render |
| `direkt1822` | 113 | 1822direkt | banks | supported | reported | json | folders, pages | direct-url, page-fetch | local |
| `discoverbank` | 96 | Discover Bank (deposits) | banks | supported | limited | json | multiple-accounts | page-fetch | local |
| `discovercard` | 46 | Discover (credit cards) | banks | supported | reported | html | load-more, multiple-accounts, pages, periods, switcher | direct-url, request | local |
| `dkb` | 162 | DKB (Deutsche Kreditbank) | banks | supported | reported | json | folders, multiple-accounts, pages | page-fetch | local |
| `dominion` | 28 | Dominion Energy (VA) | bills | supported | unknown | html | pages | download-event | local |
| `ebay` | 50 | eBay | shopping | supported | reported | html | load-more, periods, scroll | print | local |
| `etrade` | 549 | E*TRADE | investing | supported | limited | html, json | load-more, multiple-accounts, pages, periods | download-event, folder, new-tab, page-fetch, request, response | local |
| `ezpassva` | 26 | E-ZPass Virginia | bills | supported | reported | html | selected-account | direct-url, page-fetch | local |
| `fairfaxwater` | 34 | Fairfax Water (VA) | bills | supported | reported | html | load-more | new-tab, response | deliver |
| `fedex` | 69 | FedEx (Billing Online) | bills | waiting | no-documents | json | selected-account | direct-url, page-fetch, request | local |
| `fidelity` | 99 | Fidelity Investments | investing | supported | reported | json | multiple-accounts, periods | page-fetch | local |
| `fidelitydirect` | 159 | Fidelity Direct (Germany, Fidelity International) | investing | waiting | limited | json | multiple-accounts, stop-if-more | page-fetch | local |
| `firsthorizon` | 169 | First Horizon Bank | banks | supported | reported | html | multiple-accounts, switcher | download-event, folder, new-tab | local |
| `gap` | 48 | Gap Inc. (Gap, Old Navy, Banana Republic, Athleta) | shopping | supported | unknown | html | scroll | print | local |
| `github` | 53 | GitHub | bills | supported | reported | html | pages | direct-url, page-fetch, print | local |
| `golden1` | 163 | Golden 1 Credit Union | banks | supported | reported | html | multiple-accounts, pages, switcher | download-event, folder, new-tab, page-fetch, request, response | local |
| `hanseatic` | 124 | Hanseatic Bank | banks | waiting | limited | html | load-more | blob, download-event | local |
| `homedepot` | 74 | The Home Depot | shopping | supported | reported | json | pages, periods | print | local |
| `ibkr` | 72 | Interactive Brokers | investing | supported | reported | html | periods, selected-account | download-event, folder | local |
| `ing` | 621 | ING (ING-DiBa) | banks | supported | limited | html | folders, multiple-accounts, scroll, stop-if-more, switcher | direct-url, page-fetch | local |
| `invest529` | 37 | Invest529 (Virginia529 / Commonwealth Savers) | investing | supported | reported | json | multiple-accounts | page-fetch | local |
| `irs` | 62 | IRS (Individual Online Account) | bills | supported | reported | json | unknown | direct-url, request | local |
| `kaiser` | 49 | Kaiser Permanente | insurance | supported | limited | html | pages | blob, print, response | local |
| `kroger` | 168 | Kroger (Pick 'n Save, Metro Market, Fred Meyer, Ralphs and the rest) | shopping | supported | reported | json | pages | print | local |
| `lowes` | 58 | Lowe's Home Improvement | shopping | supported | reported | html | pages | print | local |
| `marcus` | 80 | Marcus by Goldman Sachs | banks | supported | reported | html | multiple-accounts, periods | download-event | deliver |
| `marinwater` | 38 | Marin Water (CA) | bills | supported | reported | html | selected-account, stop-if-more | direct-url, request | local |
| `mbna` | 266 | MBNA (Canada, credit cards) | banks | shell | untested | shell | shell | shell | shell |
| `meijer` | 298 | Meijer | shopping | supported | limited | html | pages | blob, direct-url, download-event, new-tab, page-fetch, print, response | local |
| `mercury` | 61 | Mercury | banks | supported | reported | html | stop-if-more | direct-url, request | local |
| `mtb` | 57 | M&T Bank | loans | supported | reported | html | periods | direct-url, request | local |
| `myecp` | 20 | MILITARY STAR card (MyECP, Exchange Credit Program) | banks | supported | reported | html | multiple-accounts | page-fetch | local |
| `mypay` | 59 | DFAS myPay | pay | supported | limited | json | unknown | page-fetch | local |
| `navyfederal` | 69 | Navy Federal CU | banks | supported | archive | html | multiple-accounts, periods, switcher | blob, new-tab, page-fetch | deliver |
| `nelnet` | 43 | Nelnet | loans | supported | reported | html | pages | download-event, folder, new-tab, print, request, response | local |
| `netbenefits` | 159 | Fidelity NetBenefits | investing | supported | reported | html, periods | multiple-accounts, periods, switcher | print | local |
| `newrez` | 124 | Newrez | loans | supported | reported | html | load-more, periods | download-event, folder, new-tab, page-fetch, request, response | local |
| `norisbank` | 58 | norisbank | banks | waiting | limited | html | stop-if-more | blob, download-event | local |
| `nwnatural` | 67 | NW Natural (natural gas, Oregon and Washington) | bills | supported | reported | html | selected-account, stop-if-more | direct-url, page-fetch | local |
| `officedepot` | 162 | Office Depot | shopping | shell | untested | shell | shell | shell | shell |
| `optum` | 51 | Optum Bank (HSA) | insurance | supported | limited | html | multiple-accounts | direct-url, request | local |
| `paylocity` | 22 | Paylocity | pay | supported | limited | json | periods | request | local |
| `paypal` | 559 | PayPal | banks | supported | limited | html, json | pages, selected-account | blob, direct-url, download-event, folder, page-fetch, request | deliver, place |
| `pge` | 149 | PG&E (Pacific Gas and Electric) | bills | supported | reported | html | pages | blob, download-event, new-tab, page-fetch, request, response | local |
| `poppins` | 116 | Poppins Payroll (household employers) | pay | supported | reported | html | pages, periods | direct-url, print, request | local |
| `portlandgeneral` | 62 | Portland General Electric (PGE, Oregon) | bills | supported | reported | graphql | pages, selected-account | page-fetch | local |
| `progressive` | 173 | Progressive | insurance | shell | untested | shell | shell | shell | shell |
| `raisin` | 229 | Raisin (Weltsparen, savings marketplace) | banks | waiting | untested | json | multiple-accounts, stop-if-more | page-fetch | place |
| `redcard` | 36 | Target RedCard / Circle Card (TD Bank) | banks | supported | unknown | html | periods | download-event | deliver |
| `renaultbank` | 244 | Renault Bank direkt | banks | supported | reported | json | cursor, folders, multiple-accounts | page-fetch | local |
| `republicservices` | 544 | Republic Services (trash and recycling) | bills | waiting | untested | html | selected-account, stop-if-more | direct-url, new-tab, request | place |
| `robinhood` | 269 | Robinhood | investing | supported | limited | html | load-more, multiple-accounts | direct-url, download-event, request | local |
| `rocketmortgage` | 271 | Rocket Mortgage | loans | waiting | limited | html | pages | direct-url, request | local |
| `samsclub` | 162 | Sam's Club | shopping | shell | untested | shell | shell | shell | shell |
| `santander` | 115 | Santander 1Plus Visa Card (Openbank Postbox) | banks | waiting | limited | html | stop-if-more | blob, download-event | local |
| `santanderus` | 549 | Santander Bank | banks | supported | reported | html | multiple-accounts, pages | blob, download-event, new-tab, page-fetch, request | place |
| `sba` | 185 | SBA (MySBA Loan Portal) | loans | waiting | untested | html | load-more | download-event, folder, new-tab, page-fetch, request, response | local |
| `scalable` | 510 | Scalable Capital | investing | waiting | limited | graphql | cursor, folders, selected-account | direct-url, page-fetch | place |
| `schwab` | 118 | Charles Schwab | investing | supported | limited | json | multiple-accounts | page-fetch | local |
| `sdge` | 134 | SDG&E (San Diego Gas & Electric, My Energy Center) | bills | supported | reported | html | selected-account, stop-if-more | direct-url, request | local |
| `shelbycounty` | 35 | Shelby County Trustee (Memphis, TN property tax) | bills | supported | reported | html | pages | blob | local |
| `simmons` | 156 | Simmons Bank (Banno online banking, a loan) | loans | supported | reported | html, json | periods, selected-account, stop-if-more | blob, download-event, folder, request | local |
| `simplisafe` | 44 | SimpliSafe | bills | supported | unknown | html | pages | print | local |
| `smud` | 18 | SMUD (Sacramento Municipal Utility District) | bills | supported | reported | html | load-more | download-event, folder, new-tab, page-fetch, request, response | local |
| `sonic` | 51 | Sonic | bills | supported | reported | html | stop-if-more | direct-url, request | local |
| `sparkassepc` | 94 | Sparkasse Pforzheim Calw | banks | supported | reported | html | folders, pages | direct-url, page-fetch | local |
| `spectrum` | 162 | Spectrum (Charter) | bills | supported | limited | graphql | multiple-accounts | blob, print, response | local |
| `starlink` | 41 | Starlink | bills | supported | reported | html | pages | direct-url, request | local |
| `statefarm` | 353 | State Farm | insurance | supported | reported | html, json | load-more, periods | blob, download-event, folder, new-tab, page-fetch, request, response | local |
| `strike` | 230 | Strike (strike.me) | investing | supported | limited | json | stop-if-more | csv, page-fetch | place |
| `stripe` | 58 | Stripe (merchant Dashboard) | banks | waiting | no-documents | json | cursor, selected-account | direct-url, page-fetch, request | local |
| `target` | 183 | Target | shopping | supported | attempt | html | load-more, periods | download-event, new-tab, print | local |
| `tmobile` | 29 | T-Mobile | bills | supported | unknown | html | load-more | download-event, folder | deliver |
| `traderepublic` | 199 | Trade Republic | investing | waiting | untested | periods | periods | page-fetch | place |
| `treasurydirect` | 83 | TreasuryDirect (U.S. Treasury, savings bonds and Treasuries) | investing | supported | limited | html | multiple-accounts, periods, selected-account | print | local |
| `tsp` | 25 | Thrift Savings Plan (tsp.gov) | investing | supported | reported | json | pages | page-fetch | place |
| `tualatin` | 130 | City of Tualatin, Oregon (Tualatin Water, CivicPay Online) | bills | supported | reported | html | stop-if-more | print | local |
| `uber` | 155 | Uber (rides and Uber Eats) | shopping | supported | reported | graphql, json | cursor, periods | direct-url, page-fetch | place |
| `ubiquiti` | 43 | Ubiquiti Store (store.ui.com, UniFi and UISP equipment) | shopping | supported | reported | graphql | pages | direct-url, request | local |
| `ukg` | 74 | UKG Pro / UltiPro | pay | supported | unknown | json | multiple-accounts | request | local |
| `united` | 78 | United Airlines (united.com) | shopping | supported | limited | json | load-more | new-tab, print | local |
| `ups` | 58 | UPS (Billing Center) | bills | supported | reported | json | selected-account | page-fetch | local |
| `usaa` | 41 | USAA | banks | supported | unknown | json | pages, scroll | blob, page-fetch | local |
| `usbank` | 220 | U.S. Bank | banks | supported | pending | html | load-more, multiple-accounts, pages, periods, switcher | blob, download-event, new-tab, page-fetch | local |
| `vanguard` | 134 | Vanguard | investing | supported | reported | html, json | load-more, multiple-accounts, periods | direct-url, download-event, folder, request | place |
| `venmo` | 150 | Venmo (account.venmo.com) | banks | supported | reported | embedded, graphql, html | load-more, periods | print | local |
| `verizon` | 19 | Verizon (Fios) | bills | supported | unknown | html | periods | folder | local |
| `verizonmobile` | 94 | Verizon Mobile (wireless) | bills | supported | reported | json | selected-account | direct-url, page-fetch | local |
| `walmart` | 152 | Walmart | shopping | supported | unknown | html | pages, periods | print | local |
| `wealthfront` | 142 | Wealthfront | investing | supported | unknown | html | pages, periods, scroll | download-event | local |
| `wellsfargo` | 392 | Wells Fargo | banks | supported | limited | html | load-more, multiple-accounts, switcher | download-event, folder, new-tab, page-fetch, request, response | local |
| `ziply` | 135 | Ziply Fiber | bills | supported | reported | graphql | selected-account | direct-url, page-fetch | local |
