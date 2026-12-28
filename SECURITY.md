# Security & privacy

These tools sign in to **real financial and shopping accounts** and download
**real statements and receipts**. Treat this repository accordingly.

PaperPull Server, the edition you run on a machine at home, listens on your
network where the desktop app does not, and has a page of its own,
[SECURITY-SERVER.md](SECURITY-SERVER.md).

## What must never be committed

The `.gitignore` already blocks all of the following. Do not override it.

- **Browser profile folders** (`*-browser-profile/`), these hold live logged-in
  sessions: cookies and auth tokens for your bank, brokerage, and Amazon. This
  is the single worst thing that could leak. Anyone with them can act as you.
- **`config.json` / `config.<account>.json`**, your real paths and account
  labels. Only the sanitized `config.example.json` is tracked.
- **Downloaded documents** (`*.pdf`, `*.zip`), your actual financial records.
- **Runtime state**, `discovery.json`, `progress.json`, `*.log`, `*.csv`,
  `Diagnostics/` (which can contain screenshots of signed-in pages), `Backups/`.

## Before your first commit

1. Confirm nothing sensitive is staged: `git status` should show only source,
   docs, and `config.example.json`.
2. If you ever accidentally commit a secret, deleting it in a later commit is
   **not enough**, it stays in git history. Scrub history (e.g. with
   `git filter-repo`) or start a fresh repo.

## Design safety (what the tools themselves do)

