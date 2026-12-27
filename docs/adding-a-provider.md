# Adding a provider

[Start with the two ways to help](contribute/README.md). This page is
the technical guide for someone building a provider. Claim it first and
budget a few evenings. Never copy another app's working directory.

## The three non-negotiables

These keep PaperPull safe to run against real financial accounts. A PR that
breaks any of them can't be merged.

1. **Read-only, always.** Your app may only navigate, read a document list, and
   download PDFs the provider already generated. It must **never** click a
   control that pays, transfers, redeems, enrolls, disputes, or changes any
   setting. Never submit a form, confirm a dialog or change read status.
   For every new press check the actual context, blocklist and allowlist
   for all labels. Existing apps use several approaches. See
   [SECURITY.md](../SECURITY.md) before borrowing one.
2. **Never handle credentials.** The user signs in themselves in a real browser
   window, and your app *attaches* to that already-signed-in session over the Chrome
   DevTools Protocol. Your code never sees a password, never types into a login
   field, and never touches 2FA.
3. **Never commit private data.** No real `config.json`, no `*-browser-profile/`,
   no downloaded PDFs, no logs/CSVs/state. These are all gitignored, run
   `git status` before every commit and confirm only source is staged. See
   [SECURITY.md](../SECURITY.md).

---

## How an app is built (60-second tour)

A provider usually spans at least three files.

- `*_docs.py` or `*_receipts.py` runs commands, manages discovery,
  delete-safe state, validation and filing. Check its account keys and
  delivery path for this provider.
- `*_site.py` describes URLs, selectors, history and safety guards.
  Some providers also have separate modules for particular routes.
- `storage.py`, a short `AppSpec` declaration of your folders and CSV columns
  (step 4), and `document_rules.json`, the editable rules that turn a
  document's title into the summary in its file name.
- Everything shared comes from `paperpull-core` (`core/paperpull_core/`), and
  you inherit it unchanged. That covers file names, the CSV index,
  classification, PDF checks, pressing a control (`pressing`), checking and
  filing a downloaded file (`identity`, `delivery`), numbering documents
  alike (`keys`), tabs, redirects and failure files.
