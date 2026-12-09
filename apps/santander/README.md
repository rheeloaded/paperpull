# Santander 1Plus Visa Card

PaperPull lists and downloads the PDFs already in the German Openbank
Postbox, where Santander shows the 1Plus Visa Card's statements after you
sign in at `meine.openbank.de`. Card statements first, and any other
document the Postbox lists beside them. Read-only, delete-safe, and part of
[PaperPull](../../README.md). Contributed by
[@MelleD](https://github.com/MelleD) in
[#279](https://github.com/rheeloaded/paperpull/pull/279) and requested in
[#177](https://github.com/rheeloaded/paperpull/issues/177).

**Untested beyond one account, and it may mark documents read.** On the
contributor's own account Discover listed the Postbox, a pilot saved PDFs
that passed verification, and a second run skipped them. The automated
tests run against an invented Postbox page.

To save a document, PaperPull presses its row's download button, as you
would, and Openbank may then show that document as read. An unread
document you have not looked at yet can lose its unread mark. Whether it
does has not been checked. Diagnose counts how many rows look unread, as
numbers only, so a later version can leave unread documents alone once it
is known how the Postbox marks them.

## How it reads the site

It reads the dated rows in **Alle Dokumente**, including every product the
view shows. A row is known by its date, its title and the product name and
masked number beside it, so two cards with a statement on the same day are
kept apart. A document is taken only from its own row's download button,
once that row still matches the list, and only as a PDF the portal itself
hands over from `meine.openbank.de`. Nothing else on the page is pressed.

The run stops, rather than guess, when

- another tab than Alle Dokumente is selected or a filter is set,
- the Postbox shows a further page or a show-more button, which this app
  does not press, so it cannot know the list is whole,
- a row has no download button, a date in another form, or the same date,
  title and card as another row.

A document whose title reads like an account action, a change of terms
say, is left for you to download by hand. Each run says so, none counts
it as a failure, and the rest are taken. `--redownload` asks for it again.
The file names do not say which card a statement is for, and a second
statement of the same day gets a number. A naming pattern with the
account field puts the card in the name. How far back the list goes is up
to the portal, and rows that appear only when you scroll are not seen.

## Running it

1. Run `paperpull santander login` and sign in yourself. The sign-in window
   uses port 9335.
2. Run `paperpull santander pilot --max-docs 1` to check one PDF, or
   `paperpull santander all` for the whole list. PaperPull opens **Postbox**
   in the signed-in window by its address on `meine.openbank.de`, presses
   nothing on the way, and waits until the dated rows have loaded. If it
   asks, select **Alle Dokumente** and clear any document filters before
   retrying. Diagnose reads only the page you left open, so open Postbox
   yourself before a Diagnose. The run sends the signed-in Openbank tab
   to Postbox, so use that window for PaperPull only and leave nothing
   unfinished in it.

The statement PDF is saved exactly as Openbank makes it, and it prints the
card's full number, while the Postbox row shows only its last four. No file
name, log line, record or report of PaperPull carries the full number, and
PaperPull does not read the PDF's text. Keep the folder as private as the
bank's own papers.

`paperpull santander record` records a manual trip to a PDF. Press Enter to
save `Diagnostics/recording.json`. See [Testing a provider](../../docs/testing-a-provider.md).
