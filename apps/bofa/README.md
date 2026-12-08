# Bank of America statement downloader

Downloads your own **Bank of America statements** as PDFs, checking,
savings and credit card accounts alike, for your records. Read-only,
delete-safe, and part of [PaperPull](../../README.md).

**Working on a tester's checking and credit card accounts.** Built on
2026-10-25 from two recordings a tester made on
[issue #121](https://github.com/rheeloaded/paperpull/issues/121), one trip
to a checking statement and one to a credit card statement. Its first run
on an account, on 2026-10-26, listed every statement and saved none, since
the page drew no Download PDF link until its Statements heading was opened,
which the app now does. Its second, on 2026-10-27, met Download PDF links
that open their PDF by a script of the page's own, with no address to
read, so the app now presses one such link to learn how the page asks for
a PDF. The same tester then taught it the credit card page and the links
drawn behind the front of a card, and that run saved all 388 statements
across five checking and credit card accounts, with none in Manual Review. Savings statements have not been run on a real account
yet, so if you hold one with Bank of America, **Try the newest few first**
tells whether they work, see below. Tax forms are not covered yet.

## How it reads the site

Statements & Documents opens at more than one address, a credit card's
page among them, and the app knows the ones testers have shown it. The
page fills its list from a
call of its own, one account and one year at a time, and draws a Download
PDF link for each statement under its Statements heading. The app reloads that page, keeps the list
call the page makes, and asks every account's statements the same way from
inside the page, year by year, at a person's pace, and reloads the page
again only when what it heard is five minutes old, in a long run. When the
first list marks every account as selected but the request names none of
them, the app reads using the distinct account values in the list. Each
reply is taken as the account's only when it marks exactly that account as
selected, as the bank answers. The app finishes only if each account that
was asked for has statements that name it exactly, or has no statement in
any reply at all, as a loan that only gets notices, while another account's
reply for one of the same years had statements of its own. A run kept to some
years reads an account's other years too when none of its own years
names it, and keeps none of their statements. A reply with statements
that do not name the account asked for stops the run, including when the
list is read again for a download. A combined checking and savings
statement, listed under both accounts with one document id, is recorded
and downloaded once, under the first of those accounts in the bank's own
order, and its name names every account it covers. It goes to the first
account's folder, so an account_documents_dirs entry for an account seen
only on combined statements gets no files. A sign-in read this
way that lists no statement for any of its accounts in any year now
stops, since nothing then shows whose lists they were. A sign-in with one
account is never read this way, so one with no statements yet finishes
with none, as before. A reload
leaves the Statements heading shut, with no link drawn under it, so before
it downloads, the app opens that heading. It learns the form of the page's
own Download PDF links and asks for each statement at its own address in
that form. When the links have no address, since the page opens each PDF
by a script of its own, the app presses one of them, once a run, and
learns the call the page makes for that PDF instead. It keeps nothing the
press brought, asks that call once more for the same statement to be sure
it answers with a PDF, and then asks each statement with its own call.

A statement is filed only when its text names its own day and account
better than any statement it could be taken for, the other accounts'
statements of that day and its own account's either side of it. Anything
else goes to `Manual Review`, a file the bank names for another day than
its statement among them, and is never filed. Anything on the page that does not fit what the recordings
showed stops the run, with a failure file that says what, rather than a
guess.

A statement whose PDF the bank answers with a 401, a 403 or a redirect off
its site has its account's list read again. A list refused too means you
are signed out, and the run stops. A list that does not answer, holds a
statement this app cannot read, or comes back empty says neither, so the
run stops without calling you signed out, nothing is recorded against that
statement, and the run it names, which reads the list first, asks for it
again. A list that still reads leaves that statement failed with nothing
saved, the run goes on to the others, and the next run tries it again. The
statement is never asked for twice.

## Help test it, no programming needed

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest),
   or update your checkout, and open the control panel.
2. Click **Add a provider** on the Accounts page. The first time you open
   PaperPull it shows its terms and asks which folder your documents go in,
   then shows the same list by itself. Click **Bank of America**, then
   **Continue**, then **Set up**. Back on Accounts, click **Bank of
   America** to open its page.
3. Click **More**, then **Get help**, and click **Open sign-in window**
   there. Unlike the one on the provider's page, it starts no download once
   you are signed in. Your own Edge or Chrome opens on bankofamerica.com,
   with a separate profile. Sign in yourself and answer any code it sends.
4. In that window, open **Statements & Documents**, the way you normally
   would, and leave the window there.
5. Back in PaperPull, click **Close** to leave Get help, then click **Try
   the newest few first**. It lists every account's statements and
   downloads the newest five into the `Statements` folder. To try a single
   statement first, run it from a terminal with `--max-docs 1`, for example
   `python paperpull.py bofa pilot --max-docs 1` in a checkout.
6. Look at what landed. A statement in `Statements` was checked against
   its day and account. One in `Manual Review` was not filed, and the run
   says why.
7. Say in a [new issue](https://github.com/rheeloaded/paperpull/issues/new/choose)
   whether the statements are the right ones, and paste any line that
   starts with `Waited for`.

**If a run stops early, send the file it wrote.** Every failed run leaves a
`failure-*.json` in the `Diagnostics` folder and prints where it put it. It
says which step broke and what the page looked like at the time, as counts
and states, with no text from your account in it. Attach it to the issue
the same way. A support report writes one too while the window is on
Statements & Documents, saying what the list answered as counts and names
only. It is **Make the report**, under **More** and then **Get help** on
Bank of America's page.

## Sign-in

Sign-in uses your own installed Edge or Chrome, in a separate profile. You
sign in yourself, answer your own code, and leave the window open. The app
never sees your password. The sign-in says you are signed in only when the
statements list answered, so it asks you to open Statements & Documents
first. With other Bank of America tabs open, it works in the one on
Statements & Documents, and with more than one there it stops and asks you
to close the others.

## Safety

Bank of America moves money, through transfers, Zelle and bill pay. This
app presses two controls of Statements & Documents, each only with nothing
drawn over it and only when a statement is to be downloaded. One is the
Statements heading, when the page shows it shut, and only a button whose
whole name is Statements. The other is one statement's Download PDF link,
once a run, when no link shows an address. It has to be a link, not a
button, whose words beside the bank's own names for your statements and
accounts start with Download PDF for and hold nothing the app's blocklists
refuse, read again right before the press. The link is focused first, so
any overlay the page shows when it receives focus is brought up. A
download that press starts is cancelled and a tab it opens is closed.
Login and Discover press nothing, and Diagnose never presses a link. It reloads Statements &
Documents to hear its list, at the start and every five minutes of a long
run, and asks for lists and PDFs from inside the signed-in page the way the
page itself does, every address on `bankofamerica.com`. Login opens the home page in a tab of its own only
when no tab of yours is on the site. An expired session stops the run
rather than reporting an empty success.

## Commands

```
paperpull bofa setup
paperpull bofa login        sign in, open Statements & Documents, leave it open
paperpull bofa discover     list every account's statements, download nothing
paperpull bofa pilot        the newest five (add --max-docs 1 for one)
paperpull bofa all          everything, delete-safe on a rerun
paperpull bofa resume       carry on after a run that stopped
paperpull bofa verify       re-check every saved PDF
paperpull bofa diagnose     survey the page and its statements list
paperpull bofa record       record one trip to a statement, press Enter to stop
```

## Tests

```
python -m pytest tests -q
```
