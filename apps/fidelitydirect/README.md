# Fidelity Direct (Fidelity International, Germany)

PaperPull downloads PDFs from the German Fidelity Direct mailbox after
manual sign-in in a separate browser profile. It uses the mailbox
API's **Unbegrenzt** query, so the portal's default six-month filter
does not limit the archive. A date scope set in PaperPull filters the
result locally. Documents with the same title and date are kept separate
using the provider's document IDs.

**Untested, and it may mark messages read.** To save a document, PaperPull
asks the mailbox for it the way the portal does when you open a message,
and Fidelity Direct may then show that message as read. An unread message
you have not looked at yet can lose its unread mark. Whether it does is not
verified. A later version is meant to leave unread messages alone, once it
is known how the mailbox marks them. Diagnose says whether the mailbox rows
carry a field that looks like a read mark, and how many do.

If the mailbox answer says it holds more than it sent, or carries anything
that could mean a next page, PaperPull stops rather than call a part of the
mailbox the whole. Diagnose then writes the answer's field names as shapes,
never their values, so they can be attached to an issue.

## Help test it, no programming needed

Two things are not known yet, whether asking for a document marks its
message read at Fidelity Direct, and whether the mailbox answer can come
in pages. Both can be answered without sending anything private.

1. Install PaperPull from the [latest release](https://github.com/rheeloaded/paperpull/releases/latest)
   and open the control panel. Add **Fidelity Direct** on the Accounts page.
2. On its page, click **More**, then **Get help**, and click **Open sign-in
   window** there. Sign in to direct.fidelity.de yourself, answer any code
   it sends, open the Postfach and leave the window open.
3. Back in Get help, click **Make the report**. It lists the mailbox and
   downloads nothing. `Diagnostics\diagnose-documents.json` holds
   `answer_keys` and `row_fields`, the names of the fields the mailbox
   answer and its rows carry, written as shapes where they are not on
   PaperPull's fixed list, and `read_field`, whether the rows carry a field
   that looks like a read mark and how many do. It holds no value from
   your account.
4. If you have an unread message you do not mind losing the unread mark
   on, note it, run **Try the newest few first** with that message among the
   newest, and look at whether the portal now shows it read.
5. Open the report in Notepad and look through it. If anything in it looks
   personal, delete that line. Attach it to
   [issue #208](https://github.com/rheeloaded/paperpull/issues/208), with a
   sentence on what step 4 showed.

**If a run stops early, send the file it wrote.** Every failed run leaves a
`failure-*.json` in the `Diagnostics` folder and prints where it put it. It
says which step broke and what the page looked like at the time, as counts and
states, with no text from your account in it. Attach it to the issue the same
way. It is what keeps the rounds after the first one short, and it is
described in full on the
[Testing a provider](../../docs/testing-a-provider.md#if-a-run-fails-send-the-file-it-wrote)
page.

## Run it

In the PaperPull panel, add **Fidelity Direct**, open its sign-in window,
sign in, and leave the browser open. Choose **Try the newest few first** to run a small sample
or **Get new documents** to archive all matching PDFs.

From the repository root:

```sh
./paperpull --root apps fidelitydirect setup
./paperpull --root apps fidelitydirect login
./paperpull --root apps fidelitydirect pilot --max-docs 1
./paperpull --root apps fidelitydirect all
```

The `diagnose` command writes a support report. See
[Testing a provider](../../docs/testing-a-provider.md) for recording and
diagnostic details.

[Provider request #208](https://github.com/rheeloaded/paperpull/issues/208)
