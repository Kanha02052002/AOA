import json
import threading
import unittest

from aoa.recovery import run_backstop
from aoa.rules import Battery
from aoa.store import FileLock, Log

from .fakes import Bench, FakePlatform


class Sessions(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.engine = self.bench.platform, self.bench.engine

    def assertRestored(self):
        pc = self.pc
        self.assertEqual((pc.lid_action, pc.saver, pc.muted, pc.frozen, pc.armed), (1, 30, False, set(), False))
        self.assertFalse(pc.awake and pc.awake.held)
        self.assertFalse(self.bench.paths.journal.exists())
        self.assertFalse(self.bench.paths.session.exists())

    def test_start_and_timer_end(self):
        self.assertTrue(self.bench.ask("start", seconds=3600)["ok"])
        self.assertTrue(self.pc.awake.held and self.pc.armed)
        self.assertEqual(self.pc.lid_action, 0)
        self.bench.later(3595)
        self.assertTrue(self.engine.session)
        self.bench.later(10)
        self.assertIsNone(self.engine.session)
        self.assertRestored()
        self.assertEqual(self.pc.notes, ["5m left", "Session ended"])
        self.assertEqual(self.pc.slept, 0)

    def test_second_start_and_extend(self):
        self.assertFalse(self.bench.ask("extend", seconds=60)["ok"])
        self.bench.ask("start", seconds=3600)
        self.assertIn("use extend", self.bench.ask("start", seconds=60)["message"])
        self.assertTrue(self.bench.ask("extend", seconds=1800)["ok"])
        self.bench.later(5000)
        self.assertTrue(self.engine.session)
        self.bench.later(500)
        self.assertRestored()

    def test_user_end_is_silent(self):
        self.bench.ask("start", seconds=3600)
        self.assertEqual(self.bench.ask("end")["message"], "the session ended")
        self.assertRestored()
        self.assertEqual(self.pc.notes, [])
        self.assertFalse(self.bench.ask("end")["ok"])

    def test_clock_changes_never_lengthen_a_session(self):
        self.bench.ask("start", seconds=3600)
        self.bench.clock.wall -= 86400
        self.bench.later(3605)
        self.assertIsNone(self.engine.session)
        self.bench.ask("start", seconds=3600)
        self.bench.clock.wall += 86400  # Such as a night asleep that the steady clock did not count.
        self.engine.tick()
        self.assertIsNone(self.engine.session)

    def test_nothing_starts_without_the_backstop(self):
        self.pc.refuse = {"arm"}
        self.assertFalse(self.bench.ask("start", seconds=3600)["ok"])
        self.assertIsNone(self.pc.awake)
        self.assertRestored()

    def test_failed_starts_leave_nothing_behind(self):
        for step in ("hold", "apply-lid"):
            self.pc.refuse = {step}
            answer = self.bench.ask("start", seconds=3600)
            self.assertIn("refused", answer["message"])
            self.assertFalse(answer["status"]["running"])
            self.assertRestored()

    def test_journal_is_written_before_each_change(self):
        seen = []

        def before(entry):
            seen.append(entry["key"] in {e["key"] for e in json.loads(self.bench.paths.journal.read_text())})

        self.pc.on_apply = before
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.assertEqual(seen, [True] * 4)  # lid action, mute, freeze, saver

    def test_failed_restore_is_retried_and_blocks_a_start_and_quit(self):
        self.bench.ask("start", seconds=3600)
        self.pc.refuse = {"undo-lid"}
        self.assertFalse(self.bench.ask("end")["ok"])
        self.assertFalse(self.pc.awake.held, "a failed undo must not keep the machine awake")
        self.assertTrue(self.pc.armed)
        self.assertFalse(self.bench.ask("start", seconds=60)["ok"])
        self.assertFalse(self.bench.ask("quit")["ok"])
        self.assertFalse(self.engine.quitting)
        self.pc.refuse = set()
        self.bench.later(35)
        self.assertRestored()
        self.assertEqual(self.engine.warnings, {})

    def test_quit_ends_the_session(self):
        self.bench.ask("start", seconds=3600)
        self.assertTrue(self.bench.ask("quit")["ok"])
        self.assertTrue(self.engine.quitting)
        self.assertRestored()

    def test_lost_hold_and_changed_lid_action_are_put_back(self):
        self.bench.ask("start", seconds=3600)
        self.pc.awake.held = False
        self.pc.lid_action = 2  # The user picked Hibernate meanwhile.
        self.bench.later(35)
        self.assertTrue(self.pc.awake.held)
        self.assertEqual(self.pc.lid_action, 0)
        self.bench.ask("end")
        self.assertEqual(self.pc.lid_action, 2)

    def test_a_hold_that_cannot_be_retaken_is_reported_once(self):
        self.bench.ask("start", seconds=3600)
        self.pc.awake.held, self.pc.refuse = False, {"hold"}
        self.bench.later(120)
        self.assertEqual(self.pc.notes, ["Sleep is not held"])
        self.assertIn("Sleep is not held", " ".join(self.engine.status()["warnings"]))
        self.pc.refuse = set()
        self.bench.later(35)
        self.assertEqual(self.engine.warnings, {})

    def test_keep_screen_on_applies_to_a_running_session(self):
        self.bench.ask("start", seconds=3600)
        first = self.pc.awake
        self.assertTrue(self.bench.ask("set", name="keep_screen_on", value=True)["ok"])
        self.assertTrue(self.pc.awake.screen and self.pc.awake.held)
        self.assertFalse(first.held)

    def test_autostart(self):
        self.assertFalse(self.engine.status()["autostart"])
        self.assertTrue(self.bench.ask("autostart", on=True)["status"]["autostart"])
        self.pc.refuse = {"autostart"}
        answer = self.bench.ask("autostart", on=False)
        self.assertFalse(answer["ok"])
        self.assertTrue(answer["status"]["autostart"])
        self.assertFalse(self.bench.ask("autostart", on="yes")["ok"])

    def test_unreadable_config_is_never_overwritten(self):
        self.bench.paths.config.write_text("{oops")
        self.engine.load_config()
        self.assertFalse(self.bench.ask("set", name="end_floor", value=20)["ok"])
        self.assertEqual(self.bench.paths.config.read_text(), "{oops")

    def test_status_can_be_read_while_sessions_come_and_go(self):
        done, problems = threading.Event(), []

        def read():
            while not done.is_set():
                try:
                    status = self.engine.status()
                    self.assertEqual(status["running"], status["ends_at"] is not None)
                except Exception as error:
                    problems.append(repr(error))

        reader = threading.Thread(target=read)
        reader.start()
        for _ in range(40):
            self.bench.ask("start", seconds=600)
            self.bench.ask("end")
        done.set()
        reader.join()
        self.assertEqual(problems, [])

    def test_bad_requests_are_answered(self):
        for message in ({"cmd": "start"}, {"cmd": "start", "seconds": "x"}, {"cmd": "start", "seconds": -1}, {"cmd": "nope"}, {}, {"cmd": "set", "name": "x", "value": 1}):
            self.assertFalse(self.engine.handle(message)["ok"], message)


class Floors(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.engine = self.bench.platform, self.bench.engine

    def test_battery_goes_low_then_ends_the_session(self):
        self.bench.ask("start", seconds=36000)
        self.pc.power = Battery(True, 39, False)
        self.bench.later(35)
        self.assertEqual(self.pc.saver, 100)
        self.pc.power = Battery(True, 45, True)
        self.bench.later(35)
        self.assertEqual(self.pc.saver, 30)
        self.pc.power = Battery(True, 9, False)
        self.bench.later(35)
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.pc.notes, ["Low power mode on", "Low power mode off", "Session ended"])
        self.assertFalse(self.bench.ask("start", seconds=3600)["ok"], "below the floor a session would end at once")

    def test_heat_hold_and_critical(self):
        self.bench.ask("start", seconds=36000)
        for celsius, saver in ((92, 100), (85, 100), (70, 30), (85, 30)):
            self.pc.heat = celsius
            self.bench.later(35)
            self.assertEqual(self.pc.saver, saver, celsius)
        self.pc.heat = 104
        self.bench.later(65)
        self.assertIsNone(self.engine.session)

    def test_unreadable_battery(self):
        self.bench.ask("start", seconds=36000)
        self.pc.power = Battery(True, None, False)
        self.bench.later(35)
        self.assertTrue(self.engine.session)
        self.bench.later(35)
        self.assertIsNone(self.engine.session)

    def test_low_power_failure_does_not_end_the_session(self):
        self.pc.refuse = {"low-power"}
        self.bench.ask("start", seconds=36000)
        self.bench.lid("closed")
        self.assertTrue(self.engine.session)
        self.assertIn("Low power mode", " ".join(self.engine.status()["warnings"]))


class NoLimit(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.engine = self.bench.platform, self.bench.engine

    def test_it_runs_until_ended(self):
        self.bench.ask("set", name="max_duration", value=3600)
        self.assertIn("no time limit", self.bench.ask("start", seconds=None)["message"])
        self.bench.later(400 * 86400, step=3600)
        status = self.engine.status()
        json.dumps(status, allow_nan=False)
        self.assertEqual((status["endless"], status["ends_at"], status["remaining"], status["elapsed"]), (True, None, None, 400 * 86400))
        self.assertTrue(self.pc.awake.held)
        self.assertEqual(self.pc.notes, [])
        self.assertFalse(self.bench.ask("extend", seconds=60)["ok"])
        self.assertIsNotNone(self.engine.next_due())
        self.bench.ask("end")
        self.assertEqual((self.pc.lid_action, self.pc.awake.held), (1, False))

    def test_the_battery_still_ends_it(self):
        self.bench.ask("start", seconds=None)
        self.pc.power = Battery(True, 9, False)
        self.bench.later(35)
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.pc.lid_action, 1)

    def test_a_timed_session_can_lose_its_limit(self):
        self.bench.ask("start", seconds=600)
        self.bench.later(400)
        self.assertEqual(self.pc.notes, ["5m left"])
        self.assertTrue(self.bench.ask("extend", seconds=None)["status"]["endless"])
        self.bench.later(86400, step=600)
        self.assertTrue(self.engine.session)

    def test_a_crash_is_still_undone(self):
        self.bench.ask("start", seconds=None)
        self.pc.awake.held = False
        run_backstop(self.pc, self.bench.paths, Log(self.bench.paths.log), now=lambda: self.bench.clock.wall)
        self.assertEqual(self.pc.lid_action, 1)
        self.assertFalse(self.bench.paths.session.exists())


class Notifications(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.engine = self.bench.platform, self.bench.engine

    def titles(self):
        return [i["title"] for i in self.engine.notices.items]

    def test_history_keeps_what_pop_ups_skip(self):
        self.bench.ask("set", name="notify_session", value=False)
        self.bench.ask("start", seconds=600)
        self.bench.later(700)
        self.assertEqual(self.pc.notes, [])
        self.assertEqual(self.titles(), ["Session started", "5m left", "Session ended"])
        self.assertEqual(self.engine.status()["unread"], 0, "nothing was announced, so nothing was missed")

    def test_unread_until_the_history_is_opened(self):
        self.bench.ask("start", seconds=600)
        self.bench.later(700)
        self.assertEqual(self.engine.status()["unread"], 2)
        self.assertEqual(self.bench.new_engine().status()["unread"], 2, "the history survives a restart")
        self.assertEqual(len(self.bench.ask("activity")["items"]), 3)
        self.assertEqual(self.engine.status()["unread"], 2)
        self.bench.ask("activity", read=True)
        self.assertEqual(self.engine.status()["unread"], 0)
        self.bench.ask("activity-clear")
        self.assertEqual(self.titles(), [])

    def test_reminder_time_is_a_setting(self):
        self.bench.ask("set", name="remind_before", value=1800)
        self.bench.ask("start", seconds=3600)
        self.bench.later(1790)
        self.assertEqual(self.pc.notes, [])
        self.bench.later(20)
        self.assertEqual(self.pc.notes, ["30m left"])
        self.bench.ask("set", name="remind_before", value=300)
        self.bench.later(1500)
        self.assertEqual(self.pc.notes, ["30m left", "5m left"])
        self.bench.ask("end")
        self.bench.ask("set", name="remind_before", value=0)
        self.bench.ask("start", seconds=600)
        self.bench.later(595)
        self.assertEqual(len(self.pc.notes), 2)

    def test_battery_warning_comes_once_per_discharge(self):
        self.bench.ask("start", seconds=36000)
        for level, on_ac in ((20, False), (15, False), (14, False), (14, True), (14, False)):
            self.pc.power = Battery(True, level, on_ac)
            self.bench.later(35)
        self.assertEqual([n for n in self.pc.notes if n.startswith("Battery")], ["Battery at 15%", "Battery at 14%"])

    def test_history_is_bounded_and_survives_damage(self):
        for number in range(70):
            self.engine.notices.add(number, "session", str(number), "")
        self.assertEqual((len(self.titles()), self.titles()[-1]), (50, "69"))
        self.bench.paths.notices.write_text('[{"id": 1}, 7]')
        self.assertEqual(self.bench.new_engine().notices.items, [])

    def test_a_crash_is_reported_once(self):
        self.bench.ask("start", seconds=3600)
        run_backstop(self.pc, self.bench.paths, Log(self.bench.paths.log), now=lambda: self.bench.clock.wall)
        engine = self.bench.new_engine()
        engine.startup()
        self.assertEqual([i["title"] for i in engine.notices.items], ["Session started", "Session interrupted"])


class Lid(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.engine = self.bench.platform, self.bench.engine

    def test_close_and_open(self):
        self.bench.ask("set", name="lock_on_lid_close", value=True)
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.assertEqual((self.pc.muted, self.pc.frozen, self.pc.saver, self.pc.locked), (True, {11}, 100, 1))
        self.bench.lid("open")
        self.assertEqual((self.pc.muted, self.pc.frozen, self.pc.saver), (False, set(), 30))
        self.assertTrue(self.engine.session)
        self.assertEqual(self.pc.lid_action, 0)
        self.assertEqual(self.pc.notes, [])

    def test_flapping_is_ignored(self):
        self.bench.ask("start", seconds=3600)
        self.bench.ask("lid", state="closed")
        self.bench.later(1, step=1)
        self.bench.ask("lid", state="open")
        self.bench.later(5, step=1)
        self.assertFalse(self.pc.muted)

    def test_nothing_happens_without_a_session(self):
        self.bench.lid("closed")
        self.assertEqual((self.pc.muted, self.pc.frozen), (False, set()))

    def test_a_session_started_with_the_lid_closed_acts_on_it(self):
        self.bench.lid("closed")
        self.bench.ask("start", seconds=3600)
        self.assertTrue(self.pc.muted)

    def test_at_a_desk_until_the_display_is_unplugged(self):
        self.pc.external = True
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.assertFalse(self.pc.muted)
        self.pc.external = False
        self.bench.later(10)
        self.assertTrue(self.pc.muted)
        self.pc.external = True  # Plugged in again, still shut: no change until it opens.
        self.bench.later(10)
        self.assertTrue(self.pc.muted)

    def test_ends_by_itself_with_the_lid_closed_then_sleeps(self):
        self.bench.ask("start", seconds=600)
        self.bench.lid("closed")
        self.bench.later(700)
        self.assertEqual((self.pc.slept, self.pc.muted, self.pc.frozen, self.pc.lid_action), (1, False, set(), 1))

    def test_no_sleep_when_the_user_ends_it_or_the_lid_never_slept(self):
        self.bench.ask("start", seconds=600)
        self.bench.lid("closed")
        self.bench.ask("end")
        self.assertEqual(self.pc.slept, 0)
        self.pc.lid_action = 0
        self.bench.ask("start", seconds=600)
        self.bench.later(700)
        self.assertEqual(self.pc.slept, 0)

    def test_an_unplugged_output_waits_without_blocking(self):
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.pc.output_connected = False
        self.bench.lid("open")
        self.assertTrue(self.bench.ask("end")["ok"])
        self.assertEqual(self.engine.status()["pending"], ["mute"])
        self.assertFalse(self.pc.armed)
        self.pc.output_connected = True
        self.bench.later(35)
        self.assertFalse(self.pc.muted)
        self.assertEqual(self.engine.status()["pending"], [])

    def test_a_failed_thaw_is_retried_during_the_session(self):
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.pc.refuse = {"undo-process"}
        self.bench.lid("open")
        self.assertEqual(self.pc.frozen, {11})
        self.pc.refuse = set()
        self.bench.later(35)
        self.assertEqual(self.pc.frozen, set())
        self.assertEqual(self.engine.warnings, {})

    def test_without_a_backstop_nothing_is_muted_or_frozen(self):
        self.pc.backstop_required, self.pc.refuse = False, {"arm"}
        self.assertTrue(self.bench.ask("start", seconds=3600)["ok"])
        self.bench.lid("closed")
        self.assertEqual((self.pc.muted, self.pc.frozen), (False, set()))


class Recovery(unittest.TestCase):
    def setUp(self):
        self.bench = Bench(self)
        self.pc, self.paths = self.bench.platform, self.bench.paths
        self.log = Log(self.paths.log)

    def backstop(self):
        return run_backstop(self.pc, self.paths, self.log, now=lambda: self.bench.clock.wall)

    def crash(self):
        """The app dies mid-session with the lid closed: only the OS cleans up."""
        self.bench.ask("start", seconds=3600)
        self.bench.lid("closed")
        self.pc.awake.held = False

    def test_backstop_restores_after_a_crash_and_removes_itself(self):
        self.crash()
        self.assertEqual(self.backstop(), 0)
        self.assertEqual((self.pc.lid_action, self.pc.saver, self.pc.muted, self.pc.frozen, self.pc.armed), (1, 30, False, set(), False))
        self.assertFalse(self.paths.journal.exists() or self.paths.session.exists())

    def test_backstop_sleeps_a_closed_laptop(self):
        self.crash()
        self.pc.lid = True
        self.backstop()
        self.assertEqual(self.pc.slept, 1)

    def test_backstop_leaves_a_live_session_alone(self):
        app = FileLock(self.paths.app_lock)
        app.acquire()
        self.addCleanup(app.release)
        self.crash()
        self.backstop()
        self.assertEqual(self.pc.lid_action, 0)
        self.bench.clock.wall += 3600 + 60
        self.backstop()
        self.assertEqual(self.pc.lid_action, 0, "the app gets two minutes to end it")
        self.bench.clock.wall += 120
        self.backstop()
        self.assertEqual(self.pc.lid_action, 1)
        self.assertTrue(self.pc.armed)

    def test_backstop_keeps_what_it_cannot_undo(self):
        self.crash()
        self.pc.refuse = {"undo-lid"}
        self.assertEqual(self.backstop(), 1)
        self.assertTrue(self.pc.armed and self.paths.journal.exists() and self.paths.session.exists())
        self.assertFalse(self.pc.muted)
        self.pc.refuse = set()
        self.assertEqual(self.backstop(), 0)
        self.assertEqual(self.pc.lid_action, 1)

    def test_relaunch_restores_and_does_not_resume(self):
        self.crash()
        self.bench.engine = self.bench.new_engine()
        self.bench.engine.startup()
        self.assertIsNone(self.bench.engine.session)
        self.assertEqual((self.pc.lid_action, self.pc.muted), (1, False))
        self.assertFalse(self.paths.session.exists())

    def test_unreadable_journal_is_kept_and_blocks_until_discarded(self):
        self.crash()
        self.paths.journal.write_text("{broken")
        engine = self.bench.engine = self.bench.new_engine()
        engine.startup()
        self.assertEqual(self.backstop(), 1)
        self.assertEqual(self.paths.journal.read_text(), "{broken")
        self.assertFalse(self.bench.ask("start", seconds=600)["ok"])
        self.assertTrue(self.bench.ask("recover", discard=True)["ok"])
        self.assertEqual(len(list(self.paths.state.glob("journal.json.discarded-*"))), 1)
        self.assertTrue(self.bench.ask("start", seconds=600)["ok"])

    def test_unreadable_session_counts_as_ended(self):
        self.crash()
        self.paths.session.write_text("[]")
        self.assertEqual(self.backstop(), 0)
        self.assertEqual(self.pc.lid_action, 1)


if __name__ == "__main__":
    unittest.main()
