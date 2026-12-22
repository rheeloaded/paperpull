# PaperPull for Ubuntu 24.04 LTS

Design for review. The starting point is `origin/main` at
`e5423dc547f0b0a7ac4b860671474c801f8cf633` on `ubuntu-deb-1222`.
`VERSION` is `0.81.0`. All line numbers refer to that commit. The version
examples below describe ordering and file names. Leave existing releases
alone. Local refs and commit subjects showed Linux source, browser and
test work, with no separate desktop package found. The live open issues and
pull requests for `rheeloaded/paperpull` could not be checked under the
no-network rule.

**Ship one amd64 package with its own Python and the existing control
panel.** A person downloads it from the same release as the Windows and Mac
files, opens it with Ubuntu's graphical installer where supported, approves
installation and chooses PaperPull in the application menu. The panel
opens in their usual browser. It can show the sample even on a machine
with only Firefox. For sign-in, guide them to an installed, sandboxed
browser, with Google Chrome's Ubuntu package as the first choice on a
fresh machine. They choose a provider, sign in themselves including any
second step, and get documents. No terminal, development environment or
administrator rights to run PaperPull.

## What to reuse

* There is no freezer or spec file. Both builders unpack a relocatable
  CPython from python-build-standalone, currently 3.12.16 from 20261026.
  Windows makes a portable zip, an Inno Setup installer under
  `%LOCALAPPDATA%\PaperPull` by default, and an MSIX for the Store.
  Its C# launcher starts Uvicorn, sleeps two seconds, opens a browser and
  waits. See `packaging/build_windows.py` lines 12-38, 76-124 and 391-518
  and `packaging/msix.py` lines 130-180 and 287-322. Both desktop packages
  ship the Playwright wheel and its Node driver. They leave browser
  acquisition to an installed browser or the separate Playwright cache.
* The Mac builder imports the Windows staging helpers and makes a signed
  app and disk image per architecture. The Cocoa and WebKit launcher
  runs `gui/mac_host.py` with the bundled Python. The host reserves a
  socket, passes its descriptor to Uvicorn, waits for an answer and tells
  the window where to connect. It can show an existing panel owned by
  this user and leaves that one running. See `packaging/build_macos.py`
  lines 85-114, 148-213, 263-300 and 437-574, `packaging/macos/launcher.m`
  lines 48-106 and 144-170 and `gui/mac_host.py` lines 84-214 and 293-331.
* A checkout uses `setup-all.command` lines 29-87 to build `gui/.venv`.
  `gui/run_gui.command` lines 8-20 can make a panel-only environment,
  sleeps and tries `open` on port 8765. The `paperpull` shim needs
  `python3` on PATH. `paperpull.py` lines 87-105, 181-194 and 251-276
  choose the root, prefer an app's own environment, then try the shared
  one and the running Python. Each script runs in its provider folder.
  Leave these and the Windows batch files intact. The generated
  `review_names.command` fallback looks in Mac Applications
  (`tools/make_unix_launchers.py` lines 122-147). Omit the per-provider
  batch and command files here. The panel offers Review names itself
  (`gui/app.py` lines 5266-5276).
* Preserve the packaged layout. The panel recognizes `templates/apps`
  with no sibling `apps`, copies templates when a person chooses a
  provider, and runs the copy with its own environment if present or
  `sys.executable` otherwise. New installs need no environment of their
  own. The server has different rules for running code from its image
  and storing data on a share. Keep server mode off. See `gui/app.py`
  lines 892-905, 1024-1089, 2960-2991, 3272-3391 and 5250-5299,
  and `SERVER.md` lines 621-643.

### Where the instructions differ

Linux from source is the supported README route today (`README.md`
lines 35-48 and 916-926). The quick start gives the Linux setup command
but only the Windows panel command at lines 431-449. The Unix panel
launcher relies on a fixed delay and `open`. When the package ships,
keep source setup and add the graphical route to the quick start,
requirements, FAQ and tester guide.

* `README.md` lines 787-790 and 1112-1125 still describe Azure signing
  and only a browser download. Windows now uses Certum on the signing
  PC between runs, and installed Windows and Mac copies can also fetch
  updates on request. Compare `docs/code-signing.md` lines 10-29 and
  44-81, `CHANGELOG.md` lines 438-446 and `PRIVACY.md` lines 34-67.
  `docs/testing-a-provider.md` lines 75-86 and 410-415 disagree on signing.
* The Windows welcome text promises a browser download offer and unchanged
  existing installs (`packaging/build_windows.py` lines 414-421).
  The panel closes stdin, and listing apps can refresh their files.
  `README.md` lines 937-944 describe the terminal offer correctly.
  The manual step in the quick start still works. Some sign-ins now
  start **Get new documents** on their own.
* `CONTRIBUTING.md` lines 415-419 suggest port 9248. The examples
  already reach 9346. Use the allocation rules below. The release
  checklist at lines 580-599 also needs the Ubuntu checks and the
  exception for suffixed prereleases when this ships.

