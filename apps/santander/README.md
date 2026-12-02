# Santander 1Plus Visa Card

PaperPull lists and downloads existing PDFs from the German Openbank Postbox.
It reads the dated rows in **Alle Dokumente**, including all products shown in
that view. It distinguishes products using their displayed names and masked
identifiers. The portal determines how far back the visible history goes.

1. Run `paperpull santander login` and sign in yourself.
2. Open **Postbox**, select **Alle Dokumente**, clear any document filters, and
   leave that tab open.
3. Run `paperpull santander pilot --max-docs 1` to check one PDF, or
   `paperpull santander all` for the whole list.

`paperpull santander record` records a manual trip to a PDF. Press Enter to
save `Diagnostics/recording.json`. See [Testing a provider](../../docs/testing-a-provider.md)
and [issue #177](https://github.com/rheeloaded/paperpull/issues/177).
