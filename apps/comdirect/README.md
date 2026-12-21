# comdirect PostBox

Downloads your own **comdirect PostBox documents** as PDFs, for your
records. Read-only, delete-safe, and part of [PaperPull](../../README.md).

**UNTESTED.** Built from one recording a tester made of their own trip to
a document ([issue #259](https://github.com/rheeloaded/paperpull/issues/259),
thanks [@OberstK](https://github.com/OberstK)), and not yet run against the
live site. A first run with Diagnose, then a Pilot of one, is welcome. See
[Help test it](#help-test-it-no-programming-needed).

## What it does

1. You sign in yourself in the window PaperPull opens, and open the
   **PostBox** (Postfach, at the top right of a signed-in page). The app
   opens no page by its address and presses nothing to get there.
2. It reads the PostBox table on that tab. Each document is one row, with
   its title, a date and a menu button in its last cell.
3. **Nothing is pressed**, not the menu, not Download and not the title
   link. The menu's panel is already in the page, closed, and holds the
   document's own address. For each read document in scope the app reads
   that address from the row and asks `kunde.comdirect.de` for it once,
   with the signed-in window's cookies, following no redirect. The answer is kept only when it is a whole PDF.
   It is then checked as a PDF, and a file that is not one goes to Manual
   Review.
4. A document saved once is never downloaded again, even if you delete the
   file. A document is known by its id, so one that comdirect puts in the
   place of another under the same title and date is a new one, and is
   downloaded.

## What the recording showed, and what it could not

Proven by the recording: the PostBox is one table with a row per document;
a row's title link opens a new tab; the row's last cell holds a menu button
whose panel holds two links, one named Download that only moves to a place
on the PostBox page, and one that brought the PDF. That one's address is
on `kunde.comdirect.de`, a path of three words, `/id/` and a 32 character
id, with one query parameter whose name ends in Download.

How the app holds to that:

- **The document's address.** Only inside the row's menu panel, as the
  recording shows it: the dialog in the row whose `aria-labelledby` names
  the menu button's id. In it, the link whose path has `/id/` in it,
  chosen by its address and never by its words. A link anywhere else in
  the row, an attachment in another cell say, is never taken. A row with
  no such panel stops the list. A panel with no such link, or with two,
  or one the page has turned off (inside anything `aria-disabled`,
  `disabled`, `hidden` or `inert`, or whose row menu button is), stops
  the list. So does a link whose words, label or title do not say it is a
  download, or say anything a press would be refused for, ordering a
  paid copy say, or a fee in any words (kostenpflichtig, Gebühr, Entgelt,
  Nachdruck, Ersatz, Zweitschrift, fee, charge), or an amount of money (€,
  EUR, or a number with two decimals). The words its `aria-labelledby` and
  `aria-describedby` name are held to the same. The address must be `https`, on `kunde.comdirect.de`
  exactly with no user or port, the recording's path shape ending in
  `/id/` and the id, and the one query parameter `forceDownload` with a
  value of four letters, and nothing else. Any other stops the list, and
  nothing is asked for. The recording keeps that parameter's name only
  as its shape, five letters and Download, so `forceDownload` is a guess
  of that shape, not verified. If comdirect names it otherwise, every row
  stops, and Diagnose says so.
- **The id.** When the title link carries an id it must be the address's.
  Otherwise the address is the source. No two rows may share an id. The
  list is read again before each document, and a row whose title or date
  changed since it was listed stops the run. A document no row holds any
  more, one comdirect took away or replaced, is marked no longer listed,
  not failed, and passed, and a Pilot takes the next one in its place.
  A Pilot passes documents already saved before it counts, so a new one
  is reached, and one that fails is passed the same way. A Pilot with no
  count set takes one. A Pilot asks for no more documents than
  `--max-docs`, or twice its count without it.
- **The answer.** A redirect, a refusal (401 or 403), a page
  (comdirect's sign-in page, say) or anything that is not a PDF stops the
  run, and the failure file names which. So does a 429, comdirect asking
  for a pause, and no further document is asked for. Any other status, a 503 say, or
  no answer at all, fails that document alone, and the next run or Resume
  asks for it again. An answer that
  says it is larger than 100 MB is refused before it is read into
  PaperPull. The file is never written over one already there.
- **Which cell holds the date.** A row is taken only when its shown cells
  beside the title hold exactly one date written `dd.mm.yyyy`. Otherwise
  the list stops. The date is assumed to be the date the document arrived
  in the PostBox, and the file is named by it. Two documents of one day
  and kind are told apart by the end of their ids.
- **Rows the page does not show.** A document row the page holds but does
  not show stops the list, since it may be a document you cannot see.
- **How an unread document looks.** Downloading one may mark it read. A
  row whose shown label, title or image text, a status button's or an
  icon's among them (read, never pressed) but never its menu button's or
  its panel's, or
  whose shown words beside the title link (a status cell's "Ungelesen", a
  "Neu" badge next to the title, "Ungelesene Nachricht" or any other
  form of ungelesen or unread, "nicht gelesen" or "not read"), or a word for unread in the title link
  that its own label does not hold (a badge inside it), or in the alt,
  label or title of anything inside the title link (an icon), or whose
  class, on anything the row shows outside its menu button and the
  panel it opens, says unread or new, or whose title is drawn bold
  (semibold or heavier), waits until you open it at comdirect, and is
  counted. A row that looks unread when its turn comes is left the same
  way, even when the mark changed its title, and marked so, neither done
  nor failed. Runs and Pilots pass it until a discovery lists it again,
  once it shows as read. Nothing hidden counts. A row that looks read is not
  proven read, so a first Pilot is
  best on a PostBox whose documents you have all opened. Unread rows are
  told only by their shown labels, words and title weight, so an unusual
  styling can be misread, which is why a Pilot takes one document.
- **A list shown whole.** The list is taken only when the page shows
  that it is all there: a count read whole of exactly the rows shown,
  "1 - 10 von 10" or "Dokumente 1–10 von 10", starting at 1, or a pager
  that says it is the one page, "Seite 1 von 1", in the form that holds
  the PostBox's table, never another widget's, even one beside it in the
  page's main part. Without one the list stops, as
  `list_not_shown_whole`, and nothing is recorded. The recording does not
  show whether comdirect's PostBox shows either, so a first run may stop
  here, and Diagnose says which it saw. Beside that, a PostBox showing a
  pager (other than one that holds only "Seite 1 von 1" and no control), a control for more rows (Weitere ... anzeigen, Ältere ... laden,
  Weiter, Nächste or Next), a link marked as leading to the next page, a
  table that says it has more rows than it holds (`aria-rowcount`), or a
  second table with dates in it, stops the list. So does any count that
  is not exactly the rows shown, any number after von or of, or two
  numbers with a slash, that is not such a count, and any number at all
  around the table that is neither such a count nor "Seite 1 von 1". A
  way back to an earlier page (Vorherige, Zurück, Previous, prev, « or
  ‹, or a link marked as leading to the previous page) stops it unless a
  count read whole, "1 - 10 von 10", shows in its own pager or the
  table's caption or foot.
- **A search or filter.** A search field, a date field, or a text field
  named for a search with anything in it, a list box whose choice is
  not exactly Alle, Alle Dokumente, All or All documents, a chosen radio
  button not labeled so, or a ticked tick box, around the list, stops it. No other
  field is read: never a password, a code, a name or a field in a
  dialog. A modal, an alert dialog, a dialog fixed on screen or covering
  the window or list, or a dialog asking for a one-time code stops the
  run and Diagnose before anything more of the page is read.
  Where no document row shows, whether a dialog does or not, the run says
  that no document list is showing, so the PostBox is probably not open yet,
  and to open it yourself, enter the TAN comdirect asks for there (it asks
  when the PostBox opens, not at sign-in), wait until the documents show
  and run again. When a dialog is also on the page it adds that the person
  can close it. The failure files of a tester's runs showed this page was
  comdirect's page after sign-in, not the PostBox. The run does not say which
  page it is beyond that, and keeps only counts of the tables, rows, links and
  menu buttons the page shows, and whether the tab is at the address
  /itx/posteingangsuche, and none if the tab is not on comdirect's site. This
  app opens no address itself, so it never starts the TAN step. When the tab
  is already at that address, the run says instead that the page is open but
  shows no documents, and to check it has finished loading and the TAN was
  entered.
- **A list still loading.** The list is read once the page's own
  requests are done, and a page whose requests never settle within five
  seconds stops it. Then reads half a second apart have found the same
  rows, in the same order, for two and a half seconds, with none of the
  page's own requests out the whole time. One still out at the end, a
  refresh started after the page first settled say, stops it. One marked as
  still loading (`aria-busy`, a progress bar or a loading mark) stops
  after about twelve seconds, and so does a tab that closes or cannot be
  read, which never fails a document.
- **The document's kind.** Read from its title by `document_rules.json`.
  A title it does not know, or of a kind this app keeps no folder for (an
  insurance policy, say), is filed under Sonstige Dokumente, which every
  run takes unless you turn Other Document off.

**Not covered.** comdirect's own pages and scripts are trusted not to act
against you. The app does not guard against the PostBox page itself
pointing a row at another document of yours on comdirect. Playwright
holds the whole of an answer before the 100 MB limit is checked, which
keeps a larger one out of PaperPull, not out of Playwright's memory. A
file another program writes at the same name while the document is
asked for can be replaced, as with every app's saving. Whether a
download marks a document read at comdirect is not known.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest).
2. On Accounts, click **Add a provider**, tick **comdirect** and open its
   row. Click **Open sign-in window**. PaperPull then says Get new documents starts
   by itself once you have signed in, which would download **every**
   document in scope. For a first test, press **Stop waiting** before you
   sign in. Then sign in yourself and answer any code comdirect sends.
3. Open the **PostBox** in that window and leave it there. Clear any period
   or document type filter there first, and leave one document unread, so
   Diagnose's count of unread rows can be checked. If a run starts
   before you have opened the PostBox, it stops harmlessly and records
   nothing; open the PostBox and press **Get new documents**.
4. In PaperPull, open **More**, then **Get help**, and press **Make the report**. It
   presses nothing and asks for nothing. It writes
   `Diagnostics/diagnose-documents.json` and a `survey-diagnose-*.json`
   beside it. Both hold counts, yes or no and PaperPull's own fixed words
   only, no text from your account: no address, title, heading or other
   words of the page, and nothing of comdirect's background answers but
   how many there were, not even shaped, so no name on the page reaches
   them.
5. Then run **Try the newest few first**. Open each PDF it saved and check
   it is the document whose row it came from, and whether that row now
   shows as read at comdirect.
6. Attach **only the Diagnose files and any `failure-*.json`** to
   [issue #259](https://github.com/rheeloaded/paperpull/issues/259). Never
   attach a PDF, the run's own output or summary, or anything else from
   the output folder, since those name your documents. Read every file
   through before you attach it.

What the first run will tell us:

- how many rows have a document address of the recorded shape, how many
  have two or more, and how many whose title link carries the same id
  (Diagnose);
- whether the PostBox shows a count read whole or "Seite 1 von 1", yes
  or no each, without which no run takes the list (Diagnose);
- how many rows have their menu panel, a link whose words say download,
  and the query parameter `forceDownload` exactly (Diagnose);
- how many rows look unread, and whether a search field is filled in
  (Diagnose);
- whether comdirect answers the address with the PDF, and if not, whether
  with a redirect, a refusal, its sign-in page or something else (the
  failure file names which);
- in your own words, whether a downloaded document changed to read.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile, on
port 9337. You sign in yourself, answer your own code, and leave the window
open. The app never sees your password. Login says connected only once the
PostBox rows show on the open tab.

## Commands

```
paperpull comdirect setup
paperpull comdirect login        sign in yourself, open the PostBox, leave the window open
paperpull comdirect discover     list the PostBox, download nothing
paperpull comdirect pilot        list, then download one document to check
paperpull comdirect all          list, then download every document in scope
paperpull comdirect resume       carry on with the documents a stopped run left
paperpull comdirect diagnose     survey the open PostBox, press nothing, ask for nothing
paperpull comdirect record       record one trip to a document, press Enter to stop
```

## Tests

```
python -m pytest tests -q
```

The tests serve a made-up PostBox in the recording's shape in Playwright's
own Chromium, with every name resolved to nowhere, and ask for each
document of a server of their own, and hold the address check, the row
tie, the answer checks, the stops and the failure file to what is above.
