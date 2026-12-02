"""Start the desktop grader.

    python -m app.desktop [--browser] [--data-dir DIR] [--smoke-test] [--no-open [--port N]]

Picks a free port on 127.0.0.1 and a launch token, starts the local API in a thread, and
opens the grader's window on it (pywebview, on Edge WebView2). Closing the window stops
the server. Without WebView2, or with --browser, the default browser opens instead, and
the page offers "Quit". Starting the grader again while it runs brings the running copy
forward instead of starting a second one. While grading runs, the PC is kept awake, and
closing the window asks first.

--no-open is for development: it serves the grader for a browser you open yourself, and
prints the address to open, launch token included. --port picks the port. --memory-keys
keeps keys in memory only (development and demos: Windows Credential Manager is left alone,
and keys are gone when the grader stops).

--smoke-test checks a built app from end to end: it opens the window, waits until the
page has loaded and has reached the API with its token, checks that the API refuses a
request without the token, closes the window, and exits 0 (or 1, with the reason in the
log). Use it with --data-dir and an empty folder, so the real data folder is left alone.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from . import APP_TITLE, VERSION
from .home import Home, prepare
from .instance import Instance, Taken, running

log = logging.getLogger("grader.desktop")

CLOSE_WHILE_GRADING = (
    "Grading is still running. If you close the grader now, it stops; the answers graded so far "
    "are kept, and starting the run again later costs only the rest.\n\nClose the grader anyway?"
)

# The WebView2 runtime's id under EdgeUpdate (Microsoft's documented way to find it).
WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
SMOKE_WAIT = 45.0     # seconds the smoke test waits for the page


def ui_dir() -> Path:
    """The built UI: inside the built app, or frontend/dist-desktop in the source tree."""
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        return Path(frozen) / "ui"
    return Path(__file__).resolve().parents[3] / "frontend" / "dist-desktop"


def has_webview2() -> bool:
    """Whether the WebView2 runtime is installed, for the machine or for this user."""
    try:
        import winreg
    except ImportError:
        return False
    places = [
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
    ]
    for root, path in places:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return True
    return False


def bind_local(port: int = 0) -> socket.socket:
    """A socket on 127.0.0.1, at a port the system picks unless one is given. On Windows
    no other program can bind the same port while it is open (SO_EXCLUSIVEADDRUSE)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", port))
    return sock


