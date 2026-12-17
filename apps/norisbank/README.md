# norisbank Postfach

This local CLI reads the documents shown in **Nachrichten** for the selected
Postfach and downloads PDFs for already-read, uniquely identified rows. It
opens only that row's actions menu and its **Herunterladen** option. Opening
an unread document can change its status, so unread rows are skipped.

## Use it

In the panel, add **norisbank** and use **Sign in**. Keep the signed-in
window open. A run opens **Nachrichten** in that tab itself when it is on
norisbank but somewhere else, never a tab that shows a sign-in page or asks
for a code, and it opens no document. **Discover** reads the visible list. Try the
newest few first to verify a PDF, or choose **Get new documents** to
download the eligible rows.

The implementation covers the active Postfach and visible rows. Switching
Postfächer and traversing additional archive pages have not been verified.

## Account names in folders

If your naming pattern uses `{account}`, it shows the account as norisbank
lists it, currency included. To give an account another name, set
`account_aliases` in your config. See [docs/file-naming.md](../../docs/file-naming.md)
for how.
