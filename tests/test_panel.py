"""The window. The parts that need a display are skipped without one."""

import time
import unittest
from unittest import mock

from aoa import panel, timing

from .test_engine import Bench

HOUR, DAY = 3600, 86400


class Helpers(unittest.TestCase):
    def test_stops_end_at_the_longest_session(self):
        marks = panel.stops(5 * HOUR, 2 * HOUR + 60, 9 * HOUR)
        self.assertEqual((marks[0], marks[-1]), (900, 5 * HOUR))
        self.assertIn(2 * HOUR + 60, marks)
        self.assertEqual(panel.stops(600), [600])

    def test_place_runs_from_end_to_end(self):
        marks = panel.stops(30 * DAY)
        spots = [panel.place(m, marks) for m in marks]
        self.assertEqual((spots[0], spots[-1]), (0, 1))
        self.assertEqual(spots, sorted(spots))
        self.assertEqual(panel.place(60, marks), 0)
        self.assertEqual(panel.place(600, [600]), 1)

    def test_day_names(self):
        noon = time.mktime((2026, 3, 10, 12, 0, 0, 0, 0, -1))
        self.assertEqual(panel.day_name(noon - HOUR, noon), "Today")
        self.assertEqual(panel.day_name(noon - DAY, noon), "Yesterday")
        self.assertIn("March", panel.day_name(noon - 3 * DAY, noon))


@unittest.skipIf(panel.tk is None, "no Tk")
class Shapes(unittest.TestCase):
    def test_rounded_rectangle(self):
        from aoa.widgets import rounded_pixels

        pixels = rounded_pixels(40, 30, 8, "#102030", split=20, front="#ffffff")
        self.assertEqual(len(pixels), 40 * 30 * 4)
        at = lambda x, y: tuple(pixels[(y * 40 + x) * 4 :][:4])
        self.assertEqual(at(0, 0)[3], 0, "the corner is clear")
        self.assertEqual((at(10, 15), at(30, 15)), ((255, 255, 255, 255), (16, 32, 48, 255)))
        for y in range(30):
            self.assertEqual([at(x, y)[3] for x in range(40)], [at(39 - x, y)[3] for x in range(40)])


@unittest.skipIf(panel.tk is None, "no Tk")
class Window(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        ask = lambda _paths, message: self.bench.engine.handle(message)
        for target, stand_in in (("aoa.panel.app.ensure_running", lambda _paths: None), ("aoa.panel.ipc.ask", ask)):
            patch = mock.patch(target, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        try:
            self.root, self.panel = panel.open_window(self.bench.paths)
        except panel.tk.TclError as error:
            self.skipTest(f"no display: {error}")
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(repr(error[1]))
        self.addCleanup(self.finish)
        self.until(lambda: self.panel.view == "Session")

    def finish(self):
        try:
            for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.after_cancel(job)
            self.root.destroy()
        except panel.tk.TclError:
            pass  # The test closed it.
        self.assertEqual(self.errors, [])

    def until(self, reached):
        end = time.monotonic() + 10
        while not reached():
            self.assertLess(time.monotonic(), end, "the window did not get there")
            self.root.update()
            time.sleep(0.005)

    def settle(self):
        self.until(lambda: not self.panel.waiting and not self.panel.edits)

    def test_typing_starts_a_session_and_ending_returns(self):
        typed = mock.Mock(keysym="m")
        self.panel.entry.delete(0, "end")
        self.panel.entry.insert(0, "soon")
        self.panel._typed(typed)
        self.panel._start()
        self.assertFalse(self.bench.engine.status()["running"], "not a time")
        self.panel.entry.delete(0, "end")
        self.panel.entry.insert(0, "1h 30m")
        self.panel._typed(typed)
        self.panel._start()
        self.until(lambda: self.panel.running)
        self.assertEqual(self.bench.engine.status()["length"], 5400)
        self.panel.send({"cmd": "end"})
        self.until(lambda: not self.panel.running)

    def test_dragging_picks_whole_steps(self):
        for step in range(11):
            self.panel._dragged(step / 10)
            self.assertIn(self.panel.picked, self.panel._marks())
        self.assertEqual(self.panel.picked, timing.NO_LIMIT)

    def test_everything_fits(self):
        def fits():
            self.root.update()
            return self.root.winfo_height() >= self.panel.body.winfo_y() + self.panel.body.winfo_reqheight()
        self.assertTrue(fits())
        for seconds in (3600, timing.NO_LIMIT):
            self.panel._begin(seconds)
            self.until(lambda: self.panel.running)
            self.assertTrue(fits())
            self.panel.send({"cmd": "end"})
            self.until(lambda: not self.panel.running)

    def test_no_limit(self):
        self.panel.entry.delete(0, "end")
        self.panel.entry.insert(0, "forever")
        self.panel._typed(mock.Mock(keysym="r"))
        self.panel._start()
        self.until(lambda: self.panel.running)
        self.assertTrue(self.panel.endless)
        self.panel.show("Session")
        self.panel.send({"cmd": "end"})
        self.until(lambda: not self.panel.running)
        self.panel._begin(3600)
        self.until(lambda: self.panel.running)
        self.panel.send({"cmd": "extend", "seconds": None})
        self.until(lambda: self.panel.endless)

    def test_every_setting_is_in_the_window(self):
        shown = set()
        with mock.patch.object(panel.Panel, "_setting", lambda _self, key, _text: shown.add(key)):
            with mock.patch.object(panel.Panel, "_stepper", lambda _self, key, *_rest: shown.add(key)):
                with mock.patch.object(panel.Panel, "_names", lambda _self, key, *_rest: shown.add(key)):
                    self.panel.show("Settings")
        self.assertEqual(shown, set(self.bench.engine.config.to_json()))

    def test_settings_save_and_follow_each_other(self):
        self.panel.show("Settings")
        self.panel._edit("end_floor", 45, 10)
        self.settle()
        self.assertEqual(self.bench.engine.config.low_power_floor, 50)
        presets, freeze = self.panel.fields
        freeze.entry.delete(0, "end")
        freeze.entry.insert(0, "teams, zoom")
        self.panel.show("Session")
        self.settle()
        self.assertEqual(self.bench.engine.config.freeze_list, ["teams", "zoom"], "leaving the page keeps what was typed")

    def test_closing_keeps_an_unsent_change(self):
        self.panel.show("Settings")
        self.panel._edit("low_power_floor", 25, 60_000)
        self.panel.close()
        self.until(lambda: self.bench.engine.config.low_power_floor == 25)

    def test_activity_is_read_once_opened(self):
        self.panel._list([])
        self.bench.engine._tell("problem", "Title", "Body")
        self.assertEqual(self.bench.engine.status()["unread"], 1)
        self.panel.show("Activity")
        self.settle()
        self.assertEqual(self.bench.engine.status()["unread"], 0)


if __name__ == "__main__":
    unittest.main()
