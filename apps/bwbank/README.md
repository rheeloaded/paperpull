# BW-Bank (LBBW) Postfach batch downloads

This local implementation reads the signed-in **Posteingang** and uses
BW-Bank's native page-wide download. It saves one ZIP per page. The PDFs
retain the names BW-Bank gives them, and no association between a ZIP
member and a Postfach row is inferred. The download uses BW-Bank's own
selection workflow and may change which messages the bank shows as read.

Use the same Python environment as PaperPull, with Playwright available:

```sh
python apps/bwbank/bwbank_docs.py --open-browser
python apps/bwbank/bwbank_docs.py --discover
python apps/bwbank/bwbank_docs.py --pilot
python apps/bwbank/bwbank_docs.py --all
```

Sign in manually after opening the browser. Discover counts the visible
rows on each page without downloading anything. Pilot downloads the
currently displayed inbox page. All asks for confirmation, then downloads
all pages of the inbox. Each run uses new ZIP filenames. Copy
`config.example.json` and pass `--config` to choose a different output folder.

This implementation covers the inbox for the open login and its current
filter. It does not merge inbox folders, switch to another login, or
classify the individual PDFs inside the ZIP.
