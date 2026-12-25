"""The running app's private channel: a named pipe on Windows, a Unix socket
on Linux. Both ends prove they can read an owner-only key file first, and
messages are JSON, never pickles."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener

from .store import Paths, write_bytes

LIMIT = 1 << 16


class NotRunning(Exception):
    pass


def address(paths: Paths) -> str:
    if sys.platform == "win32":
        return rf"\\.\pipe\aoa-{paths.tag}"
    # A socket path is limited to about 100 bytes, which a deep home exceeds.
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    folder = runtime if runtime and os.path.isdir(runtime) else str(paths.state)
    return os.path.join(folder, f"aoa-{paths.tag}.sock")


class Server:
    """Start only while holding the app lock: it replaces a dead app's socket."""

    def __init__(self, paths: Paths, handler):
        self.handler = handler
        write_bytes(paths.ipc_key, os.urandom(32))
        self.key = paths.ipc_key.read_bytes()
        where = address(paths)
        if sys.platform != "win32" and os.path.exists(where):
            os.unlink(where)
        self.listener = Listener(where, backlog=8, authkey=self.key)
        threading.Thread(target=self._accept, name="ipc", daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                connection = self.listener.accept()
            except (AuthenticationError, EOFError, ConnectionError):
                continue
            except OSError:
                if self.listener is None or getattr(self.listener, "_listener", None) is None:
                    return
                time.sleep(0.1)
                continue
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection) -> None:
        with connection:
            try:
                message = json.loads(connection.recv_bytes(LIMIT))
                if not isinstance(message, dict) or message.get("cmd") == "lid-event":
                    raise ValueError("not a request")
                answer = self.handler(message)
            except (ValueError, EOFError, OSError) as error:
                answer = {"ok": False, "message": f"bad request: {error}"}
            try:
                connection.send_bytes(json.dumps(answer).encode())
            except OSError:
                pass

    def close(self) -> None:
        try:
            self.listener.close()
        except OSError:
            pass


def ask(paths: Paths, message: dict, timeout: float = 65) -> dict:
    try:
        key = paths.ipc_key.read_bytes()
        connection = Client(address(paths), authkey=key)
    except (OSError, EOFError, AuthenticationError):
        raise NotRunning("AoA is not running") from None
    with connection:
        try:
            connection.send_bytes(json.dumps(message).encode())
            if not connection.poll(timeout):
                return {"ok": False, "message": "AoA did not answer in time; see the log"}
            return json.loads(connection.recv_bytes())
        except (OSError, EOFError, ValueError):
            return {"ok": False, "message": "AoA stopped before it answered; see the log"}
