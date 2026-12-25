"""A platform that keeps its whole machine in memory."""

import tempfile
from pathlib import Path

from aoa.engine import Engine
from aoa.platforms.base import Hold, Platform, Refused, Waiting
from aoa.rules import Battery
from aoa.store import Log, Paths


class FakeHold(Hold):
    def __init__(self):
        self.held = True

    def alive(self):
        return self.held

    def release(self):
        self.held = False


class FakePlatform(Platform):
    name = "Fake"
    backstop_required = True

    def __init__(self):
        self.lid_action, self.saver, self.muted = 1, 30, False
        self.frozen, self.running = set(), {"slack": 11}
        self.awake, self.low = None, None
        self.power, self.heat = Battery(True, 80, True), None
        self.lid, self.external = False, False
        self.armed, self.locked, self.slept, self.notes = False, 0, 0, []
        self.refuse = set()  # names of operations that fail
        self.output_connected = True
        self.at_sign_in = False
        self.on_apply = lambda entry: None

    def _may(self, what):
        if what in self.refuse:
            raise Refused(f"{what} refused")

    def hold_awake(self, keep_screen_on):
        self._may("hold")
        self.awake = FakeHold()
        self.awake.screen = keep_screen_on
        return self.awake

    def plan_awake(self):
        if self.lid_action == 0:
            return []
        return [{"key": "lid", "kind": "lid", "role": "awake", "label": "lid action", "previous": self.lid_action}]

    def plan_low_power(self):
        self._may("low-power")
        return [] if self.saver == 100 else [{"key": "saver", "kind": "saver", "role": "low-power", "label": "saver", "previous": self.saver}]

    def plan_mute(self):
        return [] if self.muted else [{"key": "mute", "kind": "mute", "role": "lid", "label": "mute"}]

    def plan_freeze(self, names):
        return [{"key": f"p{pid}", "kind": "process", "role": "lid", "label": f"frozen {n}", "pid": pid} for n, pid in self.running.items() if n in names]

    def lock_screen(self):
        self._may("lock")
        self.locked += 1

    def apply(self, entry):
        self._may("apply-" + entry["kind"])
        self.on_apply(entry)
        if entry["kind"] == "lid":
            self.lid_action = 0
        elif entry["kind"] == "saver":
            self.saver = 100
        elif entry["kind"] == "mute":
            self.muted = True
        else:
            self.frozen.add(entry["pid"])

    def undo(self, entry):
        self._may("undo-" + entry["kind"])
        if entry["kind"] == "lid":
            if self.lid_action == 0:
                self.lid_action = entry["previous"]
        elif entry["kind"] == "saver":
            self.saver = entry["previous"]
        elif entry["kind"] == "mute":
            if not self.output_connected:
                raise Waiting("the output is not connected")
            self.muted = False
        else:
            self.frozen.discard(entry["pid"])

    def battery(self):
        return self.power

    def temperature(self):
        return self.heat

    def lid_closed(self):
        return self.lid

    def external_display(self):
        return self.external

    def lid_should_sleep(self, entries):
        return any(e["kind"] == "lid" and e["previous"] for e in entries)

    def suspend(self):
        self.slept += 1

    def notify(self, title, body, sound):
        self.notes.append(title)

    def set_autostart(self, on, command):
        self._may("autostart")
        self.at_sign_in = on

    def autostart(self):
        return self.at_sign_in

    def arm_backstop(self, paths):
        self._may("arm")
        self.armed = True

    def disarm_backstop(self, paths):
        self.armed = False


class Clock:
    def __init__(self):
        self.wall, self.steady = 1_800_000_000.0, 1000.0

    def pass_time(self, seconds):
        self.wall += seconds
        self.steady += seconds


class Bench:
    """An engine on a fake platform with a hand-turned clock."""

    def __init__(self, test, platform=None):
        folder = tempfile.TemporaryDirectory(prefix="aoa-test-")
        test.addCleanup(folder.cleanup)
        self.paths = Paths(Path(folder.name)).ensure()
        self.platform, self.clock = platform or FakePlatform(), Clock()
        self.engine = self.new_engine()

    def new_engine(self):
        return Engine(
            self.platform, self.paths, Log(self.paths.log), clock=lambda: self.clock.wall, mono=lambda: self.clock.steady, allow_lid_simulation=True
        )

    def ask(self, cmd, **arguments):
        answer = self.engine.handle({"cmd": cmd, **arguments})
        self.engine.tick()
        return answer

    def later(self, seconds, step=5):
        while seconds > 0:
            self.clock.pass_time(min(step, seconds))
            seconds -= step
            self.engine.tick()

    def lid(self, state):
        self.ask("lid", state=state)
        self.later(3, step=1)
