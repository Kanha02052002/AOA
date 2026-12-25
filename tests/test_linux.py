"""Real processes and pipes, with stand-ins for the desktop's own tools."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("Linux only")

from aoa.platforms import linux
from aoa.platforms.base import Refused, Waiting
from aoa.platforms.linux import Linux, process_stat
from aoa.rules import Battery

HOLDER = """#!/bin/sh
echo "$@" >> "$FAKE_LOG"
if [ -n "$FAKE_REFUSE" ]; then echo "Failed to inhibit: Access denied" >&2; exit 1; fi
for last; do :; done
"$last"
"""
PACTL = """#!/bin/sh
case "$1 $2" in
"get-default-sink ") echo speakers ;;
"get-sink-mute speakers") echo "Mute: $(cat "$FAKE_LOG.mute")" ;;
"set-sink-mute speakers") if [ "$3" = 1 ]; then echo yes; else echo no; fi > "$FAKE_LOG.mute" ;;
"list short") printf '1\\t%s\\tmodule\\n' "$(cat "$FAKE_LOG.sinks")" ;;
*) exit 1 ;;
esac
"""


class Tools(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="aoa-linux-")
        self.addCleanup(folder.cleanup)
        self.folder, self.pc = Path(folder.name), Linux()
        self.log = self.folder / "log"
        (self.folder / "log.mute").write_text("no\n")
        (self.folder / "log.sinks").write_text("speakers\n")
        for name, text in {"systemd-inhibit": HOLDER, "powerprofilesctl": HOLDER, "pactl": PACTL}.items():
            (self.folder / name).write_text(text)
            (self.folder / name).chmod(0o755)
        patch = mock.patch.dict(os.environ, {"PATH": f"{folder.name}:{os.environ['PATH']}", "FAKE_LOG": str(self.log)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_sleep_lock_covers_the_lid(self):
        hold = self.pc.hold_awake(False)
        self.assertTrue(hold.alive())
        self.assertIn("--what=sleep:idle:handle-lid-switch", self.log.read_text())
        self.assertIn("--mode=block", self.log.read_text())
        hold.release()
        self.assertFalse(hold.alive())

    def test_refusal_is_reported(self):
        with mock.patch.dict(os.environ, {"FAKE_REFUSE": "1"}):
            with self.assertRaisesRegex(Refused, "Access denied"):
                self.pc.hold_awake(False)

    def test_low_power_hold(self):
        hold = self.pc.hold_low_power()
        self.assertIn("launch --profile power-saver", self.log.read_text())
        hold.release()

    def test_a_missing_tool_is_reported(self):
        (self.folder / "powerprofilesctl").unlink()
        with mock.patch.dict(os.environ, {"PATH": str(self.folder)}):
            with self.assertRaises(Refused):
                self.pc.hold_low_power()

    def test_the_lock_goes_when_the_app_is_killed(self):
        code = "import time\nfrom aoa.platforms.linux import Linux\nh = Linux().hold_awake(False)\nprint(h.process.pid, flush=True)\ntime.sleep(60)"
        environment = {**os.environ, "PYTHONPATH": os.path.join(os.path.dirname(__file__), "..", "src")}
        app = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env=environment)
        holder = int(app.stdout.readline())
        self.assertIsNotNone(process_stat(holder))
        app.kill()
        app.communicate()
        for _ in range(50):
            stat = process_stat(holder)
            if stat is None or stat[0] == "Z":
                return
            time.sleep(0.1)
        self.fail("the lock outlived the app")

    def test_mute(self):
        (entry,) = self.pc.plan_mute()
        self.pc.apply(entry)
        self.assertEqual(self.pc.plan_mute(), [])
        self.pc.undo(entry)
        self.assertEqual((self.folder / "log.mute").read_text(), "no\n")
        (self.folder / "log.sinks").write_text("headset\n")
        with self.assertRaises(Waiting):
            self.pc.undo(entry)


class Processes(unittest.TestCase):
    def setUp(self):
        self.pc = Linux()
        folder = tempfile.TemporaryDirectory(prefix="aoa-proc-")
        self.addCleanup(folder.cleanup)
        # A name of its own, so no real program can match. A script, since a
        # copied tool may refuse to run renamed. It waits for input that never comes.
        self.program = os.path.join(folder.name, "aoa-dummy")
        Path(self.program).write_text("#!/bin/sh\nread -r line\n")
        os.chmod(self.program, 0o755)
        self.child = subprocess.Popen([self.program], stdin=subprocess.PIPE)
        self.addCleanup(lambda: (self.child.kill(), self.child.wait(), self.child.stdin.close()))
        time.sleep(0.2)

    def state(self):
        return process_stat(self.child.pid)[0]

    def test_freeze_and_thaw(self):
        (entry,) = self.pc.plan_freeze(["AOA-dummy"])
        self.assertEqual(entry["pid"], self.child.pid)
        self.pc.apply(entry)
        time.sleep(0.1)
        self.assertEqual(self.state(), "T")
        self.pc.undo({**entry, "started": entry["started"] + 1})
        self.pc.undo({**entry, "boot": "another"})
        time.sleep(0.1)
        self.assertEqual(self.state(), "T", "only the process we froze may be thawed")
        self.pc.undo(entry)
        time.sleep(0.1)
        self.assertEqual(self.state(), "S")

    def test_one_someone_else_stopped_is_left_alone(self):
        self.assertEqual(len(self.pc.plan_freeze(["aoa-dummy"])), 1)
        self.child.send_signal(signal.SIGSTOP)
        time.sleep(0.1)
        self.assertEqual(self.pc.plan_freeze(["aoa-dummy"]), [])

    def test_the_desktop_is_never_frozen(self):
        self.assertEqual(self.pc.plan_freeze(["systemd", "bash", "python3", "gnome-shell"]), [])


class Readings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="aoa-sys-")
        self.addCleanup(folder.cleanup)
        self.pc = Linux()
        self.pc.root = folder.name

    def put(self, path, **values):
        folder = Path(self.pc.root) / path
        folder.mkdir(parents=True, exist_ok=True)
        for name, value in values.items():
            (folder / name).write_text(f"{value}\n")

    def test_battery(self):
        supply = "sys/class/power_supply/"
        self.assertEqual(self.pc.battery(), Battery())
        self.put(supply + "hid-mouse", type="Battery", scope="Device", capacity=3, status="Discharging")
        self.assertEqual(self.pc.battery(), Battery())
        self.put(supply + "BAT1", type="Battery", capacity=55, status="Discharging")
        self.assertEqual(self.pc.battery(), Battery(True, 55, False))
        self.put(supply + "AC1", type="Mains", online=1)
        self.assertEqual(self.pc.battery(), Battery(True, 55, True))
        self.put(supply + "AC1", online=0)
        self.put(supply + "BAT1", energy_full=30000)
        self.put(supply + "BAT0", type="Battery", capacity=95, status="Unknown", energy_full=10000)
        self.assertEqual(self.pc.battery(), Battery(True, 65, False))
        self.put(supply + "BAT0", capacity="")
        self.assertEqual(self.pc.battery(), Battery(True, None, False))

    def test_temperature(self):
        self.assertIsNone(self.pc.temperature())
        self.put("sys/class/thermal/thermal_zone0", temp=61000)
        self.put("sys/class/thermal/thermal_zone1", temp=-274000)
        self.assertEqual(self.pc.temperature(), 61)

    def test_lid_and_displays(self):
        self.assertIsNone(self.pc.lid_closed())
        self.put("proc/acpi/button/lid/LID0", state="state:      closed")
        self.assertTrue(self.pc.lid_closed())
        self.put("sys/class/drm/card1-eDP-1", status="connected")
        self.put("sys/class/drm/card1-HDMI-A-1", status="disconnected")
        self.assertFalse(self.pc.external_display())
        self.put("sys/class/drm/card1-HDMI-A-1", status="connected")
        self.assertTrue(self.pc.external_display())

    def test_lid_watch_reports_changes(self):
        self.put("proc/acpi/button/lid/LID0", state="state:      open")
        seen = []
        with mock.patch.object(linux, "LID_POLL", 0.05):
            self.pc.watch_lid(seen.append)
            time.sleep(0.2)
            self.put("proc/acpi/button/lid/LID0", state="state:      closed")
            time.sleep(0.3)
            self.pc.unwatch_lid()
        self.assertEqual(seen, [False, True])


if __name__ == "__main__":
    unittest.main()
