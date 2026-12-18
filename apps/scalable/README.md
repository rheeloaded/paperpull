# Scalable Capital document downloader

Downloads your own **Scalable Capital documents** from the mailbox as
PDFs, for your records. Read-only, delete-safe, and part of
[PaperPull](../../README.md).

**UNTESTED.** Built on 2026-12-07 from a recording a tester made on their
own account ([issue #170](https://github.com/rheeloaded/paperpull/issues/170)).
The tester's first run saved documents, and what it showed is fixed here. A recording keeps the shapes of the
mailbox's calls and never their values, so what it could not show is
built the strictest way and named below. One Login, one Diagnose and one
Pilot from you settle it, see [Help test it](#help-test-it-no-programming-needed).

The default CDP port is **9309**.

## How it reads the site

Sign in and leave the window open. A run takes your Scalable tab to the
mailbox (Postfach) itself, by the address of the mailbox link in Scalable's
own menu, read from the page and never pressed, and only when that address
is on the tab's own scalable.capital host. A tab already on the mailbox is
reloaded once instead. Either way the app hears the page's own list of
documents as the page asks for it, so nothing is clicked and the app sends
no call of its own to read the list. A Resume does the same at its start.
Only the start of a run moves the tab. If you take the tab to another page
while a run is going, the run stops when it next reads the list rather
than take the tab back. A tab on a sign-in page or showing a code or a
check is never moved, and a page with no mailbox link, or links to two
different mailboxes, stops the run and asks you to open the mailbox
yourself. The list holds every document of the account
in one answer, each with its own id, its date, its file name and whether
you have read it. A list that holds anything beside its documents that
could mean it goes on past this answer, an error, a document with no id of
its own, or a date the app does not read stops the run with a failure
file, and the list is never taken as whole.

**An unread document stays unread.** A run never changes a read mark,
so every document that was unread before a run is still unread after it,
and the ones it saved keep their marks too.

**An unread document is never opened.** Opening a document in the mailbox
marks it read, which the recording shows as a call of the page's own, and
PaperPull never changes anything in your account. So a document is taken
only when its own row says it is read, as a true or false value. An
unread one is counted and said as waiting for you to open it in Scalable
first, and the run after you have opened it saves it. A row that does not
say is not taken either, and nor is one whose portfolio is not one of the
account's own. When no document that names a portfolio names one of the
account's own, the run stops with a failure file instead of saving
nothing, since that match has not been seen with a real mailbox. A document is asked for only while the list heard in this
run still says it is read, and the list is heard again after five minutes
and for a Resume, so a document that is unread again by then is left as
it is.

**A document's file.** The recording shows a document opening in a tab of
its own on Scalable's site, but not the file's own request. So the app
asks for the address the list gives for the file from inside the mailbox
tab, with the tab's own session, only on the mailbox's own host, with no
redirect followed, and keeps only a PDF within PaperPull's size limit. A
file refused with a sign-in or a redirect has the list heard again, which
stops the run when you have been signed out and fails that document alone
otherwise. After three documents in a row are refused this way, the run
stops and asks for a recording of you opening one PDF, rather than reload
your mailbox for every document. This is the part your first Pilot proves.

**Each saved PDF prints its own day.** A document is filed only when its
text prints the day the mailbox lists it for, written day first as German
documents write it (04.03.2026, 4. März 2026, 4. Mär. 2026 or 2026-03-04),
or with the month named in English (4 March 2026, March 4, 2026). A
letter's place and day ("München, 04.03.2026") count even when the space
after the comma is lost in the PDF's text. When the mailbox gives a time
near midnight, the day that same moment was in UTC counts too, since a
tax certificate or a notice made in the night may print it. One that
prints none of these, or whose text cannot be read, goes to Manual Review
and is never filed, and its failure file says, as yes or no only, whether
it prints the day before or after. With `refuse_wrong_documents` set to true in config.json, one that
prints another day is not kept at all.

**One account at a time.** The mailbox answers for the account it shows,
and a child's sub-account is chosen in the mailbox's own dropdown. The app
reads whichever account the mailbox shows when it loads. The line that
starts "Discovery complete" says how many documents that mailbox lists, so
comparing it with the count the sub-account shows in Scalable tells which
account was read. To take a sub-account, choose it in the dropdown in
the same tab, leave the tab on the mailbox, and run again with the same
Scalable Capital provider. Each document it lists is noted with a short
tag of that account ("Account" and the last four characters of the id
Scalable gives the account) and a hash of the account's whole id, kept only
in this install's own records, and a run takes only the documents noted
for the account the mailbox shows. Two accounts whose ids end alike are
still told apart. With the usual file names the files of every account go
into the same folders. `{account}` in `filename_pattern` puts each tag in a
folder of its own, and `account_aliases` gives each tag a name of your
choosing (see [file naming](../../docs/file-naming.md)). That keeps a
sub-account apart only if Scalable answers it as an account of its own,
with an id of its own. If a sub-account is a portfolio under your own
account instead, its documents carry your account's tag, and they may even
be counted as another portfolio's and not taken. Neither has been seen
yet, and nor has whether a reload keeps a sub-account you chose.

## Trade confirmations (Transaktionen)

Trade confirmations are not in the mailbox. They are only in a portfolio's
Transaktionen page, each with its transaction, so reading them is a setting
of its own, off by default. Set `"read_trade_confirmations": true` in
config.json to turn it on. Anything but `true` counts as off, and then a run
reads the mailbox as described above and nothing else.

With it on, the page your tab shows decides what a run reads. On a
portfolio's Transaktionen page (its address ends in `/transactions` and
names the portfolio) it reads that portfolio's transactions. On any other
page it reads the mailbox. Each portfolio, a sub-account's too, is a run of
its own with its page open. The run never takes the tab to Transaktionen
itself.

**How it reads them.** The run reloads the page and hears the page's own
first answer, the newest transactions. It asks for the rest of the list, and
then for each transaction's documents, with the same read-only questions the
page sends when you scroll or move the mouse over a row. It asks them from
inside the page, one at a time with a pause between, and presses nothing.
Before it asks, it passes the pointer over a few rows once, so that it can
ask for details in the page's own words. When no row answers, it asks for
less in words of its own. With each question it passes on the page's own
sign-in header, which it keeps in memory for that run and never writes down.

It asks rather than scroll and hover because a question that names a
transaction is answered for that one or not at all, while a row passed over
on the page could be missed with no sign of it. Nothing that could change
your account can be sent.

**A long history.** Try the newest few first asks about the newest
transactions only, until it has enough documents. A full run asks about every
one in the dates you chose, which takes a second or two for each. What it
has read is kept, so a run that stops goes on from there the next time, and a
transaction older than 30 days that has its answer is not asked about again
unless the list shows it changed. That keeps the ids, days and labels of
your transactions in `scalable-transactions.json` in the output folder, and
never an address.

If Scalable issues a confirmation again for a transaction older than that and
its list shows no change, a run does not notice. To have every transaction
asked about again, delete `scalable-transactions.json` and do a full run.
What is saved already is not downloaded again.

The mailbox and each portfolio keep a note of their own of whether the whole
list was read. A run looks at which page your tab shows before it does
anything else, and then touches that list alone. With both open in tabs of
their own it takes the one you used last, and when the browser does not say
which that is, it stops and asks you to leave only one open. A Resume
carries on with it and only says how many documents wait in the others. A
document not saved yet takes the new day when its transaction's day changes.
One already saved stays as it is. When the new day crosses the edge of the
dates you chose, the document may wait for a run without those dates.

**In the panel.** A run over a portfolio is no check of the whole account,
since the mailbox was not opened, so one that finds nothing new leaves a due
account due. The panel works out what is due from the newest saved document
of any kind, trade confirmations included, so a new confirmation can make
the account read as up to date while a statement waits in the mailbox. Only
statements are looked at for a Possible gap, since a confirmation comes only
when there is a trade.

**What it files.** A document is asked for only at the address this run was
given for its own transaction, only at `/broker/api/download` with its id, or
under it, on the page's own host. A redirect is followed once, and only to
another such address with the same id. It is filed only when it prints
a day of its transaction, the day the list gives or one from the
transaction's history, and it goes to Manual Review when it names only
another security (ISIN) than its transaction's. One kept there because it
prints no day of its transaction or names another security is asked for
again on each later run, until it fits. If Scalable itself gave the PDF of
another trade in the same security on the same day, nothing here would show
it. It goes with the securities documents, unless its name says it is a tax
document. Each is noted for its portfolio, as "Portfolio" and the last four
characters of the portfolio's id, which `{account}` and `account_aliases`
use as they do an account's tag. A pending transaction is left for a later
run. Cash movements are asked about like any other, since some have a
document.

**When something cannot be read.** It is counted, the rest is saved, and the
run ends by saying it did not read the whole list, with a failure file of
counts and fixed words. After three in a row that cannot be read, no more
are asked about in that run, and the next run leaves those for last. A
question or a file with no whole answer in time, 30 seconds for a question
and 60 for a file, counts as not read. So does a document whose transaction
gives no address for it that the app takes. A request from Scalable to slow
down stops the run at once, whether it answers the app or the page itself. A
filter or a search on the list stops it too and asks you to clear it, since
a filtered list is not the whole one.

**Not yet known.** Whether Scalable answers these questions when the app asks
them, whether a download is sent on to another address, which day a
confirmation prints, and what the documents are called there. The failure
file says each of these in a word or a count. The 30 days are this app's own
choice.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open it. On a Mac it opens in a window of its own.
2. On Accounts, click **Add a provider** and tick **Scalable Capital**. Then click
   its row to open it.
3. Click **Open sign-in window**. Your own Edge or Chrome opens on
   Scalable Capital's sign-in page, with a separate profile. Sign in
   yourself, answer any code it sends, and leave the window open. The run
   opens the mailbox (Postfach) itself.
4. Press **Try the newest few first**. It saves the five newest documents
   you have already read and names the unread ones it left waiting.
5. If it stops, it writes a `failure-*.json` in the `Diagnostics` folder
   and prints where. Under **More**, then **Get help**, **Make the report**
   (Diagnose) writes the mailbox's counts too. Read each file through,
   then attach them to [issue #170](https://github.com/rheeloaded/paperpull/issues/170).
   They hold counts and the page's own shape, with
   no text from your account in them.
6. For trade confirmations, set `"read_trade_confirmations": true` in
   config.json, open a portfolio's Transaktionen page with no filter set, and
   press **Try the newest few first** again. Check that each PDF is the one
   Scalable shows for that transaction.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. You
sign in yourself, answer your own code, and leave the window open. The app
never sees your password. Login says you are signed in only when the
mailbox answered, and otherwise names a sign-in page, a check, or a tab
that is not on the mailbox.

## Safety

Scalable Capital buys and sells, runs savings plans and moves money in and
out, and its subscription costs money. This app presses nothing on its
pages at all. Login opens the sign-in page in a tab of its own only when
no tab of yours is on the site. The only other navigation is a run taking
your own signed-in tab to the mailbox by the address of the site's own
mailbox link, or reloading it while it is on the mailbox or, with
`read_trade_confirmations` on, on a Transaktionen page. Login and
Diagnose only look and never move your tab. Every address it acts on
is on `scalable.capital`, and a document's file is asked for only on the
mailbox's own host.

## Commands

```
paperpull scalable setup
paperpull scalable login        sign in yourself, leave the window open
paperpull scalable discover     list the mailbox's read documents
paperpull scalable pilot        download the 5 newest, then stop (--max-docs 1 for one)
paperpull scalable all          download everything in scope
paperpull scalable resume       continue an interrupted run
paperpull scalable verify       re-validate every saved PDF
paperpull scalable diagnose     survey the open page and count the mailbox, download nothing
paperpull scalable record       record one trip to a document, press Enter to stop
```

## Tests

```
python -m pytest tests -q
```
