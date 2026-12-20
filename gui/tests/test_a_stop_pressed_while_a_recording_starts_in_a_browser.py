"""A Stop pressed while a recording still says Starting ends it (#373).

The whole way through: the page's own script in Playwright's own headless
Chromium, the real panel on a free local port, its event stream and its
Stop endpoint, and an app that records with the real recorder on the
recorder tests' own stand-in page. Stop is pressed before the page knows
which recording it is, and reaches the folder while the recorder is still
inside its start(). Every setting is under a temp folder, and no browser
of the person's is started.
"""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
uvicorn = pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")

CORE = Path(__file__).resolve().parents[2] / "core"

# Records with record_session on the recorder tests' FakePage, held inside
# Recorder.start until a file named go is there, which is where a Stop
# pressed while the run says Starting used to be lost.
APP = '''
import importlib.util, sys, time
from pathlib import Path
sys.path.insert(0, %(core)r)
from paperpull_core import recorder
spec = importlib.util.spec_from_file_location("recorder_tests", %(tests)r)
tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tests)
here = Path(__file__).resolve().parent


class Page(tests.FakePage):
    waits = 0

    def wait_for_timeout(self, ms):
        self.waits += 1
        if self.waits > 200:
            raise KeyboardInterrupt
        time.sleep(0.05)


real_start = recorder.Recorder.start


def start(self):
    real_start(self)
    print("Starting the recording", flush=True)
    for _ in range(1200):
        if (here / "go").exists():
            break
        time.sleep(0.05)


recorder.Recorder.start = start
recorder.can_ask = lambda: False


class Site:
    is_safe_url = staticmethod(tests.safe)


page = Page("https://bank.example/documents")
recorder.record_session(page, Site, here / "Diagnostics", provider="Testco", owner="")
print("Waited %%d times" %% page.waits, flush=True)
sys.exit(0 if page.waits <= 200 else 3)
''' % {"core": str(CORE), "tests": str(CORE / "tests" / "test_recorder.py")}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip("Playwright's own Chromium is not installed here, %s"
                        % str(e).strip().splitlines()[0])
        yield chromium
        chromium.close()


@pytest.fixture(scope="module")
def base():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(600):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "the panel did not start"
    yield "http://127.0.0.1:%d" % port
    server.should_exit = True
    thread.join(10)


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.delenv(app_module.RECORDING_ENV, raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    app_module._RUNS.clear()
    folder = tmp_path / "apps" / "Shop Docs"
    folder.mkdir(parents=True)
    (folder / "shop_docs.py").write_text(APP, encoding="utf-8")
    (folder / "config.json").write_text('{"output_dir": "."}', encoding="utf-8")
    return folder


@pytest.fixture()
def tab(browser, base, folder):
    context = browser.new_context()
    tab = context.new_page()
    tab.goto(base + "/#/a/Shop%20Docs/primary")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    yield tab
    context.close()


def stops(folder):
    return sorted(p.name for p in (folder / "Diagnostics").glob(".stop-recording*"))


def test_a_stop_pressed_while_the_recording_starts_ends_it(tab, folder):
    held = tab.evaluate("""() => {
        startRun(ROWS.find(r => r.app === 'Shop Docs'), 'record', {});
        stopRecording();
        return [stopHeld, recordingRun];
    }""")
    assert held == [True, None], "pressed before the page knows which recording it is"
    tab.wait_for_function("() => RUN.lines.includes('Starting the recording')", timeout=60000)
    for _ in range(600):
        if stops(folder):
            break
        time.sleep(0.05)
    run = tab.evaluate("recordingRun")
    assert stops(folder) == [".stop-recording-" + run], "the Stop is there while start() has not returned"
    (folder / "go").write_text("", encoding="utf-8")
    tab.wait_for_function("() => RUN.state === 'done'", timeout=60000)
    assert tab.evaluate("RUN.code") == "0"
    assert "Waited 0 times" in tab.evaluate("RUN.lines")
    assert stops(folder) == [], "and the recording removed its own Stop"
