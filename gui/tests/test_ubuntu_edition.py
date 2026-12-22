"""Ubuntu package behavior with invented settings, processes and listeners."""
import asyncio
from io import BytesIO
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if not sys.platform.startswith("linux"):
    pytest.skip("Ubuntu package tests need Linux", allow_module_level=True)

GUI = Path(__file__).resolve().parents[1]
REPO = GUI.parent
sys.path.insert(0, str(GUI))
import app as panel
import ubuntu_host as host
import updater
from fastapi import HTTPException
from fastapi.dependencies import utils as dependencies
from paperpull_core import browser, ubuntu


@pytest.fixture
def package(tmp_path, monkeypatch):
    root = tmp_path / "package"
    (root / "gui").mkdir(parents=True)
    (root / ubuntu.MARKER).touch()
    monkeypatch.setattr(panel, "HERE", root / "gui")
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "données inventées"))
    monkeypatch.setattr(panel, "_SAMPLE", None)
    return root


def test_package_roots_do_not_attach_a_source_install(package, tmp_path, monkeypatch):
    checkout = tmp_path / "checkout" / "apps"
    checkout.mkdir(parents=True)
    sentinel = checkout / "progress.json"
    sentinel.write_text('{"test": true}')
    monkeypatch.setenv("APPS_ROOT", str(checkout))
    panel._write_settings({"apps_root": str(checkout)})
    assert panel._settings_path() == Path.home() / ".config/paperpull-deb/settings.json"
    assert panel.apps_root() == tmp_path / "données inventées/paperpull-deb/apps"
    assert panel.root_source() == "package"
    assert "own provider folder" in panel._root_problem(str(checkout))[1]
    with pytest.raises(HTTPException, match="provider folder"):
        asyncio.run(panel.api_root_set(None))
    assert panel._history_root("") == (panel.apps_root(), False)
    with pytest.raises(HTTPException, match="provider folder"):
        panel._history_root(str(checkout))
    assert sentinel.read_text() == '{"test": true}'


def test_package_default_documents_uses_xdg_and_writable_destinations(package, tmp_path, monkeypatch):
    destination = tmp_path / "Mes documents"
    def xdg_dir(cmd, **kwargs):
        assert cmd == ["/usr/bin/xdg-user-dir", "DOCUMENTS"]
        return SimpleNamespace(stdout=str(destination) + "\n")
    with monkeypatch.context() as mp:
        mp.setattr(ubuntu.subprocess, "run", xdg_dir)
        assert ubuntu.documents() == destination / "PaperPull Ubuntu"
    monkeypatch.setattr(panel, "_ubuntu_documents_default", lambda: str(destination / "PaperPull Ubuntu"))
    assert panel._documents_root() == str(destination / "PaperPull Ubuntu")
    panel._write_settings({"documents_root": str(tmp_path / "Another folder")})
    assert panel._documents_root() == str(tmp_path / "Another folder")


def test_ubuntu_panel_requires_chrome_and_can_recheck_without_downloading(package, monkeypatch):
    monkeypatch.setattr(ubuntu, "chrome", lambda: None)
    answer = panel.api_ubuntu_chrome()
    assert answer == {"installed": False, "page": "https://www.google.com/chrome/",
                      "help": ubuntu.MISSING_CHROME}
    markup = panel.index()
    dialog = markup.split('<dialog id="dlg-ubuntu-chrome"', 1)[1].split("</dialog>", 1)[0]
    for label in ("Google Chrome is needed", "Open Google's Chrome download page", "Check again", "Cancel"):
        assert f">{label}<" in dialog
    assert "const UBUNTU = true;" in markup
    monkeypatch.setattr(ubuntu, "chrome", lambda: "/usr/bin/google-chrome-stable")
    assert panel.api_ubuntu_chrome()["installed"] is True


def test_only_installed_stable_chrome_is_selected_in_the_package(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ubuntu, "installed", lambda root=None: True)
    chrome_path = tmp_path / "opt/google/chrome/chrome"
    chrome_path.parent.mkdir(parents=True)
    chrome = chrome_path.with_name("google-chrome")
    wrapper = tmp_path / "google-chrome-stable"
    monkeypatch.setattr(ubuntu, "CHROME", wrapper)
    monkeypatch.setattr(ubuntu, "CHROME_BINARY", chrome_path)
    snap = tmp_path / "snap/chromium"
    snap.parent.mkdir()
    snap.touch(mode=0o755)
    wrapper.symlink_to(snap)
    monkeypatch.setattr(browser, "_real_browsers", lambda: [(browser.CHROME, str(snap))])
    monkeypatch.setattr(browser, "_bundled_chromium", lambda: [str(snap)])
    assert browser.browser_candidates() == []
    assert browser.open_signin_browser(tmp_path / "profile", "9430", "https://example.invalid/") is None
    assert ubuntu.MISSING_CHROME in capsys.readouterr().out
    assert browser.fetch_bundled_chromium(assume_yes=True) is False
    wrapper.unlink()
    wrapper.symlink_to(chrome)
    chrome.touch(mode=0o755)
    chrome_path.touch(mode=0o755)
    assert browser.browser_candidates() == [(browser.CHROME, str(wrapper))]
    assert browser.browser_candidates(mode="bundled") == []
    assert browser.installed_brands() == ["chrome"]


