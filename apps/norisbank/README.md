# norisbank Postfach

This local CLI reads the documents shown in **Nachrichten** for the selected
Postfach and downloads PDFs for already-read, uniquely identified rows. It
opens only that row's actions menu and its **Herunterladen** option. Opening
an unread document can change its status, so unread rows are skipped.

From the checkout, using PaperPull's Python environment:

```sh
python apps/norisbank/norisbank_docs.py --open-browser
python apps/norisbank/norisbank_docs.py --discover
python apps/norisbank/norisbank_docs.py --pilot
python apps/norisbank/norisbank_docs.py --all
```

Sign in yourself and open **Nachrichten** before running Discover or Pilot.
Discover counts the visible documents without opening their menus. Pilot
saves one eligible PDF by default. All asks for confirmation before
downloading all eligible rows currently displayed. The tool validates
files before saving and skips verified local copies on repeat runs. Copy
`config.example.json` and use `--config` to choose another output folder.

This first version covers the active Postfach and visible rows. Switching
Postfächer, traversing additional archive pages and panel integration
are outside its scope.
