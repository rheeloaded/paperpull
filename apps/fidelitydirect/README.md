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