## Package choice

| Approach | Compatibility and dependencies | Size, upgrades and upkeep |
| --- | --- | --- |
| Freeze the panel and providers | Would need a new entry point for child scripts, dynamic imports, data files and the Playwright Node driver. A frozen executable cannot stand in for Python. | Could trim some libraries. Separate executables risk duplicating them. Rebuild and test freezer hooks at each upgrade. |
| Private relocatable Python in `/usr/lib/paperpull` | Same subprocess model and hashed wheels as both desktops. One interpreter for every provider. Check the Linux binaries on Noble. | Carries CPython and Node once. Replace the whole runtime with the package. The project must ship security updates for both. |
| dh-virtualenv with Ubuntu Python | Builds an environment at its final path. Depends on the distro interpreter and ABI. Would need a separate build recipe and checks for absolute paths. | Saves the interpreter, still carries wheels and Node. Ubuntu patches Python. Rebuild for interpreter transitions. |
| Distro packages and a source copy | A checkout expects setup, writable folders and compatible versions of every dependency. Noble cannot be assumed to provide the pinned set and driver. | Small download, but splits upgrades across packages and leaves a setup problem on a clean desktop. |

Choose the second. Install wheels into the private interpreter as on Mac.
Copying a build machine's virtual environment would carry its paths.
Measure compressed and installed sizes in the build. Exclude browser
binaries, development files, caches and tests.

1. Build in `packaging/build_ubuntu.py` from a clean tagged tree and the
   Linux `x86_64-unknown-linux-gnu` baseline stripped install archive.
   Confirm the asset exists and pin its published SHA-256 before use.
   Check cached bytes too. Reuse
   `fetch`, safe tar extraction and the interpreter version check
   (`packaging/build_windows.py` lines 164-184 and 534-546,
   `packaging/build_macos.py` lines 176-192).
2. Add one target to `packaging/lock.py` lines 45-81 and 117-149 for
   `packaging/requirements-linux-x86_64.txt`. Keep the same Python,
   resolver, cutoff, binary wheels and hashes for transitive dependencies.
   Use `packaging/requirements.in` lines 8-20, including Playwright
   1.64.1 and `pypdf[crypto]`. The checkout uses ranges in
   `gui/requirements.txt`, `apps/*/requirements.txt` and `gui/pyproject.toml`
   lines 13-28. Server has its own `server/requirements.in` and locked
   `server/requirements.txt`. Keep the dependency census in
   `gui/tests/test_uv_matches_requirements.py` and reuse `install_locked`
   in `packaging/build_windows.py` lines 322-360. Build the core with the
   locked backend, check dependencies and remove build packages. Check for
   leftover build paths in links, executable scripts and metadata.
3. Start with tracked files and the Windows exclusions at lines 137-145
   and 187-212. Keep only runtime files. Build the archive with
   `dpkg-deb --root-owner-group` and normalize staged timestamps to the
   source commit time. Audit the final payload again,
   including named configs, profiles, cookies, history, documents, logs,
   diagnostics and backups (`gui/app.py` lines 2913-2957). Refuse private
   files without printing their names. Exercise the installed interpreter,
   driver, imports, provider help and discovery as in
   `packaging/build_macos.py` lines 388-406.

## What Ubuntu installs

Use package `paperpull`, architecture `amd64`, section `utils`, priority
`optional`, homepage `https://github.com/rheeloaded/paperpull` and a
maintainer-approved name and email. Describe it as a local, read-only
downloader for statements and receipts. State the browser requirement.
Calculate Installed-Size from the stage. Use root ownership, directories
and programs mode 0755 and ordinary files 0644. No setuid bits, writable
application tree, system service, repository setup or maintainer scripts.
Use the desktop's normal icon and menu triggers. Installation, upgrade,
removal and purge run no PaperPull downloads or per-user setup. Ubuntu
may need its own repositories to resolve dependencies.

| Path | Purpose |
| --- | --- |
| `/usr/bin/paperpull` | Start the desktop host with the private Python by absolute path. |
| `/usr/lib/paperpull/` | `python/bin/python3` and its libraries, `gui/` including the desktop host, static files and provider cards, the installed core, `templates/apps/`, `VERSION`, terms and `paperpull.ico`. Keep a root-owned package marker here for package-only behavior. |
| `/usr/lib/paperpull/tools/` | Status, both spreadsheet exports, sample, add account and history migration. See the list in `server/Dockerfile` lines 124-139 and lookup in `gui/app.py` lines 1132-1137. |
| `/usr/share/applications/io.github.rheeloaded.paperpull.desktop` | `Type=Application`, `Name=PaperPull`, `Exec=/usr/bin/paperpull`, `Icon=io.github.rheeloaded.paperpull`, `Terminal=false`, `Categories=Office;Finance;`. No URL or file arguments. |
| `/usr/share/icons/hicolor/256x256/apps/io.github.rheeloaded.paperpull.png` | Convert the largest entry of `packaging/paperpull.ico` with `packaging/icons.py` lines 14-50. Keep the original for the favicon. |
| `/usr/share/doc/paperpull/` | `copyright`, compressed changelog, licenses, notices and a link to the matching source. |

