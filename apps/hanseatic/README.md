# Hanseatic Bank documents

PaperPull lists and downloads PDFs available in the signed-in Hanseatic
Postbox. It expands the Postbox history when the bank offers **Mehr
anzeigen**. Support for separate product views still needs a live check.
See [issue #176](https://github.com/rheeloaded/paperpull/issues/176).

## Run a pilot

1. Set up this checkout using the
   [source setup instructions](../../CONTRIBUTING.md#run-paperpull-from-the-source).
2. In the panel, add **Hanseatic Bank** and open its sign-in window.
   Sign in and open the **Postbox**. Leave that tab open.
3. Run **Discover** and compare the list with the Postbox. Use **Try the newest few first**
   to download a few PDFs and open them to verify the contents.
4. If Hanseatic asks for verification again, complete it yourself in the
   bank prompt. PaperPull waits for the Postbox to return.

From the checkout, the equivalent commands are:

```sh
./paperpull --root apps hanseatic login
./paperpull --root apps hanseatic discover
./paperpull --root apps hanseatic pilot
./paperpull --root apps hanseatic all
```

PaperPull opens Postbox entries as you would in the browser. The bank may
mark opened entries as read. PaperPull does not handle credentials, issue
payments or change account settings. It validates PDFs before marking them
complete. After a successful download, later runs skip that document.

For a support report choose **Make a support report**. To capture a missed path use
**Record steps**, described in [Testing a provider](../../docs/testing-a-provider.md).