@pytest.mark.parametrize("output, message", [
    ("No usable sandbox", ubuntu.SANDBOX), ("Remote debugging is disabled", ubuntu.NO_DEBUGGING)])
def test_ubuntu_chrome_reports_distinct_startup_failures(tmp_path, monkeypatch, capsys, output, message):
    monkeypatch.setattr(ubuntu, "installed", lambda root=None: True)
    monkeypatch.setattr(ubuntu, "cdp_session", lambda profile, port, **kwargs: None)
    monkeypatch.setattr(browser, "_read_quietly", lambda said: output)
    def launch(cmd, **kwargs):
        assert "--remote-debugging-address=127.0.0.1" in cmd
        assert not any(browser.turns_sandbox_off(arg) for arg in cmd[1:])
        return SimpleNamespace(pid=123, poll=lambda: 1)
    monkeypatch.setattr(browser.subprocess, "Popen", launch)
    assert browser._launch("/usr/bin/google-chrome-stable", browser.CHROME,
                           tmp_path / "profile", "9430", "https://example.invalid/") is None
    assert capsys.readouterr().out.strip() == message


@pytest.fixture
def chrome_listener(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "net").mkdir(parents=True)
    ip4 = proc / "net/tcp"
    (proc / "net/tcp6").write_text("header\n")
    row = f"0: 0100007F:24D6 00000000:0000 0A 0:0 00:0 0 {os.getuid()} 0 470\n"
    ip4.write_text("header\n" + row)
    owner = proc / "123"
    (owner / "fd").mkdir(parents=True)
    monkeypatch.setattr(ubuntu, "CHROME_BINARY", tmp_path / "chrome")
    (owner / "exe").symlink_to(ubuntu.CHROME_BINARY)
    (owner / "fd/4").symlink_to("socket:[470]")
    return proc, owner, row


@pytest.mark.parametrize("separator", ["\0", " "], ids=["argv", "rewritten"])
def test_cdp_listener_requires_the_correct_socket_and_exact_profile_and_port(
        tmp_path, monkeypatch, chrome_listener, separator):
    proc, owner, row = chrome_listener
    ip4 = proc / "net/tcp"
    profile = tmp_path / "Échantillon Profile"
    cmdline = owner / "cmdline"
    args = [str(ubuntu.CHROME_BINARY), f"--user-data-dir={profile}",
            "--remote-debugging-port=9430", "--", "https://example.invalid/"]
    cmdline.write_bytes(os.fsencode(separator.join(args) + "\0"))
    link = owner / "fd/4"
    assert ubuntu.listener_pid(profile, 9430, proc) == 123
    cmdline.write_bytes(os.fsencode(separator.join([args[0], args[2], args[1]])))
    assert ubuntu.listener_pid(profile, 9430, proc) == 123
    for suffix in (" 2", " --extra"):
        sibling = profile.with_name(profile.name + suffix)
        cmdline.write_bytes(os.fsencode(separator.join([args[0], f"--user-data-dir={sibling}", *args[2:]]) + "\0"))
        assert ubuntu.listener_pid(profile, 9430, proc) is None
        assert ubuntu.listener_pid(sibling, 9430, proc) == 123
    cmdline.write_bytes(os.fsencode(separator.join(args) + "\0"))

    other = proc / "456"
    (other / "fd").mkdir(parents=True)
    (other / "exe").symlink_to(ubuntu.CHROME_BINARY)
    link.unlink()
    (other / "fd/4").symlink_to("socket:[470]")
    (other / "cmdline").write_bytes(os.fsencode(separator.join(
        [args[0], f"--user-data-dir={sibling}", *args[2:]]) + "\0"))
    assert ubuntu.listener_pid(profile, 9430, proc) is None
    link.symlink_to("socket:[470]")
    (other / "fd/4").unlink()
    exe = owner / "exe"
    exe.unlink()
    exe.symlink_to(tmp_path / "not-chrome")
    assert ubuntu.listener_pid(profile, 9430, proc) is None
    exe.unlink()
    exe.symlink_to(ubuntu.CHROME_BINARY)
    uid = os.getuid()
    with monkeypatch.context() as wrong_uid:
        wrong_uid.setattr(os, "getuid", lambda: uid + 1)
        ip4.write_text("header\n" + row.replace(f" {uid} ", f" {uid + 1} "))
        assert ubuntu.listener_pid(profile, 9430, proc) is None
    ip4.write_text("header\n" + row.replace("0100007F", "00000000"))
    assert ubuntu.listener_pid(profile, 9430, proc) is None
    ip4.write_text("header\n" + row)
    cmdline.write_bytes(os.fsencode(separator.join(args[:2] + ["--", args[2]]) + "\0"))
    assert ubuntu.listener_pid(profile, 9430, proc) is None
    cmdline.write_bytes(os.fsencode(separator.join([args[0], "--", *args[1:]]) + "\0"))
    assert ubuntu.listener_pid(profile, 9430, proc) is None


