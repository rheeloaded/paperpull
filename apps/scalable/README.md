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
mailbox link, or reloading it while it is on the mailbox. Login and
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
