"""Start the installed panel and handle repeat desktop activations."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import errno
import fcntl
import http.client
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys
import time

from paperpull_core import ubuntu

PORT = 8765
READY_SECONDS = 120
DRAIN_SECONDS = 25
INSTALL_NOTICE_SECONDS = 2
START_FAILED = "PaperPull could not start. Reinstall the Ubuntu package and try again."
SESSION_FAILED = "PaperPull needs a private Ubuntu desktop session. Sign out of Ubuntu, sign back in, and try again."
BUSY = "PaperPull is still starting or closing. Wait a moment and try again."
MARKS = (b"<title>PaperPull</title>", b"const UBUNTU = 'true' === 'true';")


def watch_install(root: Path):
    def stamp():
        try:
            info = (root / "VERSION").stat()
            return info.st_dev, info.st_ino, info.st_ctime_ns
        except OSError:
            return None

    # The file is replaced even when the package has the same version.
    original = stamp()
    message = ""

    def changed() -> str:
        nonlocal message
        if not message:
            current = stamp()
            if current is None or not (root / ubuntu.MARKER).is_file():
                message = "PaperPull was removed. You can close this tab. Your settings and documents are kept."
            elif current != original:
                message = "PaperPull was updated. Close this tab and open PaperPull again from your apps."
        return message

    return changed


def runtime_dir() -> Path:
    parent = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not parent.is_absolute():
        raise OSError(SESSION_FAILED)
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError(SESSION_FAILED)
    return ubuntu.private_dir(parent / "paperpull")


def panel_socket() -> socket.socket:
    sock = socket.socket()
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", PORT))
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
            sock.bind(("127.0.0.1", 0))
        sock.listen()
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def activate(path: Path, wait: float = 5) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(0.5)
                sock.connect(str(path))
                sock.sendall(b"show\n")
                return sock.recv(16) == b"ok\n"
        except OSError:
            time.sleep(0.1)
    return False


def page_ready(port: int) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.4)
    try:
        conn.request("GET", "/")
        answer = conn.getresponse()
        if answer.status != 200:
            return False
        page = answer.read(8 * 1024 * 1024)
        return all(mark in page for mark in MARKS)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def dialog(message: str, retry: bool = False) -> bool:
    cmd = ["/usr/bin/zenity", "--title=PaperPull", "--text=" + message]
    cmd += ["--question", "--ok-label=Try again", "--cancel-label=Close"] if retry else ["--error"]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


async def open_panel(url: str, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            opener = await asyncio.create_subprocess_exec(
                "/usr/bin/xdg-open", url, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # Some desktop openers stay alive while the browser is open.
            try:
                code = await asyncio.wait_for(opener.wait(), 5)
            except TimeoutError:
                return
            if code == 0:
                return
        except OSError:
            pass
        # This prompt need not hold the panel open while it shuts down.
        prompt = await asyncio.create_subprocess_exec(
            "/usr/bin/zenity", "--title=PaperPull", "--question", "--ok-label=Try again",
            "--cancel-label=Close", f"--text=Open this address in your browser.\n{url}",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if await prompt.wait():
                return
        finally:
            if prompt.returncode is None:
                prompt.terminate()
                await prompt.wait()


async def serve(sock: socket.socket, path: Path) -> bool:
    install_changed = watch_install(Path(__file__).resolve().parents[1])
    import uvicorn
    import app as panel

    class Server(uvicorn.Server):
        @contextmanager
        def capture_signals(self):
            yield

    port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    stopping = asyncio.Event()
    show = asyncio.Event()
    show.set()

    def install_message():
        message = install_changed()
        if message:
            panel._UPDATE_RESTARTING = True
        return message

    panel._ubuntu_quit = stopping.set
    panel._ubuntu_install_message = install_message
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, stopping.set)

    async def requested(reader, writer):
        try:
            if await asyncio.wait_for(reader.readuntil(b"\n"), 0.5) == b"show\n" \
                    and not stopping.is_set():
                show.set()
                writer.write(b"ok\n")
                await writer.drain()
        except (OSError, ValueError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()

    server = Server(uvicorn.Config(panel.app, access_log=False, log_config=None,
                                   proxy_headers=False, timeout_graceful_shutdown=6))
    async with await asyncio.start_unix_server(requested, path=path, limit=16):
        runner = asyncio.create_task(server.serve(sockets=[sock]))
        opener = None
        try:
            deadline = loop.time() + READY_SECONDS
            while not stopping.is_set() and not runner.done() and loop.time() < deadline:
                if server.started and (install_message() or await asyncio.to_thread(page_ready, port)):
                    break
                await asyncio.sleep(0.1)
            else:
                return stopping.is_set()
            notice_until = None
            while not stopping.is_set() and not runner.done():
                if install_message():
                    if notice_until is None:
                        notice_until = loop.time() + INSTALL_NOTICE_SECONDS
                    if loop.time() >= notice_until and not panel._what_an_exit_would_cut():
                        stopping.set()
                        break
                if show.is_set() and (opener is None or opener.done()):
                    show.clear()
                    opener = asyncio.create_task(open_panel(url, stopping))
                await asyncio.sleep(0.1)
            panel._UPDATE_RESTARTING = True
            deadline = loop.time() + DRAIN_SECONDS
            while panel._what_an_exit_would_cut() and not runner.done() \
                    and (install_message() or loop.time() < deadline):
                await asyncio.sleep(0.1)
            return stopping.is_set()
        finally:
            server.should_exit = True
            if opener is not None:
                opener.cancel()
                await asyncio.gather(opener, return_exceptions=True)
            await asyncio.to_thread(panel._ubuntu_stop_children)
            await runner


def log(state: Path, event: str) -> None:
    try:
        path = state / "launcher.log"
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
        fd = os.open(path, flags | os.O_APPEND | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "ab") as stream:
            info = os.fstat(stream.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if info.st_size >= 4096:
                    stream.truncate(0)
                stream.write((event + "\n").encode())
    except OSError:
        pass


def main() -> int:
    os.umask(0o077)
    if os.getuid() == 0:
        dialog("Open PaperPull from the application menu using your usual Ubuntu account.")
        return 1
    try:
        folder = runtime_dir()
        lock = os.open(folder / "panel.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        dialog(SESSION_FAILED)
        return 1
    with os.fdopen(lock, "rb") as held:
        path = folder / "panel.sock"
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if activate(path):
                return 0
            dialog(BUSY)
            return 1
        try:
            path.unlink(missing_ok=True)
            state = ubuntu.private_dir(ubuntu.xdg("STATE"))
            ubuntu.private_dir(ubuntu.xdg("CONFIG"))
            ubuntu.private_dir(ubuntu.xdg("DATA"))
            ubuntu.private_dir(ubuntu.xdg("DATA") / "apps")
            log(state, "Starting")
            try:
                sock = panel_socket()
            except OSError:
                log(state, "Address unavailable")
                dialog(SESSION_FAILED)
                return 1
            with sock:
                ok = asyncio.run(serve(sock, path))
            log(state, "Stopped" if ok else "Startup failed")
        except Exception:
            ok = False
        finally:
            path.unlink(missing_ok=True)
    if not ok:
        dialog(START_FAILED)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        dialog(START_FAILED)
        sys.exit(1)
