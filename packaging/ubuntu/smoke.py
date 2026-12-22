"""Exercise the extracted Ubuntu host without opening a desktop browser."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

app = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    runtime = home / "run"
    runtime.mkdir(mode=0o700)
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env.update(HOME=tmp, XDG_RUNTIME_DIR=str(runtime), PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1")
    script = """
import asyncio
import sys
import ubuntu_host as host

async def opened(url, stopping):
    from urllib.parse import urlsplit
    # page_ready blocks, and this loop also serves the page it asks for.
    assert await asyncio.to_thread(host.page_ready, urlsplit(url).port)
    (host.runtime_dir() / "ready").touch()

host.open_panel = opened
host.dialog = lambda message: print(message, file=sys.stderr)
bind_panel = host.panel_socket

def bind():
    try:
        return bind_panel()
    except OSError as error:
        print(f"Cannot bind the panel's loopback socket (errno {error.errno}).", file=sys.stderr)
        raise

host.panel_socket = bind
raise SystemExit(host.main())
"""
    args = [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(app / 'gui')!r})\n" + script]
    proc = subprocess.Popen(args, cwd=home, env=env)
    ready = runtime / "paperpull/ready"
    try:
        deadline = time.monotonic() + 15
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        if not ready.exists():
            raise RuntimeError("The extracted Ubuntu panel did not become ready.")
        ready.unlink()
        subprocess.run(args, cwd=home, env=env, timeout=5, check=True)
        deadline = time.monotonic() + 5
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        if not ready.exists():
            raise RuntimeError("A second activation did not reach the Ubuntu panel.")
        proc.send_signal(signal.SIGTERM)
        if proc.wait(timeout=10):
            raise RuntimeError("The Ubuntu panel did not stop cleanly.")
        if (runtime / "paperpull/panel.sock").exists():
            raise RuntimeError("The Ubuntu host left its activation socket behind.")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