Start Depends with `ca-certificates`, `xdg-utils`, `xdg-user-dirs`, `zenity`,
`procps`, `libc6`, `libgcc-s1` and `libstdc++6`. The Playwright driver includes a
native Node executable. Resolve the final list and version floors with
`dpkg-shlibdeps` over **all** staged ELF binaries and extensions, pointing
it at private libraries. Fail on unresolved dependencies and test runtime
loads, fonts and the system CA bundle in a clean install. A browser installed
separately brings its own libraries. Avoid a hard dependency on a third-party
repository or the transitional `chromium-browser` package.

Include the full AGPL-3.0-only text, `LICENSE-MIT`, `NOTICE.md`,
`TRADEMARK.md`, `PRIVACY.md` and `TERMS.md`. Preserve the earlier MIT
attribution and the name and logo terms (`NOTICE.md` lines 15-43,
`TRADEMARK.md` lines 17-23). Inventory the actual archive, wheels and
their native libraries. Retain their licenses, including CPython's,
Playwright's `driver/LICENSE` and `driver/package/{LICENSE,NOTICE,ThirdPartyNotices.txt}`.
The Apache seccomp profile belongs to Server. Provide corresponding source
and build instructions alongside the binary, including any required
third-party sources (`LICENSE` lines 233-278). Review omissions before release.

### Versions

Read `VERSION`, require the matching `v` tag and keep the upstream number
in the panel and public file name. For example, `v0.81.0` maps to
`paperpull_0.81.0_amd64.deb` with Debian Version `0.81.0-1`. The last
number is the packaging revision. Start at 1 for each new upstream
version. Ship fixes under a new PaperPull tag so the update check sees
them. Never reuse a published file name on the same release.

For ordering, accept numeric `N.N.N` and the historical `N.N.N-label.N`
shape with a lowercase alphabetic label. Change the prerelease separator
to `~` before adding the revision. This covers `-beta.1`, `-github.1` and
`-kroger.1` in the existing tags (`CHANGELOG.md` lines 10428-10460 for
the provider previews). Require canonical numbers and reject other
suffixes and build metadata until an ordering is agreed. These comparisons
all exit successfully.

```sh
dpkg --compare-versions 0.29.1-1 lt 0.30.0~github.1-1
dpkg --compare-versions 0.30.0~kroger.1-1 lt 0.30.0-1
dpkg --compare-versions 0.30.0~kroger.9-1 lt 0.30.0~kroger.10-1
dpkg --compare-versions 0.80.0-1 lt 0.81.0-1
dpkg --compare-versions 0.81.0-1 lt 0.81.0-2
dpkg --compare-versions 0.81.0-2 lt 0.81.1-1
dpkg --compare-versions 0.81.9-1 lt 0.81.10-1
```

## Opening and quitting the panel

`gui/app.py` exports a FastAPI app. Its launchers choose where to listen
and when to open the page. The panel's run claims are in memory, so two
processes would each think the same account was free. Use one Ubuntu
host per logged-in user.

1. Start as the desktop user. Resolve resources under
   `/usr/lib/paperpull` regardless of the working directory. Use the
   private interpreter with user packages and bytecode writes disabled
   for the host and children. Clear inherited Python path and home,
   `APPS_ROOT`, server and data overrides. Keep the desktop session and
   locale. Use argument lists, UTF-8 and the existing provider working
   directory and closed input pipe (`gui/app.py` lines 5279-5299 and
   5863-5894). Never run a setup script.
2. Hold an exclusive file lock for the host's lifetime under
   `$XDG_RUNTIME_DIR/paperpull/` in a private directory owned by the user.
   A second start asks that host over a same-user Unix socket to show
   the panel again, even while starting or on a fallback port. Only the
   lock holder may clear a stale socket. If it cannot answer, say
   “PaperPull is still starting or closing. Wait a moment and try again.”
   Never start a second writer, trust a saved PID or open an arbitrary
   service that answers on 8765.
3. Bind IPv4 `127.0.0.1:8765` before starting Uvicorn. If occupied,
   bind `127.0.0.1:0` and read back the assigned port. This also leaves a
   source panel on 8765 alone. Keep the socket and pass it directly to
   one in-process Uvicorn server with proxy header handling off. Adapt the
   Mac host's socket and readiness checks without its Mac-specific `lsof`
   or stdin watcher. Poll the actual loopback URL with short timeouts
   and no proxy or redirects while the server is alive. Require HTTP 200
   and the desktop page markers on
   `GET /` within 120 seconds (`gui/mac_host.py` lines 38-52 and 110-128).
   A listening socket alone proves too little. A fallback port changes
   the browser origin and can reset browser-local preferences. Account
   data and panel settings are on disk and survive the port change.
