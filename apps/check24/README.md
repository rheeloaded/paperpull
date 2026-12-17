# CHECK24 document downloader

Downloads your own **CHECK24 documents** as PDFs, the contracts, insurance
policies, invoices and confirmations each contract in the Kundenbereich
holds, for your records. Read-only, delete-safe, and part of
[PaperPull](../../README.md).

**UNTESTED.** Built from one recording a tester made of their own trip to
two documents ([issue #290](https://github.com/rheeloaded/paperpull/issues/290),
requested by [@GiuseppeGroth](https://github.com/GiuseppeGroth), recorded by
[@OberstK](https://github.com/OberstK)), and not yet run on an account. The
recording shows one contract. Other products may have other pages, and those
are passed over and counted rather than guessed at. See
[Help test it](#help-test-it-no-programming-needed).

## What it does

1. You sign in yourself in the window PaperPull opens, and leave it open.
2. The app opens a tab of its own at your page of activities,
   `/user/account/activities.html` on `kundenbereich.check24.de`, and
   listens to the one list that page asks for.
3. It opens each activity's own link in that tab, one after another, when
   the link has exactly the form the recording shows of a contract's page,
   and listens to the documents list that page asks for, its own address
   with `/documents` on the end. The tab is closed again at the end, and
   its page loads are checked until it is gone. If it is the window's only
   tab it stays open on a blank page.
4. Each document is asked for once, at the address its own row gives, with
   the signed-in window's cookies. The answer is kept only when it is a
   whole PDF. **Nothing is pressed**, on any page.
5. A document saved once is never downloaded again, even if you delete the
   file.
6. The files go to `Vertragsunterlagen`, `Versicherungsunterlagen`,
   `Rechnungen`, `Kreditunterlagen`, `Steuerbescheinigungen`,
   `Mitteilungen` or `Sonstige Dokumente`. The kind is read from the
   document's name, then its description and its type, by
   `document_rules.json`. One of no known kind keeps its own name.
7. The date is the day CHECK24 says the document last changed, and the
   activity's date when that cannot be read. The account is the product's
   name and the last four characters of the contract's id.

## How documents are told apart

A document is known by its contract's host and id and by its own row,
its type, name, description and date. Its own web address is not used
for that, since it may be another on each visit. A row is only taken
from the answer a contract's page asked for at its own address, and its
PDF only from that page's own host, so a PDF of one contract is not
filed as another's. Two rows of a contract that are the same in
everything, and two rows anywhere that give one address, cannot be told
apart. Neither is taken, and the run says how many were left. If CHECK24
later changes a document's name or description, it counts as a new
document and is saved a second time.

## What it passes over, and how a run ends

An activity is passed over, counted, and the run goes on, when it has no
link, when the link is not of the recorded form, when its page sends the tab
anywhere else, another contract among them, when its page asks for a
sign-in, or when its page asks for no documents list of the kind this
version knows. After a page that asks for a code no more are opened, since
each could send another code. A document CHECK24 gives no date this app
reads, or an address of another shape, is counted the same way.

The list also counts as not whole when the page of activities or a
contract's page asks for its list with a query, shows a control that brings
more of it, or gets an answer with a part this version does not know. So
does a page that was answered twice with different rows. The same goes for a
contract that is read again while its documents are taken and then holds one
the list did not have. The next run lists it.

A run that passed anything over, or read a list that was not whole, saves
what it could read and then ends as one that **did not read the whole
list**. It writes a `failure-*.json` that says why, as counts, with the
shape of each address it did not open. A document such a list does not hold
is left for the next run and never noted as gone. Resume ends the same way
when the list it read for itself was not whole, also when nothing it still
had to take was on what it passed over.

A run stops at once when the activities themselves cannot be read, when
CHECK24 asks it to slow down, and when a contract read again no longer
answers. A refused document is asked for once more after your activities and
its contract are read again, and then fails alone. The third refused one
after another stops the run.

## What is not known yet

Record keeps only the words on PaperPull's own list and writes any other as
its shape. So these are told by their shape, and the live site may differ.

- The two-letter word in the addresses of the activities list and of a
  contract's page, and the seven-letter word in a document's address. The
  recording does not name them.
- Whether the address in an activity's `link` is the one a press of its
  details opens. Only an address of exactly the recorded form is opened, on
  a host with a name of 9 letters, with an id of 18 letters and digits.
- Whether a contract's page works without its query, which may name the
  session. It is kept as the activity gives it, when its names and values
  have the recorded forms.
- Whether a long list of documents comes in parts. One that only grows as
  the page is scrolled, with no control and no query, would not be noticed.
- How a date is written. `2026-03-31` and `31.03.2026` are read, with or
  without a time.
- Whether a document's address stops working after a while. One older than
  four minutes is read again from its contract first.
- What names CHECK24 gives its documents, so `document_rules.json` is
  written from the words German contract papers usually carry.
- Whether the list of activities holds older or hidden ones.
- Every product but the one recorded.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own. On PaperPull
   Server, pull the new image and restart the container instead.
2. On Accounts, click **Add a provider**, tick **CHECK24** and open its row.
   Click **Open sign-in window**. Your own Edge or Chrome opens on
   kundenbereich.check24.de, with a separate profile. Sign in yourself,
   answer any code CHECK24 sends, and leave the window open. Use the site in
   German, as you always do. **Do not press Get new documents yet.**
3. In PaperPull, open **More**, then **Get help**, and press **Make the
   report** (Diagnose). It opens your activities and each contract's page in
   a tab of its own, downloads nothing, and writes
   `Diagnostics/diagnose-documents.json` and a `survey-diagnose-*.json`
   beside it, with counts and PaperPull's own fixed words about your
   contracts and no name, number or address of one.
4. Then run **Try the newest few first** (Pilot). Open each PDF it saved and
   check three things. It is the document its name says, it is in the folder
   of the right kind, and its `Document Title` and `Document Date` in the
   document index, `CHECK24 Document Index.csv`, are the ones CHECK24 shows
   for it on the page of the contract the PDF names.
5. If that is right, press **Get new documents** and compare how many it
   saved with what your contracts show.
6. Attach **only the Diagnose files and any `failure-*.json`** to
   [issue #290](https://github.com/rheeloaded/paperpull/issues/290), and say
   which kinds of contract you have and which of them it passed over. Never
   attach a PDF, the document index, or the run's own output, since those
   name your documents. Read every file through before you attach it.

**If a contract was passed over, a recording of it helps most.** Press
**Record steps** under **More**, **Get help**, and click your way to one
document of that contract. The walkthrough is
[Testing a provider](../../docs/testing-a-provider.md). Only open and view
things while recording.

**If a run stops early, send the file it wrote.** A run that fails leaves a
`failure-*.json` in the `Diagnostics` folder and prints where it put it. It
names the step, and holds counts and states with no text from your account.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. The
window opens `kundenbereich.check24.de`, the address the request names, and
you sign in from there. You sign in yourself, answer your own code, and
leave the window open. The app never sees your password. Login says what
the window shows, a sign-in page or a check, and otherwise that it cannot
tell whether you are signed in, which only reading the list shows.

## Safety

CHECK24 holds contracts that a press can cancel, switch to another tariff
or provider, renew or take out new, and it keeps how each one is paid. This
app presses **nothing** on CHECK24's pages, and never loads or moves a tab
of yours. It opens only two kinds of page, your page of activities and a
contract's, each of exactly the form the recording shows. Every page load of
its own tab, a redirect's next step too, is held until its address is found
to be one of the two, and is refused before it is asked otherwise. As a
second check an address with a word of an action in it, such as kündigen,
wechseln, bestellen or bezahlen, is refused too, also inside a longer word.
When no tab of yours is on CHECK24, Login opens your page of activities in a
tab and leaves it open for you to look at. From then on it is a tab like any
you open yourself, and PaperPull no longer checks where it goes.
Opening a contract's page is what you do to read it, and what that page does
by itself, its background calls and its frames, is CHECK24's own traffic,
the same as without PaperPull.

## Commands

```
paperpull check24 setup
paperpull check24 login        sign in yourself, leave the window open
paperpull check24 discover     list the documents without downloading
paperpull check24 pilot        list, then download a few to check
paperpull check24 all          list, then download every document in scope
paperpull check24 resume       carry on with the documents a stopped run left
paperpull check24 diagnose     list and survey, download nothing
paperpull check24 record       record your own path to a document
```

## Tests

```
python -m pytest tests -q
```
