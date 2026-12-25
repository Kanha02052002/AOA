"""Files on disk: where they live, atomic owner-only writes, the locks and
the recovery journal."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

LOG_CAP = 1024 * 1024


class Paths:
    def __init__(self, home: "str | os.PathLike | None" = None):
        override = home or os.environ.get("AOA_HOME")
        if override:
            self.state = self.config_dir = Path(override).absolute()
        elif sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
            self.state = self.config_dir = Path(base) / "AoA"
        else:
            self.state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "aoa"
            self.config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "aoa"
        self.overridden = bool(override)
        self.config = self.config_dir / "config.json"
        self.session = self.state / "session.json"
        self.journal = self.state / "journal.json"
        self.notices = self.state / "notifications.json"
        self.app_lock = self.state / "app.lock"
        self.recovery_lock = self.state / "recovery.lock"
        self.ipc_key = self.state / "ipc.key"
        self.log = self.state / "aoa.log"

    @property
    def tag(self) -> str:
        """Names the pipe, socket and backstop, so two homes never collide."""
        return hashlib.sha256(os.path.normcase(str(self.state)).encode()).hexdigest()[:12]

    def ensure(self) -> "Paths":
        for folder in {self.state, self.config_dir}:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self


def write_bytes(path: Path, data: bytes) -> None:
    """Replace `path` in one step. mkstemp makes the file 0600."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows refuses while a reader or a virus scanner has it open.
                if sys.platform != "win32" or attempt == 19:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: Path, value) -> None:
    write_bytes(path, (json.dumps(value, indent=2) + "\n").encode())


def read_json(path: Path):
    """None when the file does not exist. Raises OSError or ValueError."""
    for attempt in range(20):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except PermissionError:
            # Windows refuses for a moment while another process replaces it.
            if sys.platform != "win32" or attempt == 19:
                raise
            time.sleep(0.05)


class LockBusy(Exception):
    pass


class FileLock:
    """An exclusive lock the OS drops when its holder dies."""

    def __init__(self, path: Path):
        self.path, self._fd = path, None

    def acquire(self, timeout: float = 0) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fd = fd
                return
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise LockBusy(str(self.path)) from None
                time.sleep(0.05)

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    @contextmanager
    def held(self, timeout: float = 0):
        self.acquire(timeout)
        try:
            yield self
        finally:
            self.release()


class JournalUnreadable(Exception):
    pass


class Journal:
    """Every change that outlives the process, written before it is made.

    An entry is a dict with a unique `key`, a `kind` the platform can undo, a
    `role` (`awake`, `low-power` or `lid`) and a `label` for people. Always
    read from disk: the app and the backstop take turns under the recovery
    lock."""

    def __init__(self, path: Path):
        self.path = path

    def entries(self) -> "list[dict]":
        try:
            raw = read_json(self.path)
        except (OSError, ValueError) as error:
            raise JournalUnreadable(f"{self.path} cannot be read: {error}") from None
        if raw is None:
            return []
        if not isinstance(raw, list) or any(
            not isinstance(e, dict) or not all(isinstance(e.get(k), str) for k in ("key", "kind", "role", "label")) for e in raw
        ):
            raise JournalUnreadable(f"{self.path} is not a journal")
        return raw

    def put(self, *new: dict) -> None:
        keys = {e["key"] for e in new}
        self._write([e for e in self.entries() if e["key"] not in keys] + list(new))

    def remove(self, key: str) -> None:
        self._write([e for e in self.entries() if e["key"] != key])

    def _write(self, entries: "list[dict]") -> None:
        if entries:
            write_json(self.path, entries)
        else:
            self.path.unlink(missing_ok=True)


class Log:
    def __init__(self, path: Path, echo: bool = False):
        self.path, self.echo = path, echo

    def __call__(self, message: str) -> None:
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + message
        if self.echo and sys.stderr:
            print(line, file=sys.stderr, flush=True)
        try:
            if self.path.exists() and self.path.stat().st_size > LOG_CAP:
                os.replace(self.path, self.path.with_name(self.path.name + ".1"))
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass  # A full disk must not stop a restore.