def test_new_chrome_must_hold_the_socket_in_the_session_paperpull_started(
        tmp_path, monkeypatch, chrome_listener):
    proc, owner, _ = chrome_listener
    profile = tmp_path / "A Space"
    (owner / "cmdline").write_bytes(b"chrome\0")
    monkeypatch.setattr(ubuntu.os, "getsid", lambda pid: 100)
    assert ubuntu.listener_pid(profile, 9430, proc, launch_pid=100) == 123
    (owner / "cmdline").write_bytes(os.fsencode(
        f"chrome\0--user-data-dir={profile}\0--remote-debugging-port=9430\0"))
    assert ubuntu.listener_pid(profile, 9430, proc, launch_pid=200) is None


def test_chrome_startup_checks_its_own_launch(tmp_path, monkeypatch, chrome_listener):
    proc, owner, _ = chrome_listener
    profile = tmp_path / "A Space"
    addr = "ws://127.0.0.1:9430/devtools/browser/test"
    answer = json.dumps({"Browser": "Chrome/159", "webSocketDebuggerUrl": addr}).encode()
    monkeypatch.setattr(browser, "open_local", lambda *args, **kwargs: BytesIO(answer))
    monkeypatch.setattr(ubuntu, "installed", lambda root=None: True)
    monkeypatch.setattr(ubuntu.os, "getsid", lambda pid: pid)
    listener_pid = ubuntu.listener_pid
    monkeypatch.setattr(ubuntu, "listener_pid",
                        lambda profile, port, **kwargs: listener_pid(profile, port, proc, **kwargs))

    def launch(cmd, **kwargs):
        assert kwargs["start_new_session"]
        assert f"--user-data-dir={profile}" in cmd
        return SimpleNamespace(pid=int(owner.name), poll=lambda: 1)

    monkeypatch.setattr(browser.subprocess, "Popen", launch)
    assert browser._launch(str(ubuntu.CHROME), browser.CHROME, profile, "9430",
                           "https://example.invalid/") == browser.CHROME


def test_ubuntu_sign_in_and_runs_refuse_another_accounts_listener(package, tmp_path, monkeypatch):
    meta = {"dir": str(tmp_path)}
    config = {"profile_dir": "profile", "cdp_url": "http://127.0.0.1:9430"}
    monkeypatch.setattr(panel, "_config_of", lambda meta, account: config)
    monkeypatch.setattr(panel, "_port_is_only_its_own", lambda *args: True)
    monkeypatch.setattr(ubuntu, "chrome", lambda: "/usr/bin/google-chrome-stable")
    monkeypatch.setattr(ubuntu, "cdp_session", lambda profile, port: None)
    monkeypatch.setattr(browser, "_port_taken", lambda port: True)
    for action in ("login", "discover", "diagnose", "record"):
        assert panel._ubuntu_run_problem({}, meta, "test", "primary", action) == ubuntu.OTHER_WINDOW
    assert panel._ubuntu_cdp(meta, "primary", 9430) is None
    monkeypatch.setattr(ubuntu, "cdp_session", lambda profile, port: "ws://127.0.0.1:9430/devtools/browser/test")
    assert panel._ubuntu_run_problem({}, meta, "test", "primary", "discover") == ""


