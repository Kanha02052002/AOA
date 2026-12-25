"""The real process and command channel, on the fake platform."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from aoa import ipc
from aoa.store import FileLock, LockBusy, Paths, read_json, write_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_MAIN = """
import sys
from tests.fakes import FakePlatform
from aoa import app, cli, platforms
fake = FakePlatform()
platforms.current = lambda: fake
sys.exit(cli.main(sys.argv[1:]))
"""


def aoa(home, *arguments, **options):
    environment = {**os.environ, "AOA_HOME": home, "PYTHONIOENCODING": "utf-8"}
    return subprocess.Popen(
        [sys.executable, "-c", FAKE_MAIN, *arguments], cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **options
    )


class RealProcess(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="aoa-app-")
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.paths = Paths(self.home).ensure()
        self.app = aoa(self.home, "run", "--headless")
        self.addCleanup(self._stop)
        for _ in range(100):
            if self.app.poll() is None:
                try:
                    ipc.ask(self.paths, {"cmd": "status"})
                    return
                except ipc.NotRunning:
                    time.sleep(0.1)
        self.fail("the app did not start")

    def _stop(self):
        if self.app.poll() is None:
            self.app.kill()
        self.app.communicate()

    def cli(self, *arguments):
        process = aoa(self.home, *arguments)
        out, err = process.communicate(timeout=30)
        return process.returncode, out.strip(), err.strip()

    def test_whole_session_from_the_command_line(self):
        code, out, _ = self.cli("start", "2h")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^running until .* \((2h|1h 59m) left\)$")
        self.assertEqual(self.cli("start", "2h")[0], 1)
        self.assertEqual(self.cli("extend", "30m")[0], 0)
        status = json.loads(self.cli("status", "--json")[1])
        self.assertTrue(status["running"] and status["changed"])
        self.assertAlmostEqual(status["remaining"], 9000, delta=60)
        self.assertEqual(self.cli("config", "end_floor", "20")[0], 0)
        self.assertEqual(read_json(self.paths.config)["end_floor"], 20)
        self.assertEqual(self.cli("run", "--headless")[0], 1, "a second copy must not start")
        self.assertEqual(self.cli("end")[:2], (0, "the session ended"))
        self.assertEqual(self.cli("quit")[0], 0)
        self.assertEqual(self.app.wait(10), 0)
        self.assertEqual(self.cli("end")[0], 1)

    def test_no_limit_from_the_command_line(self):
        code, out, _ = self.cli("start", "forever")
        self.assertEqual(code, 0)
        self.assertIn("no time limit", out)
        status = json.loads(self.cli("status", "--json")[1])
        self.assertEqual((status["endless"], status["ends_at"]), (True, None))
        self.assertEqual(self.cli("extend", "forever")[0], 1)
        self.assertEqual(self.cli("end")[0], 0)

    def test_a_killed_app_frees_its_lock_and_leaves_the_journal(self):
        self.assertEqual(self.cli("start", "1h")[0], 0)
        self.app.kill()
        self.app.wait(10)
        self.assertTrue(self.paths.journal.exists())
        with FileLock(self.paths.app_lock).held(timeout=2):
            pass
        self.assertEqual(self.cli("backstop")[0], 0)
        self.assertFalse(self.paths.journal.exists() or self.paths.session.exists())

    def test_a_wrong_key_is_turned_away(self):
        key = self.paths.ipc_key.read_bytes()
        self.paths.ipc_key.write_bytes(b"x" * 32)
        with self.assertRaises(ipc.NotRunning):
            ipc.ask(self.paths, {"cmd": "end"})
        self.paths.ipc_key.write_bytes(key)
        self.assertTrue(ipc.ask(self.paths, {"cmd": "status"})["ok"])

    def test_bad_messages_do_not_hurt_the_app(self):
        for message in ([1], {"cmd": "lid-event", "closed": True}, {"cmd": None}):
            self.assertFalse(ipc.ask(self.paths, message)["ok"])
        self.assertTrue(ipc.ask(self.paths, {"cmd": "status"})["ok"])


class Storage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="aoa-store-")
        self.addCleanup(folder.cleanup)
        self.paths = Paths(folder.name).ensure()

    def test_lock_excludes(self):
        first, second = FileLock(self.paths.recovery_lock), FileLock(self.paths.recovery_lock)
        with first.held():
            with self.assertRaises(LockBusy):
                second.acquire(timeout=0.1)
        second.acquire()
        second.release()

    def test_writes_survive_a_busy_reader(self):
        stop = threading.Event()

        def read():
            while not stop.is_set():
                read_json(self.paths.config)

        write_json(self.paths.config, {"n": -1})
        reader = threading.Thread(target=read)
        reader.start()
        try:
            for n in range(100):
                write_json(self.paths.config, {"n": n})
        finally:
            stop.set()
            reader.join()
        self.assertEqual(read_json(self.paths.config), {"n": 99})
        self.assertEqual([p.name for p in self.paths.state.iterdir()], ["config.json"])

    @unittest.skipIf(sys.platform == "win32", "Windows folders in a user profile are already private")
    def test_files_are_owner_only(self):
        write_json(self.paths.session, {})
        self.assertEqual(self.paths.session.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
