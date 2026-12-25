"""Reads the real machine, but changes only processes these tests start.
Power plan writes go to a dictionary."""

import subprocess
import sys
import threading
import time
import unittest
import xml.dom.minidom
from unittest import mock

from aoa.store import Paths

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

from aoa.platforms import windows
from aoa.platforms.base import Refused
from aoa.platforms.windows import LID_ACTION, SAVER_THRESHOLD, OpenedProcess, Windows

PLAN = "381b4222-f694-41f0-9685-ff5bb260df2e"


class PowerPlan(unittest.TestCase):
    def setUp(self):
        self.pc = Windows()
        self.plan = {(PLAN, LID_ACTION, "AC"): 1, (PLAN, LID_ACTION, "DC"): 2, (PLAN, SAVER_THRESHOLD, "DC"): 30}
        self.active = PLAN
        for name, fake in {
            "active_scheme": lambda: self.active,
            "read_setting": lambda scheme, _group, setting, source: self.plan.get((scheme, setting, source)),
            "write_setting": lambda scheme, _group, setting, source, value: self.plan.__setitem__((scheme, setting, source), value),
        }.items():
            patch = mock.patch.object(windows, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def test_override_and_restore(self):
        before = dict(self.plan)
        entries = self.pc.plan_awake() + self.pc.plan_low_power()
        self.assertEqual(len({e["key"] for e in entries}), 3)
        for entry in entries:
            self.pc.apply(entry)
        self.assertEqual(sorted(self.plan.values()), [0, 0, 100])
        self.assertEqual(self.pc.plan_awake() + self.pc.plan_low_power(), [])
        self.assertTrue(self.pc.lid_should_sleep(entries))
        for entry in entries * 2:  # Twice: an undo must be safe to repeat.
            self.pc.undo(entry)
        self.assertEqual(self.plan, before)

    def test_a_choice_made_meanwhile_stays(self):
        entry = self.pc.plan_awake()[0]
        self.pc.apply(entry)
        self.plan[(PLAN, LID_ACTION, "AC")] = 3
        self.pc.undo(entry)
        self.assertEqual(self.plan[(PLAN, LID_ACTION, "AC")], 3)

    def test_a_deleted_plan_has_nothing_to_undo(self):
        entry = self.pc.plan_awake()[0]
        self.plan.clear()
        self.pc.undo(entry)
        self.assertEqual(self.plan, {})


class RealMachine(unittest.TestCase):
    def setUp(self):
        self.pc = Windows()

    def test_readings(self):
        battery = self.pc.battery()
        self.assertTrue(battery.percent is None or 0 <= battery.percent <= 100)
        self.assertIn(self.pc.lid_closed(), (True, False, None))
        self.assertIsInstance(self.pc.external_display(), bool)
        heat = self.pc.temperature()
        self.assertTrue(heat is None or 0 < heat < 130)
        self.assertRegex(windows.active_scheme(), r"^[0-9a-f-]{36}$")
        self.assertTrue(dict(self.pc.doctor()))

    def test_power_request(self):
        hold = self.pc.hold_awake(True)
        self.assertTrue(hold.alive())
        hold.release()
        hold.release()
        self.assertFalse(hold.alive())

    def test_freeze_and_thaw_a_real_process(self):
        child = subprocess.Popen(
            [sys.executable, "-u", "-c", "import time\nwhile True:\n print(1)\n time.sleep(0.02)"], stdout=subprocess.PIPE
        )
        self.addCleanup(lambda: (child.kill(), child.wait()))
        child.stdout.readline()
        with OpenedProcess(child.pid) as process:
            entry = {"kind": "process", "pid": child.pid, "started": process.started()}

        lines = []
        threading.Thread(target=lambda: lines.extend(iter(child.stdout.readline, b"")), daemon=True).start()

        def moves():
            before = len(lines)
            time.sleep(0.5)
            return len(lines) > before

        self.assertTrue(moves())
        self.pc.apply(entry)
        time.sleep(0.2)
        self.assertFalse(moves(), "a frozen process prints nothing")
        self.pc.undo(entry)
        self.pc.undo(entry)
        self.assertTrue(moves(), "it goes on after the thaw")
        with self.assertRaises(Refused):
            self.pc.apply({**entry, "started": entry["started"] + 1})
        self.pc.undo({**entry, "started": entry["started"] + 1})

    def test_recovery_task_definition(self):
        text = windows.task_xml(Paths("C:\\a & b"), "S-1-5-21-1", ["C:\\p y\\pythonw.exe", "C:\\a & b\\aoa", "backstop"], "2026-01-01T00:00:00")
        document = xml.dom.minidom.parseString(text.encode("utf-16"))

        def value(tag):
            return document.getElementsByTagName(tag)[0].firstChild.data

        self.assertEqual(value("DisallowStartIfOnBatteries"), "false")
        self.assertEqual(value("StopIfGoingOnBatteries"), "false")
        self.assertEqual(value("Arguments"), '"C:\\a & b\\aoa" backstop')

    def test_tray_icon_pixels(self):
        from aoa.tray_windows import make_icon, user32

        for awake in (True, False):
            icon = make_icon(16, awake)
            self.assertTrue(icon)
            user32.DestroyIcon(windows.W.HICON(icon))


if __name__ == "__main__":
    unittest.main()
