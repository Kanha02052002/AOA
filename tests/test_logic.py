import json
import unittest
from pathlib import Path

from aoa import artwork, menu, rules, timing
from aoa.config import Config, check
from aoa.rules import CRITICAL, FAIR, NOMINAL, SERIOUS, Battery, Heat, end_reason, low_power_cause


class Timing(unittest.TestCase):
    def test_durations(self):
        for text, seconds in {"7200": 7200, "2h": 7200, "1h30m": 5400, "1d 2h": 93600, "90 m": 5400, "45S": 45}.items():
            self.assertEqual(timing.parse_duration(text), seconds, text)
        for text in ("", "0", "0m", "-5", "2h2h", "1.5h", "h", "2x", "99999999999", "\u0662h"):
            with self.assertRaises(ValueError, msg=text):
                timing.parse_duration(text)

    def test_no_limit(self):
        for text in ("forever", "No limit", "UNLIMITED"):
            self.assertEqual(timing.parse_length(text), timing.NO_LIMIT)
        self.assertEqual(timing.parse_length("2h"), 7200)
        session = timing.new_session(100, timing.NO_LIMIT, 3600)
        saved = json.loads(json.dumps(session.to_json(), allow_nan=False))
        self.assertIsNone(saved["ends_at"])
        self.assertEqual(timing.Session.from_json(saved), session)
        timed = timing.Session(0, 1000, [50])
        self.assertEqual(timing.extended(timed, timing.NO_LIMIT, 0, 3600), timing.Session(0, timing.NO_LIMIT, [50]))
        with self.assertRaises(ValueError):
            timing.Session.from_json({"started_at": 0, "ends_at": float("inf")})

    def test_clamp(self):
        self.assertEqual(timing.new_session(100, 5, 3600).ends_at, 160)
        self.assertEqual(timing.new_session(100, 9999, 3600).ends_at, 3700)

    def test_extend_stops_at_the_ceiling_and_never_shortens(self):
        session = timing.Session(0, 1000)
        self.assertEqual(timing.extended(session, 500, 0, 10000).ends_at, 1500)
        self.assertEqual(timing.extended(session, 99999, 0, 3600).ends_at, 3600)
        self.assertEqual(timing.extended(session, 60, 0, 500).ends_at, 1000)

    def test_text(self):
        for seconds, text in {59: "<1m", 60: "1m", 7200: "2h", 8040: "2h 14m", 266400: "3d 2h", 259200: "3d"}.items():
            self.assertEqual(timing.format_remaining(seconds), text)
        for seconds, text in {0: "00:00", 0.2: "00:01", 1800: "30:00", 3661: "1:01:01", 90061: "1d 1:01:01"}.items():
            self.assertEqual(timing.format_countdown(seconds), text)


class Settings(unittest.TestCase):
    def test_defaults_survive_a_bad_key(self):
        config, problems = Config.from_json({"end_floor": "ten", "mute_on_lid_close": False, "unknown": 1})
        self.assertEqual(config.end_floor, 10)
        self.assertFalse(config.mute_on_lid_close)
        self.assertEqual(len(problems), 1)

    def test_not_an_object(self):
        self.assertEqual(Config.from_json([1])[0], Config())

    def test_round_trip(self):
        config = Config()
        config.set("freeze_list", ["Slack.EXE", " Discord ", "slack"])
        self.assertEqual(config.freeze_list, ["slack", "discord"])
        self.assertEqual(Config.from_json(json.loads(json.dumps(config.to_json()))), (config, []))

    def test_floors_keep_their_order(self):
        config = Config()
        config.set("end_floor", 50)
        self.assertEqual((config.end_floor, config.low_power_floor), (50, 55))
        config.set("low_power_floor", 20)
        self.assertEqual((config.end_floor, config.low_power_floor), (15, 20))
        config.set("low_power_floor", 0)
        self.assertEqual((config.end_floor, config.low_power_floor), (0, 0))
        for end in range(0, 96):
            for low in range(0, 101):
                config, _ = Config.from_json({"end_floor": end, "low_power_floor": low})
                self.assertEqual(config.end_floor, end)
                self.assertTrue(end == 0 or end < config.low_power_floor <= 100)

    def test_booleans_are_not_numbers(self):
        with self.assertRaises(ValueError):
            check("end_floor", True)
        with self.assertRaises(ValueError):
            check("thermal_rules", 1)


