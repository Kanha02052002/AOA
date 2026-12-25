"""Undoing the journal. The app and the backstop both do it through here,
holding the recovery lock."""

from __future__ import annotations

import time

from .notices import Notices
from .platforms.base import Refused, Waiting
from .store import FileLock, Journal, JournalUnreadable, LockBusy, read_json
from .timing import Session

HUNG_AFTER = 120


def undo_all(platform, journal: Journal, log, roles=None) -> "tuple[list[str], list[str]]":
    """Undo entries, newest first. Returns (failed, waiting) descriptions.
    An entry leaves the journal only once it is undone."""
    failed, waiting = [], []
    for entry in reversed(journal.entries()):
        if roles and entry["role"] not in roles:
            continue
        try:
            platform.undo(entry)
        except Waiting as reason:
            waiting.append(f"{entry['label']}: {reason}")
            if not entry.get("waiting"):
                journal.put({**entry, "waiting": True})
            continue
        except (Refused, OSError, KeyError, ValueError) as error:
            failed.append(f"{entry['label']}: {error}")
            log(f"could not undo {entry['label']}: {error}")
            continue
        journal.remove(entry["key"])
        log(f"undid {entry['label']}")
    return failed, waiting


def dirty(entries: "list[dict]") -> "list[dict]":
    return [e for e in entries if not e.get("waiting")]


def load_session(paths) -> "Session | None":
    """None when there is none; an unreadable one counts as long expired."""
    try:
        raw = read_json(paths.session)
        return None if raw is None else Session.from_json(raw)
    except (OSError, ValueError, KeyError, TypeError):
        return Session(0, 0)


def run_backstop(platform, paths, log, now=time.time) -> int:
    """One pass of the recovery job. It leaves a live app alone unless its
    session is well past its end, which means the app hangs."""
    app = FileLock(paths.app_lock)
    try:
        app.acquire()
        alive = False
    except LockBusy:
        alive = True
    try:
        session = load_session(paths)
        if alive and (session is None or now() < session.ends_at + HUNG_AFTER):
            return 0
        journal = Journal(paths.journal)
        with FileLock(paths.recovery_lock).held(timeout=10):
            entries = journal.entries()
            if session or dirty(entries):
                log("backstop: " + ("the app hangs past the session's end" if alive else "the app is gone") + "; restoring")
            should_sleep = platform.lid_should_sleep(dirty(entries))
            failed, _ = undo_all(platform, journal, log)
            if failed:
                return 1
            paths.session.unlink(missing_ok=True)
        if not alive:
            platform.disarm_backstop(paths)
            if session:
                title, body = "Session interrupted", "AoA stopped unexpectedly. Its changes are undone, and the computer can sleep again."
                Notices(paths.notices, log).add(now(), "problem", title, body)
                platform.notify(title, body, False)
        # A closed laptop whose lid action was just put back does not notice
        # that its lid is already shut.
        if session and should_sleep and platform.lid_closed() and not platform.external_display():
            log("backstop: the lid is closed; sleeping")
            platform.suspend()
        return 0
    except (JournalUnreadable, LockBusy, Refused, OSError) as error:
        log(f"backstop: {error}")
        return 1
    finally:
        app.release()
