"""update --then: reboot or power off after the run. Nothing calls the real
systemctl: the tests pass fake run and wait functions."""

import io
import os
import pty
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import write

from hausmeister.cli import main
from hausmeister.power import RunEnd, countdown, no_sleep, run_then, systemctl_unattended, then_action
from hausmeister.term import cbreak, key_within


class ThenActionTest(unittest.TestCase):
    def test_actions(self):
        ok, ok_reboot = RunEnd(0, False), RunEnd(0, True)
        self.assertEqual(then_action("reboot", ok), ("reboot", ""))
        self.assertEqual(then_action("poweroff", ok), ("poweroff", ""))
        self.assertEqual(then_action("reboot-if-needed", ok_reboot), ("reboot", ""))
        why = "--then reboot-if-needed: no step needs a reboot."
        self.assertEqual(then_action("reboot-if-needed", ok), ("", why))

    def test_not_after_a_failure(self):
        failed = RunEnd(1, True)
        for then, word in (("reboot", "reboot"), ("poweroff", "power off"), ("reboot-if-needed", "reboot")):
            with self.subTest(then=then):
                self.assertEqual(
                    then_action(then, failed),
                    ("", f"--then {then}: a step failed or the run was stopped, so no {word}."),
                )


class CountdownTest(unittest.TestCase):
    def countdown(self, wait, seconds=3):
        with tempfile.TemporaryFile() as out:
            result = countdown(seconds, "Reboot", wait, out.fileno())
            out.seek(0)
            return result, out.read().decode()

    def test_runs_out(self):
        waits = []
        result, text = self.countdown(lambda timeout: waits.append(timeout) or False)
        self.assertTrue(result)
        self.assertEqual(waits, [1.0, 1.0, 1.0])
        self.assertEqual(
            text,
            "\r Reboot in  3 s. Press any key to cancel.\r Reboot in  2 s. Press any key to cancel."
            "\r Reboot in  1 s. Press any key to cancel.\n",
        )

    def test_key_cancels(self):
        keys = iter([False, True])
        result, text = self.countdown(lambda timeout: next(keys))
        self.assertFalse(result)
        self.assertTrue(text.endswith(" 2 s. Press any key to cancel.\n Cancelled.\n"))

    def test_ctrl_c_cancels(self):
        def wait(timeout):
            raise KeyboardInterrupt

        result, text = self.countdown(wait)
        self.assertFalse(result)
        self.assertTrue(text.endswith("\n Cancelled.\n"))


class KeyWithinTest(unittest.TestCase):
    def test_terminal(self):
        master, slave = pty.openpty()
        try:
            with cbreak(slave):
                self.assertFalse(key_within(slave, 0.05))
                os.write(master, b"\x1b[A")  # an arrow key: three bytes
                self.assertTrue(key_within(slave, 1.0))
                self.assertFalse(key_within(slave, 0.05))  # nothing of the arrow key is left
        finally:
            os.close(master)
            os.close(slave)

    def test_no_terminal_only_waits(self):
        with tempfile.TemporaryFile() as f:
            start = time.monotonic()
            self.assertFalse(key_within(f.fileno(), 0.05))
            self.assertGreaterEqual(time.monotonic() - start, 0.05)


class RunThenTest(unittest.TestCase):
    def setUp(self):
        self.actions, self.notes = [], []
        self.enterContext(mock.patch("hausmeister.power.COUNTDOWN", 2))

    def end(self, code=0, reboot=False):
        return RunEnd(code, reboot, lambda line, short: self.notes.append((line, short)))

    def run_then(self, then, end, keys=(), ok=True):
        keys = iter(keys)

        def run(action):
            self.actions.append(action)
            return ok

        with tempfile.TemporaryFile() as out:
            result = run_then(then, end, out.fileno(), lambda timeout: next(keys, False), run)
            out.seek(0)
            return result, out.read().decode()

    def test_reboot_is_noted_before_it_starts(self):
        def run(action):
            self.actions.append((action, list(self.notes)))
            return True

        with tempfile.TemporaryFile() as out:
            result = run_then("reboot-if-needed", self.end(reboot=True), out.fileno(), lambda timeout: False, run)
            out.seek(0)
            self.assertIn(" Reboot in  2 s.", out.read().decode())
        self.assertTrue(result)
        [(action, notes)] = self.actions
        self.assertEqual(action, "reboot")
        [(line, short)] = notes
        self.assertRegex(line, r"^Reboot at \d\d:\d\d \(--then reboot-if-needed\)\.$")
        self.assertRegex(short, r"^reboot at \d\d:\d\d$")

    def test_power_off(self):
        self.assertTrue(self.run_then("poweroff", self.end())[0])
        self.assertEqual(self.actions, ["poweroff"])
        self.assertTrue(self.notes[0][0].startswith("Power off at "))

    def test_nothing_to_do(self):
        result, text = self.run_then("reboot-if-needed", self.end())
        self.assertFalse(result)
        self.assertEqual(text, " --then reboot-if-needed: no step needs a reboot.\n")
        self.assertEqual((self.actions, self.notes), ([], []))

    def test_cancelled(self):
        result, text = self.run_then("reboot", self.end(), keys=[True])
        self.assertFalse(result)
        self.assertIn("Cancelled", text)
        self.assertEqual((self.actions, self.notes), ([], []))

    def test_systemctl_fails(self):
        result, text = self.run_then("reboot", self.end(), ok=False)
        self.assertFalse(result)
        self.assertIn(" systemctl reboot failed, also with sudo -n.\n", text)
        line, short = self.notes[-1]
        self.assertTrue(line.endswith(" (--then reboot) failed: systemctl reboot failed."))
        self.assertEqual(short, "reboot failed")

    def test_without_run_folder(self):
        self.assertTrue(self.run_then("reboot", RunEnd(0, False))[0])


