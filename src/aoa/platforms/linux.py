"""Linux: systemd-logind inhibitors, power-profiles-daemon, PulseAudio or
PipeWire, and signals. Nothing here runs as root."""

from __future__ import annotations

import glob
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

from ..rules import Battery
from .base import Hold, Platform, Refused, Waiting, command, freezable, package_dir

LOGIN1 = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
INTERNAL_CONNECTORS = ("eDP", "LVDS", "DSI")
LID_POLL = 2


def run(arguments: "list[str]", what: str, timeout: float = 10) -> str:
    try:
        done = subprocess.run(arguments, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    except FileNotFoundError:
        raise Refused(f"{what}: {arguments[0]} is not installed") from None
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"{what}: {error}") from None
    if done.returncode:
        raise Refused(f"{what}: {(done.stderr or done.stdout).strip() or done.returncode}")
    return done.stdout.strip()


class PipeHold(Hold):
    """A lock held by `<holder> cat`. cat only starts once the holder has the
    lock, so an echoed byte proves it. Its stdin is a pipe from this process:
    if AoA dies, however it dies, cat reads the end of the pipe and exits,
    and the lock goes with it."""

    def __init__(self, holder: "list[str]", what: str, timeout: float = 10):
        try:
            self.process = subprocess.Popen(
                [*holder, "cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, start_new_session=True
            )
        except OSError as error:
            raise Refused(f"{what}: {error}") from None
        try:
            self.process.stdin.write(b".")
            ready, _, _ = select.select([self.process.stdout], [], [], timeout)
            if ready and self.process.stdout.read(1) == b".":
                return
        except OSError:
            pass  # It exited before reading; its stderr says why.
        try:
            self.process.wait(1)
            reason = self.process.stderr.read().decode(errors="replace").strip() or f"exit code {self.process.returncode}"
        except subprocess.TimeoutExpired:
            reason = "no answer in time"
        self.release()
        raise Refused(f"{what}: {reason}")

    def alive(self) -> bool:
        return self.process.poll() is None

    def release(self) -> None:
        self._close()
        self.process.stderr.close()

    def _close(self) -> None:
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            # The group: a killed systemd-inhibit alone would leave cat behind.
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(5)


class ScreenHold(Hold):
    """org.freedesktop.ScreenSaver.Inhibit, which GNOME, KDE, Xfce and others
    serve. The desktop drops it when this connection closes."""

    def __init__(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            raise Refused("keeping the screen on needs PyGObject (python3-gi)") from None
        self._glib, self._gio, self.cookie = GLib, Gio, None
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self.cookie = self._ask("Inhibit", GLib.Variant("(ss)", ("AoA", "Keep-awake session")), "(u)")[0]
        except GLib.Error as error:
            raise Refused(f"the desktop refused to keep the screen on: {error.message}") from None

    def _ask(self, method, arguments, reply):
        kind = self._glib.VariantType(reply) if reply else None
        name = "org.freedesktop.ScreenSaver"
        return self.bus.call_sync(name, "/org/freedesktop/ScreenSaver", name, method, arguments, kind, self._gio.DBusCallFlags.NONE, 5000, None)

    def release(self) -> None:
        if self.cookie is not None:
            try:
                self._ask("UnInhibit", self._glib.Variant("(u)", (self.cookie,)), None)
            except self._glib.Error:
                pass
            self.cookie = None


class Holds(Hold):
    def __init__(self, *holds: Hold):
        self.holds = holds

    def alive(self) -> bool:
        return all(h.alive() for h in self.holds)

    def release(self) -> None:
        for hold in self.holds:
            hold.release()


def read(path) -> "str | None":
    try:
        return Path(path).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def boot_id() -> str:
    return read("/proc/sys/kernel/random/boot_id") or ""


def process_stat(pid: int) -> "tuple[str, int] | None":
    """(state, start time in ticks since boot), or None when it is gone."""
    text = read(f"/proc/{pid}/stat")
    if not text:
        return None
    # The name is in parentheses and may itself contain spaces and them.
    rest = text.rpartition(")")[2].split()
    return rest[0], int(rest[19])


def process_names(pid: int) -> "set[str]":
    names = {(read(f"/proc/{pid}/comm") or "").lower()}
    try:
        names.add(os.path.basename(os.readlink(f"/proc/{pid}/exe")).lower())
    except OSError:
        pass
    return names - {""}


def signal_process(pid: int, started: int, number: int) -> bool:
    """Signal a process only if it is still the one we mean. The pidfd pins
    it, so the pid cannot be reused between the check and the signal."""
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return False
    try:
        stat = process_stat(pid)
        if stat is None or stat[1] != started:
            return False
        signal.pidfd_send_signal(fd, number)
        return True
    except ProcessLookupError:
        return False
    finally:
        os.close(fd)


def unit_name(paths) -> str:
    return f"aoa-backstop-{paths.tag}"


class Linux(Platform):
    name = "Linux"
    root = "/"

    def __init__(self):
        self._stop: "threading.Event | None" = None

    def _path(self, path: str) -> str:
        return os.path.join(self.root, path)

    # Staying awake

    def hold_awake(self, keep_screen_on: bool) -> Hold:
        # logind ignores a plain sleep lock when the lid closes
        # (LidSwitchIgnoreInhibited=yes), so handle-lid-switch is the one that counts.
        lock = ["systemd-inhibit", "--what=sleep:idle:handle-lid-switch", "--who=AoA", "--why=Keep-awake session", "--mode=block"]
        hold = PipeHold(lock, "systemd-logind refused the sleep lock")
        if not keep_screen_on:
            return hold
        try:
            return Holds(hold, ScreenHold())
        except Refused:
            hold.release()
            raise

    def awake_warnings(self, on_ac: bool) -> "list[str]":
        if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", ""):
            return ["KDE Plasma handles the lid itself. Set its lid action to Do nothing in Power Management for lid-closed sessions."]
        return []

    # Low power mode

    def hold_low_power(self) -> "Hold | None":
        return PipeHold(
            ["powerprofilesctl", "launch", "--profile", "power-saver", "--reason", "Keep-awake session", "--appid", "AoA"],
            "the power-saver profile is not available",
        )

    # Lid close

    def plan_mute(self) -> "list[dict]":
        device = run(["pactl", "get-default-sink"], "the audio output could not be read")
        if not device or run(["pactl", "get-sink-mute", device], "the audio output could not be read").endswith("yes"):
            return []
        return [{"key": f"mute:{device}", "kind": "mute", "role": "lid", "label": "audio mute", "device": device}]

    def plan_freeze(self, names: "list[str]") -> "list[dict]":
        wanted, entries, boot, me = freezable(names), [], boot_id(), os.getuid()
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                if entry.stat().st_uid != me:
                    continue
            except OSError:
                continue
            matched = process_names(pid) & wanted
            stat = process_stat(pid) if matched else None
            # One that is already stopped was stopped by someone else.
            if stat and stat[0] not in "TtZX":
                name = sorted(matched)[0]
                entries.append(
                    {"key": f"process:{pid}:{stat[1]}", "kind": "process", "role": "lid", "label": f"frozen {name} ({pid})", "pid": pid, "started": stat[1], "boot": boot}
                )
        return entries

    def lock_screen(self) -> None:
        run(["loginctl", "lock-session"], "the screen could not be locked")

    # Journal entries

    def apply(self, entry: dict) -> None:
        if entry["kind"] == "mute":
            run(["pactl", "set-sink-mute", entry["device"], "1"], "the output could not be muted")
        elif entry["kind"] == "process":
            if not signal_process(entry["pid"], entry["started"], signal.SIGSTOP):
                raise Refused("the process has exited")
        else:
            raise Refused(f"unknown change {entry['kind']!r}")

    def undo(self, entry: dict) -> None:
        if entry["kind"] == "mute":
            sinks = run(["pactl", "list", "short", "sinks"], "the audio outputs could not be read")
            if entry["device"] not in {line.split("\t")[1] for line in sinks.splitlines() if "\t" in line}:
                raise Waiting("the output is not connected")
            run(["pactl", "set-sink-mute", entry["device"], "0"], "the output could not be unmuted")
        elif entry["kind"] == "process":
            if entry["boot"] == boot_id():
                signal_process(entry["pid"], entry["started"], signal.SIGCONT)
        else:
            raise Refused(f"unknown change {entry['kind']!r}")

    # Readings

    def battery(self) -> Battery:
        batteries, mains = [], []
        for folder in sorted(glob.glob(self._path("sys/class/power_supply/*"))):
            kind = read(f"{folder}/type")
            if kind == "Battery" and read(f"{folder}/scope") != "Device":  # Device: a mouse or a headset
                batteries.append(folder)
            elif kind in ("Mains", "USB"):
                mains.append(read(f"{folder}/online") not in (None, "0"))
        if not batteries:
            return Battery()
        discharging = any(read(f"{b}/status") == "Discharging" for b in batteries)
        on_ac = any(mains) if mains else not discharging
        levels = []
        for folder in batteries:
            capacity = read(f"{folder}/capacity")
            if capacity is None or not capacity.isdigit():
                return Battery(True, None, on_ac)
            full = read(f"{folder}/energy_full") or read(f"{folder}/charge_full") or ""
            levels.append((min(int(capacity), 100), int(full) if full.isdigit() else 0))
        if len(levels) > 1 and all(weight for _, weight in levels):
            percent = sum(level * weight for level, weight in levels) // sum(weight for _, weight in levels)
        else:
            percent = sum(level for level, _ in levels) // len(levels)
        return Battery(True, percent, on_ac)

    def temperature(self) -> "float | None":
        readings = []
        for file in glob.glob(self._path("sys/class/thermal/thermal_zone*/temp")):
            try:
                readings.append(int(read(file) or "") / 1000)
            except ValueError:
                pass
        return max((r for r in readings if 0 < r < 130), default=None)

    def lid_closed(self) -> "bool | None":
        for file in glob.glob(self._path("proc/acpi/button/lid/*/state")):
            text = read(file)
            if text:
                return text.endswith("closed")
        return None

    def external_display(self) -> bool:
        for file in glob.glob(self._path("sys/class/drm/card*-*/status")):
            connector = os.path.basename(os.path.dirname(file)).split("-", 1)[1]
            if read(file) == "connected" and not connector.startswith(INTERNAL_CONNECTORS):
                return True
        return False

    def watch_lid(self, callback) -> None:
        """The kernel file has no change event for an ordinary user, so this
        reads it every two seconds."""
        if self.lid_closed() is None:
            return
        stop = self._stop = threading.Event()

        def poll():
            last = None
            while True:
                closed = self.lid_closed()
                if closed is not None and closed != last:
                    last = closed
                    callback(closed)
                if stop.wait(LID_POLL):
                    return

        threading.Thread(target=poll, name="lid", daemon=True).start()

    def unwatch_lid(self) -> None:
        if self._stop:
            self._stop.set()

    # Ending with the lid closed

    def lid_should_sleep(self, entries: "list[dict]") -> bool:
        """What logind would do with this lid. It re-checks a closed lid once
        our lock goes, so asking for sleep as well is only a backup."""
        names = ["HandleLidSwitchExternalPower"] if self.battery().on_ac else []
        for name in names + ["HandleLidSwitch"]:
            try:
                value = run(["busctl", "get-property", *LOGIN1, name], "logind did not answer").partition(" ")[2].strip('"')
            except Refused:
                return False
            if value:
                return value not in ("ignore", "lock")
        return False

    def suspend(self) -> None:
        run(["systemctl", "suspend"], "the computer could not be put to sleep")

    def notify(self, title: str, body: str, sound: bool) -> None:
        if shutil.which("notify-send"):
            try:
                icon = os.path.join(package_dir(), "assets", "aoa-awake.svg")
                quiet = [] if sound else ["--hint=boolean:suppress-sound:true"]
                subprocess.Popen(["notify-send", "--app-name=AoA", f"--icon={icon}", *quiet, "--", title, body], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass

    # Recovery and startup

    def arm_backstop(self, paths) -> None:
        self.disarm_backstop(paths)
        run(
            [
                "systemd-run", "--user", "--quiet", f"--unit={unit_name(paths)}", "--description=Undo an interrupted AoA session",
                "--on-active=60", "--on-unit-active=60", "--timer-property=AccuracySec=5",
                *command("backstop", "--home", str(paths.state)),
            ],
            "systemd refused the recovery timer",
        )  # fmt: skip

    def disarm_backstop(self, paths) -> None:
        unit = unit_name(paths)
        # Only the timer: the backstop calls this from inside the service.
        subprocess.run(["systemctl", "--user", "stop", f"{unit}.timer"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
        subprocess.run(["systemctl", "--user", "reset-failed", f"{unit}.service"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)

    def backstop_armed(self, paths) -> bool:
        done = subprocess.run(["systemctl", "--user", "is-active", f"{unit_name(paths)}.timer"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=False)
        return done.stdout.strip() == "active"

    def _autostart_file(self) -> Path:
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "aoa.desktop"

    def set_autostart(self, on: bool, command: "list[str]") -> None:
        file = self._autostart_file()
        if not on:
            file.unlink(missing_ok=True)
            return
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"[Desktop Entry]\nType=Application\nName=AoA\nComment=Timed keep-awake sessions\nExec={desktop_command(command)}\nTerminal=false\n")

    def autostart(self) -> bool:
        return self._autostart_file().exists()

    def doctor(self) -> "list[tuple[str, str]]":
        rows = [("Desktop", os.environ.get("XDG_CURRENT_DESKTOP") or "none")]
        for label, action in (("Lid close", "HandleLidSwitch"), ("Lid close, plugged in", "HandleLidSwitchExternalPower")):
            try:
                rows.append((label, run(["busctl", "get-property", *LOGIN1, action], "logind did not answer").partition(" ")[2].strip('"') or "same as Lid close"))
            except Refused as error:
                rows.append((label, str(error)))
        try:
            self.hold_awake(False).release()
            rows.append(("Sleep lock", "granted"))
        except Refused as error:
            rows.append(("Sleep lock", str(error)))
        for label, tool in (("Low power mode", "powerprofilesctl"), ("Audio", "pactl"), ("Notifications", "notify-send"), ("Recovery timer", "systemd-run")):
            rows.append((label, tool if shutil.which(tool) else f"off: {tool} is not installed"))
        rows.append(("Python", sys.version.split()[0]))
        return rows


def desktop_command(arguments: "list[str]") -> str:
    """Quote for a desktop file's Exec key, where % is special too."""
    return shlex.join(arguments).replace("%", "%%")
