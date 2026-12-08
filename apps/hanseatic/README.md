# Hanseatic Bank documents

PaperPull lists and downloads PDFs available in the signed-in Hanseatic
Postbox. It expands the Postbox history when the bank offers **Mehr
anzeigen**. Support for separate product views still needs a live check.
See [issue #176](https://github.com/rheeloaded/paperpull/issues/176).

**Untested, and it may mark messages read.** To save a document, PaperPull
opens its Postbox message the way you would, and Hanseatic may then show
that message as read. An unread message you have not looked at yet can
lose its unread mark. A later version is meant to leave unread messages
alone, once it is known how the Postbox marks them.

## Run a pilot

1. Set up this checkout using the
   [source setup instructions](../../CONTRIBUTING.md#run-paperpull-from-the-source).
2. In the panel, add **Hanseatic Bank** and open its sign-in window.
   Sign in and open the **Postbox**. Leave that tab open.
3. Run **Discover** and compare the list with the Postbox. Use **Try the newest few first**
   to download a few PDFs and open them to verify the contents.
4. Hanseatic usually asks you to confirm it is you again after the first
   document. Approve it yourself in the Hanseatic Bank Secure app, or type
   the code the bank sends into the browser window. PaperPull presses
   nothing for it and waits up to three minutes for the Postbox to come
   back. If it is not approved in time the run stops, keeps everything it
   saved, and **Resume** carries on from the next document.

From the checkout, the equivalent commands are:

```sh
./paperpull --root apps hanseatic login
./paperpull --root apps hanseatic discover
./paperpull --root apps hanseatic pilot
./paperpull --root apps hanseatic all
```

PaperPull does not handle credentials, issue
payments or change account settings. It validates PDFs before marking them
complete, and a PDF that prints none of the dates its Postbox entry shows
goes to Manual Review instead. That catches a PDF printing none of those
dates. It does not prove the PDF is the right document, since a neighboring
month's statement can print one of them. After a successful download, later
runs skip that document.

For a support report choose **Make a support report**. To capture a missed path use
**Record steps**, described in [Testing a provider](../../docs/testing-a-provider.md).
