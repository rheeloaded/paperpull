# Hanseatic Bank documents

PaperPull lists and downloads PDFs available in the signed-in Hanseatic
Postbox. It expands the Postbox history when the bank offers **Mehr
anzeigen**. Support for separate product views still needs a live check.
See [issue #176](https://github.com/rheeloaded/paperpull/issues/176).

**It marks messages read.** To save a document, PaperPull opens its
Postbox message the way you would, and Hanseatic then shows that message as
read, as a tester saw. An unread message you have not looked at yet loses
its unread mark. A later version is meant to leave unread messages alone,
once it is known how the Postbox marks them.

## Run a pilot

1. Set up this checkout using the
   [source setup instructions](../../CONTRIBUTING.md#run-paperpull-from-the-source).
2. In the panel, add **Hanseatic Bank** and open its sign-in window.
   Sign in and leave that tab open. A run opens the **Postbox** itself by
   the page's own Postbox link. If a run says to open it, open it yourself
   and run again.
3. Run **Discover** and compare the list with the Postbox. Use **Try the newest few first**
   to download a few PDFs and open them to verify the contents.
4. Hanseatic usually asks you to confirm it is you again after the first
   document. Approve it yourself in the Hanseatic Bank Secure app, or type
   the code the bank sends into the browser window, and sign in again if
   the bank asks. PaperPull presses nothing for it and waits up to three
   minutes. When the bank shows another page afterward, or opening a
   document takes you to its sign-in or a code page, the run waits for
   you, opens the Postbox again itself and carries on. If it is not approved in time the
   run stops, keeps everything it saved, and **Resume** carries on from the
   next document.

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

A Servicemitteilung or other Mitteilung is saved as a message, in
Mitteilungen, named by its kind and date and never by the number in its
title. A Mitteilung about taxes, an Ertragsmitteilung say, stays a tax
document. Only Kontoauszug and Kreditkartenabrechnung or Monatsabrechnung
documents count as a monthly series, so notices never show a Possible gap
in the panel.

For a support report choose **Make a support report**. To capture a missed path use
**Record steps**, described in [Testing a provider](../../docs/testing-a-provider.md).