4. Open that URL with `xdg-open`. On repeat activation, reopening a tab
   is sufficient when the browser cannot focus one. Closing the tab
   leaves the host available from the application menu. Put **Quit
   PaperPull** in the panel, reachable from the welcome and terms screens,
   with a same-origin desktop-only request. Use Zenity for startup
   failures. On opener failure show the exact local URL to paste and
   offer retry. If neither address can bind, say to sign out of Ubuntu
   and back in, then reopen PaperPull. On an unhealthy startup or missing
   files stop the failed instance and suggest reinstalling the package.
   Show fixed messages and disable Uvicorn access logs as the Mac host
   does (`gui/mac_host.py` lines 185-200).
5. Let the panel handle a lost run stream. It normally stops the child
   with a five-second grace period. Rename, Move and Review names can
   finish after the tab goes away. On Quit check
   `_what_an_exit_would_cut` and block new work on the event loop before
   exiting. If busy, tell the person to finish or stop the run and try
   again. On logout or termination drain work that must finish, including
   imports, spreadsheet builds and the move after a download. Reap owned
   children, close listeners and release the lock last. Shutdown at
   logout is bounded by the session manager. Keep the existing atomic
   writes and recovery paths for an interrupted exit. The detached
   sign-in browser can outlive the panel. Ask the user to close it after
   use and keep unrelated browser sessions out of cleanup. See
   `gui/app.py` lines 419-427, 1517-1539, 5794-5820, 5951-6024 and
   8319-8364. The Mac host waits on
   `/api/finishing` and stops its own process group
   (`gui/mac_host.py` lines 214-283). That endpoint alone does not list
   every active job.

Keep desktop access checks intact. There is no desktop password or bearer
token. Host is restricted to loopback names. API requests check
`Sec-Fetch-Site` and match supplied Origin and Referer against Host,
including the port. Direct navigation may open the page. API links marked
`none` are refused. Missing browser headers can pass on desktop, so this
does not authenticate other local processes. Keep the terms and sample
gates, frame protection, script hashes, no-store and nosniff. Never enable
Server's password gate, network listener or browser screen. See
`gui/app.py` lines 548-656, 795-841 and 8406-8463, `gui/server_mode.py`
lines 499-525 and `SECURITY.md` lines 335-363.

## Which browser signs in

The browser showing the panel and the window a provider uses have
different jobs. Firefox can do the first. The second needs a Chromium
browser with a working sandbox and Chrome DevTools Protocol (CDP).

### What happens now

* In `core/paperpull_core/browser.py` lines 276-361 and 418-473, Linux
  checks fixed names under `/usr/bin` for Edge, Google Chrome, Chromium,
  Brave, Vivaldi and Opera, in that order, deduplicated by real path.
  Distro Chromium counts as `chrome`. Automatic normally tries installed
  browsers first on Linux. An older `chrome-linux` cache can change that
  unless the provider requests a real browser. An explicit brand stays
  with that brand. The panel offers detected brands and Automatic
  (`gui/app.py` lines 7684-7697).
* New installs start with the example port, moved past other configured
  ports. Additional people get separate output and profile folders and
  ports from 9400 up (`gui/app.py` lines 3423-3446,
  `tools/add_account.py` lines 95-135 and 154-215). That search sees
  sibling installs only. A listening CDP browser can be reused and a new
  tab opened. A silent holder blocks launch. Edge can be distinguished
  from Chrome, but several brands answer alike. See `browser.py` lines
  1304-1339, 1408-1445 and 1621-1652 and `core/paperpull_core/ports.py`
  lines 1-20.
* Launch uses an absolute, separate `--user-data-dir`, sibling profiles
  for named brands and fallbacks, `--remote-debugging-port` and a checked
  address after `--`. Keep the nondefault profile even with modern Chrome
  versions that ignore debugging switches on the default profile. Wait up
  to 20 seconds for `/json/version` on 127.0.0.1 to return a WebSocket
  address. A failed launch can terminate its own unusable child.
  See `browser.py` lines 1461-1479, 1848-1873, 1923-1982, 2045-2073
  and 2344-2404. Runs attach with `connect_over_cdp`, for example
  `apps/chase/chase_docs.py` lines 281-303 and 373-390.
* A person handles every password and second step. Where there is a plan
  and an unshared port, the panel watches only tab addresses and titles
  from `/json/list` in memory every two seconds for up to ten minutes.
  Three settled looks can start the intended run once. Otherwise leave
  **Get new documents** available. Keep the read-only provider guards
  and document checks. `ready.py` tests a page invariant within a budget.
  It cannot tell whether the panel or a CDP port is ready. See
  `core/paperpull_core/signin_watch.py` lines 62-66 and 183-231,
  `gui/app.py` lines 5556-5645, `gui/static/app.js` lines 1289-1357 and
  `core/paperpull_core/ready.py` lines 402-480.

### Ubuntu 24.04 choices

