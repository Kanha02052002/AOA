"""The resident app: one engine, the command channel and, where the desktop
has one, a tray icon."""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
import time

from . import ipc
from .engine import Engine
from .platforms.base import Refused, command
from .store import FileLock, LockBusy, Log, Paths

LAUNCH_TIMEOUT = 20


class App:
    def __init__(self, platform, paths: Paths, echo: bool, simulate_lid: bool):
        self.platform, self.paths = platform, paths
        self.log = Log(paths.log, echo)
        self.engine = Engine(platform, paths, self.log, allow_lid_simulation=simulate_lid)
        self.tray = None
        self._panel: "subprocess.Popen | None" = None

    def run(self, headless: bool) -> int:
        lock = FileLock(self.paths.app_lock)
        try:
            # The backstop holds this lock for as long as one pass takes.
            lock.acquire(timeout=0 if is_running(self.paths) else 12)
        except LockBusy:
            print("AoA is already running", file=sys.stderr)
            return 1
        try:
            self.engine.startup()
            self.engine.run_in_thread()
            server = ipc.Server(self.paths, self.engine.request)
            for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), self._signalled)
            if not headless:
                self._start_tray()
            self.log(f"running ({'tray' if self.tray else 'headless'})")
            if self.tray:
                self.tray.run()
            while not self.engine.quitting:
                time.sleep(0.5)
            # The thread answering the quit request ends with this process.
            time.sleep(0.3)
            server.close()
            return 0
        finally:
            lock.release()

    def _start_tray(self) -> None:
        try:
            if sys.platform == "win32":
                from .tray_windows import Tray

                self.tray = Tray(self)
                self.engine.notify = self.tray.balloon
            else:
                from .tray_linux import Tray, Unavailable

                try:
                    self.tray = Tray(self)
                except Unavailable as error:
                    self.log(f"no tray icon ({error}); use the aoa command or `aoa panel`")
                    return
        except OSError as error:
            self.log(f"no tray icon: {error}")
            return
        self.engine.on_change = self.tray.refresh

    def _signalled(self, *_):
        threading.Thread(target=self._stop, daemon=True).start()

    def _stop(self) -> None:
        answer = self.ask({"cmd": "quit"})
        if not answer["ok"]:
            # Told to stop, so stop: the armed backstop finishes the undo.
            self.log("stopping with a change not undone; the recovery job takes over")
            self.engine.quitting = True
            self.engine.on_change()

    # What the tray calls

    def ask(self, message: dict) -> dict:
        return self.engine.request(message)

    def status(self) -> dict:
        return self.engine.status()

    def quitting(self) -> bool:
        return self.engine.quitting

    def autostart(self) -> bool:
        return self.platform.autostart()

    def act(self, action: tuple) -> None:
        """Off the UI thread, so a slow start never freezes the menu."""
        threading.Thread(target=self._act, args=action, daemon=True).start()

    def _act(self, kind: str, value=None) -> None:
        if kind == "panel":
            self.open_panel()
        elif kind == "autostart":
            try:
                self.platform.set_autostart(value, command("run"))
            except (Refused, OSError) as error:
                self.engine.notify("AoA", f"Start at sign-in could not be changed: {error}")
            self.engine.on_change()
        elif kind == "request":
            answer = self.ask(value)
            if not answer["ok"]:
                self.engine.notify("AoA", answer["message"])

    def open_panel(self) -> None:
        if self._panel is None or self._panel.poll() is not None:
            self._panel = spawn(command("panel", *home_arguments(self.paths)))


def home_arguments(paths: Paths) -> "list[str]":
    return ["--home", str(paths.state)] if paths.overridden else []


def is_running(paths: Paths) -> bool:
    try:
        ipc.ask(paths, {"cmd": "status"}, timeout=5)
        return True
    except ipc.NotRunning:
        return False


def spawn(arguments: "list[str]") -> subprocess.Popen:
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform != "win32":
        return subprocess.Popen(arguments, start_new_session=True, **quiet)
    detached = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Leave the terminal's job object, or closing the terminal can end AoA too.
        return subprocess.Popen(arguments, creationflags=detached | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except PermissionError:
        return subprocess.Popen(arguments, creationflags=detached, **quiet)


def ensure_running(paths: Paths) -> None:
    """Start the app in the background if it is not up. Raises NotRunning."""
    if is_running(paths):
        return
    process = spawn(command("run", *home_arguments(paths)))
    deadline = time.monotonic() + LAUNCH_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(0.15)
        if is_running(paths):
            return
        if process.poll() is not None:
            break
    raise ipc.NotRunning(f"AoA did not start; see {paths.log}")
