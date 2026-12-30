# ING (ING-DiBa) document downloader

Downloads the PDFs in your ING **Postbox**, the bank's document inbox, and in
its archive, for your records. Kontoauszüge, Kreditkartenabrechnungen,
Wertpapierdokumente, Steuerbescheinigungen, Vertragsinformationen and
Mitteilungen. Read-only, delete-safe, and part of
[PaperPull](../../README.md). Contributed by
[@MelleD](https://github.com/MelleD) in
[#203](https://github.com/rheeloaded/paperpull/pull/203), built after the
[DKB](../dkb) app and requested in
[#169](https://github.com/rheeloaded/paperpull/issues/169).

**Status. Tested on one contributor's real ING account from the command
line.** A full run saved documents and a pilot after it saved no new files.
A populated archive and some document types have not been checked, and no
run from the panel on a real account has been confirmed yet. The app was
first written from public descriptions of the Postbox (see
[Sources](#sources)), and its automated tests run against an invented page.
Where ING's page differs from what the app expects, a run stops and says
what it did not find, rather than guess or report an empty success.

## How it reads the site

After sign-in the browser is on ING's web banking at `banking.ing.de`. The
app reads two lists there, the Postbox (`/app/postbox/postbox`) and its
archive (`/app/postbox/postbox_archiv`), as the rows the page shows, each
row's document type, subject, date and download link. A row is filed by the
words of its document type, or, when the type names only a message or
nothing below, by its type and subject together. The first line that
matches wins.

| Words in the row (German or English) | Folder | `document_types` entry |
|---|---|---|
| Steuer, Freistellung, Verlust- or Jahresbescheinigung, Erträgnis | `Steuerbescheinigungen` | `Tax Document` |
| Kreditkarte, VISA | `Kreditkartenabrechnungen` | `Credit Card Statement` |
| Depot, Wertpapier, Dividende, Ausschüttung, Kauf, Verkauf, Sparplan, Kosteninformation, Fonds | `Wertpapierdokumente` | `Securities Document` |
| Kontoauszug, Girokonto, Tagesgeld, Rechnungsabschluss | `Kontoauszuege` | `Statement` |
| Vertrag, Bedingungen, Preis- und Leistungsverzeichnis, Vereinbarung, Kontoeröffnung | `Vertragsinformationen` | `Contract Information` |
| Mitteilung, Information, Schreiben, Brief | `Mitteilungen` | `Message` |
| anything else | `Sonstige Dokumente` | `Other Document` |

The app never clicks, types or submits anything in the Postbox. It opens
each list by its own address and follows verified account tab links. It
waits for rows to settle, scrolls the list so rows that load on scrolling
appear, and reads them. You can apply ING's maximum-period filter yourself
when prompted. The app checks the response and reads the table it puts on
screen. The filter stays confirmed while the same account's Postbox or
archive remains open. If a second link is needed, reload that view once
when prompted. PaperPull verifies that the reload is a GET of the same
ten-year list, then uses that exact GET to refresh the links. It checks
that the list's metadata and row order remain the same. A successful
fetch may mark that row as read.
When unread documents are included, only that change is accepted in the
next response. Each PDF is fetched with a GET from inside the signed-in
page, so the session cookies stay in the browser. A ZIP holding one PDF is
unpacked, and anything else in a ZIP is kept for manual review.

A list is read whole or not at all. A run stops, and says which list and
why, when a list is still loading, has a further page or a "show more"
button (the app presses neither), shows more than 5000 rows, shows rows but
none the app reads, shows no download link in any row (it may sit in a
menu, which the app does not open), or has no row with a date it can read.
Nothing read is then taken as the whole list. It stops the same way when
ING shows its sign-in page.

Column headings are not document rows. A list with no document rows shows
ING's notice that nothing matches, "Zu Ihrer Suche können keine Dokumente
angezeigt werden", in the list's own box. ING shows the same notice for a
search or filter that finds nothing. It keeps a search or filter only while
the address carries the session id ING adds to it, and a list opened by its
own address, as the app normally opens each one, is under the default
filter, with no search. @MelleD saw the widest period on their account
(#203), but another account showed a shorter period. The default read
cannot establish that older documents outside that default are absent.
A matched maximum-period response can also establish an empty list.
Diagnose reads the page as it stands, where the notice alone is
insufficient. The same words anywhere else on the page, a count, or "keine neuen Nachrichten" (no new
messages, which is not no messages) are not taken for the notice.

**Several accounts (#169).** When one sign-in holds several accounts, your
own and a child's say, ING shows one tab per account above the list, in the
Postbox and in its archive alike, and a child's documents show only on the
child's tab. The list's own address always opens the first tab, your own
account. A run reads that one as it always did, then follows each other
tab by the link the page shows for it right then, a plain page load as your
click makes, and reads that account's list. Before it reads a list, and
before each download, it checks that exactly one tab is shown selected and
that it is the tab it followed, among the same tabs in the same order, and
stops that list, saving nothing, when it is not or when a tab's link is not
ING's own list page. An unread count in brackets after a tab's name, such
as "(2)", is not part of the name.

If the account tabs cannot be read as one row of accounts (which tab is
selected cannot be told, two tabs carry one name, or a tab offers to add
or open an account), the supervised full-list run stops rather than
claim the full list was read. The app remembers which tab the
Postbox opened on, as a salted fingerprint in `ing-accounts.json` rather
than the name. From then on, tabs that cannot be read stop the list rather
than read a page that may show another account, and so does a Postbox that
opens on another tab than the remembered one, so no account's documents
are ever filed as yours. So does a Postbox that shows no tabs at all,
since a hidden tab or a bar drawn late reads as none, and the signed-in
site may still show the account an earlier run followed. When no account
but your own is left, take `ing-accounts.json` out of the output folder.
Discover says how many documents each account had, by its place, never
its name.

By default your own account's documents are filed and named exactly as
before. Set `home_account_folder` to a folder name to file them under that
name inside the folder of their kind, without changing their record keys.
Each other account's go into a folder named after its tab inside the folder of
their kind, such as `Kontoauszuege\Mia Muster\`, and the account is part of
each record's key, so two accounts' documents are never taken for one.
Rename and a documents folder keep them in that folder. When the folder
would leave no room for the file under `max_path_length`, the download is
marked failed rather than saved beside your own. Rename and the documents
folder's Move do not check that, so a documents folder whose path is much
longer than the output folder's can put such a file in the folder of its
kind. A document set aside in `Manual Review` goes there whichever account
it is from.

Some rows are passed over, and Discover says how many and why. These are
rows the Postbox marks unread when `include_unread` is `false`, rows with
no download link, with more than one, or with one the app does not follow,
and rows without a date in the form `dd.mm.yyyy`, which includes rows dated
"Heute" or "Gestern". Nothing is saved for them. Open them in the Postbox
yourself.

Each document is identified by its kind, its title, the last four digits of
the account, depot or card it names, and its date, never by its link, which
changes with every page. Documents alike in all four are told apart by their
order in the list only while the list shows as many of them as Discover
found. When it does not, that document is marked failed with the reason
rather than guessed. File names carry the date, a fixed name for the kind,
such as `Kontoauszug`, and the last four digits of the account, depot or
card, never the whole number and never the subject.

**Options** in `config.json`.

- `document_types`, which kinds a run downloads, all seven by default. Drop
  the ones you do not want, for example keep only `"Statement"` and
  `"Tax Document"`.
- `include_unread`, `true` by default, so rows the Postbox marks unread are
  downloaded too. A contributor observed that downloading a newly unread
  document can mark it as read on ING. The app accepts this one expected
  change only for the row it just saved, in the next filtered response.
  Set this to `false` to leave unread rows alone.
- `read_archive`, `true` by default. `false` reads the Postbox only.
- For ten years of documents, use the CLI so you can see the prompts.
  When prompted during discovery, clear search, choose all accounts and
  document types, select the maximum period and press Filter anwenden
  yourself within fifteen seconds. Leave it alone to use ING's default range.
  Apply the filter again when a download group opens another account or
  view. When asked to confirm a reload, press Ctrl+F5 yourself in the same
  view and cancel any form resubmission prompt. You have up to two minutes
  for each download prompt. Leave the bank tab alone between prompts.
  PaperPull stops if the reload loses the filter or the list cannot be
  verified. A child account's list may not be safe to reload, so it can
  give only one document per run. PaperPull says how many are left in that
  list, goes on with the other lists and then ends the run as stopped. Run
  it again and apply the filter for the next one. Your existing date settings
  (`--year`, `--start-date`, `--end-date`, `default_start_date`) still
  determine which documents are recorded and downloaded.
- `read_marked_account_row`, `false` by default. Turn it on only if your
  Post-Box shows more than one row of links above the documents and you
  have checked that the row with your selected account is the account
  switcher and that no other row holds accounts of yours, since the other
  rows are not read. With it on, the app reads the accounts of that row and passes
  the other rows over. It still refuses when no row, or more than one row,
  shows a selected account, when a row was not read whole, or when a row
  only filters the list. Anything but `true` counts as `false`. With
  ambiguous account rows on the first run, PaperPull reads the default
  range for the account the Postbox opens on, if no home folder is set.
  If you have verified the marked row is your account switcher, turn the
  setting on. Once a run with it on has read your accounts, turning it off
  again stops the Postbox list. Turn it on again, or use Diagnose and ask
  on the ING issue.
- `home_account_folder`, an optional single, safe local folder name (empty
  by default), for example `"Alex Muster"`. It must not be another account's
  folder, including an earlier home account folder still holding documents
  when a new child tab appears. Folder aliases to another account are refused on Download, Rename and
  Move. Named folders containing PDFs whose account cannot be established
  are left alone, including folders made by filename patterns.
  It changes where new files of the home account are saved, not the
  browser profile, account identity or the memory of successful downloads.
  Existing files stay where they are until you use Rename: back up the
  output folder, preview with `--rename`, then use `--rename --apply` if
  the preview is correct. Rename updates the index and recorded file paths
  together; it does not download the files again. Manual Review stays flat.
  An empty string restores the original naming for future downloads and
  for the next Rename. A file known only from the index that cannot be
  assigned safely to an account stays in its existing folder. Rename leaves
  files in place if their required destination cannot be used.
- `pilot_count`, how many documents a pilot downloads, 5 by default.
- `delay_min_seconds` and `delay_max_seconds`, the pause between documents.

## Sign-in

You sign in yourself in your own Edge or Chrome, in a separate profile, and
complete any confirmation in the ING app yourself. The app never sees your
password and never confirms anything. The launcher opens ING's
[official banking entry](https://banking.ing.de/app/obligo), which redirects
to the sign-in page. Open the Postbox once you are signed in, and leave the
window open.

## Staying signed in

How long ING keeps a session that only a run uses has not been checked. When
ING shows its sign-in page, the run stops and says so, and everything saved
so far is kept. Sign in again in the open window and run Resume, which
carries on where it stopped. The app does not keep the session alive behind
the bank's back.

When ING answers one document with a 401, a 403 or its sign-in page, the
Postbox is opened and read again. A sign-in page there means you are signed
out, and the run stops. A Postbox that does not open, cannot be read whole
or shows no document says neither, so the run stops without calling you
signed out, nothing is recorded against that document, and the run it
names, which reads the list first, asks for it again. A list that still
reads leaves that one document failed with nothing saved, the run goes on
to the others, and the next run tries it again.

## Safety

This is a bank account, and may hold a credit card and a securities account.
The site can transfer money, set up standing orders, buy and sell
securities, change limits and lock cards. This app activates no control at
all. It reads the rows of the two Postbox lists, follows the link of
each account tab as a plain page load, and fetches the rows' download
links. A link is fetched only when it is `https` on `banking.ing.de` under
`/app/`, and never when its address carries a word of an action, such as
logout, delete, archive, move, mark read, unread, transfer, payment,
setting, cancel or lock, in German or English, as written or decoded. The
in-page request refuses any other host before it is sent, sends only GET,
and refuses an answer that was redirected to another host. An expired
session stops the run rather than reporting an empty success.

## Limits

The supervised flow has been exercised on an ING session with three account
tabs and populated and empty archives, with a limited sample of downloads.
It does not cover every account, document type or layout.

- A document download can change its read status; the run accepts only
  that expected change in the confirmed view (see `include_unread`).
- If the archive's layout differs and cannot be verified, the run stops.
  `read_archive: false` leaves it out.
- Account tabs (#169) were mapped from one account's recordings, which do
  not show how ING marks the selected tab. The app reads a mark in aria or
  a class word such as active or selected, or the one tab whose classes are
  the others' and more. When none of these tells on the first run,
  PaperPull reads the default range for the account the Postbox opens on.
  Diagnose counts the tab bars, tabs and marked tabs it finds, and boxes
  of links it did not read as tabs, numbers only.
- A tab renamed in ING is a new folder, and its documents are downloaded
  again into it. When the tab the Postbox opens on is renamed, the run
  stops. Take `ing-accounts.json` out of the output folder to go on.
- ING's default period can be shorter than ten years. Use the maximum
  period filter to include the older documents ING offers.
- A whole listing notes in `last-listing.json` whether it covered one year
  or ten, as ING's own period control showed it, or that this could not be
  told, as when the Postbox and the archive were read at two periods. Resume
  looks at that control and reads the lists again first when it shows
  another period than the one noted, or when either is not known, as with a
  list from before this was noted. Each list then opens at ING's own period
  again, so apply ten years when the run asks. When ING showed ten years and
  not every list was then read at ten, the run says older documents may be
  missing. Resume needs the signed-in window for this even when nothing is
  left to download. A dry run asks
  nothing of the browser and compares no period.
- A list with paging or a "show more" button stops the run, since nothing is
  pressed. A download link inside a menu is not followed.
- A link that ING sends on to another host fails.
- A document listed identically in both the Postbox and the archive is
  saved twice.
- When one of two documents alike was saved and the other failed, later
  runs mark the other failed rather than guess which it is.
- A repeated pilot saved no new files on the one account. Other document
  sets have been tested only against invented pages.

## Local test before a PR

From the repository root on macOS, with a Chromium-based browser installed.

```bash
# Once, if the checkout has not been set up:
./setup-all.command

# Do not overwrite an existing personal config.
[ -e apps/ing/config.json ] || cp apps/ing/config.example.json apps/ing/config.json
```

In `apps/ing/config.json`, set `owner`, and set `output_dir` to a folder
outside the checkout, by its full path, such as `/Users/you/Documents/ING-Test`,
or from your home folder, such as `~/Documents/ING-Test`, so no statement,
log or run file is written into the repository. For the first test, set
`pilot_count` to `2`. Then follow these steps.

1. `./paperpull --root apps ing login` opens the browser. Sign in yourself,
   open the Postbox, and leave the window open.
2. `./paperpull --root apps ing diagnose` looks at the Postbox on screen
   without moving, scrolling or clicking anything, and downloads nothing. It
   prints how many rows it found, with a readable date and with a download
   link, and how many a run would read and why the rest are left out.
3. `./paperpull --root apps ing discover` reads the Postbox and the archive
   and lists what a run would download, downloading nothing. Compare its
   count with what the Postbox shows.
4. `./paperpull --root apps ing pilot` downloads the newest two. Open the
   PDFs and check that they are the right documents, in the right folders.
5. Run `pilot` again. It must say "Already downloaded and verified" for both
   and save nothing new.
6. `./paperpull --root apps ing all`, then compare the folders with the
   Postbox and the archive.

Optionally, to check the report that a download leaves a document unread,
when the newest document in the Postbox is unread, set `pilot_count` to `1`, run
`pilot`, and see whether ING now shows it as read.

When a step stops, its message says which list and why, and it writes a
`failure-*.json` of counts and states to `Diagnostics` in the output folder.
Send the message, that file and the output of `diagnose`, run with the list
in question open in the browser. Diagnose shapes every word that is not on
PaperPull's fixed list, `a` for a letter and `9` for a digit, so it shows no
subject, name or number. It also writes `Diagnostics/diagnose-documents.json`
in the output folder. Read them all through before sharing them.

When the page needs mapping again, `./paperpull --root apps ing record`
records the navigation you choose after it starts. Open the Postbox, the
archive and one PDF yourself, then press Enter. Opening a message yourself
may mark it read in ING. It writes `Diagnostics/recording.json` in the output
folder, with shaped addresses, query-parameter names, methods and statuses
for HTML navigations and requests, but never query values, HTML bodies or
form contents. If Record says its request limit was reached or that an
answer could not be recorded, the file may be incomplete. Save it before
starting another recording, which otherwise replaces it.

Record and Diagnose shape or redact data, but cannot guarantee that every
personal detail is removed. Never commit them, your browser profile, config,
PDFs, credentials or account data.

Run the automated checks, one suite per pytest process.

```bash
(cd apps/ing && ../../gui/.venv/bin/python -m pytest tests -q)
gui/.venv/bin/python -m pytest core/tests/test_every_app_guard.py -q
gui/.venv/bin/python -m pytest gui/tests/test_provider_cards.py -q
git status --short --untracked-files=all
```

## Commands

```
paperpull ing setup
paperpull ing login        sign in yourself, open the Postbox, leave the window open
paperpull ing diagnose     look at the Postbox on screen, download nothing
paperpull ing discover     list what the Postbox and archive have, download nothing
paperpull ing pilot        the newest five (pilot_count)
paperpull ing all          everything, delete-safe on a rerun
paperpull ing resume       carry on after a stop
paperpull ing verify       re-check every saved PDF
paperpull ing record       record your own way through the Postbox, for mapping
```

## Tests

```
python -m pytest tests -q
```

The automated tests run against an invented Postbox, including one in a real
headless browser. They show that the app reads what it expects and stops
where it should. The real-account test covers only one account.

## Sources

ING's [Postbox help](https://www.ing.de/hilfe/persoenliches/postbox/) describes
the inbox and archive. A public [Postbox downloader](https://github.com/LinusHoppe/ing-postbox-downloader)
describes the document rows in the page, but handles only the documents on
screen and uses browser clicks because programmatic downloads can fail.
Another [browser extension](https://github.com/et15/firefox_ing_mailboxdownload)
fetches links from the table on screen using the signed-in session. An
[additional userscript](https://github.com/Erzmaster/Unofficial-ING-Documents-Batch-Downloader)
tells an unread row by its class and clicks a row when its mark-as-read
option is turned on. None of them shows how to read the whole Postbox or
whether downloading alone changes a document's read status.