- **Read-only.** There is no code anywhere that moves money or changes a
  setting, and with one documented exception, none that submits a form or
  confirms a dialog. The exception: AAFMAA interposes a disclosure dialog
  ("I confirm that I have read the message above") before serving some
  documents, and the AAFMAA app may tick that checkbox and click View. The
  dialog changes nothing on the account, and the app checks the dialog's id,
  requires the disclosure's own sentence in its text, and refuses it if a
  single money-related word appears. A dialog left over from an earlier
  document is cleared by reloading, never answered, because its View button
  belongs to a different document. How the read-only rule is enforced
  elsewhere depends on
  how the provider exposes its documents:

  - **Apps that hold a control to an allowlist** (AAFMAA, ADP, Ally, Alpaca,
    American Family, Apple Card, AT&T, Bank of America, Best Buy, Bilt, Chase, Chase Business,
    Coinbase, Connected Care, Costco, Discover, Discover Bank, Dominion, eBay, E*TRADE, Fairfax Water, First
    Horizon, Golden 1, Hanseatic Bank, Interactive Brokers, Kaiser Permanente, M&T, Meijer, Mercury, Nelnet, Newrez,
    PayPal, PG&E, RedCard, Santander, Santander Bank, SBA, Shelby County, Simmons Bank, SimpliSafe, SMUD,
    Sparkasse Pforzheim Calw, Spectrum, Starlink,
    State Farm, T-Mobile, TreasuryDirect, U.S. Bank, Vanguard, Venmo and
    Wells Fargo) decide which of the page's controls may be
    pressed with `is_safe_control()`, a hard blocklist (`FORBIDDEN_CONTROL_RE`,
    buy/sell/transfer/pay/delete/change-setting) **plus** a document
    allowlist (`SAFE_DOC_CONTROL_RE`). A control must pass **both**, so
    anything unrecognized is refused, deny by default. AAFMAA runs the same
    two patterns inline. Alpaca, Best Buy, Bilt, Chase Business, Discover
    Bank, First Horizon, Simmons Bank, Spectrum, TreasuryDirect and Venmo
    narrow the allowlist to the whole labels they press, and all of them but
    TreasuryDirect give each control a guard of its own built the same way.
    Mercury only toggles the checkbox label bound to a validated statement
    row and checks the generated link against the same statement ID before
    fetching the PDF from Mercury's backend.
    Connected Care presses only its top menu's Claims link and a claim's
    own number in its Claims table, each whose whole label must be Claims or
    a claim number, through the shared press guard. It draws the claim's details in an isolated context, and asks its
    document host, `secure.healthx.com`, only for a claim's original EOB at
    that host's one EOB address, following no redirect.
    SimpliSafe presses only the Monitoring Payments paginator's Next page
    and Previous page buttons, a verified invoice row and its invoice
    dialog's Close button, all through the shared press guards, changes
    none of the site's requests and renders the invoice in an isolated
    context.
    Starlink presses only the Invoices grid's exact page controls. Invoice PDFs
    come from the same-origin invoice link, with redirects disabled, and
    must match the listed invoice number and show the Billing date or the
    following date as the issue date.
    Kaiser Permanente presses only the whole labels Premium Bills, Download
    PDF and View statement on the selected row, My Documents' Next results
    and Previous results, and the Close of Kaiser's survey popup and of the
    medical statement viewer. The medical PDF is kept only when it matches
    the selected statement date. Premium bills are rendered in the core's
    isolated PDF context.
    Wells Fargo presses, besides its document controls, only the statement
    time-period picker and the Recent statements or year option of the list
    it owns, and only after every control inside it has passed the same name
    guards. A control that would send a form, or is or holds a link to a
    page, is not pressed. While a period is pressed, and while the picker is
    opened until its options are read, the page may not navigate, may not
    request anything off Wells Fargo's own hosts except the images, styles,
    fonts, media and scripts a page loads from other hosts as it always does,
    each redirect hop included, and a page that press opens is closed, and
    no other tab is. A press that does any of that stops the run, keeping
    what was read. Whatever else about a period cannot be read leaves that
    period unread and the list not called whole, and the page's opening view
    is read and downloaded as before. The checks read a control just before
    the press, and a page script that swapped it in between is not something
    they can see. Service workers and sockets the page opened before the
    press are outside this guard.
    Hanseatic Bank presses only the Postbox history control and a uniquely
    matched document link. Its downloads must be blobs from its banking
    origin. Any verification is completed by the person in the browser.
    Santander Bank presses only a mortgage statement's own link, whose whole
    words must be exactly its statement ID, a bank statement's own PDF icon,
    and the list's next and previous page arrows, and none of them when it
    would submit a form. The PDF icon opens a new tab at Santander's own
    hosts. That tab's first request is canceled and made once from the
    statements page, with no redirect followed, and the tab is closed. It is
    read only when the browser's own ids say that the one new tab the
    statements tab opened is making it. What any other tab sends is passed on
    without being looked at, and no other tab is closed. A request that is a
    form is made again only to the statements host, and none the press brings
    is let through when its address names an action, such as a payment or a
    sign-in. The names of its fields are held to the same only in that one
    new tab, before its first page has loaded. Two names of the form Santander
    sends for a PDF read like an action and are let pass, `authenticationType`
    and `dse_applicationName`, when the two fields that say what the form does
    are there. The values of those two, `dse_operationName` and
    `dse_nextEventName`, are looked at for a word of moving money or of
    changing a setting, which refuses the form, and are not kept, logged or
    written. No other value is
    looked at. What the statements tab itself
    sends is never read. A press that opens more than one tab stops the run.
    A tab that opened before the press, and a download asked for before it,
    are never taken for the statement's. A press that brings more than one
    download saves none, and so does one during which the person presses
    anything else in the statements tab or its frames. To tell a download by its own load, the answer to a
    load in the statements tab, in a tab it opened or in a frame, when it is
    no page, is given a file name made up for it. Nothing else in it is
    changed, and no address is kept for this. A page arrow has to stand in
    the list's own pager and name no action. While a press is made, page
    arrows included, the statements tab and a tab it opens load no page of
    another site, a redirect's included, and a PDF from any other host is
    refused.
    Republic Services presses only an invoice's own link, whose whole
    words must be exactly the invoice number of a row it listed. It takes
    the PDF only from the tab that link opens, at an Amazon S3 address of
    the shape recorded for Republic Services' document storage (matched by
    shape, not yet by its name, with other spellings of its first folder
    and of the month) that names that same invoice number, or at
    an address Republic's own payment service, answering that press, names
    together with that invoice and the tab went to (a trust placed in that
    service, since the storage is matched by shape), and
    closes the tab and deletes the file of any download the press began.
    Best Buy presses only its year menu and a year in it. Discover Bank
    presses only the keep-alive button of Discover's inactivity dialog, a
    button whose whole name is I'm still here, Stay signed in, Continue
    session or Keep me signed in, or logged in for signed in, and that the
    blocklist passes. It opens its statements page by its address and asks
    for every list and PDF from inside the page. Bank of America
    presses only the Statements heading of its statements page, a button
    whose whole name is Statements and which says it is shut, when the page
    shows no Download PDF link, and again after a later reload shuts it,
    never one a press would submit a form with, and one statement's
    Download PDF link once a run, when every link's address is a script, a
    link and not a button whose words beside the bank's own names for the
    statements and accounts it listed pass both patterns. It keeps nothing
    that press brought, cancels the download and closes the tab it opened,
    and asks for every list and PDF from inside the page. M&T presses only
    the year headings of its statements list, and since a year is no
    document word, `is_safe_control()` would refuse them. So the heading
    has a guard of its own, the blocklists plus its whole words, a year
    with at most the few words a heading carries beside it, and a year left
    closed stops the run rather than leave the list short. Sparkasse
    Pforzheim Calw presses only the Postfach's own numbered page buttons,
    which `is_safe_control()` passes only as a bare page number, and a
    document's own direct download link, found by its row's identity and
    held to its class and its folder's own address, never to the subject
    it shows, which is the document's own words.
    comdirect presses nothing, and asks `is_safe_control()` of each document
    link's own words before it asks for its address, and refuses a link
    whose words, or those its `aria-labelledby` or `aria-describedby` name,
    say a fee or a price. A known residual: an ordinary slow refresh the
    page started before the run took its tab cannot be heard, so the old
    rows it was about to replace may be read and recorded as the list. It reads each PostBox
    row's document address from the closed panel dialog that the row's own
    menu button labels, never pressing it and never taking a link from
    elsewhere in the row, and asks for it with the window's cookies only
    when it is `https` on `kunde.comdirect.de` exactly, with no user or
    port, the recorded path ending in `/id/` and the row's own id, and the
    one query parameter `forceDownload`. The recording keeps that name only
    as its shape, so the exact name is unverified. Its list is taken only
    when the page shows a whole count or a one-page pager, and no field that
    may hold a password, a code or a name is read. A link the page turned
    off, or whose row menu button it turned off, stops the list. It follows
    no redirect, stops the run on a 429, and keeps the answer only when it
    is a whole PDF, checked for a file already there before it is asked for.
    Playwright's driver holds the whole answer before PaperPull sees it,
    whatever its declared length. An answer declared over the 100 MB
    document limit is never copied into PaperPull, and one with no declared
    length is checked after the copy. A file another program writes at the
    same name in the meantime can be replaced, as with every app that saves
    through `delivery.place`. comdirect's own pages are trusted: nothing
    guards against the PostBox page itself pointing a row at another of the
    person's documents on its own host. Its sign-in may land on
    `www.comdirect.de` as well, the only other host it takes, and a page the
    sign-in redirect leaves for anywhere else is not used.
    AOK presses nothing. It loads the person's own Postfach tab again, at
    the address it is on and only when that address is a Postfach page on
    `meine.aok.de`. While the list is read it holds that tab's own page
    navigations to plain GETs on `meine.aok.de` or `api.aok.de` with no
    redirect, and takes nothing once the tab is anywhere but where it began.
    What the page does inside itself, its frames, background calls and later
    timers, is the page's own traffic, as it is without PaperPull, and is
    not controlled. The app's own requests are what it keeps to the two
    hosts. It listens to the one list call that page makes on
    `api.aok.de` and takes the list only when that answer says it is whole,
    which needs every key of the answer and of its paging object to be one
    it knows, and no list call that started to be left unanswered. It never
    opens a message, since AOK may mark one read when it is. It asks
    `api.aok.de` with the window's cookies for each PDF only, at an address
    it builds itself from a UUID, `https` on `api.aok.de` exactly with no
    user, port or query, following no redirect, and only while the tab still
    shows the exact address the list was read at. The answer is kept only as
    a whole PDF, never over a file already there, with the same limits on its
    size as comdirect's. When no AOK tab of the person's is open, Login sends
    the tab the run opened itself to Meine AOK's sign-in page. That is the
    site's own navigation, made the same way by every app's Login, and
    where its redirects lead is the site's own. AOK's own pages are trusted,
    and whether `api.aok.de` accepts the window's cookies is unverified.
    Scalable Capital presses nothing. With `read_trade_confirmations` on,
    which it is not unless you set it, a run started on a portfolio's
    Transaktionen page reloads that tab, passes the pointer over a few rows
    without pressing, and asks two read-only questions from inside the page,
    at the address the page itself just used, for the list's next page and
    for one transaction's documents. With them it passes on five named
    headers of the page's own question when the page sent them, which are
    `authorization`, `content-type`, `accept` and the two in which a GraphQL
    client gives its name and version. Every other header is left out. A
    text that is not one query under one of those two names is never sent,
    so no mutation can be. Each answer must name the account, the portfolio
    and the transaction it was asked for. A document is asked for only
    at `/broker/api/download` with an id, or under it, on the tab's own host,
    and one redirect is followed, only to another such address with the same id.
    The headers' values stay in memory for the run, go to the
    tab's own host alone, and are never written or logged. A failure file
    says which of the five were there and how many others, and nothing of
    what they held. Every question and every confirmation's file is given up
    at a deadline. The ids, days and labels of transactions already read are
    kept in `scalable-transactions.json` in the output folder, with no
    address.
    Diagnose on that page reloads it and passes the pointer over a few rows
    too, which can make the page ask for a row's details itself, and asks
    nothing of its own.
    CHECK24 presses nothing. It opens two kinds of page by their address,
    its page of activities, and a contract's page, from the link its activity
    gives, and only in a tab the run opened itself. A tab of the person's is
    never loaded. Every page load of the run's tab, each redirect's next step
    among them, is held until its address is checked, until the tab is
    closed, and let go only as a plain GET over `https` for one of the two. A
    tab that cannot be closed is put on a blank page. Only Login leaves its
    tab open, on the page of activities, for the person to look at, and it is
    not checked once Login has ended.
    A contract's page has to match the recording in its host, its path and
    the names and values of its query, and be the contract that was asked
    for. An address with a word of an action in it is refused as a second
    check. The page's own frames and background calls are
    CHECK24's traffic and are not held. The documents list is heard from the
    call the contract's page makes to its own address, and an address it
    gives for a PDF is asked for with the window's cookies only when it is on
    that page's own host, in the recorded shape and without a query. No
    redirect is followed, a 429 stops the run, and the answer is kept only as
    a whole PDF, never over a file already there. An address that is old or
    refused is read again, the activities first and then its contract, before
    it is asked once more, and the third refused in a row stops the run. A
    contract is a portal's page, and that opening one changes nothing there
    rests on the recording of one. CHECK24's pages are trusted otherwise.
    Besides those,
    an app may press a control it finds by a selector or by words written
    in the app, such as a session dialog's "Continue session", an
    accordion, a year menu or a list's "Next", which a document allowlist
    would refuse.
  - **Apps that press only controls they find themselves** (Amex, Capital
    One, Navy Federal, Robinhood, Target, USAA, Verizon, Walmart and
    Wealthfront) call no `is_safe_control()` during a run. They press
    controls they find by a selector or by words written in the app, such as
    a statement row by its test id, a link that says Statements, a "Next
    page" button or a year menu. Capital One only presses its own
    "continue session" dialog. Target and Walmart, whose order
    pages are printed, have no `is_safe_control()` at all. They press
    fixed controls (the purchase history tabs, a year menu, Load more, a
    list's Next, the items toggle) and check every receipt control against
    the blocklist inline, since a document allowlist would refuse the paging
    they need.
  - **Apps that click nothing at all during a run** (1&1, 1822direkt, Affirm, Amazon, Amazon Visa,
    American Express Banking, Anthem, AOK, Apple, BBVA, Cetera, CHECK24, CIBC, Citi, Cloudflare, Consorsbank,
    DKB, E-ZPass Virginia, FedEx, Fidelity, Fidelity Direct, Gap, GitHub,
    Home Depot, Huntington Bank, ING, Invest529, IRS, Kroger, Lowe's, Marin Water, MBNA, MILITARY STAR, myPay,
    NetBenefits, NW Natural, Office Depot, Optum Bank, ottonova, Paylocity, Poppins Payroll, Portland General Electric,
    Progressive, Raisin, Renault Bank direkt, Rocket Mortgage,
    Sam's Club, Scalable Capital, Schwab, SDG&E, Sonic, Stripe, Strike, Trade Republic, TSP, Tualatin Water, Uber, Ubiquiti Store, UKG, UPS,
    Verizon Mobile and Ziply Fiber) open the provider's
    pages by their address and read them, or ask for the same lists and
    files the provider's own page asks for, from inside the signed-in page or
    with its cookies. On a site that can also change direct deposit and tax
    withholding, not activating a control is the strongest guarantee
    available, and UKG additionally refuses any URL whose path says `EDIT`
    rather than `VIEW`. The Diagnose command of Affirm, DKB, Fidelity, Invest529,
    NetBenefits and TSP, run by hand to help repair a provider, may follow up to six
    links whose whole text is a section name it knows, such as Statements or
    Documents, each through `is_safe_control()`.
  - **ottonova cuts off the page's own writes, within the browser's
    ordinary requests.** While it drives the tab, every write the page sends
    to ottonova is aborted but the session's renewal, and a tab sent to
    another site is never read. A script on ottonova's own page that used an
    already open socket, or a service worker, is outside that, and the app
    trusts that page's scripts as the person does when they use it.
  - **Every app has a host allowlist.** A stored or page-supplied URL that
    resolves to any other host is refused before the browser goes there.
    So is an address Python and a browser could read differently, one with
    a backslash before its query or a host that is anything but a plain
    name (`https://evil.example\.chase.com/` is Chase's to one and
    evil.example's to the other). A link is resolved against its page by
    one shared step that gives nothing for a link a browser would take to
    another host, and a repo-wide test finds a host compared by its ending,
    or a link joined, outside that shared code the way the old copies were
    (`core/tests/test_every_host_check_goes_through_urls.py`). A
    repo-wide test (`core/tests/test_every_app_guard.py`) checks that every
    app has the allowlist and a working guard, that a guard an app defines
    is asked on a path its run takes, that an app said here to click nothing
    presses nothing in its run, and that no broad click is left unguarded.
    When an app asks for a document through Playwright's own client, which
    carries the browser's cookies, each redirect is checked with the same
    guard before it is followed, one step at a time,
    and an address asked for a second time follows none
    (`core/tests/test_no_request_follows_a_redirect_off_the_allowlist.py`).
    Target's headless fallback print asks the same guard about each request
    its browser holds before sending, each redirect hop included, leaves
    that browser no address for any host but Target's, and prints nothing
    once the page has left Target
    (`core/tests/test_headless_render_keeps_to_the_provider.py`).
  - **A page the browser opens follows the provider's own redirects.**
    When an app loads an address it holds in the signed-in browser, the
    address is checked against the allowlist before the browser goes
    there. A link a page offers and an app presses is a different path,
    where the press is what is guarded, not always where the link leads.
    If the
    provider's own server then answers with a redirect, the browser follows
    it the way it would for a person, before PaperPull sees where it led,
    since Playwright's request routing is shown only the first address of
    a redirect chain and so cannot hold a hop to another host. That request
    is the browser's own, sent where the provider's site sent it. There is
    no check across every app that stops it beforehand, and this is a known
    limit rather than a guarantee. Where an app does check the page it
    landed on, a page of another host is not read, and the run stops or, as
    DKB's Diagnose does, goes back. ING, while it opens
    an account tab and for a moment and a half after, also refuses before
    it is requested a page of another host that the tab's own page moves
    on to by a script or a meta refresh. A frame inside the page is not
    held, so a frame that loads or moves to another host is let through as
    it would be for a person. Once that moment is over the tab is
    unguarded again, as every other page is.
    Target's headless renderer above already holds every hop, through
    Chromium's own debugging protocol on a browser that is the renderer's
    alone. The signed-in browser is the person's and holds their own tabs,
    so doing the same there would take holding only the run's own tab's
    requests, which is noted as possible future work. Scalable Capital's
    reload of a Transaktionen page does it for that one tab's page loads
    while the reload lasts, and refuses a redirect off the tab's host before
    it is followed. ING normally reads its default period. To read ten years,
    PaperPull observes the account holder's own maximum-period filter request.
    It checks that the matched main-frame response finishes and replaces the
    table on the same account and browser document with the expected filter
    fields. For later links in the same account and view, the holder
    confirms a reload that preserves the full ten-year list. PaperPull
    repeats only the exact bodyless GET to the ING banking host and refuses
    redirects before they are followed. While reading the replayed list, the
    guard blocks requests for scripts and style sheets as well as XHR. It
    verifies the same account, filter, list metadata and order before taking
    a link. If downloading marks a row read, only the change to the row just
    saved is accepted.
    PaperPull never presses or submits the filter or saves its request body.
- **Every browser starts inside its sandbox.** A browser an app starts
  itself goes through the core, which always asks for Chromium's sandbox,
  refuses any setting that would turn it off, takes no switch it has not
  been told keeps the sandbox whole, and starts nothing when the sandbox
  cannot start (`core/tests/test_every_browser_starts_in_its_sandbox.py`).
- **You sign in, not the tool.** The tools attach to a browser *you* logged into
  (via Chrome DevTools Protocol). They never handle your password or 2FA.
- **A password manager is your choice, per account.** PaperPull never installs
  one and never stores or types a password. If you add one to an account's
  sign-in window, another program on your machine could see a password as it
  is filled in, and might use other logins while the vault is unlocked. The
  panel's guide (Set up a password manager, under More) explains that and
  records nothing about your consent or any manager. It cannot confirm that two accounts do not share a
  window or profile, and a manager installed in a shared one reaches both, so
  it says to check the window and the signed-in account instead. The extension stays in the old browser's window if
  you later switch the account's sign-in browser, so remove it there first. Keep the profile folder
  private, since the manager's data lives in it.
- **Local only.** The browser's debugging port and the GUI both listen on
  `127.0.0.1` (localhost), nothing is exposed to your network. Note that while
  the signed-in browser is open, any program running **on your own machine**
  could attach to that debugging port, so close the browser window when you're
  done downloading. The panel answers only a request its own page sent to
  `127.0.0.1` or `localhost`, so another website you have open cannot drive
  it, not even one that points a name of its own at your computer, and no
  other site may show the panel inside a page of its own. A link opened
  from an email, a chat or a PDF can open the panel, never start a run.
  Every answer it makes tells the browser to take it for exactly the kind
  of file it says it is, and to keep no copy of a page, a record or a
  download, and its page runs only its own script, named by its hash.
- **Spreadsheet text stays text.** Item names, store and merchant names and
  document titles are chosen by other people, and a spreadsheet takes a cell
  that starts with =, +, - or @ as a formula. The CSV files every app keeps
  beside its PDFs and both spreadsheet tools write such text with a single
  quote in front, or as an Excel text cell, so a spreadsheet opening one
  takes it as text, and an app reading its own files back takes that quote
  off again.
  The rule is `core/paperpull_core/sheets.py`, and a repo-wide test
  (`core/tests/test_sheets.py`) checks that every CSV reader and writer goes
  through it.
- **Delete-safe.** A sticky `downloaded_ok` marker means deleting the PDFs after
  you import them elsewhere will not cause re-downloads.

## If something may have been exposed

If your computer, its disk, a backup of the downloaders' folders or a copy
of a browser profile folder may be in someone else's hands, do these in
order. PaperPull Server has steps of its own, see
[SECURITY-SERVER.md](SECURITY-SERVER.md).

1. **PaperPull's own panel** keeps no sign-in on the desktop, and answers
   only on this computer, so there is nothing to end there.
2. **End the sign-ins at the providers.** Each provider's folder holds a
   browser profile folder with its live sign-in, `browser-profile` or a
   name ending in `-browser-profile`, and a copy of it works wherever it
   is. Close every sign-in browser, then delete those folders, which signs
   this computer out of every provider. A copy made
   before still works until each provider ends it. So sign in at each
   provider's own website from a device you trust, sign out every other
   device or session where it offers that, and change the password there.
3. **Take the newest release** from the
   [releases page](https://github.com/rheeloaded/paperpull/releases), or
   let the Store update it.

**How security fixes are announced.** Every release that fixes a security
problem says so under Security in [CHANGELOG.md](CHANGELOG.md) and in its
notes on the [releases page](https://github.com/rheeloaded/paperpull/releases).
To hear of every release, watch the repository on GitHub and choose
Releases, under Watch and then Custom.

## Reporting

This is a personal-use project with no warranty. If you find a security issue,
write to support@paperpull.net so it can be fixed before it is public, or open
an issue if it is not sensitive. Either way, never include real credentials,
account numbers or downloaded documents.
