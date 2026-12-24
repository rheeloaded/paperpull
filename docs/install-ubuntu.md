# Install PaperPull on Ubuntu

The package is for **Ubuntu 24.04 LTS** on a 64-bit Intel or AMD computer
(`amd64`). Ubuntu Settings under **About** shows the Ubuntu version. If
you are unsure of the architecture, `dpkg --print-architecture` in Terminal
should say `amd64`.

1. Open the [latest PaperPull release](https://github.com/rheeloaded/paperpull/releases/latest)
   and download `paperpull_<version>_amd64.deb` from **Assets**. The numbers
   in the file name match the release version. For example, version 0.82.0
   would use `paperpull_0.82.0_amd64.deb`. The checksum is in
   `SHA256SUMS-ubuntu.txt`.
2. **To verify on the clean VM.** In Files, open **Downloads**, then open
   the downloaded package with Ubuntu's graphical package installer.
   Choose **Install** and approve Ubuntu's administrator prompt.
3. **To verify on the clean VM.** If App Center does not open the file,
   use **Open With** and choose a local package installer such as GNOME
   Software or GDebi if one is available on your computer.
4. Open **Show Apps**, search for **PaperPull**, and choose it. The panel
   opens in your usual browser. If you just want to look around, open the
   sample archive.

## Set up sign-in

On the accounts list, press **Sign in** beside a provider. Sign in yourself,
including any second step. PaperPull opens a separate Google Chrome stable
window for that account.

If Chrome is missing, press **Open Google's Chrome download page**. Choose
Google's 64-bit Debian/Ubuntu package and approve its installation in
Ubuntu. Return to PaperPull, press **Check again**, then **Sign in** beside
the provider. Firefox can show the panel. Provider sign-in requires Google's
installed Chrome stable. PaperPull leaves browser installation to you.
Close the PaperPull sign-in window when you finish.

## Find and keep your files

Finished documents normally go in **Documents → PaperPull Ubuntu**.
**Settings → Documents folder** lets you choose another folder. In the
panel, **Open folder** takes you to the files from a run.

Settings are in `~/.config/paperpull-deb` and provider history, sign-ins
and other working files are in `~/.local/share/paperpull-deb`. The launcher
keeps a small log in `~/.local/state/paperpull-deb`. These folders follow
your XDG settings if you have changed them. Use **Ctrl+H** in Files to
show hidden folders.

To bring over history from a source installation, use **Export history**
in its Settings. Then choose **Import history** in the Ubuntu panel,
review the plan and confirm. Keep the archive private. Copy any PDFs you
want separately and sign in again in the Ubuntu edition.

## Upgrade or remove PaperPull

Press **Quit PaperPull** once current work finishes. To upgrade, download
the new `paperpull_<version>_amd64.deb`, open it in the same installer
(**to verify on the clean VM**) and open PaperPull again. The update check
in Settings is optional and links to the release. Your settings and files
carry forward.

Quit PaperPull first, from its panel. To uninstall, remove it in Ubuntu's
installed applications list (**to verify on the clean VM**). Reinstalling
can reuse your files and sign-ins. To erase them yourself, use Files to remove the
`paperpull-deb` configuration, data and state folders above and any
`paperpull-deb` cache folder in `~/.cache`. Remove your chosen documents
folder only if you also want to erase those documents.

## If something goes wrong

- If the panel does not open, follow the desktop message. Opening
  PaperPull again from **Show Apps** can bring back a tab you closed.
- If Ubuntu asks about a keyring when the sign-in window opens, Ubuntu is
  protecting your saved sign-ins. Enter your Ubuntu login password to unlock it.
- If Chrome cannot start its sandbox, update or reinstall Chrome from
  Google. If its debugging port is disabled, close the PaperPull Chrome
  window and try again. On a managed computer, ask your administrator
  whether Chrome policy allows remote debugging.
- If PaperPull cannot verify a sign-in window, close other PaperPull
  sign-in windows that use the same port and open the one for this account.
- Some Target receipts require a print fallback. Open those receipts in
  Target and save them manually.