**Google Chrome stable from Google's amd64 .deb** is the recommended
first test. The standard install supplies `/usr/bin/google-chrome-stable`
and installs its own dependencies. This host has
`kernel.apparmor_restrict_unprivileged_userns = 1`. The profile in
`/etc/apparmor.d/chrome` lines 7-8 grants `userns` to
`/opt/google/chrome/chrome`. Verify the active policy and sandbox in a VM.
Copying Chrome elsewhere can lose that path-specific allowance.

**Snap Chromium** can be at `/snap/bin/chromium`, outside the search
list. Ubuntu's `/usr/bin/chromium-browser` may itself be a launcher for
the snap. Finding that file does not prove the snap can use an arbitrary
hidden profile directory, honor the debugging arguments, expose CDP on
loopback or save a download where the provider expects. Test an isolated
profile per account under `~/snap/chromium/common/` and verify where the
browser actually writes, including after a snap refresh. Until those
checks pass, exclude the snap and its wrappers from the package's
automatic choices and detected brands. Point a snap-only user to the
supported browser. Leave source discovery alone.

**Playwright Chromium** is a separate download described as about 400 MB
in the current prompt. The
desktop builders install the Python package and driver. The browser
called `bundled` is found in a cache. Linux uses
`$XDG_CACHE_HOME/ms-playwright` or `~/.cache/ms-playwright` unless
`PLAYWRIGHT_BROWSERS_PATH` overrides it. The core checks completion
markers, sorts builds and handles the headless shell separately
(`browser.py` lines 69-106 and 126-216). For 1.64.1 the driver's
`driver/package/lib/coreBundle.js` lines 32559-32596 list Noble's
libraries, including `libasound2t64`, ATK and AT-SPI t64 packages,
`libcups2t64`, `libglib2.0-0t64`, NSS, NSPR, DRM, GBM, Pango, Cairo,
D-Bus, X11, XCB and XKB, plus font requirements. These are separate
from the driver's dependencies.

Installing libraries alone cannot give a downloaded executable permission
to create user namespaces. Chromium uses that isolation or a supported
setuid helper for its first layer, and seccomp for syscall filtering.
Without a usable sandbox Chromium can exit
immediately with “No usable sandbox!” before CDP starts. Direct sign-in
recognizes this for downloaded Chromium. Playwright launches must go
through the core wrappers with `chromium_sandbox=True` and the switch
allowlist. Preserve refusal. Never use `--no-sandbox`, change the host
sysctl, add a broad AppArmor exception, run as root or copy Server's
privileged helper setup. See `browser.py` lines 1157-1209, 1971-2029
and 2081-2110, `CHANGELOG.md` lines 5909-5923 and 8035-8046 and
`SERVER.md` lines 208-249.

### First sign-in

1. Offer installed choices verified on Noble, starting with Chrome stable.
   Do not inherit a checkout's cached Playwright browser as an automatic
   candidate. On a
   missing browser show **Open Google's Chrome download page**, **Check
   again** and **Cancel**. Explain that this opens Google's site and
   that the user chooses the 64-bit Debian/Ubuntu package and approves
   installation in Ubuntu. Google's package has its own update setup.
   Only open the official HTTPS page on that click. No background
   requests, redistribution, automatic install or
   silent fallback download. Return to the panel, check again and press
   **Open sign-in window**. On sandbox refusal or a disabled debugging
   port, explain which failed and offer another supported browser.
2. Keep browser acquisition outside PaperPull in the first release.
   A manual web download carries no claim of PaperPull verification.
   If a later version offers a download itself, require explicit consent
   naming the publisher, size and destination first. For Chrome follow
   `server/Dockerfile` lines 48-61 and `server/chrome.sh` lines 190-224.
   Check Google's pinned key fingerprint, restrict trust to that source
   and verify the exact package against signed APT metadata before use.
   For fixed archives use the pinned SHA-256 practice from the desktop
   builds (`packaging/build_windows.py` lines 164-184) and fail closed on
   mismatch. An exit code and `INSTALLATION_COMPLETE` alone prove no
   digest. Today's terminal prompt and update offer in `browser.py`
   lines 550-561, 636-724 and 853-917 cannot ask from a panel child.
3. Try an unused port for each new account. Before reusing a port for
   sign-in, watching or running, require local
   CDP and match the listener to this user's process and the account's
   expected profile and port. A source copy can use the same example
   port. Extend the checks around `browser.py` lines 1506-1523 for this
   package. Match the actual listener and exact argument boundaries,
   since `ps` output alone does not bind a PID to the socket. On doubt
   refuse the attachment and ask the user to close the other sign-in
   window and retry. Keep debugging on loopback only and verify the
   effective listener in the VM.
   Anyone on the machine could attach while the window is open. Remind
   the person to close it when finished. Linux cannot establish which
   window is in front, so automatic close leaves it open (lines 1526-1556).