- `config.json`, per install, holds the output folder, the browser profile
  folder, the browser to use and a unique CDP port in `cdp_url`.
  `"browser": "auto"` takes the person's own Edge or Chrome and falls back to
  the bundled Chromium. `"installed"` takes only a browser of their own,
  `"bundled"` only the bundled Chromium, and `"edge"`, `"chrome"`, `"brave"`,
  `"vivaldi"` or `"opera"` only that brand (README, "Can I choose the browser
  it signs in with?"). Your app hands the setting to the core as it is.
  `config.example.json` is the tracked template.
- `login.bat` opens that browser with a debugging port, and the app attaches
  to it over the Chrome DevTools Protocol.

## Step by step

### 1. Start a disabled shell

Follow [the decision guide](contribute/decision-guide.md#for-the-assistant).
The [generator](../tools/new_app.py) uses reviewed files from a first
shell, builds the launchers, adds untested rows and a panel card, and
registers the new name with the cross-app tests. It selects one
[reference](app-patterns.md#representative-starting-points) for the
observed behavior. A PDF button alone doesn't tell you how a file
arrives, how far back the list goes or when a session expires.

### 2. Check the settings

The folder name, called the slug, determines the entry script. Confirm
the port in `config.example.json` is unique across examples and below
`paperpull_core.ports.PEOPLE_PORTS`. For a local command-line run, make
a private `config.json` beside the example if missing. Use a fresh output
folder and separate browser profile. Don't reuse another account's.
Use `python paperpull.py --root apps <slug> login` from the checkout to
avoid running an installed version. The browser belongs to the person.

### 3. Observe one path

After sign-in, [record a trip](testing-a-provider.md#record-one-trip-to-a-document)
in the panel or use the same command with `record` in place of `login`.
[Check the recording](testing-a-provider.md#check-the-recording) and remove
or hide anything private before attaching it to the provider's issue.
Record steps observes actions and response shapes.
Check list evidence, account boundaries, history and file identity yourself.
If the provider's own page already receives the file, consider the same
read-only route inside the page. Don't infer safety from one recording.

### 4. Declare the provider

Your app's `storage.py` is a short `AppSpec` declaration, not a copy of anyone
else's storage code, the folders you file into, how a document routes to one,
your CSV columns, and a few config defaults. Everything else comes from
`paperpull-core`. See [core/README.md](../core/README.md) for the fields, and
any existing app for a worked example. Say which country the provider is for
with `countries`, such as `countries=("DE",)`, since the panel's list starts
on the person's own country.

Mark a folder `precreate=False` when the provider *can* route there but rarely
does. It is then created only when a document actually lands in it, so an
install never grows a folder it can never fill.

### 5. Implement the site layer

Map navigation, listing and delivery to the engine. The following are
examples. An engine may instead use a DocumentRequest and delivery.deliver,
place existing bytes, or render a receipt.

| Function | Does |
|---|---|
| `goto_documents(page)` | Navigate to the documents area; return `True` if it loaded |
| `collect_download_docs(page)` (or `collect_documents`) | Return a list of docs, each with an ISO `date_text` and a `title` |
| `download_document(page, …, out_path)` (or `download_bill`) | Download one doc's PDF to `out_path`, return `True`/`False` |
| `looks_signed_out(page)` / `detect_security_challenge(page)` | Session/challenge detection (mostly inherited) |
| `is_safe_control(name)` + `FORBIDDEN_CONTROL_RE` / `SAFE_DOC_CONTROL_RE` | The read-only guard, **tune the blocklist to your provider** |
| `paperpull_core.pressing.click(page, locator, css=…, what=…, words=…)` | Presses a control once, as a person sees it with nothing on top of it, or stops the run |
| `parse_date` / `parse_period_date` | Date parsing (inherited; extend the format list if your dates are unusual) |

### 6. Tune the read-only guard

Add provider-specific dangerous verbs to `FORBIDDEN_CONTROL_RE` (e.g. a card
portal needs `redeem`, `balance transfer`, `cash advance`, and a utility needs
`autopay`, `budget billing`). Extend the refusal tests in the shell's
`tests/test_spec.py` with every money or account control you encounter.

**Anchor the verb stems on both sides.** Every one of the last four
contributed providers arrived with `edit\s+` or `edit\b` in the blocklist,
and both match the end of "Credit", so "Credit Card Statement" was refused
on a credit-card provider. The form that works is

```
r"\bchang(e|es|ed|ing)\b|\bedit(s|ed|ing)?\b|\bupdat(e|es|ed|ing)\b|"
```

and a test that says a label with "Credit" in it is allowed while "Edit
profile" is not. Copy one from any recent app.

**Every click goes through the guard, with the element's own label.** Not
just the ones you expect to be risky. A provider once fetched each bill by
clicking the first link or button in the row when the labeled one was not
found, and a bill row also holds Pay. The repo-wide test refuses any
function that clicks what a bare selector (`a`, `button`, a wildcard, an
unnamed role) finds without consulting the guard, and it will fail your PR
until the guard is in the path.

**Press with `paperpull_core.pressing.click`, not `locator.click()`.** It
takes the page, the locator, a CSS selector the control matches, a few words
naming it ("the View bill button") and your app's
word list. It reads the control the way a person sees it, presses it only
when nothing sits on top of it, and stops the run rather than press when
something is off. A plain `locator.click()` checks none of that.

### 7. Test it

Start with invented tests for each new behavior. Run them from the
app folder on the setup-all environment. From the repository root run
the cross-app tests for the slug. Before submission run whole suites.

```
python -m pytest core/tests -k <slug>
python tools/run_all_tests.py --suites <slug>,core,core-more,core-censuses-1,core-censuses-2,core-browsers,gui
```

Each suite runs in a pytest of its own. A pytest that reaches into two, such
as `pytest .` or an app's tests together with the core's, stops before it
collects anything and says what to run instead.

These are the ones a review would otherwise send back. They check that the
guard refuses controls that commit something, that the URL check refuses
other hosts, that no function clicks what a bare selector finds, that Login
says signed in only once the document list is on the page, that an app on
core delivery has a test driving its download path
(`paperpull_core.testkit.StrictDelivery`), that documents numbered alike are
numbered by every field of their key, that a failed capture removes the
empty file it left, that `new-this-run.txt` is replaced on every download
run (even an empty one) and kept as it is by Discover, Verify, Rename and a
dry run (`lists_what_it_saved`), and that `write_run_summary` ends with
`report_run_result(s)` and `main` returns 130 on Ctrl+C, which is how the
control panel tells a clean run from a bad one.

Follow [the supervised pilot](contribute/assistant.md#a-supervised-pilot).
A first shell refuses listing and delivery. Only try a real sample once
the route has been implemented and reviewed.

### 8. Scrub and open a draft

Follow [the final checks](contribute/assistant.md#review-submission-or-help)
and [CONTRIBUTING.md](../CONTRIBUTING.md). Review both provider rows, the
card in [gui/providers.json](../gui/providers.json), permissions, launchers,
census entries and every staged file. Report untested parts explicitly.

## Tips (hard-won, one app at a time)

- **When unsure, refuse.** A document the app can't tell from another goes to
  Manual Review, or the run stops with a failure file. It never goes into the
  wrong folder or under another document's name. A missed document shows up
  in a Pilot, a wrong one doesn't.
- **Signed in means the list is on the page.** Login, Discover and Resume say
  signed in, or nothing new, only once the document list itself has rendered,
  never because no sign-in form or challenge showed. A blank page has
  neither. `core/tests/test_every_app_login_needs_the_list.py` checks every
  app's Login.
- **Number documents alike by their whole key.** When two documents share a
  title and a day, `paperpull_core.keys.told_apart` gives each a number. Its
  `fields` must hold every field your key holds, an account or a category
  included, or two accounts' statements of one day share one set of numbers.
  A census in `core/tests/test_a_document_told_apart_by_its_place.py` checks
  every app that uses it.
- **Never copy a real value into source.** Invent account numbers, dates,
  amounts and names of the same shape for tests, fixtures and comments, even
  when building against your own account.

- **If the site has a year picker, let a scoped run skip years.** Selecting
  a year is a round trip. Take `keep=None` in your collector, and when it
  is given, drop the picker options it refuses before selecting any of
  them. The orchestrator passes `scope.period_filter(self.args, self.config)`
  from `paperpull_core`, which is `None` on an unscoped run so every year is
  still walked and `discovery.json` stays complete. See `chase_site.py` for
  the six lines.


- **Download mechanisms vary, identify yours first.** The ones seen so far
  are the site's own API asked from inside the page with the page's own
  headers (Fidelity, TSP, USAA, Bank of America), a real browser **download
  event** (`page.expect_download`), an inline **blob in a new tab** you
  `fetch()` from the page (Navy Federal), CDP **`Page.printToPDF`** when the
  receipt is a print-only page with no download button (Walmart, Target), and
  a browser-managed download folder when attached to a browser the person
  launched (Verizon). Rank anything tied to the page's own answer above a
  download event.
- **Bot detection?** With `"browser": "auto"` an app already opens the
  person's own Edge or Chrome when one is installed, which passes most checks
  the Playwright build fails. If a site still blocks it (a WAF page, an
  endless "are you human" loop), see how `walmart` and `verizon` open and
  attach to a browser the person launched (`cmd_open_browser`).
- **SPA vs server session.** If `page.goto` logs you out, the session lives in an
  in-memory token, navigate by **clicking** the app's own links and reuse the
  signed-in tab (see `amex`). If `goto` is fine, use URLs (most providers).
- **Never work in a tab of another site.** The browser an app attaches to is
  the person's own, with whatever tabs they have open. `page()` takes their
  tab on the provider's own host when one is open and otherwise a new tab of
  the run's own from `paperpull_core.tabs.new_tab`, never the first tab it
  finds. `process()` asks `tabs.on_its_site` for the tab before each
  document. A provider whose session is a cookie passes it a way to open its
  documents page by address, and one that keeps its session in the tab it
  was signed in with passes none, so Resume with that tab closed stops and
  says so rather than reading or clicking whatever page is open.
  `core/tests/test_no_app_acts_on_another_sites_tab.py` holds every app to
  both.
- **Ask from outside the page without following a redirect.**
  `page.request` and `page.context.request` send every cookie the person's
  browser holds for the host they ask, and by themselves they follow up to
  twenty redirects to any host. Asking again an address the browser already
  got its document from needs none, so pass `max_redirects=0`. A link asked
  for the first time goes through `paperpull_core.redirects.get` with the
  app's own `is_safe_url`, which follows a redirect one step at a time and
  only to the provider's own hosts.
  `core/tests/test_no_request_follows_a_redirect_off_the_allowlist.py`
  names every other call it can find, so keep the client in a plain name,
  attribute or parameter where it can follow it.
- **Short sessions.** Some bank portals expire fast and the SPA keeps showing a
  cached page while download clicks silently no-op. Detect it (a hard reload
  bounces to the login URL) and report it so `--resume` retries after re-login
  (see `redcard`).
- **Pagination / history.** Statements are often split by year/period behind a
  dropdown or "load more", walk all of them during discovery.
- **Broken `aria-label`s happen.** Derive dates from the visible row text, not a
  label the site failed to interpolate (see `redcard`).
- **A pattern handed to a locator is read by the browser, not by Python.**
  Playwright writes it into its selector between slashes, so a `/` outside
  a character class ends it early, and a named group `(?P<x>...)` is
  refused outright. Write the slash as `\/`, and put text into a pattern
  with `paperpull_core.controls.escape_for_locator`, never `re.escape`,
  which leaves `/` bare. The locator fails only when it is used, and the
  callers catch that, so nothing else will say so.
  `core/tests/test_every_app_hands_playwright_a_pattern_it_can_read.py`
  follows each pattern back to where it is built and names the one.

Use the selected reference as an example. Confirm each behavior independently.

Further reading in this folder covers recordings and tester rounds
([testing-a-provider.md](testing-a-provider.md)), how a downloaded file is
checked and filed ([delivery-architecture.md](delivery-architecture.md)),
what a failure file holds ([failure-diagnostics.md](failure-diagnostics.md))
and how files are named ([file-naming.md](file-naming.md)).
