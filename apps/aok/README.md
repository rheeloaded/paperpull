# AOK Postfach

Downloads your own **AOK documents** as PDFs, the letters, certificates and
notices in the Meine AOK Postfach, for your records. Read-only,
delete-safe, and part of [PaperPull](../../README.md).

**UNTESTED.** Built from one recording a tester made of their own click on
a document ([issue #303](https://github.com/rheeloaded/paperpull/issues/303),
thanks [@OberstK](https://github.com/OberstK)), and not yet run on an
account. The recording shows one opened message and its PDF, not the list,
so the part that reads the list is a careful guess and is the likeliest
place for a first run to stop. A first run with Diagnose, then a Pilot of the
newest few, is welcome. See [Help test it](#help-test-it-no-programming-needed).

## What it does

1. You sign in yourself in the window PaperPull opens, and open the
   **Postfach** (at the top right of a signed-in page). The app opens no
   page by its address and presses nothing to get there.
2. It loads that tab again, at the address it is on, and listens to the one
   list call AOK's own page makes on `api.aok.de`. The recording shows
   that a message is `GET /in-and-outbox/postbox-entries/<id>` there and a
   PDF `GET /in-and-outbox/attachments/<id>`, so the list is looked for at
   `/in-and-outbox/postbox-entries`.
3. **Nothing is pressed, and no message is opened.** Only a message
   shown as read, whose list entry holds its attachments and nothing says
   there are more, is taken. A message whose list entry has no attachments,
   or says there may be more, is left and counted as needing its own page,
   which this version does not open. For each PDF the app asks once for the
   attachment at its own address, built from its id alone, with the
   signed-in window's cookies, following no redirect. The answer starts as
   a PDF and is checked after saving: it is kept only when it starts and
   ends like a PDF, and is then checked as a PDF, and a file that is not
   one goes to Manual Review.
4. A document saved once is never downloaded again, even if you delete the
   file. A document is known by its attachment's id.
5. Where the files go. By default under the output folder, in
   `Bescheinigungen`, `Bescheide und Abrechnungen` and `Schreiben`,
   named by date and kind. A title it does not know is filed as an Other
   Document. The kind is read from the message's subject, or the file's
   name when no subject is known, by `document_rules.json`.
6. No field of a document is rewritten by the download, so nothing is
   taken from the PDF in place of what the list said.

## Safety

Meine AOK is where a press can send a sick note, submit a bill for a
refund, apply for a benefit or a card, sign a family member on, change a
tariff or the bank details, cancel a membership, or grant someone access to
the electronic patient record. This app presses **nothing** on AOK's pages.
The only navigations are opening Meine AOK in a tab of its own when none of
yours is on the site, and loading your own Postfach tab again at the
address it is on, which must end where it began. Every address it acts on
is on `meine.aok.de` or `api.aok.de` exactly, never the regional AOKs'
public pages elsewhere on `aok.de`. The only requests are GETs, for
addresses the app builds itself from a UUID, never for an address a page
supplies. It never marks a message read or unread, moves, hides or deletes
one, and never uploads, sends or applies for anything.

How it stops rather than guess:

- **A list shown whole.** The list is taken only when its own answer says it
  is all there: a total that is exactly the entries given, a last page, no
  further page, or one page. An answer that says none of those, or says
  there is more, stops the list as `list_not_known_whole` or
  `further_page_shown`, and nothing is recorded.
- **Unread.** Opening a message at AOK may mark it read, so this version
  never opens one. A message is taken only when its list entry carries a
  read mark the app knows by name (`readAt` as a real, plausible date,
  `read`, `isRead`, or `unread`, `isUnread`), every such mark says read, and
  no other key anywhere in the entry looks like a mark (a name with read,
  seen, new, status, state, viewed or opened in it, `canRead`,
  `flags.unread` or `readStatus` say). Such an entry is left, counted as
  unclear. An entry shown as unread waits until you open it at AOK. A value
  the app does not read, `"Y"`, `"N"` or a date that is not one, stops the
  list as `read_state_unknown`, as does a list with no read mark at all.
- **Paging in headers.** A `Link` header with a next page, or any paging header (total, page, cursor, range, more, continuation, token and the like) that does not prove the single page, stops the list. `X-Total-Pages: 1` is fine. A page count proves one page only when it is exactly 1.
- **One list.** A Postfach that makes more than one list call, the inbox
  and the sent items say, stops the list as `several_lists`. A page that
  makes none stops as `list_not_heard`. A list call that started and has not answered after a short wait stops the list too, and the calls are counted again before anything is kept.
- **A page that moved.** A tab that is not the Postfach, shows a dialog, or
  does not end where it began when loaded again stops the run. While the list
  is read, the tab's own page loads are held to plain GETs on `meine.aok.de`
  or `api.aok.de`, with no redirect followed, and a form that would be sent
  again is never loaded again. Only the app's own requests are held to those
  two hosts. What AOK's own page does inside itself, its frames, background
  calls and later timers, is the page's own traffic, the same as without
  PaperPull, and is not controlled.
- **A list this app does not know yet.** The list is called whole only when
  every key of its answer, and of its paging object, is one the app knows.
  Any other key stops the list as `list_keys_unknown`. That is expected on a
  first run, since the real format is not seen yet. Send the failure file it
  wrote, which says what the list looked like in counts and types only.
- **A list call's query.** The first page is taken only when each parameter
  of the list call is explained, as a page size, a first page or a sort order
  by name and the value it may hold, with plain digits 0 to 9 only. Any other,
  a filter, a folder or a name like count among them, stops the list as
  `list_query_unknown`, since it may show only part of the postbox. The
  failure file says, for each time a name is given, its place on a fixed list
  of names (0 when it is not on it), the kind of its value, and when the value
  is the answer's own page size or page number, that it is. That is a fact and
  never a reason to take it. Never a name off the list or a value.
- **A tab not yet on the Postfach.** When the window is on meine.aok.de and
  signed in but not at the Postfach, for up to ten seconds only its address is
  watched by the clock, since the page may still be on its way back after the
  last run loaded it again. Nothing is pressed or loaded for it, and the page
  is not asked. The reload is made only at an address checked as the Postfach
  just before it. Then the run stops as
  `postbox_not_open`, with how many parts the address has and whether it ends
  in inbox, and never a word of it.
- **A refusal.** A 401 or 403 stops the run and says to sign in again. A
  redirect is never followed. A 429 stops the run. An answer that is a page
  or not a whole PDF stops it.
- **No two alike.** Two entries or two attachments with one id stop the list.
- **A page that changed.** What was read is bound to the exact address the
  tab showed, query included. Before each PDF the tab must still show it,
  or the run stops.
- **Only PDFs.** An attachment whose content type is positively something
  else (an image, text, an archive, an Office or OpenDocument file by its
  exact type) is left, and counted. Any other is asked for and kept only
  when it is a whole PDF.

**Not covered.** AOK's own pages and scripts are trusted not to act against
you. Playwright holds the whole of an answer before the 100 MB limit is
checked, which keeps a larger one out of PaperPull, not out of Playwright's
memory. A file another program writes at the same name while the document is
asked for can be replaced, as with every app's saving. Whether `api.aok.de`
accepts the window's cookies, or needs something only AOK's own page holds,
is not known.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own. On PaperPull
   Server, pull the new image and restart the container instead.
2. On Accounts, click **Add a provider**, tick **AOK** and open its row.
   Click **Open sign-in window**. Your own Edge or Chrome opens on
   meine.aok.de, with a separate profile. PaperPull may then say Get new
   documents starts by itself once you have signed in, which would download
   **every** document in scope. For a first test, press **Stop waiting**
   before you sign in. Then sign in yourself and answer any code AOK sends.
   Use the site in German, as you always do.
3. Open the **Postfach** in that window, on the inbox, and leave it there.
   Open any message you want taken first, so it shows as read. If a run
   starts before you have opened the Postfach, it stops harmlessly and
   records nothing. **Do not press Get new documents yet.**
4. In PaperPull, open **More**, then **Get help**, and press **Make the
   report** (Diagnose). It writes `Diagnostics/diagnose-documents.json` and
   a `survey-diagnose-*.json` beside it. It loads your Postfach tab once
   more and listens to the page, and writes counts, yes or no and
   PaperPull's own fixed words only, no text from your account. On a
   sign-in or code page it loads nothing.
5. Then run **Try the newest few first** (Pilot, which aims to save the five newest, passes over one that fails or is gone, and stops after ten tries. It can save fewer). Open each PDF it saved
   and check it is the document you expect. Only after that, press **Get
   new documents**.
6. Attach **only the Diagnose files and any `failure-*.json`** to
   [issue #303](https://github.com/rheeloaded/paperpull/issues/303). Never
   attach a PDF, the run's own output or summary, or anything else from the
   output folder, since those name your documents. Read every file through
   before you attach it.

What the first run will tell us:

- whether the Postfach makes the list call this app looks for, how many
  entries it holds, whether it says it is whole and how, and how many show
  as read (Diagnose);
- how many attachments are PDFs (Diagnose);
- whether `api.aok.de` answers the PDF with the window's
  cookies, and if not, which check stopped the run (the failure file);
- whether one sign-in shows family members' documents too, and whether the
  inbox is the only list.

**If a run stops early, send the file it wrote.** A run that fails leaves a
`failure-*.json` in the `Diagnostics` folder and prints where it put it. It
names the check that stopped it, and holds counts and states with no text
from your account.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. The
window opens `meine.aok.de` and you sign in from there. You sign in
yourself, answer your own code, and leave the window open. The app never
sees your password. Login says what the window shows, a sign-in page, a
check, or the Postfach.

## Commands

```
paperpull aok setup
paperpull aok login        check that the Postfach is open
paperpull aok discover     list the Postfach without downloading
paperpull aok pilot        list, then download a few to check
paperpull aok all          list, then download every document in scope
paperpull aok resume       carry on with the documents a stopped run left
paperpull aok diagnose     survey the page you left open, download nothing
paperpull aok record       record your own path to a document
```

## Tests

```
python -m pytest tests -q
```
