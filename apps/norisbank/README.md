# norisbank Postfach

This local CLI reads the documents shown in **Nachrichten** for the selected
Postfach and downloads PDFs for already-read, uniquely identified rows. It
opens only that row's actions menu and its **Herunterladen** option. Opening
an unread document can change its status, so unread rows are skipped.

## Use it

In the panel, add **norisbank**, use **Sign in**, and open **Nachrichten**
in the signed-in window. **Discover** reads the visible list. Try the
newest few first to verify a PDF, or choose **Get new documents** to
download the eligible rows.

The implementation covers the active Postfach and visible rows. Switching
Postfächer and traversing additional archive pages have not been verified.
