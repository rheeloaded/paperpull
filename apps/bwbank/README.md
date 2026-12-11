# BW-Bank (LBBW)

Sign in yourself and open **Posteingang** in the BW-Bank electronic
Postfach. PaperPull discovers the inbox page by page. The panel supports
the standard PaperPull document workflow.

## Sammeldownload

The bank's page-wide ZIP download is also available from the source
checkout:

```sh
./paperpull --root apps bwbank batch-pilot
./paperpull --root apps bwbank batch
```

The first command downloads the current inbox page. The second asks for
confirmation and collects every page of the active inbox. PaperPull closes
each result and continues from the inbox. The ZIPs go to `Sammeldownloads`
inside the provider's folder, retaining the PDF names given by BW-Bank.
The ZIPs are separate from the individual document index, so a second
batch run saves every page again rather than only what is new. A ZIP is
kept only when it opens, holds a PDF and names no file outside its own
folder, and the run says so when a ZIP holds a different number of PDFs
than the rows it selected. The bank may mark documents read when it
prepares a download.

The live check read 22 inbox pages and saved two batches. The offline test
checks consecutive downloads and closing the batch results. The standard
individual PDF workflow still needs a live check. Separate mail folders
and account switching have not been verified.

## Help test it (no programming needed)

The panel's own workflow, Login, Discover, Try the newest few first and
Get new, has not been run on an account yet. If you bank with BW-Bank,
sign in with Open sign-in window, open Posteingang and press Try the
newest few first. Then say in
[#173](https://github.com/rheeloaded/paperpull/issues/173) how many
documents Discover read and whether the saved PDFs are the ones they are
named for. If a run stops, attach the `failure-*.json` from the
Diagnostics folder after reading it through. It holds counts and states,
with no text from your account in it.