class Rules(unittest.TestCase):
    config = Config()

    def test_battery_end(self):
        self.assertEqual(end_reason(Battery(True, 9, False), 0, NOMINAL, self.config), "battery")
        self.assertIsNone(end_reason(Battery(True, 10, False), 0, NOMINAL, self.config))
        self.assertIsNone(end_reason(Battery(True, 9, True), 0, NOMINAL, self.config))
        self.assertIsNone(end_reason(Battery(True, 0, False), 0, NOMINAL, Config(end_floor=0)))

    def test_unreadable_battery_takes_two_misses(self):
        unreadable = Battery(True, None, False)
        self.assertIsNone(end_reason(unreadable, 1, NOMINAL, self.config))
        self.assertEqual(end_reason(unreadable, 2, NOMINAL, self.config), "battery-unreadable")
        self.assertIsNone(end_reason(unreadable, 2, NOMINAL, Config(end_floor=0)))
        self.assertIsNone(end_reason(Battery(), 5, NOMINAL, self.config))

    def test_heat_end(self):
        self.assertEqual(end_reason(Battery(), 0, CRITICAL, self.config), "heat")
        self.assertIsNone(end_reason(Battery(), 0, CRITICAL, Config(thermal_rules=False)))

    def test_low_power_causes(self):
        low, full = Battery(True, 39, False), Battery(True, 90, True)
        self.assertEqual(low_power_cause(low, SERIOUS, True, True, self.config), "heat")
        self.assertEqual(low_power_cause(low, NOMINAL, False, True, self.config), "battery")
        self.assertEqual(low_power_cause(full, NOMINAL, False, True, self.config), "lid")
        self.assertIsNone(low_power_cause(full, NOMINAL, False, False, self.config))
        self.assertEqual(low_power_cause(full, FAIR, True, False, self.config), "heat")
        self.assertIsNone(low_power_cause(full, FAIR, False, False, self.config))
        self.assertIsNone(low_power_cause(full, FAIR, True, False, Config(thermal_hold=False)))

    def test_one_spike_is_not_critical(self):
        heat = Heat()
        self.assertEqual([heat.read(t, self.config) for t in (105, 70, 105, 105)], [SERIOUS, NOMINAL, SERIOUS, CRITICAL])

    def test_hot_lasts_until_nominal(self):
        heat = Heat()
        hot = [(heat.read(t, self.config), heat.hot)[1] for t in (85, 92, 85, 70, 85)]
        self.assertEqual(hot, [False, True, True, False, False])
        heat.read(None, self.config)
        self.assertEqual((heat.state, heat.hot), (rules.NOMINAL, False))


class Menu(unittest.TestCase):
    def status(self, **changes):
        return {"running": False, "ends_at": None, "remaining": 0, "endless": False, "elapsed": 0, "warnings": [], "pending": [], "autostart": False, "config": Config().to_json(), **changes}

    def labels(self, items):
        return [i.label for i in items if i.label]

    def test_idle(self):
        items = menu.build(self.status(), 0)
        self.assertEqual(self.labels(items), ["AoA: no session", "Start 4h", "Start for", "Open AoA", "Options", "Quit"])
        self.assertEqual(items[3].children[0].action, ("request", {"cmd": "start", "seconds": 1800}))

    def test_running(self):
        items = menu.build(self.status(running=True, ends_at=7200, remaining=7200, warnings=["w"], autostart=True), 0)
        self.assertIn("End session", self.labels(items))
        self.assertIn("w", self.labels(items))
        options = next(i for i in items if i.label == "Options").children
        self.assertTrue(options[-1].checked)
        self.assertEqual(options[-1].action[1], {"cmd": "autostart", "on": False})
        self.assertEqual(options[0].action[1], {"cmd": "set", "name": "keep_screen_on", "value": True})


class Artwork(unittest.TestCase):
    def test_the_shipped_icon_is_current(self):
        file = Path(artwork.__file__).with_name("assets") / "aoa.ico"
        self.assertEqual(file.read_bytes(), artwork.ico(), "run: python -m aoa.artwork (from src)")


if __name__ == "__main__":
    unittest.main()
