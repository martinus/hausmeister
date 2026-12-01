"""Milestone 4: step logs, reasons, the lines in the overview, colours. The
folder of each run is in test_run_history.py."""

import datetime
import os
import pty
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import DISTRO, FEDORA_44, FIXTURE_STEPS, write

from hausmeister.overview import RunInfo, important_lines, render_overview
from hausmeister.runner import Result, Runner, core_reason
from hausmeister.steps import State, Step, base_env, load_steps
from hausmeister.system import short_path
from hausmeister.term import RED, RESET, use_colours


class ReasonTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(core_reason(1, b"", cancelled=True), "cancelled")
        self.assertIn("sudo cache expired", core_reason(1, b"x\r\nsudo: a password is required\r\n", False))
        self.assertEqual(core_reason(127, b"", False), "command not found")
        self.assertEqual(core_reason(126, b"", False), "not executable")
        self.assertEqual(core_reason(-9, b"", False), "killed by signal 9")
        self.assertEqual(core_reason(1, b"", False), "")


class ImportantLinesTest(unittest.TestCase):
    def test_error_lines_first(self):
        lines = ["Downloading", "Error: no network", "x", "E: Unable to fetch", "unpack FAILED", "done", "the end"]
        self.assertEqual(important_lines(lines), ["Error: no network", "E: Unable to fetch", "unpack FAILED"])

    def test_last_lines_without_error(self):
        lines = [f"line {i}" for i in range(8)] + ["see E: in the middle is no match"]
        self.assertEqual(important_lines(lines), ["line 4", "line 5", "line 6", "line 7", lines[-1]])

    def test_at_most_five(self):
        lines = [f"error {i}" for i in range(9)]
        self.assertEqual(important_lines(lines), [f"error {i}" for i in range(4, 9)])


class RunnerLogsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.enterContext(mock.patch.dict(os.environ, FAKE_OS_RELEASE=str(self.os_release)))
        self.out = self.enterContext(tempfile.TemporaryFile())
        self.steps = {s.id: s for s in load_steps([FIXTURE_STEPS])}
        self.logs = self.tmp / "run"
        self.logs.mkdir()

    def run_steps(self, *ids):
        steps = [self.steps[i] for i in ids]
        results, _ = Runner(base_env(DISTRO), self.out.fileno(), self.os_release, self.logs).run_steps(steps)
        return {r.step.id: r for r in results}

    def test_log_per_step(self):
        results = self.run_steps("ok", "fail")
        self.assertEqual(results["ok"].log, self.logs / "ok.log")
        self.assertEqual((self.logs / "ok.log").read_bytes(), b"all fine\r\n")
        self.assertIn(b"something broke", (self.logs / "fail.log").read_bytes())

    def test_no_log_dir(self):
        steps = [self.steps["ok"]]
        results, _ = Runner(base_env(DISTRO), self.out.fileno(), self.os_release).run_steps(steps)
        self.assertIsNone(results[0].log)

    def test_core_reasons(self):
        results = self.run_steps("killed", "sudo-expired", "missing-command", "reason")
        self.assertEqual(results["killed"].reason, "killed by signal 15")
        self.assertIn("sudo cache expired", results["sudo-expired"].reason)
        self.assertEqual(results["missing-command"].reason, "command not found")
        self.assertEqual(results["reason"].reason, "Network is down")  # the reason file comes first

    def test_ok_step_has_no_reason(self):
        self.assertEqual(self.run_steps("ok")["ok"].reason, "")


class OverviewDetailsTest(unittest.TestCase):
    def render(self, result, colours=False):
        started = datetime.datetime(2026, 11, 6, 4, 19, 0)
        return render_overview(RunInfo(DISTRO, [result.step], started), [result], started, False, colours)

    def failed(self, **kwargs):
        step = Step(id="rustup", path=Path("/x"), name="Rust toolchains", state=State.INSTALLED)
        return Result(step, "FAILED", 1, 6.2, **kwargs)

    def test_important_lines_and_log(self):
        log = Path.home() / ".local" / "state" / "hausmeister" / "runs" / "1" / "rustup.log"
        tail = ["info: syncing", "error: could not download", "info: rollback", "done"]
        text = self.render(self.failed(tail=tail, log=log))
        self.assertIn("   > error: could not download\n   Full log: ~/.local/state/hausmeister/runs/1/rustup.log", text)
        self.assertNotIn("info: syncing", text)

    def test_log_outside_home(self):
        self.assertEqual(short_path(Path("/var/log/x.log")), "/var/log/x.log")

    def test_colours(self):
        plain = self.render(self.failed())
        self.assertNotIn("\x1b[", plain)
        coloured = self.render(self.failed(), colours=True)
        self.assertIn(f" {RED}FAILED    {RESET}rustup", coloured)
        self.assertIn(f"{RED} ✘ rustup · exit code 1{RESET}", coloured)

    def test_use_colours(self):
        master, slave = pty.openpty()
        try:
            self.assertTrue(use_colours(slave, {"TERM": "xterm-256color"}))
            self.assertFalse(use_colours(slave, {"TERM": "dumb"}))
            self.assertFalse(use_colours(slave, {}))
            self.assertFalse(use_colours(slave, {"TERM": "xterm", "NO_COLOR": "1"}))
        finally:
            os.close(master)
            os.close(slave)
        with tempfile.TemporaryFile() as f:
            self.assertFalse(use_colours(f.fileno(), {"TERM": "xterm"}))


if __name__ == "__main__":
    unittest.main()
