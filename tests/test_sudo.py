"""The sudo cache. All tests replace sudo with a script that only writes a log."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from support import FEDORA_44, FIXTURE_STEPS, ROOT, make_step, write

from hausmeister.sudo import SudoAnswer, SudoKeepAlive, cache_sudo, get_sudo, needs_password
from hausmeister.update import run_update

SUDO_STEPS = ROOT / "tests" / "fixtures" / "sudo-steps"


class GetSudoTest(unittest.TestCase):
    def get(self, results, keys):
        results, keys = iter(results), iter(keys)
        with (
            mock.patch("hausmeister.sudo.cache_sudo", lambda: next(results)),
            tempfile.TemporaryFile() as out,
        ):
            got = get_sudo(["dnf"], (lambda: next(keys)) if keys else None, out.fileno())
        return got

    def test_answers(self):
        self.assertIs(self.get([True], []), SudoAnswer.HAVE)
        self.assertIs(self.get([False, True], ["a"]), SudoAnswer.HAVE)
        self.assertIs(self.get([False], ["c"]), SudoAnswer.WITHOUT)
        self.assertIs(self.get([False], ["C"]), SudoAnswer.WITHOUT)  # Caps Lock
        self.assertIs(self.get([False, True], ["A"]), SudoAnswer.HAVE)
        self.assertIs(self.get([False], ["r", "q"]), SudoAnswer.QUIT)  # r was try again up to v0.9.0, now no answer
        self.assertIs(self.get([False], ["\x1b[A", "q"]), SudoAnswer.QUIT)  # an arrow key is no answer

    def test_looks_like_the_end_of_a_run(self):
        """A red line like a failure in the overview, then a menu like the end
        menu: key caps with colours, brackets without."""
        cap, end, red = "\x1b[1;7m", "\x1b[0m", "\x1b[31m"
        head = " ✘ sudo has no password · these steps need it: dnf"
        expected = {
            False: f"{head}\n [a] try again · [c] continue without them · [q] quit",
            True: f"{red}{head}{end}\n"
            f" {cap} a {end} try again   {cap} c {end} continue without them   {cap} q {end} quit",
        }
        for colours, menu in expected.items():
            with (
                self.subTest(colours=colours),
                mock.patch("hausmeister.sudo.cache_sudo", lambda: False),
                tempfile.TemporaryFile() as out,
            ):
                get_sudo(["dnf"], lambda: "q", out.fileno(), colours)
                out.seek(0)
                self.assertEqual(out.read().decode(), f"\n{menu}\n")

    def test_without_terminal_goes_on(self):
        results = iter([False])
        with mock.patch("hausmeister.sudo.cache_sudo", lambda: next(results)):
            self.assertIs(get_sudo(["dnf"], None), SudoAnswer.WITHOUT)


class CacheSudoTest(unittest.TestCase):
    def test_result(self):
        self.assertTrue(cache_sudo(["true"]))
        self.assertFalse(cache_sudo(["false"]))
        self.assertFalse(cache_sudo(["/nonexistent/hausmeister-test-sudo"]))


class NeedsPasswordTest(unittest.TestCase):
    def test_result(self):
        self.assertFalse(needs_password(["true"]))
        self.assertTrue(needs_password(["false"]))
        self.assertTrue(needs_password(["/nonexistent/hausmeister-test-sudo"]))


class SudoKeepAliveTest(unittest.TestCase):
    def test_refreshes_until_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            with SudoKeepAlive(["sh", "-c", f"echo refresh >> {log}"], interval=0.05):
                threading.Event().wait(0.5)
            count = len(log.read_text().splitlines())
            self.assertGreaterEqual(count, 2)
            threading.Event().wait(0.2)
            self.assertEqual(len(log.read_text().splitlines()), count)


class UpdateWithSudoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.log = self.tmp / "sudo.log"
        self.marker = self.tmp / "root-step-ran"
        self.enterContext(mock.patch.dict(os.environ, FAKE_OS_RELEASE=str(self.os_release), MARKER=str(self.marker)))
        self.out = self.enterContext(tempfile.TemporaryFile())
        self.enterContext(mock.patch("sys.stderr", new=self.enterContext(tempfile.TemporaryFile(mode="w+"))))
        self.sudo(validate_ok=True)
        self.no_password(False)
        self.enterContext(mock.patch("hausmeister.sudo.SUDO_REFRESH", self.fake("refresh", True)))
        self.enterContext(mock.patch("hausmeister.sudo.SUDO_REFRESH_INTERVAL", 0.05))

    def fake(self, word, ok):
        return ["sh", "-c", f"echo {word} >> {self.log}; exit {0 if ok else 1}"]

    def sudo(self, validate_ok):
        patcher = mock.patch("hausmeister.sudo.SUDO_VALIDATE", self.fake("validate", validate_ok))
        patcher.start()
        self.addCleanup(patcher.stop)

    def no_password(self, ok):
        patcher = mock.patch("hausmeister.sudo.SUDO_NO_PASSWORD", self.fake("check", ok))
        patcher.start()
        self.addCleanup(patcher.stop)

    def sudo_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def update(self, steps_dir, keys=None):
        keys = iter(keys) if keys is not None else None
        ask = (lambda: next(keys)) if keys is not None else None
        code = run_update(steps_dir, self.os_release, self.tmp / "no-ostree-booted", self.out.fileno(), ask=ask).code
        self.out.seek(0)
        return code, self.out.read().decode()

    def test_password_asked_one_time_and_kept_alive(self):
        code, _ = self.update(SUDO_STEPS)
        self.assertEqual(code, 0)
        self.assertTrue(self.marker.exists())
        calls = self.sudo_calls()
        self.assertEqual(calls[:2], ["check", "validate"])
        self.assertEqual(calls.count("validate"), 1)
        self.assertGreaterEqual(calls.count("refresh"), 2)
        self.assertFalse(any(t.name == "sudo-keep-alive" for t in threading.enumerate()))

    def test_no_password(self):
        self.sudo(validate_ok=False)
        code, out = self.update(SUDO_STEPS)
        self.assertEqual(code, 1)
        self.assertFalse(self.marker.exists())
        self.assertIn("user step", out)
        self.assertIn(" ✘ root · not run\n   Reason: No sudo password\n", out)
        self.assertEqual(self.sudo_calls(), ["check", "validate"])

    def test_no_password_continue_without_root_steps(self):
        self.sudo(validate_ok=False)
        code, out = self.update(SUDO_STEPS, keys=["x", "c"])  # x is no answer, it asks on
        self.assertEqual(code, 1)
        self.assertIn(" ✘ sudo has no password · these steps need it: root\n [a] try again", out)
        self.assertIn("user step", out)
        self.assertIn(" ✘ root · not run\n   Reason: No sudo password\n", out)

    def test_no_password_quit(self):
        self.sudo(validate_ok=False)
        for key in ("q", ""):  # "" is Ctrl-C
            with self.subTest(key=repr(key)):
                code, out = self.update(SUDO_STEPS, keys=[key])
                self.assertEqual(code, 1)
                self.assertNotIn("user step", out)
                self.assertFalse(self.marker.exists())
                self.assertIn(" Stopped at the sudo password. No step ran.", out)
                self.assertNotIn("No step applies", out)

    def test_no_password_try_again(self):
        self.sudo(validate_ok=False)
        self.update(SUDO_STEPS, keys=["a", "a", "q"])
        self.assertEqual(self.sudo_calls(), ["check"] + ["validate"] * 3)

    def test_no_prompt_when_sudo_needs_no_password(self):
        self.no_password(True)
        code, _ = self.update(SUDO_STEPS)
        self.assertEqual(code, 0)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.sudo_calls(), ["check"])  # no validate, no keep-alive

    def test_no_prompt_without_sudo_step(self):
        self.update(FIXTURE_STEPS)
        self.assertEqual(self.sudo_calls(), [])

    def test_no_prompt_for_sudo_step_that_does_not_apply(self):
        steps = self.tmp / "steps"
        make_step(steps, "absent", info='description = "N"\nsudo = true\nwhen_installed = "hausmeister-test-missing"\n')
        make_step(steps, "unused", info='description = "N"\nsudo = true\n', condition="exit 1\n")
        make_step(steps, "user")
        code, _ = self.update(steps)
        self.assertEqual(code, 0)
        self.assertEqual(self.sudo_calls(), [])


if __name__ == "__main__":
    unittest.main()