def test_ubuntu_update_requires_the_named_asset_and_cannot_self_update(package, monkeypatch):
    monkeypatch.setattr(updater, "__file__", str(package / "gui/updater.py"))
    panel._write_settings({"update_check": True})
    ver = "9.9.9"
    tag = "v" + ver
    name = "paperpull_9.9.9_amd64.deb"
    asset = {"name": name, "size": 4, "digest": "sha256:" + "a" * 64,
             "browser_download_url": updater.DOWNLOAD_PREFIX + tag + "/" + name}
    release = {"tag_name": tag, "assets": [dict(asset, digest="")]}
    monkeypatch.setattr(updater, "fetch_json", lambda url: release)
    missing = panel._update_check()
    assert missing["edition"] == "ubuntu" and not missing["newer"] and missing["ubuntu_missing"]
    assert missing["page"] == updater.RELEASE_PAGE + tag
    release["assets"] = [asset]
    present = panel._update_check()
    assert present["newer"] and not present["can_install"]
    assert "Quit PaperPull" in present["why"]
    for route in (panel.api_update_install, panel.api_update_restart):
        with pytest.raises(HTTPException) as stopped:
            route()
        assert stopped.value.status_code == 409


def test_quit_is_same_origin_and_refuses_active_work_even_before_terms(package, monkeypatch):
    monkeypatch.setattr(panel, "_TERMS_TAKEN", False)
    monkeypatch.setattr(panel, "_ubuntu_quit", lambda: None)
    busy = {("provider", "primary"): {"action": "rename_apply"}}
    monkeypatch.setattr(panel, "_RUNS", busy)
    monkeypatch.setattr(panel, "_UPDATE_RESTARTING", False)

    async def run_here(fn, **kwargs):
        return fn(**kwargs)

    monkeypatch.setattr(dependencies, "run_in_threadpool", run_here)

    async def post(site="same-origin"):
        messages = []
        async def receive():
            return {"type": "http.disconnect"}
        async def send(message):
            messages.append(message)
        scope = {"type": "http", "scheme": "http", "method": "POST", "path": "/api/ubuntu/quit",
                 "headers": [(b"host", b"127.0.0.1:8765"), (b"sec-fetch-site", site.encode())],
                 "query_string": b""}
        await asyncio.wait_for(panel.app(scope, receive, send), 2)
        return messages[0]["status"], json.loads(messages[1]["body"])

    async def quit_panel():
        asked = []
        monkeypatch.setattr(panel, "_ubuntu_quit", lambda: asked.append(True))
        assert (await post("cross-site"))[0] == 403
        assert (await post())[0] == 409
        busy.clear()
        (package / ubuntu.MARKER).unlink()
        assert await post() == (200, {"closing": True})
        await asyncio.sleep(0.3)
        assert asked == [True]
    asyncio.run(quit_panel())
    assert panel._UPDATE_RESTARTING
    monkeypatch.setattr(panel, "_ubuntu_quit", None)
    assert asyncio.run(post())[0] == 404


def test_first_sign_in_instructions_name_the_accounts_list_button(package):
    markup = panel.index()
    assert "'Open one below and press '" not in markup
    assert "Press Sign in beside a provider below." in markup
    assert "Next, press Sign in beside " in markup
    assert "label: 'Sign in', run: 'login'" in markup


def test_chrome_ready_banner_uses_the_button_that_opened_the_dialog(package):
    markup = panel.index()
    assert "'Google Chrome is ready. Press ' + dialog.dataset.signinButton + ' to continue.'" in markup
    assert "dialog.dataset.signinButton = button" in markup
    assert "checkUbuntuChrome(() => startRun(r, action, {...opts, chromeChecked: true}), opts.signinButton)" in markup
    assert "opts.signinButton = el.textContent.trim()" in markup
    assert markup.count("signinButton: el.textContent.trim()") == 2


def test_quitting_disables_the_terms_buttons_when_the_panel_confirms(package):
    markup = panel.index()
    quit_panel = markup.split("async function ubuntuQuit()", 1)[1].split("function startRun(", 1)[0]
    assert quit_panel.index("await postJSON('/api/ubuntu/quit', {})") < quit_panel.index(
        "terms.querySelectorAll('button').forEach(button => { button.disabled = true; })") < quit_panel.index(
        "PaperPull has quit. You can close this tab.")


def test_install_guide_explains_quitting_before_removal_and_unlocking_the_keyring():
    guide = (REPO / "docs/install-ubuntu.md").read_text()
    removal, troubleshooting = guide.split("## If something goes wrong", 1)
    assert "Quit PaperPull first, from its panel." in removal.split("## Upgrade or remove PaperPull", 1)[1]
    assert "Ubuntu is protecting your saved sign-ins." in " ".join(troubleshooting.split())
    assert "Enter your Ubuntu login password to unlock it." in troubleshooting


