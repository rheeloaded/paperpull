# Santander 1Plus Visa Card

PaperPull lists and downloads the PDFs already in the German Openbank
Postbox, where Santander shows the 1Plus Visa Card's statements after you
sign in at `meine.openbank.de`. Card statements first, and any other
document the Postbox lists beside them. Read-only, delete-safe, and part of
[PaperPull](../../README.md). Contributed by
[@MelleD](https://github.com/MelleD) in
[#279](https://github.com/rheeloaded/paperpull/pull/279) and requested in
[#177](https://github.com/rheeloaded/paperpull/issues/177).

**Status. Run on the contributor's own account.** Discover listed the
Postbox, a pilot saved PDFs that passed verification, and a second run
skipped them. The automated tests run against an invented Postbox page.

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
say, is left for you to download by hand, and the run goes on to the next.
How far back the list goes is up to the portal.

## Running it

1. Run `paperpull santander login` and sign in yourself. The sign-in window
   uses port 9335.
2. Open **Postbox**, select **Alle Dokumente**, clear any document filters,
   and leave that tab open.
3. Run `paperpull santander pilot --max-docs 1` to check one PDF, or
   `paperpull santander all` for the whole list.

`paperpull santander record` records a manual trip to a PDF. Press Enter to
save `Diagnostics/recording.json`. See [Testing a provider](../../docs/testing-a-provider.md).
