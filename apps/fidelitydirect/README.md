# Fidelity Direct (Fidelity International, Germany)

PaperPull downloads PDFs from the German Fidelity Direct mailbox after
manual sign-in in a separate browser profile. It uses the mailbox
API's **Unbegrenzt** query, so the portal's default six-month filter
does not limit the archive. A date scope set in PaperPull filters the
result locally. Documents with the same title and date are kept separate
using the provider's document IDs.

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
