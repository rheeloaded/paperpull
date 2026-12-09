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
The ZIPs are separate from the individual document index. The bank may
mark documents read when it prepares a download.

The live check read 22 inbox pages and saved two batches. The offline test
checks consecutive downloads and closing the batch results. The standard
individual PDF workflow still needs a live check. Separate mail folders
and account switching have not been verified.
