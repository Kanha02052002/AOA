"""The session engine. One thread owns all state: requests and lid events
arrive through a queue, and `tick` does the timed work."""

from __future__ import annotations

import queue
import threading
import time

from . import rules, timing
from .config import Config
from .notices import KINDS, Notices
from .platforms.base import Hold, Platform, Refused
from .platforms.base import command as own_command
from .recovery import dirty, undo_all
from .store import FileLock, Journal, JournalUnreadable, LockBusy, Log, Paths, read_json, write_json

DEBOUNCE = 2
READ_EVERY = 30
READ_EVERY_LID_CLOSED = 5
BATTERY_WARNING = 5  # Percentage points above the end floor.

REASONS = {
    "timer": "Time is up.",
    "user": "You ended the session.",
    "quit": "AoA quit.",
    "battery": "The battery fell below the end floor.",
    "battery-unreadable": "The battery level could not be read.",
    "heat": "The computer reached its critical temperature.",
}
ERRORS = (Refused, OSError, ValueError, KeyError, JournalUnreadable, LockBusy)


class Failure(Exception):
    """A request that did not work; the message goes back to the caller."""


class Engine:
    def __init__(self, platform: Platform, paths: Paths, log: Log, clock=time.time, mono=time.monotonic, allow_lid_simulation=False):
        self.platform, self.paths, self.log = platform, paths, log
        self.clock, self.mono = clock, mono
        self.allow_lid_simulation = allow_lid_simulation
        self.journal = Journal(paths.journal)
        self.recovery = FileLock(paths.recovery_lock)
        self.deliver = platform.notify  # The tray replaces this where it can do better.
        self.notices = Notices(paths.notices, log)
        self.on_change = lambda: None
        self.config = Config()
        self.session: "timing.Session | None" = None
        self.battery = rules.Battery()
        self.heat_reported = False
        self.warnings: "dict[str, str]" = {}
        self.quitting = False
        self._queue: "queue.Queue" = queue.Queue()
        self._thread: "threading.Thread | None" = None
        self._mono_end = 0.0
        self._holds: "dict[str, Hold]" = {}
        self._low_power: "str | None" = None
        self._heat = rules.Heat()
        self._misses = 0
        self._reminded = False
        self._battery_warned = False
        self._backstop_armed = False
        self._restore_due: "float | None" = None
        self._next_read = 0.0
        self._lid_raw = False  # what the switch says
        self._lid_closed = False  # what the session acts on
        self._lid_due: "float | None" = None

    # Thread and requests

    def run_in_thread(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="engine", daemon=True)
        self._thread.start()

    def request(self, message: dict, timeout: float = 60) -> dict:
        """Called from other threads. Waits for the answer."""
        reply: "queue.Queue" = queue.Queue(1)
        self._queue.put((message, reply))
        try:
            return reply.get(timeout=timeout)
        except queue.Empty:
            return {"ok": False, "message": "AoA did not answer in time; see the log"}

    def join(self, timeout: "float | None" = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _loop(self) -> None:
        while not self.quitting:
            due = self.next_due()
            try:
                message, reply = self._queue.get(timeout=None if due is None else max(due - self.mono(), 0))
            except queue.Empty:
                message = reply = None
            if message:
                answer = self.handle(message)
                if reply:
                    reply.put(answer)
            if not self.quitting:
                try:
                    self.tick()
                except Exception as error:  # Never leave the machine held awake by a dead loop.
                    self.log(f"internal error: {error!r}")
                    self._next_read = self.mono() + READ_EVERY

    def next_due(self) -> "float | None":
        now, due = self.mono(), []
        if self.session:
            left = self.remaining()
            due.append(now + left)
            if not self._reminded and left > self.config.remind_before:
                due.append(now + left - self.config.remind_before)
            due.append(self._next_read)
            if self._lid_due is not None:
                due.append(self._lid_due)
        if self._restore_due is not None:
            due.append(self._restore_due)
        return min(due) if due else None

    def handle(self, message: dict) -> dict:
        command, extra = message.get("cmd"), {}
        try:
            if command == "start":
                text = self.start(timing.length_from_json(message["seconds"]))
            elif command == "extend":
                text = self.extend(timing.length_from_json(message["seconds"]))
            elif command == "end":
                text = self.end("user")
            elif command == "status":
                text = self.status_line()
            elif command == "set":
                text = self.set_config(message["name"], message["value"])
            elif command == "autostart":
                text = self.set_autostart(message["on"])
            elif command == "activity":
                text, extra = "", {"items": list(self.notices.items)}
                if message.get("read"):
                    self.notices.mark_read()
            elif command == "activity-clear":
                self.notices.clear()
                text, extra = "cleared", {"items": []}
            elif command == "notify-test":
                self.deliver("Notifications work", "This is how AoA will reach you.", self.config.notify_sound)
                text = "test sent"
            elif command == "recover":
                text = self.recover(bool(message.get("discard")))
            elif command == "quit":
                text = self.quit()
            elif command == "lid":
                text = self.simulate_lid(message.get("state"))
            elif command == "lid-event":
                self.lid_event(message["closed"])
                text = ""
            else:
                raise Failure(f"unknown command {command!r}")
            return {"ok": True, "message": text, "status": self.status(), **extra}
        except Failure as error:
            return {"ok": False, "message": str(error), "status": self.status()}
        except (KeyError, TypeError, ValueError) as error:
            return {"ok": False, "message": f"bad request: {error}", "status": self.status()}
        except Exception as error:
            self.log(f"internal error in {command}: {error!r}")
            return {"ok": False, "message": f"internal error: {error}", "status": self.status()}

    # Startup and settings

    def startup(self) -> None:
        """Clean up after a crash. A session never survives the app: the OS
        dropped its hold when the app died, so there is nothing to resume."""
        self.load_config()
        interrupted = self.paths.session.exists()
        if interrupted:
            self.log("the last session was cut short; restoring")
        restored = self._restore()
        if interrupted:
            self._tell("problem", "Session interrupted", "The last session was cut short. " + ("Its changes are undone." if restored else "Some changes are not undone yet."))
        self.heat_reported = self.platform.temperature() is not None
        self.platform.watch_lid(lambda closed: self._queue.put(({"cmd": "lid-event", "closed": closed}, None)))

    def load_config(self) -> None:
        try:
            raw = read_json(self.paths.config)
        except (OSError, ValueError) as error:
            self._warn("config", f"config.json cannot be read, so the defaults apply: {error}")
            self.config = Config()
            return
        self.config, problems = Config.from_json(raw if raw is not None else {})
        self._warn("config", "; ".join(problems))
        for problem in problems:
            self.log(problem)

    def set_config(self, name: str, value) -> str:
        if self.warnings.get("config", "").startswith("config.json cannot be read"):
            raise Failure("config.json cannot be read, and saving would replace it; fix or remove the file first")
        updated, _ = Config.from_json(self.config.to_json())
        try:
            updated.set(name, value)
            write_json(self.paths.config, updated.to_json())
        except (ValueError, OSError) as error:
            raise Failure(str(error)) from None
        self.config = updated
        self._warn("config", "")
        if self.session:
            if name == "keep_screen_on":
                try:
                    self._hold_awake()
                except ERRORS as error:
                    raise Failure(f"saved, but the running session could not change: {error}") from None
            if name == "remind_before":
                self._reminded = self._too_late_to_remind()
            self._next_read = self.mono()
        self.on_change()
        return f"{name} = {getattr(updated, name)}"

    def set_autostart(self, on) -> str:
        if not isinstance(on, bool):
            raise Failure("autostart must be true or false")
        try:
            self.platform.set_autostart(on, own_command("run"))
        except (Refused, OSError) as error:
            raise Failure(f"start at sign-in could not be changed: {error}") from None
        self.on_change()
        return "AoA starts at sign-in" if on else "AoA does not start at sign-in"

    def _tell(self, kind: str, title: str, body: str, popup: bool = True) -> None:
        """Add to the history and, unless that kind is off, show a pop-up."""
        popup = popup and getattr(self.config, KINDS[kind])
        self.notices.add(self.clock(), kind, title, body, read=not popup)
        if popup:
            self.deliver(title, body, self.config.notify_sound)

    def _too_late_to_remind(self) -> bool:
        return not self.config.remind_before or self.remaining() <= self.config.remind_before

    # Sessions

    def remaining(self) -> float:
        """The shorter of the wall clock's and the steady clock's answer, so
        setting the clock back never lengthens a session."""
        session = self.session  # The tray asks from another thread; read it once.
        if not session:
            return 0
        return max(min(session.ends_at - self.clock(), self._mono_end - self.mono()), 0)

    def start(self, seconds: float) -> str:
        if self.session:
            raise Failure("a session is already running; use extend")
        if seconds <= 0:
            raise Failure("the duration must be positive")
        if self.paths.config.exists():
            self.load_config()
        self.battery, self._misses, self._heat = self.platform.battery(), 0, rules.Heat()
        if rules.end_reason(self.battery, 0, rules.NOMINAL, self.config):
            raise Failure(f"the battery is at {self.battery.percent}%, below the {self.config.end_floor}% end floor; plug in first")
        if not self._restore():
            raise Failure("an earlier change is not undone yet: " + self.warnings.get("restore", "see the log"))
        for key in ("awake", "lid", "low-power", "backstop"):
            self._warn(key, "")
        self._backstop_armed = False
        try:
            self.platform.arm_backstop(self.paths)
            self._backstop_armed = True
        except (Refused, OSError) as error:
            self.log(f"backstop not armed: {error}")
            if self.platform.backstop_required:
                raise Failure(f"the recovery job could not be set up, so nothing started: {error}") from None
            self._warn("backstop", "No recovery job, so lid close will not mute audio or freeze apps.")
        session = timing.new_session(self.clock(), seconds, self.config.max_duration)
        try:
            write_json(self.paths.session, session.to_json())
            self.session = session
            self._mono_end = self.mono() + session.ends_at - session.started_at
            self._hold_awake()
            self._change(self.platform.plan_awake)
        except ERRORS as error:
            self.log(f"start failed: {error}")
            self._release_holds()
            self.session = None
            self._restore()
            raise Failure(f"could not keep the computer awake: {error}") from None
        self._reminded, self._battery_warned = self._too_late_to_remind(), False
        self._low_power, self._lid_closed, self._lid_due = None, False, None
        self._next_read = self.mono()
        self._warn("awake", " ".join(self.platform.awake_warnings(self.battery.on_ac)))
        if self._lid_raw:
            self._lid_due = self.mono()
        until = "you end it" if session.endless else timing.format_end(session.ends_at, session.started_at)
        self.log(f"session started until {until}")
        self._tell("session", "Session started", f"Awake until {until}.", popup=False)
        self.on_change()
        return self.status_line()

    def extend(self, seconds: float) -> str:
        if not self.session or self.remaining() <= 0:
            raise Failure("no session is running")
        if seconds <= 0:
            raise Failure("the duration must be positive")
        if self.session.endless:
            raise Failure("the session already has no time limit")
        updated = timing.extended(self.session, seconds, self.clock(), self.config.max_duration)
        added = updated.ends_at - self.session.ends_at
        if added < 1:
            raise Failure("the session is already as long as a session can be")
        try:
            write_json(self.paths.session, updated.to_json())
        except OSError as error:
            raise Failure(f"the session could not be saved: {error}") from None
        self.session = updated
        self._mono_end += added
        self._reminded = self._too_late_to_remind()
        self.log("session extended " + ("with no time limit" if updated.endless else f"by {timing.format_remaining(added)}"))
        self.on_change()
        return self.status_line()

    def end(self, reason: str) -> str:
        if not self.session:
            raise Failure("no session is running")
        self.log(f"session ending: {reason}")
        # Holds go first and need no lock or disk, so a failed restore never
        # keeps the computer awake past the end.
        self.session = None
        self._lid_due = None
        closed = self._lid_closed or (self._lid_raw and not self.platform.external_display())
        self._lid_closed = False
        should_sleep = False
        if closed and reason not in ("user", "quit"):
            try:
                should_sleep = self.platform.lid_should_sleep(self.journal.entries())
            except ERRORS as error:
                self.log(f"cannot tell whether the lid should sleep: {error}")
        self._release_holds()
        restored = self._restore()
        self._low_power = None
        for key in ("awake", "low-power", "lid", "backstop"):
            self._warn(key, "")
        body = REASONS[reason] + ("" if restored else " Not every change is undone yet.")
        self._tell("session" if restored else "problem", "Session ended", body, popup=reason != "user" or not restored)
        self.on_change()
        if should_sleep:
            self.log("the lid is closed; sleeping")
            try:
                self.platform.suspend()
            except (Refused, OSError) as error:
                self.log(f"could not sleep: {error}")
        if not restored:
            raise Failure("the session ended, but not every change is undone yet: " + self.warnings.get("restore", "see the log"))
        return "the session ended"

    def quit(self) -> str:
        if self.session:
            self.end("quit")
        elif not self._restore():
            raise Failure("not quitting while a change is not undone: " + self.warnings.get("restore", "see the log"))
        self.platform.unwatch_lid()
        self.quitting = True
        self.log("quit")
        self.on_change()
        return "AoA quit"

    def recover(self, discard: bool) -> str:
        if self.session:
            raise Failure("a session is running; end it first")
        if self._restore() and not discard:
            waiting = self.status()["pending"]
            return "waiting: " + "; ".join(waiting) if waiting else "nothing left to undo"
        if discard:
            try:
                with self.recovery.held(timeout=5):
                    for entry in self._entries_or_none() or []:
                        self.log(f"discarded {entry['label']}")
                    if self.paths.journal.exists():
                        kept = self.paths.journal.with_name(f"journal.json.discarded-{int(self.clock())}")
                        self.paths.journal.replace(kept)
                        self._restore_done()
                        return f"dropped the journal; a copy is in {kept}"
            except (LockBusy, OSError) as error:
                raise Failure(f"could not drop the journal: {error}") from None
            return "nothing left to undo"
        raise Failure(self.warnings.get("restore", "see the log"))

    # Timed work

    def tick(self) -> None:
        now = self.mono()
        if self._restore_due is not None and now >= self._restore_due and not self.session:
            self._restore()
            self.on_change()
        if not self.session:
            return
        if self.remaining() <= 0:
            self._end_quietly("timer")
            return
        if not self._reminded and self._too_late_to_remind():
            self._reminded = True
            left = timing.format_remaining(self.remaining() + 30)
            self._tell("session", f"{left} left", f"The session ends at {timing.format_end(self.session.ends_at, self.clock())}. Open AoA to add time.")
        if self._lid_due is not None and now >= self._lid_due:
            self._lid_due = None
            self._settle_lid()
        if self.session and now >= self._next_read:
            self._read()

    def _end_quietly(self, reason: str) -> None:
        try:
            self.end(reason)
        except Failure as error:
            self.log(str(error))

    def _read(self) -> None:
        self._next_read = self.mono() + (READ_EVERY_LID_CLOSED if self._lid_raw else READ_EVERY)
        self.battery = self.platform.battery()
        unreadable = self.battery.present and self.battery.percent is None
        self._misses = self._misses + 1 if unreadable else 0
        thermal = self._heat.read(self.platform.temperature() if self.config.thermal_rules else None, self.config)
        reason = rules.end_reason(self.battery, self._misses, thermal, self.config)
        if reason:
            self._end_quietly(reason)
            return
        self._warn_battery()
        self._check_awake()
        # A display unplugged from a closed laptop turns a desk into a bag.
        if self._lid_raw and not self._lid_closed and self._lid_due is None:
            self._settle_lid()
        # An undo that failed or had to wait when the lid opened.
        if not self._lid_closed and any(e["role"] == "lid" for e in self._entries_or_none() or []):
            if self._undo_roles("lid"):
                self._warn("lid", "")
        self._apply_low_power(thermal)

    def _warn_battery(self) -> None:
        """Once per discharge, before the end floor cuts the session short."""
        floor, level = self.config.end_floor, self.battery.percent
        if self.battery.on_ac or not floor or level is None:
            self._battery_warned = False
        elif level <= floor + BATTERY_WARNING and not self._battery_warned:
            self._battery_warned = True
            self._tell("power", f"Battery at {level}%", f"The session ends below {floor}%. Plug in to keep it going.")

    def _check_awake(self) -> None:
        """Another program, or a switch to another power plan, can undo what
        keeps the computer awake. Put it back, and say so if that fails."""
        try:
            if not self._holds["awake"].alive():
                self.log("the hold was lost; taking it again")
                self._hold_awake()
            self._change(self.platform.plan_awake)
            warnings = self.platform.awake_warnings(self.battery.on_ac)
            self._warn("awake", " ".join(warnings))
        except ERRORS as error:
            if "Sleep is not held" not in self.warnings.get("awake", ""):
                self._tell("problem", "Sleep is not held", str(error))
            self._warn("awake", f"Sleep is not held: {error}")

    def _apply_low_power(self, thermal: int) -> None:
        cause = rules.low_power_cause(self.battery, thermal, self._heat.hot, self._lid_closed, self.config)
        was, hold = self._low_power, self._holds.get("low-power")
        if cause and (not was or (hold and not hold.alive())):
            try:
                self._change(self.platform.plan_low_power)
                hold = self.platform.hold_low_power()
                if hold:
                    self._holds["low-power"] = hold
            except ERRORS as error:
                if "low-power" not in self.warnings:
                    self.log(f"low power mode unavailable: {error}")
                self._warn("low-power", f"Low power mode could not be turned on: {error}")
                return
            self._warn("low-power", "")
            self.log(f"low power mode on ({cause})")
            if cause == "battery":
                self._tell("power", "Low power mode on", f"The battery is at {self.battery.percent}%, below the {self.config.low_power_floor}% floor.")
            elif cause == "heat":
                self._tell("power", "Low power mode on", f"The computer is hot ({rules.THERMAL_NAMES[thermal]}).")
        elif not cause and was:
            self._release_hold("low-power")
            if not self._undo_roles("low-power"):
                return
            self.log("low power mode off")
            if was != "lid":
                self._tell("power", "Low power mode off", "The battery and temperature are back in range.")
        self._low_power = cause

    # Lid

    def lid_event(self, closed: bool) -> None:
        if closed == self._lid_raw:
            return
        self._lid_raw = closed
        if self.session:
            self._lid_due = self.mono() + DEBOUNCE

    def simulate_lid(self, state) -> str:
        if not self.allow_lid_simulation:
            raise Failure("start AoA with `aoa run --simulate-lid` to use this")
        if state not in ("closed", "open"):
            raise Failure("use closed or open")
        self.lid_event(state == "closed")
        return f"lid {state}"

    def _settle_lid(self) -> None:
        """Act on the lid once it has stopped moving. Closed on an external
        display the computer is in use at a desk, so that is not a close; one
        already treated as closed stays closed until it opens."""
        if self._lid_raw and not self._lid_closed:
            if self.platform.external_display():
                self._next_read = min(self._next_read, self.mono() + READ_EVERY_LID_CLOSED)
                return
            self._lid_closed = True
            self._lid_actions()
        elif not self._lid_raw and self._lid_closed:
            self._lid_closed = False
            self.log("lid opened")
            self._undo_roles("lid")
        self._next_read = self.mono()
        self.on_change()

    def _lid_actions(self) -> None:
        self.log("lid closed")
        problems = []

        def attempt(what: str, action) -> None:
            try:
                action()
            except ERRORS as error:
                self.log(f"{what} failed: {error}")
                problems.append(f"{what} failed: {error}")

        if self.config.lock_on_lid_close:
            attempt("Locking the screen", self.platform.lock_screen)
        if self._backstop_armed:
            if self.config.mute_on_lid_close:
                attempt("Muting audio", lambda: self._change(self.platform.plan_mute))
            if self.config.freeze_list:
                attempt("Freezing apps", lambda: self._change(lambda: self.platform.plan_freeze(self.config.freeze_list)))
        self._warn("lid", " ".join(problems))

    # Changes and undo

    def _hold_awake(self) -> None:
        """Take the new hold before dropping the old one, so there is no gap."""
        new = self.platform.hold_awake(self.config.keep_screen_on)
        old = self._holds.get("awake")
        self._holds["awake"] = new
        if old:
            old.release()

    def _release_hold(self, name: str) -> None:
        hold = self._holds.pop(name, None)
        if hold:
            try:
                hold.release()
            except (Refused, OSError) as error:
                self.log(f"could not release the {name} hold: {error}")

    def _release_holds(self) -> None:
        for name in list(self._holds):
            self._release_hold(name)

    def _change(self, plan) -> None:
        """Journal each planned change, then make it. One that fails is
        undone at once and does not stop the others."""
        errors = []
        with self.recovery.held(timeout=5):
            entries = plan()
            if not entries:
                return
            self.journal.put(*entries)
            for entry in entries:
                try:
                    self.platform.apply(entry)
                    self.log(f"changed {entry['label']}")
                except (Refused, OSError) as error:
                    errors.append(f"{entry['label']}: {error}")
                    try:
                        self.platform.undo(entry)
                        self.journal.remove(entry["key"])
                    except ERRORS as second:
                        self.log(f"could not take back {entry['label']}: {second}")
        if errors:
            raise Refused("; ".join(errors))

    def _undo_roles(self, *roles: str) -> bool:
        try:
            with self.recovery.held(timeout=5):
                failed, _ = undo_all(self.platform, self.journal, self.log, roles)
        except ERRORS as error:
            failed = [str(error)]
        if failed:
            self._warn("lid", "Not undone yet: " + "; ".join(failed))
        return not failed

    def _restore(self) -> bool:
        """Undo everything outside a session. A failure is retried until it
        works, with the backstop left armed behind it."""
        waiting = []
        try:
            with self.recovery.held(timeout=5):
                failed, waiting = undo_all(self.platform, self.journal, self.log)
                if not failed:
                    self.paths.session.unlink(missing_ok=True)
        except ERRORS as error:
            failed = [str(error)]
        if failed:
            self._warn("restore", "Not undone yet: " + "; ".join(failed))
            self._restore_due = self.mono() + READ_EVERY
            return False
        self._restore_done()
        if waiting:
            self._restore_due = self.mono() + READ_EVERY
        return True

    def _restore_done(self) -> None:
        self._warn("restore", "")
        self._restore_due = None
        try:
            self.platform.disarm_backstop(self.paths)
        except (Refused, OSError) as error:
            self.log(f"could not remove the recovery job: {error}")
        self._backstop_armed = False

    # Status

    def _warn(self, key: str, text: str) -> None:
        if text:
            self.warnings[key] = text
        else:
            self.warnings.pop(key, None)

    def _entries_or_none(self) -> "list[dict] | None":
        try:
            return self.journal.entries()
        except JournalUnreadable:
            return None

    def status_line(self) -> str:
        if not self.session:
            return "no session is running"
        now = self.clock()
        if self.session.endless:
            line = f"running with no time limit ({timing.format_remaining(now - self.session.started_at)} so far)"
        else:
            line = f"running until {timing.format_end(self.session.ends_at, now)} ({timing.format_remaining(self.remaining())} left)"
        return line + "".join(f"\nwarning: {w}" for w in self.warnings.values())

    def status(self) -> dict:
        entries = self._entries_or_none() or []
        session = self.session  # The tray asks from another thread; read it once.
        timed = None if session and session.endless else session
        return {
            "running": session is not None,
            "endless": bool(session and session.endless),  # Then the next three that say when are null.
            "ends_at": timed.ends_at if timed else None,
            "length": timed.ends_at - timed.started_at if timed else None,
            "remaining": None if session and not timed else self.remaining(),
            "elapsed": max(self.clock() - session.started_at, 0) if session else 0,
            "unread": self.notices.unread,
            "latest": self.notices.items[-1] if self.notices.items else None,
            "lid_closed": self._lid_raw,
            "low_power": self._low_power,
            "battery": self.battery.percent,
            "on_ac": self.battery.on_ac,
            "warnings": list(self.warnings.values()),
            "changed": [e["label"] for e in dirty(entries)],
            "pending": [e["label"] for e in entries if e.get("waiting")],
            "autostart": self.platform.autostart(),
            "heat_reported": self.heat_reported,
            "config": self.config.to_json(),
        }