class Served:
    """The local API, served by uvicorn in a thread of its own."""

    def __init__(self, app, sock: socket.socket):
        import uvicorn

        config = uvicorn.Config(
            app, log_config=None, log_level="warning", access_log=False,
            loop="asyncio", http="h11", ws="none", lifespan="on", server_header=False,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [sock]},
                                       name="grader-api", daemon=True)

    def start(self, timeout: float = 20.0) -> None:
        self.thread.start()
        deadline = time.monotonic() + timeout
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("The grader's local server did not start.")
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def local_request(port: int, path: str, token: str | None, method: str = "GET") -> int:
    """Ask the local server something, with or without the token: its status code. Never
    through a proxy."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Grader-Token"] = token
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers,
                                 data=b"{}" if method == "POST" else None)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as res:
            return res.status
    except urllib.error.HTTPError as exc:
        return exc.code


def grading_now() -> bool:
    """Whether a run is grading in this process."""
    try:
        from ..grader import runner
    except Exception:
        return False
    return runner.is_running()


class KeepAwake:
    """Keeps the PC from going to sleep while grading runs (the screen may still turn off).
    Windows ties the request to the thread that makes it, so one thread of its own makes
    it, checks every few seconds, and lets go when grading ends or the grader stops."""

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001

    def __init__(self, busy=grading_now, every: float = 5.0):
        self.busy = busy
        self.every = every
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="keep-awake", daemon=True)
        self.awake = False

    def _set(self, awake: bool) -> None:
        if awake == self.awake:
            return
        self.awake = awake
        if os.name != "nt":
            return
        import ctypes

        flags = self.ES_CONTINUOUS | (self.ES_SYSTEM_REQUIRED if awake else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)

    def _loop(self) -> None:
        try:
            while not self.stopping.is_set():
                self._set(bool(self.busy()))
                self.stopping.wait(self.every)
        finally:
            self._set(False)

    def start(self) -> "KeepAwake":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stopping.set()
        self.thread.join(timeout=5)


class WindowFiles:
    """The window's native Open and Save dialogs, for the export (routes: /export/choose and
    /export/save). Called from a worker thread. pywebview's WinForms dialogs run on the thread
    that calls them, and a WinForms dialog needs the window's own (STA) thread, so the call is
    handed to that thread; the dialog is then modal to the window."""

    TYPES = ("CSV files (*.csv)", "All files (*.*)")

    def __init__(self, shown: dict):
        self.shown = shown

    def _on_window_thread(self, window, work):
        try:
            from System import Func, Type
            from webview.platforms.winforms import BrowserView
        except Exception:           # not WinForms: let pywebview handle it
            return work()
        form = BrowserView.instances.get(window.uid)
        if form is None or not form.InvokeRequired:
            return work()
        box: dict = {}

        def run():
            box["out"] = work()

        form.Invoke(Func[Type](run))
        return box.get("out")

    def _dialog(self, kind_name: str, **kwargs):
        import webview

        window = self.shown.get("window")
        if window is None:
            return None
        kind = getattr(webview.FileDialog, kind_name)
        picked = self._on_window_thread(
            window, lambda: window.create_file_dialog(kind, file_types=self.TYPES, **kwargs))
        if isinstance(picked, (list, tuple)):
            picked = picked[0] if picked else None
        return picked or None

    def open_csv(self) -> str | None:
        return self._dialog("OPEN", allow_multiple=False)

    def save_csv(self, folder: str, name: str) -> str | None:
        return self._dialog("SAVE", directory=folder or "", save_filename=name)


def _confirm_close(window) -> bool:
    """Ask before the window closes while grading runs. True: close."""
    if not grading_now():
        return True
    try:
        return bool(window.create_confirmation_dialog(APP_TITLE, CLOSE_WHILE_GRADING))
    except Exception:
        if os.name != "nt":
            return True
        import ctypes

        # MB_OKCANCEL | MB_ICONWARNING; IDOK = 1
        return ctypes.windll.user32.MessageBoxW(None, CLOSE_WHILE_GRADING, APP_TITLE, 0x01 | 0x30) == 1


def _log_to(home: Home) -> None:
    from .keys import ScrubLogs

    handler = logging.handlers.RotatingFileHandler(
        home.logs / "desktop.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(ScrubLogs())      # no key in the log, whatever wrote the line
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    log.setLevel(logging.INFO)


def _say(text: str, quiet: bool) -> None:
    """Tell the person something when there is no window to say it in."""
    log.warning(text)
    if quiet:
        return
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, 0x40)   # MB_ICONINFORMATION
    elif sys.stderr:
        print(text, file=sys.stderr)


def _console(text: str) -> None:
    """A line for the terminal, when the grader was started from one."""
    if sys.stdout:
        print(text, flush=True)


def _bring_forward(home: Home, quiet: bool) -> int:
    info = running(home.root)
    if info:
        try:
            if local_request(info["port"], "/desktop/api/show", info["token"], "POST") == 200:
                _console(f"{APP_TITLE} is already running; it has been brought forward.")
                return 0
        except OSError:
            pass
    _say(f"{APP_TITLE} is already running, but it does not answer. Close it in Task Manager, "
         "then start it again.", quiet)
    return 1


def _window(url: str, home: Home, port: int, token: str, smoke: bool, shown: dict) -> int:
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True                  # CSV exports and templates
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(APP_TITLE, url, width=1280, height=860, min_size=(900, 600),
                                   text_select=True, zoomable=True)
    shown["window"] = window
    if not smoke:
        # Returning False keeps the window open.
        window.events.closing += lambda: _confirm_close(window)
    result = {"code": 0}

    def smoke_check() -> None:
        result["code"] = 1
        try:
            if not window.events.loaded.wait(SMOKE_WAIT):
                log.error("smoke test: the page did not load")
                return
            deadline = time.monotonic() + SMOKE_WAIT
            state = None
            while time.monotonic() < deadline:
                state = window.evaluate_js("window.graderDesktop || null")
                if state and state.get("ready"):
                    break
                if state and state.get("problem"):
                    break
                time.sleep(0.25)
            if not (state and state.get("ready")):
                log.error("smoke test: the page did not reach the API (%s)", (state or {}).get("problem"))
                return
            without = local_request(port, "/grader/api/health", None)
            with_token = local_request(port, "/grader/api/health", token)
            if without != 401 or with_token != 200:
                log.error("smoke test: the lock answered %s without the token and %s with it",
                          without, with_token)
                return
            # The key store loads (nothing is written): its Windows backend and what it needs
            # were bundled.
            from keyring.backends.Windows import WinVaultKeyring

            if WinVaultKeyring.priority <= 0:
                log.error("smoke test: Windows Credential Manager is not available to the grader")
                return
            result["code"] = 0
            log.info("smoke test passed: the page loaded and reached the API with its token; "
                     "a request without the token was refused; the key store loads")
        except Exception:
            log.exception("smoke test failed")
        finally:
            window.destroy()

    webview.start(func=smoke_check if smoke else None, private_mode=False,
                  storage_path=str(home.webview), gui="edgechromium")
    return result["code"]


def _run(args, home: Home, instance: Instance) -> int:
    token = secrets.token_urlsafe(32)
    sock = bind_local(args.port)
    port = sock.getsockname()[1]
    use_window = not (args.browser or args.no_open) and has_webview2()
    if not (args.browser or args.no_open) and not use_window:
        log.warning("WebView2 is not installed; the grader opens in the default browser instead.")
    mode = "window" if use_window else "browser"
    url = f"http://127.0.0.1:{port}/#token={token}"
    quit_requested = threading.Event()
    shown: dict = {}

    def on_show() -> None:
        window = shown.get("window")
        if args.no_open:
            _console(f"Open {url}")
            return
        if window is None:
            webbrowser.open(url)
            return
        window.restore()
        window.show()
        window.on_top = True
        window.on_top = False

    from .server import create_app      # only now: the grader must not be imported before prepare()

    app = create_app(token, port, ui_dir(), mode=mode, data_folder=str(home.root),
                     settings_folder=home.root, on_show=on_show, on_quit=quit_requested.set,
                     files=WindowFiles(shown) if use_window else None)
    served = Served(app, sock)
    served.start()
    awake = KeepAwake().start()
    instance.publish(port, token)
    log.info("%s %s listening on 127.0.0.1:%d (%s)", APP_TITLE, VERSION, port, mode)
    try:
        if use_window:
            _console(f"{APP_TITLE} is open in its own window. Close the window to stop it.")
            return _window(url, home, port, token, args.smoke_test, shown)
        if args.smoke_test:
            log.error("smoke test: WebView2 is needed for the window, and it is not installed")
            return 1
        if args.no_open:
            _console(f"{APP_TITLE} is serving on 127.0.0.1:{port} for a browser you open yourself.")
            _console(f"Open {url}")
        else:
            webbrowser.open(url)
            _console(f"{APP_TITLE} is open in your browser.")
        _console("Choose \"Quit the grader\" on the page, or press Ctrl+C here, to stop it.")
        try:
            while not quit_requested.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        awake.stop()
        served.stop()


def main(argv: list[str] | None = None) -> int:
    # A built app has no console: anything written to stdout or stderr goes nowhere.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    ap = argparse.ArgumentParser(prog="RubricGrader", description=f"{APP_TITLE} {VERSION}: the desktop grader.")
    ap.add_argument("--browser", action="store_true", help="open the default browser instead of the window")
    ap.add_argument("--data-dir", default=None, help=r"the data folder (default: %%LOCALAPPDATA%%\RubricGrader)")
    ap.add_argument("--smoke-test", action="store_true",
                    help="open the window, check that the page reaches the API, close it again")
    ap.add_argument("--no-open", action="store_true",
                    help="development: serve for a browser you open yourself, and print its address")
    ap.add_argument("--port", type=int, default=0, help="development: the port (default: any free one)")
    ap.add_argument("--memory-keys", action="store_true",
                    help="development: keep keys in memory only, not in Windows Credential Manager")
    args = ap.parse_args(argv)
    if args.smoke_test:
        sys.stdout = open(os.devnull, "w")      # no console lines from a check

    home = prepare(args.data_dir)
    _log_to(home)
    if args.memory_keys:
        from . import keys

        keys.use(keys.MemoryKeys())
    log.info("%s %s starting; data folder %s", APP_TITLE, VERSION, home.root)
    instance = Instance(home.root)
    try:
        instance.acquire()
    except Taken:
        return _bring_forward(home, quiet=args.smoke_test)
    try:
        return _run(args, home, instance)
    except Exception:
        log.exception("the grader stopped because of a problem")
        _say(f"{APP_TITLE} could not start. What went wrong is written in {home.logs / 'desktop.log'}.",
             quiet=args.smoke_test)
        return 1
    finally:
        instance.release()