class SystemctlUnattendedTest(unittest.TestCase):
    def test_sudo_first_then_polkit(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[0] == "sudo":
                return subprocess.CompletedProcess(argv, 1)
            return subprocess.CompletedProcess(argv, 0)

        with mock.patch.object(subprocess, "run", side_effect=run):
            self.assertTrue(systemctl_unattended("reboot"))
        self.assertEqual(calls, [["sudo", "-n", "systemctl", "reboot"], ["systemctl", "--no-ask-password", "reboot"]])

    def test_no_sudo_and_no_permission(self):
        def run(argv, **kwargs):
            if argv[0] == "sudo":
                raise FileNotFoundError
            return subprocess.CompletedProcess(argv, 1)

        with mock.patch.object(subprocess, "run", side_effect=run):
            self.assertFalse(systemctl_unattended("poweroff"))


class NoSleepTest(unittest.TestCase):
    def test_lock_while_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "pid"
            # A stand-in for systemd-inhibit with a child, like "sleep infinity".
            command = ["sh", "-c", f"sleep 30 & echo $! > {pid_file}; wait"]
            with no_sleep(command):
                for _ in range(100):
                    if pid_file.exists() and pid_file.read_text().strip():
                        break
                    time.sleep(0.02)
                child = int(pid_file.read_text())
                os.kill(child, 0)  # it runs
            for _ in range(100):
                try:
                    os.kill(child, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.02)
            else:
                self.fail("the child of the inhibitor still runs")

    def test_without_systemd_inhibit(self):
        with no_sleep(["/nonexistent/systemd-inhibit"]):
            pass


class MainThenTest(unittest.TestCase):
    """main() with --then, with update, start_tmux and end_menu replaced."""

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write(tmp / "hausmeister" / "config.toml", "[select]\n")
        self.enterContext(mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(tmp), XDG_STATE_HOME=str(tmp)))
        self.enterContext(mock.patch.object(os, "geteuid", return_value=1000))
        self.enterContext(mock.patch.object(os, "isatty", return_value=False))
        self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))
        self.start_tmux = self.enterContext(mock.patch("hausmeister.cli.start_tmux", return_value=""))
        self.enterContext(mock.patch("hausmeister.cli.run_self_update", return_value=None))
        self.enterContext(mock.patch("hausmeister.cli.version", return_value="v0.0.0"))
        self.enterContext(mock.patch("hausmeister.cli.run_update", return_value=RunEnd(0, True)))
        self.end_menu = self.enterContext(mock.patch("hausmeister.cli.end_menu"))

    def test_then(self):
        with mock.patch("hausmeister.cli.run_then", return_value=True) as run_then:
            self.assertEqual(main(["update", "--then", "reboot-if-needed"]), 0)
        self.assertEqual(run_then.call_args.args[:2], ("reboot-if-needed", RunEnd(0, True)))
        self.assertEqual(self.start_tmux.call_args.args[4], ("update", "--then", "reboot-if-needed"))

    def test_without_then(self):
        with mock.patch("hausmeister.cli.run_then") as run_then:
            main(["update"])
        run_then.assert_not_called()

    def test_wrong_value(self):
        with mock.patch("sys.stderr", new=io.StringIO()) as err, self.assertRaises(SystemExit):
            main(["update", "--then", "suspend"])
        self.assertIn("invalid choice: 'suspend'", err.getvalue())


if __name__ == "__main__":
    unittest.main()