4. Test receipt printing separately. A successful sign-in does not
   supply the private Chromium that Target's fallback starts
   (`apps/target/target_receipts.py` lines 995-1019,
   `core/paperpull_core/receipt_pdf.py` lines 908-961). Test an installed
   Chrome channel through the same sandbox wrapper in an isolated
   headless context, retaining the host and request guards. Until proven,
   report the unavailable fallback and suggest saving the receipt manually.
   Do not send a package user to a terminal. New provider templates all
   supply CDP. Cover the older missing-`cdp_url` path separately.

## Where the files go

Today the desktop panel and dispatcher read the platform settings below.
`APPS_ROOT` or a saved root can override the default. A checkout normally
runs existing installs in `apps/`. The desktop package and the welcome
flow suggest `~/Documents/PaperPull`. Sources are `gui/app.py` lines
149-270, `paperpull.py` lines 69-105 and `gui/README.md` lines 46-74.

| Install | Settings and runtime data today |
| --- | --- |
| Windows installer, portable and Store | `%APPDATA%\PaperPull\settings.json` as seen by the running process. First use can move the older `%LOCALAPPDATA%\PaperPull\settings.json`. Provider data goes in the chosen folder, outside the program by default. |
| macOS app and checkout | `~/Library/Application Support/PaperPull/settings.json`. The native app host puts its panel log in `~/Library/Logs/PaperPull/panel.log` and sends its panel bytecode to `~/Library/Caches/PaperPull/pycache` (`gui/mac_host.py` lines 76-81 and 185-200). |
| Linux checkout | `$XDG_CONFIG_HOME/paperpull/settings.json`, default `~/.config/paperpull/settings.json`. Provider data stays in the checkout or the chosen root. |
| Server | The mounted `/config` for panel and server settings, `/profiles` for sign-ins, `/data` for provider data and `/browser` for Chrome (`server/Dockerfile` lines 148-161 and `SERVER.md` lines 540-555). |

In the desktop provider folder, `config.json` and `config.<account>.json`
name each account's output, profile and CDP port. Templates usually start
with `output_dir` set to `.`. Profiles are separate per account and can
have sibling folders by browser brand. The output folder holds
`progress.json`, discovery and run notes, document and receipt indexes,
`Logs`, `Diagnostics`, `Backups` and `Manual Review`. The panel can already
put the documents themselves elsewhere without moving the records. Keep
the current lookup and naming rules. See `apps/chase/config.example.json`
lines 1-8, `tools/add_account.py` lines 154-215,
`core/paperpull_core/storage.py` lines 180-241, 531-561 and 1294-1364,
`README.md` lines 316-332 and 660-695, and `docs/file-naming.md` lines
508-528.

| Ubuntu package path | Use |
| --- | --- |
| `$XDG_CONFIG_HOME/paperpull-deb/settings.json` | Package panel settings and terms, separate from the checkout. Default base `~/.config`. Keep provider config files together with their existing account data. |
| `$XDG_DATA_HOME/paperpull-deb/apps/` | Provider folders, configs, profiles and durable records with their existing relative layout. Default base `~/.local/share`. Keep run logs, diagnostics, backups and Manual Review next to the records so the existing panel can find them. |
| `$(xdg-user-dir DOCUMENTS)/PaperPull Ubuntu/` | Suggested document folder, using the existing Documents folder setting and keeping the existing `Documents/PaperPull` default separate. Use `~/Documents/PaperPull Ubuntu` if the lookup has no dedicated Documents location or returns the home directory. Let the user pick another writable folder. Avoid a silent fallback into the data tree if an explicit destination fails. |
| `$XDG_STATE_HOME/paperpull-deb/` | Bounded launcher log with fixed startup and exit events only. Default base `~/.local/state`. |
| `$XDG_CACHE_HOME/paperpull-deb/` | Disposable package scratch files if needed. Default base `~/.cache`. No profiles or documents here. |
| `$XDG_RUNTIME_DIR/paperpull/` | Single-instance lock and socket. Require a private user-owned runtime directory and show a desktop-session error if one is unavailable. |

Resolve XDG bases as absolute paths and use defaults for empty or relative
bases, except for the runtime directory. Create private data directories
as the desktop user and keep settings, profiles and diagnostics private.
Use the existing path helpers, UTF-8 and direct argument lists. Exercise
an XDG home and Documents path with spaces and non-ASCII from setup
through a second account, a saved PDF, Reveal and restart. Keep document
values, names, paths, dates, addresses and amounts out of launcher logs
and failure messages. Use fixed failure kinds as in
`docs/failure-diagnostics.md` lines 225-255 and `SECURITY.md` lines 10-29.

The `.deb` replaces only system-owned files. On next start let the panel
refresh code from the new templates inside the package's data root. It
backs up edited shipped files and adds missing settings, and retains
user settings, profiles, progress, indexes and documents (`gui/app.py`
lines 3546-3640 and 3801-3841). `tools/upgrade.py` lines 159-216 and
230-280 handle older source settings and bundled cores with backups.
`tools/check_installs.py` lines 38-96 and 122-143 reports drift and
looks for an older per-app environment. Keep both as development tools.
Ask people to quit before a package upgrade or removal so their running
panel and provider processes finish before system files are replaced.
Uninstall and purge remove menu, icon and program files and leave all
per-user data and separately installed browsers in place. Reinstall can
reuse the same data. Document where to remove retained sessions and
documents manually if the user chooses to erase them.

