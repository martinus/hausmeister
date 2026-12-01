"""The folder of each run: logs, overview.txt, the last 10 runs, hausmeister log."""

import contextlib
import datetime
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import FEDORA_44, FIXTURE_STEPS, make_step, write

from hausmeister.cli import main
from hausmeister.history import list_runs, new_run_dir, runs_dir_path, show_log
from hausmeister.overview import summary_line
from hausmeister.runner import Result
from hausmeister.selfupdate import SelfUpdate
from hausmeister.steps import Step
from hausmeister.system import short_path
from hausmeister.update import run_update

NOW = datetime.datetime(2026, 11, 29, 4, 19, 26)


def names(paths):
    return [p.name for p in paths]


class NewRunDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runs = self.tmp / "hausmeister" / "runs"
        self.stderr = self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))

    def test_location(self):
        with mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.tmp)):
            self.assertEqual(runs_dir_path(), self.runs)

    def test_folder_and_last_link(self):
        run = new_run_dir(self.runs, NOW)
        self.assertEqual(run, self.runs / "2026-11-29T04-19-26")
        self.assertTrue(run.is_dir())
        self.assertEqual(os.readlink(self.runs / "last"), "2026-11-29T04-19-26")
        later = new_run_dir(self.runs, NOW + datetime.timedelta(minutes=1))
        self.assertEqual((self.runs / "last").resolve(), later.resolve())

    def test_same_second(self):
        for _ in range(11):
            new_run_dir(self.runs, NOW, keep=20)
        found = names(list_runs(self.runs))
        self.assertEqual(found[:3], ["2026-11-29T04-19-26-11", "2026-11-29T04-19-26-10", "2026-11-29T04-19-26-9"])
        self.assertEqual(found[-1], "2026-11-29T04-19-26")

    def test_keeps_the_newest_and_nothing_else_counts(self):
        write(self.runs / "notes.txt", "mine")
        (self.runs / "2020-01-01").mkdir(parents=True)  # not a run name
        write(self.runs / "2020-01-01T00-00-00", "a file, not a folder")
        for minute in range(5):
            new_run_dir(self.runs, NOW + datetime.timedelta(minutes=minute), keep=3)
        self.assertEqual(
            names(list_runs(self.runs)), ["2026-11-29T04-23-26", "2026-11-29T04-22-26", "2026-11-29T04-21-26"]
        )
        left = {p.name for p in self.runs.iterdir()}
        self.assertTrue({"notes.txt", "2020-01-01", "2020-01-01T00-00-00", "last"} <= left)
        self.assertEqual(len(left), 7)

    def test_unusable(self):
        blocker = write(self.tmp / "file", "")
        self.assertIsNone(new_run_dir(blocker / "runs", NOW))
        self.assertIn("Running without step logs", self.stderr.getvalue())

    def test_removes_last_run_of_old_versions(self):
        old = self.tmp / "hausmeister" / "last-run"
        write(old / "dnf.log", "old")
        new_run_dir(self.runs, NOW)
        self.assertFalse(old.exists())

    def test_keeps_other_files_in_last_run(self):
        old = self.tmp / "hausmeister" / "last-run"
        write(old / "dnf.log", "old")
        write(old / "notes.txt", "keep me")
        new_run_dir(self.runs, NOW)
        self.assertEqual(names(old.iterdir()), ["notes.txt"])


class UpdateHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.runs = self.tmp / "runs"
        self.enterContext(mock.patch.dict(os.environ, FAKE_OS_RELEASE=str(self.os_release), RUNS=str(self.runs)))

    def update(self, steps_dir, **kwargs):
        with tempfile.TemporaryFile() as out:
            code = run_update([steps_dir], self.os_release, self.tmp / "no-ostree", out.fileno(), **kwargs).code
            out.seek(0)
            return code, out.read().decode()

    def test_logs_overview_and_summary(self):
        _, screen = self.update(FIXTURE_STEPS, runs_dir=self.runs)
        run = list_runs(self.runs)[0]
        self.assertTrue((run / "ok.log").is_file())
        self.assertIn(f"   Full log: {run / 'fail.log'}\n", screen)
        overview = (run / "overview.txt").read_text()
        self.assertIn(f"   Full log: {run / 'fail.log'}\n", overview)
        self.assertNotIn("\x1b[", overview)
        self.assertNotIn("Not finished", overview)
        summary = (run / "summary.txt").read_text()
        self.assertRegex(summary, r"^\d{4}-\d\d-\d\d \d\d:\d\d · .* · \d+ ok, \d+ failed: fail, .* · reboot needed$")

    def test_overview_while_a_step_runs(self):
        steps = self.tmp / "steps"
        make_step(steps, "a", info='description = "A"\norder = 1\n')
        make_step(
            steps,
            "b",
            info='description = "B"\norder = 2\n',
            update='cat "$RUNS/last/overview.txt" "$RUNS/last/summary.txt"\n',
        )
        self.update(steps, runs_dir=self.runs)
        seen = (self.runs / "last" / "b.log").read_text()
        self.assertRegex(seen, r" ok        a ")
        self.assertRegex(seen, r"Not finished: b started at \d\d:\d\d:\d\d and has not ended\.")
        self.assertIn("1 ok · not finished", seen)
        self.assertNotIn("Not finished", (self.runs / "last" / "overview.txt").read_text())

    def test_note_after_the_run(self):
        steps = self.tmp / "steps"
        make_step(steps, "a")
        with tempfile.TemporaryFile() as out:
            end = run_update([steps], self.os_release, self.tmp / "no-ostree", out.fileno(), runs_dir=self.runs)
        end.note("Reboot at 04:23 (from the menu).", "reboot at 04:23")
        overview = (self.runs / "last" / "overview.txt").read_text()
        self.assertIn("\n Reboot at 04:23 (from the menu).\n", overview)
        self.assertRegex((self.runs / "last" / "summary.txt").read_text(), r" · 1 ok · reboot at 04:23\n$")
        end.note("Reboot at 04:23 (from the menu) failed: systemctl reboot failed.", "reboot failed")
        overview = (self.runs / "last" / "overview.txt").read_text()
        self.assertNotIn("(from the menu).", overview)  # the new note replaces the old one
        self.assertIn(" systemctl reboot failed.", overview)

    def test_self_line_in_the_saved_overview(self):
        steps = self.tmp / "steps"
        make_step(steps, "a")
        self.update(steps, runs_dir=self.runs, self_result=SelfUpdate("ok", "v0.3.0 → v0.4.0", 1.2))
        self.assertIn(" ok        self ", (self.runs / "last" / "overview.txt").read_text())

    def test_without_runs_dir(self):
        steps = self.tmp / "steps"
        make_step(steps, "a")
        self.assertEqual(self.update(steps)[0], 0)
        self.assertFalse(self.runs.exists())


class SummaryLineTest(unittest.TestCase):
    def result(self, step_id, status, reboot=False, received=None):
        return Result(Step(id=step_id, path=Path("/x")), status, 0, 1.0, reboot=reboot, received=received)

    def test_line(self):
        results = [
            self.result("dnf", "ok", reboot=True, received=412_000_000),
            self.result("rustup", "FAILED", received=3_000_000),
            self.result("x", "skipped"),
        ]
        line = summary_line(results, NOW, NOW + datetime.timedelta(minutes=4, seconds=12), "")
        self.assertEqual(
            line, "2026-11-29 04:19 · 4m 12s · 415.0 MB downloaded · 2 ok, 1 failed: rustup · reboot needed"
        )

    def test_all_ok_and_note(self):
        line = summary_line([self.result("dnf", "ok")], NOW, NOW, "not finished")
        self.assertEqual(line, "2026-11-29 04:19 · 0s · 1 ok · not finished")


class ShowLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runs = self.tmp / "hausmeister" / "runs"
        self.stderr = self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))

    def add_run(self, minute, overview=None, summary=None):
        run = new_run_dir(self.runs, NOW + datetime.timedelta(minutes=minute))
        if overview is not None:
            write(run / "overview.txt", overview)
        if summary is not None:
            write(run / "summary.txt", summary + "\n")
        return run

    def show(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = show_log(self.runs, *args)
        return code, out.getvalue()

    def test_no_run(self):
        code, out = self.show(1, False)
        self.assertEqual(code, 1)
        self.assertIn("No run yet", out)

    def test_last_and_earlier(self):
        old = self.add_run(0, " old overview\n")
        new = self.add_run(1, " new overview\n")
        self.assertEqual(self.show(1, False), (0, f" new overview\n Logs: {short_path(new)}/\n"))
        self.assertEqual(self.show(2, False), (0, f" old overview\n Logs: {short_path(old)}/\n"))

    def test_no_such_run(self):
        self.add_run(0, "x\n")
        for number in (0, 2, -1):
            with self.subTest(number=number):
                self.assertEqual(self.show(number, False), (2, ""))
        self.assertIn("there is no run 2. 1 run is kept", self.stderr.getvalue())

    def test_missing_overview(self):
        self.add_run(0)
        code, out = self.show(1, False)
        self.assertEqual(code, 0)
        self.assertIn("No overview", out)

    def test_list(self):
        self.add_run(0, summary="2026-11-29 04:19 · 1 ok")
        second = self.add_run(1)
        self.assertEqual(self.show(1, True), (0, f"  1  {second.name}\n  2  2026-11-29 04:19 · 1 ok\n"))

    def test_main(self):
        self.add_run(0, " the overview\n")
        out = io.StringIO()
        with mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.tmp)), contextlib.redirect_stdout(out):
            self.assertEqual(main(["log"]), 0)
            self.assertEqual(main(["log", "--list"]), 0)
        self.assertIn(" the overview\n", out.getvalue())


if __name__ == "__main__":
    unittest.main()