def test_ubuntu_host_reserves_a_different_loopback_port_when_occupied(monkeypatch):
    attempts = []
    listener = SimpleNamespace(
        setsockopt=lambda *args: None, listen=lambda: None, setblocking=lambda value: None)
    def bind(address):
        attempts.append(address)
        if address[1] == host.PORT:
            raise OSError(98, "address in use")
    listener.bind = bind
    monkeypatch.setattr(host.socket, "socket", lambda: listener)
    assert host.panel_socket() is listener
    assert attempts == [("127.0.0.1", host.PORT), ("127.0.0.1", 0)]


def test_ubuntu_host_opens_only_after_readiness_and_reuses_the_instance(package, tmp_path):
    for name in ("app.py", "updater.py", "run_result.py", "server_mode.py", "ubuntu_host.py"):
        shutil.copyfile(GUI / name, package / "gui" / name)
    shutil.copytree(GUI / "static", package / "gui/static")
    for name in ("VERSION", "TERMS.md"):
        shutil.copyfile(REPO / name, package / name)
    env = dict(os.environ, PYTHONPATH=str(REPO / "core"), PYTHONDONTWRITEBYTECODE="1")
    subprocess.run([sys.executable, REPO / "packaging/ubuntu/smoke.py", package],
                   cwd=tmp_path, env=env, timeout=35, check=True)


def test_ubuntu_shutdown_stops_only_panel_children(package, monkeypatch):
    monkeypatch.setattr(panel, "_UBUNTU_STOPPING", False)
    monkeypatch.setattr(panel, "_UBUNTU_CHILDREN", set())
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    unrelated = subprocess.Popen(cmd, start_new_session=True)
    owned = panel._panel_child(cmd)
    try:
        panel._ubuntu_stop_children()
        assert owned.poll() == -signal.SIGTERM
        assert unrelated.poll() is None
        with pytest.raises(OSError, match="closing"):
            panel._panel_child(cmd)
    finally:
        for proc in (owned, unrelated):
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def test_ubuntu_readiness_requires_the_ubuntu_panel(monkeypatch):
    bodies = iter([(200, b"<title>Other Service</title>"),
                   (302, b"".join(host.MARKS)), (200, b"".join(host.MARKS))])
    def connect(address, port, timeout):
        assert address == "127.0.0.1" and port == 8765
        status, page = next(bodies)
        return SimpleNamespace(
            request=lambda method, path: (method, path) == ("GET", "/"),
            getresponse=lambda: SimpleNamespace(status=status, read=lambda limit: page),
            close=lambda: None)
    monkeypatch.setattr(host.http.client, "HTTPConnection", connect)
    assert not host.page_ready(8765)
    assert not host.page_ready(8765)
    assert host.page_ready(8765)


def test_repeat_activation_queues_only_the_ready_local_panel(tmp_path, monkeypatch):
    opened = []
    replies = []
    ready = iter([False, True])
    stopped = asyncio.Event()
    # A synthetic activation arrives while the server is still starting.
    class UnixServer:
        def __init__(self, requested):
            self.requested = requested

        async def __aenter__(self):
            class Reader:
                async def readuntil(self, separator):
                    return b"show\n"

            class Writer:
                def write(self, data):
                    replies.append(data)

                async def drain(self):
                    pass

                def close(self):
                    pass

            await self.requested(Reader(), Writer())

        async def __aexit__(self, *args):
            pass

    async def unix_server(requested, **kwargs):
        return UnixServer(requested)

    class Server:
        def __init__(self, config):
            self.started = False
            self.should_exit = False

        async def serve(self, sockets):
            assert sockets == [sock]
            self.started = True
            await stopped.wait()

    async def open_panel(url, stopping):
        assert replies == [b"ok\n"]
        opened.append(url)
        stopping.set()
        stopped.set()

    def page_ready(port):
        assert port == 9876 and not opened
        return next(ready)

    sock = SimpleNamespace(getsockname=lambda: ("127.0.0.1", 9876))
    async def run_here(fn, *args):
        return fn(*args)

    monkeypatch.setattr(host.asyncio, "to_thread", run_here)
    monkeypatch.setattr(host.asyncio, "start_unix_server", unix_server)
    monkeypatch.setattr(host, "open_panel", open_panel)
    monkeypatch.setattr(host, "page_ready", page_ready)
    monkeypatch.setattr(panel, "_ubuntu_quit", None)
    monkeypatch.setattr(panel, "_UPDATE_RESTARTING", False)
    monkeypatch.setattr(panel, "_ubuntu_stop_children", stopped.set)
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(Server=Server, Config=lambda *a, **k: k))
    assert asyncio.run(asyncio.wait_for(host.serve(sock, tmp_path / "panel.sock"), 2))
    assert opened == ["http://127.0.0.1:9876/"]