Keep the package's provider root separate from the checkout, including
on the welcome, Settings and history import paths. The existing saved
root path can cause template refresh in the chosen folder. Do not use it
to attach a checkout in this edition. For a deliberate move, export a
`.ppz` from the source panel, open the package's Import history flow,
review its plan and confirm it. Use the existing merge and backup
behavior (`gui/app.py` lines 4667-4749 and `tools/migrate.py` lines
18-39, 1307-1335 and 1388-1446). This brings progress and selected
provider settings. The archive can contain private document metadata and
needs the same care as the documents. The original checkout, its index files, PDFs, logs
and profiles stay where they are. Choose a new documents destination
or copy existing documents separately and sign in again. No scanning
of home directories or automatic migration at install or first run.

## Build and release

1. Prepare `.github/workflows/build-ubuntu.yml` for review. Use a clean
   `ubuntu-24.04` x86-64 runner and the existing `v*` tag workflow pattern
   with pinned action revisions and read-only repository permissions.
   Check the tag, `VERSION`, commit and architecture. Build from the
   pinned runtime archive and hashed wheel lock, then smoke-test, inspect
   and lint the `.deb`. Capture the installed size and the exact shipped
   dependencies. Reserve workflow artifacts for the `.deb`, its own
   `SHA256SUMS.txt` and a build record. The job gets no release write
   permission or signing credentials. Leave suspended workflows, signing
   and workflow dispatch alone during review.
2. Name the download `paperpull_<version>_amd64.deb` and label it
   **Ubuntu 24.04 LTS (64-bit Intel or AMD)**. Keep the build record with
   the tag, commit, workflow run and attempt, runner image, archive and
   lock digests, package version, architecture and package SHA-256. Verify
   the artifact's run and bytes when assembling the release. Publish the
   Ubuntu checksum manifest beside the download as `SHA256SUMS-ubuntu.txt`
   and link to the build run and corresponding source in the notes. The
   manifest checks the bytes against the reviewed build. A separate
   GitHub artifact attestation can be considered with maintainer approval
   of the extra permissions, as used for Server's image in
   `.github/workflows/server-image.yml` lines 134-147 and 179-195.
3. Have `tools/release.sh` require an **Ubuntu package** run for the same
   pushed tag and commit. Extend the explicit selection in
   `tools/release_runs.py` lines 21-47 and use the existing wait and
   recheck in `tools/release.sh` lines 134-174. Check the expected artifact
   name and candidate files before flattening. Require exactly one `.deb`
   and one valid checksum entry from that run, reject missing or duplicate
   inputs, and match the build record and the package control metadata to
   the release. The publisher can run on Windows or WSL. Put the control
   inspection in the Ubuntu build and pass its result in the build record
   so `release.sh` can gate on the validated digest with no new host tool.
4. Use one required-asset rule in `tools/release_assets.py` for collection,
   labels and notes (lines 74-132 and 162-179). Once Ubuntu support starts,
   require the verified package and its manifest on every regular release.
   Keep suffixed provider previews Mac and Server only for the first
   rollout, as they are today. Include a graphical install and browser
   requirement in the generated Downloads section. Validate handwritten
   Downloads sections against the same rules. If the Ubuntu run fails or
   expires, a file is missing, or a digest disagrees, stop before creating
   the release. Keep the release a draft until all required uploads are
   present and the Ubuntu asset digest matches the build record. Verify
   the public asset list after the maintainer publishes.
5. Preserve the signing-PC record check for Windows, both Mac disk
   images, the Server kit and image publish-on-release path, and the
   Store's separate MSIX submission. The Windows historical attachment
   workflow validates existing assets and only attaches missing Windows
   assets (`tools/release_windows.py` lines 168-205 and 258-320). Keep it
   separate. Fix a published Ubuntu package in a new version and release.
   Never replace published bytes or move a published tag. Merge, tag and
   publish only with maintainer approval.

## Updating the Ubuntu package

Linux from source is `other` in `gui/updater.py` lines 248-280. The asset
selector defaults to the Mac disk image on Linux, but the installability
check refuses self-update and suggests `git pull` for a checkout (lines
293-320 and 381-418). Settings starts with update checks off. Opening the
page or turning them on contacts nobody. Only **Check github.com for an
update** asks for the latest stable release, and the panel remembers the
answer. A newer version offers **What's new** and **Later** on Linux.
Windows and Mac installers can stage verified bytes on request, the Store
uses the Store, and Server gives image update steps. See `gui/app.py`
lines 8160-8298 and `gui/static/app.js` lines 3664-3782.

Recognize this edition by the installed package marker and keep
`VERSION` as the user-visible version. Reuse the optional, one-click
metadata check, the GitHub host allowlist and stable release parsing.
Treat an Ubuntu update as available only when the newer release has the
expected amd64 asset with the expected name, GitHub URL and SHA-256
metadata. Keep the release link available when a release has no Ubuntu
asset and say so. Show **Open release** with instructions to quit PaperPull,
download the Ubuntu package, open it in Ubuntu's installer and open
PaperPull again. The package manager uses the Debian version in the
control file to order upgrades. Keep download, install and restart routes
for self-update unavailable to this edition, including direct requests.
The app does not ask for elevation, call APT or replace any installed file.

## Validation before release

### Automated with invented data

* Check lock resolution, wheel and runtime hashes, staged files, root
  ownership and execute bits, `dpkg-deb --info`, `dpkg-deb --contents`,
  `dpkg --compare-versions`, `desktop-file-validate` and `lintian`.
  Make the release job fail on packaging errors and explicitly review any
  lint findings tied to the private runtime. Assert no private runtime
  data, system Python use or unresolved ELF library. Start the extracted
  package from another working directory with a fresh temporary home.
* Use synthetic listeners and stub children for simultaneous starts,
  stale socket, arbitrary HTTP on port 8765, fallback and browser opener
  failure, readiness timeout and exit while a download or file operation
  is active. Verify loopback, the existing origin and terms checks and
  no startup downloads. Start with `gui/tests/test_terms.py` and
  `core/tests/test_mac_host.py` as models.
* Test browser candidate filtering, users declining the browser guidance,
  the sandbox error, named browser isolation and same-port cross-account
  or source-copy refusal across the sign-in, wait and run endpoints. Use
  `core/tests/test_browser_launch.py`, `test_signin_watch.py`,
  `test_a_sign_in_and_a_run_use_one_browser.py` and
  `test_every_browser_starts_in_its_sandbox.py`. Test the guarded receipt
  print against an invented local fixture. Require regression tests to
  fail without each later behavior change.
* Use temporary XDG directories, a checkout sentinel and a `.ppz` fixture
  to prove both no implicit migration and an explicit import whose repeat
  preserves the original. Upgrade and remove two synthetic packages on a
  disposable system and compare user files. Add tests alongside
  `core/tests/test_migrate_tool.py` and `gui/tests/test_updater.py` for the
  new paths and update behavior.
* Extend `core/tests/test_release_runs_tool.py` and
  `test_release_assets_tool.py` with fake run lists and artifacts for wrong
  tag or SHA, skipped or expired run, missing asset, digest mismatch,
  duplicate candidates and false Downloads notes. Assert no publish call
  on failure and compare the remaining platform assets and preview notes.
  The existing Tests workflow runs provider suites on Windows and a
  narrower POSIX set (lines 87-137 and 138-203). Add the package checks on
  Noble without changing those jobs. Count any added tests with
  `--collect-only` before updating README.

### Clean Ubuntu 24.04 LTS desktop VM

Use a fully updated amd64 VM snapshot with the stock AppArmor policy,
Wayland and Firefox. Leave git, development environments and any existing
PaperPull data out. From a fresh login, open the downloaded file in the
file manager and test dependency handling, admin authorization, menu
entry and icon, the sample and quitting without accepting terms. Check
whether the image's App Center opens local packages. Where it does not,
validate a supported graphical alternative such as GNOME Software or
GDebi before documenting it. Do not present the terminal as the normal
installation route. Repeat with a second activation and a checkout panel
on 8765.

On a Firefox-only snapshot verify the guidance and that canceling fetches
nothing. Install Chrome from its official package using the tested
graphical route and check CDP listener ownership and the running sandbox,
for example Chrome's `chrome://sandbox`, under the default policy. Test
a synthetic provider fixture for manual sign-in, a download and reveal,
two account profiles, closing, and relaunch. Test Snap and downloaded
Chromium on separate snapshots to confirm the documented limits. Repeat
with an upgrade over the previous test package and a remove and reinstall.
Prove the document, history and settings survive. A maintainer can run a
read-only pilot on their own account before release. Keep real accounts
and documents out of build runners, fixtures and test evidence.

## Decisions for the maintainer

* Approve the first-release scope of Noble amd64, installed Chrome stable
  as the supported first-run route, and no browser bundled with the
  `.deb`. Determine whether the guarded receipt print fallback must ship
  with the first package or can be called out as a provider limitation.
* Approve the package name, Debian Maintainer contact, XDG paths, manual
  history import and stable-release asset requirement. Confirm the first
  Ubuntu release and whether to add artifact attestation in a later review.
* Provide an Ubuntu desktop VM snapshot and an administrator for installing
  packages there. This host has the AppArmor restriction enabled and
  `desktop-file-validate` on PATH. `lintian` and a local VM runner were
  unavailable here. Installing host tools or preparing local
  virtualization needs administrator setup. The graphical installer,
  Chrome sandbox and exact runtime dependencies remain to be validated
  on the clean desktop. Check the live issues and PRs before implementation.
