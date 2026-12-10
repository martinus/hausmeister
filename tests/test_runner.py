import datetime
import os
import pty
import re
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import DISTRO, FEDORA_44, FIXTURE_STEPS, make_step, write

from hausmeister.cli import main
from hausmeister.overview import (
    RunInfo,
    Stop,
    format_duration,
    render_overview,
    render_table,
)
from hausmeister.runner import Result, Runner, describe_exit, last_lines, spawn_update
from hausmeister.steps import State, Step, base_env, load_steps
from hausmeister.tmux import tmux_window_name
from hausmeister.update import run_update

PRINT_CTTY = "print('ctty', open('/proc/self/stat').read().rsplit(')', 1)[1].split()[4], flush=True)"


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.enterContext(mock.patch.dict(os.environ, FAKE_OS_RELEASE=str(self.os_release)))
        self.out = self.enterContext(tempfile.TemporaryFile())
        self.all_steps = {s.id: s for s in load_steps(FIXTURE_STEPS)}

    def run_steps(self, *ids):
        steps = [self.all_steps[i] for i in ids]
        results, stopped = self.runner().run_steps(steps)
        self.assertFalse(stopped)
        return {r.step.id: r for r in results}

    def runner(self, **kwargs):
        return Runner(base_env(DISTRO), self.out.fileno(), self.os_release, **kwargs)

    def output(self):
        self.out.seek(0)
        return self.out.read().decode()

    def test_success(self):
        r = self.run_steps("ok")["ok"]
        self.assertEqual((r.status, r.exit_code, r.reason, r.note, r.reboot), ("ok", 0, "", "", False))
        self.assertEqual(r.tail, ["all fine"])
        self.assertRegex(self.output(), r"── \d\d:\d\d:\d\d · 1/1 · ok ──\n")
        self.assertIn("all fine", self.output())

    def test_position(self):
        seen = []
        steps = [self.all_steps[i] for i in ("fail", "ok")]
        before = lambda step, position, results: seen.append((step.id, position, len(results)))  # noqa: E731
        self.runner().run_steps(steps, before)
        self.assertEqual(seen, [("fail", "1/2", 0), ("ok", "2/2", 1)])
        self.assertRegex(self.output(), r"· 1/2 · fail ──\n(.|\n)*· 2/2 · ok ──\n")

    def test_no_sudo_counts_too(self):
        steps = [Step(id="root", path=self.tmp, sudo=True), self.all_steps["ok"]]
        seen = []
        before = lambda step, position, results: seen.append((step.id, position))  # noqa: E731
        self.runner(have_sudo=False).run_steps(steps, before)
        self.assertEqual(seen, [("ok", "2/2")])

    def test_failure_does_not_stop_the_run(self):
        results = self.run_steps("fail", "ok")
        self.assertEqual((results["fail"].status, results["fail"].exit_code), ("FAILED", 1))
        self.assertEqual(results["fail"].tail, ["first line", "something broke"])
        self.assertEqual(results["ok"].status, "ok")

    def test_reason_file(self):
        r = self.run_steps("reason")["reason"]
        self.assertEqual((r.status, r.exit_code, r.reason), ("FAILED", 3, "Network is down"))

    def test_note_file(self):
        r = self.run_steps("note")["note"]
        self.assertEqual((r.status, r.note), ("ok", "Firmware updates available"))

    def test_reboot_file(self):
        self.assertTrue(self.run_steps("reboot")["reboot"].reboot)

    def test_command_not_found(self):
        r = self.run_steps("missing-command")["missing-command"]
        self.assertEqual((r.status, r.exit_code), ("FAILED", 127))

    def test_release_change_fails_the_step(self):
        results = self.run_steps("release-change", "ok")
        r = results["release-change"]
        self.assertEqual((r.status, r.exit_code), ("FAILED", 0))
        self.assertEqual(r.reason, "The distribution release changed (44 → 99).")
        self.assertEqual(results["ok"].status, "ok")

    def test_environment(self):
        self.run_steps("env")
        out = self.output().replace("\r\n", "\n")
        self.assertIn("SUDO=sudo -n\n", out)
        self.assertIn("DISTRO=fedora\nVERSION_ID=44\n", out)
        self.assertIn(f"STEP_DIR={self.all_steps['env'].path}\n", out)
        self.assertIn(f"PWD={Path.home()}\n", out)
        self.assertIn("stdout is a terminal\n", out)

    def test_step_keeps_the_controlling_terminal(self):
        """sudo caches the password per terminal. The step must have the controlling
        terminal of hausmeister, else `sudo -n` does not find the password of `sudo -v`."""
        pid, fd = pty.fork()  # gives the child a controlling terminal, like a real shell
        if pid == 0:
            try:
                exec(PRINT_CTTY)
                spawn_update([sys.executable, "-c", PRINT_CTTY], dict(os.environ), Path.home(), 1)
            finally:
                os._exit(0)
        output = b""
        while True:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            output += data
        os.close(fd)
        os.waitpid(pid, 0)
        ttys = re.findall(r"ctty (\d+)", output.decode())
        self.assertEqual(len(ttys), 2, output)
        self.assertNotEqual(ttys[0], "0")
        self.assertEqual(ttys[1], ttys[0])

    def test_update_that_cannot_start(self):
        step = Step(id="gone", path=self.tmp / "gone")
        results, _ = self.runner().run_steps([step])
        self.assertEqual((results[0].status, results[0].exit_code), ("FAILED", 127))

    def ctrl_c_step(self, step_id, presses, exit_code):
        """A step that presses Ctrl-C: it sends SIGINT to hausmeister, its parent.
        The pause keeps two signals apart: the kernel merges a signal that comes
        while the same one is still pending, as no human double press would."""
        kills = "".join("kill -INT $PPID\nsleep 0.3\n" for _ in range(presses))
        return make_step(self.tmp / "steps", step_id, f'description = "{step_id}"\n', kills + f"exit {exit_code}\n")

    def ctrl_c_run(self, *specs):
        for step_id, presses, exit_code in specs:
            self.ctrl_c_step(step_id, presses, exit_code)
        return self.runner().run_steps(load_steps(self.tmp / "steps"))

    def test_ctrl_c_cancels_the_step(self):
        results, stopped = self.ctrl_c_run(("a", 1, 130), ("b", 0, 0))
        self.assertEqual([(r.status, r.reason) for r in results], [("cancelled", "cancelled"), ("ok", "")])
        self.assertFalse(stopped)

    def test_ctrl_c_twice_stops_the_run(self):
        results, stopped = self.ctrl_c_run(("a", 2, 130), ("b", 0, 0))
        self.assertEqual([r.step.id for r in results], ["a"])
        self.assertTrue(stopped)

    def test_ctrl_c_twice_across_two_steps_stops_the_run(self):
        # Most tools exit on the first Ctrl-C, so the second press comes in the next step.
        results, stopped = self.ctrl_c_run(("a", 1, 130), ("b", 1, 130), ("c", 0, 0))
        self.assertEqual([r.status for r in results], ["cancelled", "cancelled"])
        self.assertTrue(stopped)

    def test_ctrl_c_twice_in_the_last_step(self):
        """No other step is left, so the run was not stopped: the step is cancelled."""
        results, stopped = self.ctrl_c_run(("a", 2, 130))
        self.assertEqual((results[0].status, stopped), ("cancelled", False))

    def test_ctrl_c_ignored_by_a_step_that_succeeds(self):
        results, stopped = self.ctrl_c_run(("a", 1, 0))
        self.assertEqual((results[0].status, stopped), ("ok", False))

    def test_ctrl_c_between_steps_does_not_crash(self):
        def before(step, position, results):
            os.kill(os.getpid(), signal.SIGINT)

        results, stopped = self.runner().run_steps([self.all_steps["ok"]], before)
        self.assertEqual((results[0].status, stopped), ("ok", False))

    def test_background_child_that_keeps_writing(self):
        pid_file = self.tmp / "pid"
        loop = f'(for _ in $(seq 200); do echo more; sleep 0.05; done) &\necho $! > "{pid_file}"\nexit 0\n'
        make_step(self.tmp / "steps", "chatty", update=loop)
        self.enterContext(mock.patch("hausmeister.runner.AFTER_EXIT", 0.1))
        self.addCleanup(lambda: os.kill(int(pid_file.read_text()), signal.SIGKILL))
        start = time.monotonic()
        results, _ = self.runner().run_steps(load_steps(self.tmp / "steps"))
        self.assertEqual(results[0].status, "ok")
        self.assertLess(time.monotonic() - start, 5)


class LastLinesTest(unittest.TestCase):
    def test_progress_bar_and_colours(self):
        output = b"\x1b[32mone\x1b[0m\r\n\r\n 10%\r 50%\r100%\r\ntwo  \r\n"
        self.assertEqual(last_lines(output), ["one", "100%", "two"])

    def test_cursor_to_line_start(self):
        # fwupd moves the cursor with ESC[G, sudo under systemd adds OSC 3008 that ends with ESC \
        output = (
            b"\x1b]3008;start=1;comm=sudo\x1b\\Updating lvfs\r\n"
            b"\x1b[G\x1b[KDownloading 10%\x1b[?25l\x1b[G\x1b[KDownloading 100%\x1b[?25l\x1b[?25h\r\n"
            b"checksum wrong\r\n\x1b]3008;end=1\x1b\\"
        )
        self.assertEqual(last_lines(output), ["Updating lvfs", "Downloading 100%", "checksum wrong"])

    def test_redrawn_lines(self):
        # claude goes up a line, writes only the cells that changed, and jumps over blanks with ESC[nG
        output = (
            "\x1b7\x1b[r\x1b8\x1b[?25hUpdating\x1b[10Gmarketplaces...\r\r\n"
            "\x1b[?25l\r\x1b[1A1 m\x1b[5Grketpl\x1b[12Gce could not be\x1b[28Grefreshed\x1b[38G(see"
            "\x1b[43G--debug):\x1b[53Grnd-ai-knowledgebase\r\r\n"
            "\u2718\x1b[3GUpdated\x1b[11G3\x1b[13Gmarketplaces,\x1b[27Gbut\x1b[31Gnot\x1b[35Gall\r\r\n"
            "\x1b[?25h\x1b(B\x0f\x1b[?1016l\x1b[>4m\x1b[<u\x1b7\x1b[r\x1b8"
        ).encode()
        self.assertEqual(
            last_lines(output),
            [
                "1 marketplace could not be refreshed (see --debug): rnd-ai-knowledgebase",
                "\u2718 Updated 3 marketplaces, but not all",
            ],
        )

    def test_cursor_moves_and_erase(self):
        output = b"abcdef\x1b[3D\x1b[KX\r\nline 2\r\nline 3\r\x1b[1A\x1b[2C!\x1b[1B\rlast\x1b[J\r\n\tend\x08\x08ND"
        self.assertEqual(last_lines(output), ["abcX", "li!e 2", "last", "        eND"])

    def test_only_the_last_lines(self):
        output = "".join(f"line {i}\r\n" for i in range(10)).encode()
        self.assertEqual(last_lines(output, 5), [f"line {i}" for i in range(5, 10)])
        many = "".join(f"line {i}\r\n" for i in range(100)).encode()
        self.assertEqual(len(last_lines(many)), 40)


class OverviewTest(unittest.TestCase):
    def test_overview(self):
        def step(step_id, state, detail=""):
            return Step(id=step_id, path=Path("/x"), state=state, detail=detail)

        dnf = step("dnf", State.INSTALLED)
        rustup = step("rustup", State.INSTALLED)
        fwupd = step("fwupd", State.INSTALLED)
        steps = [
            dnf,
            rustup,
            fwupd,
            step("flatpak-system", State.NOT_IN_USE),
            step("apt", State.NOT_INSTALLED, detail="missing apt-get"),
            step("snap", State.NOT_INSTALLED),
            step("mine", State.BROKEN, detail="update is not executable"),
        ]
        results = [
            Result(dnf, "ok", 0, 185.4, reboot=True),
            Result(fwupd, "ok", 0, 4.04, note="Firmware updates available. Run: fwupdmgr update"),
            Result(rustup, "FAILED", 1, 6.2, reason="A download failed.", tail=["error: could not download"]),
        ]
        started = datetime.datetime(2026, 11, 6, 4, 19, 0)
        text = render_overview(
            RunInfo(DISTRO, steps, started), results, started + datetime.timedelta(seconds=252), False
        )
        self.assertEqual(
            text,
            "\n".join(
                [
                    " hausmeister · Fedora Linux 44 · 04:19 to 04:23",
                    "",
                    "                                                                                time",
                    " ok        dnf                                                                3m 05s",
                    " ok        fwupd           Firmware updates available. Run: fwupdmgr update       4s",
                    " FAILED    rustup                                                                 6s",
                    " " + "─" * 83,
                    " total                                                                        3m 15s",
                    "",
                    " Not in use: flatpak-system. Not installed: apt, snap. Broken: mine (update is not executable).",
                    "",
                    " Reboot needed (dnf).",
                    "",
                    " ✘ rustup · exit code 1",
                    "   Reason: A download failed.",
                    "   > error: could not download",
                    "",
                ]
            ),
        )

    def test_nothing_ran(self):
        started = datetime.datetime(2026, 11, 6, 4, 19, 0)
        info = RunInfo(DISTRO, [], started)
        self.assertIn(" No step applies on this machine.", render_overview(info, [], started, None))
        text = render_overview(info, [], started, Stop.AT_SUDO)
        self.assertIn(" Stopped at the sudo password. No step ran.", text)
        self.assertNotIn("No step applies", text)
        self.assertIn(" Stopped with Ctrl-C.", render_overview(info, [], started, Stop.CTRL_C))

    def test_signal(self):
        self.assertEqual(describe_exit(-15), "killed by signal 15")

    def test_not_run(self):
        step = Step(id="dnf", path=Path("/x"), state=State.INSTALLED)
        ran = Step(id="uv", path=Path("/x"), state=State.INSTALLED)
        results = [Result(step, "FAILED", 0, 0.0, ran=False), Result(ran, "ok", 0, 2)]
        lines = render_table(results, lambda text, colour: text)
        self.assertRegex(lines[1], r" FAILED +dnf +–$")

    def test_format_duration(self):
        self.assertEqual(
            [format_duration(s) for s in (0.04, 0.6, 9.94, 12.9, 59.6, 60, 185.4, 3725)],
            ["0s", "1s", "10s", "13s", "1m 00s", "1m 00s", "3m 05s", "1h 02m"],
        )


class UpdateCommandTest(unittest.TestCase):
    """The update command end to end, with the fixture steps only."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.enterContext(mock.patch.dict(os.environ, FAKE_OS_RELEASE=str(self.os_release)))
        self.out = self.enterContext(tempfile.TemporaryFile())
        self.enterContext(mock.patch("sys.stderr", new=self.enterContext(tempfile.TemporaryFile(mode="w+"))))

    def update(self, steps_dir):
        code = run_update(steps_dir, self.os_release, self.tmp / "no-ostree-booted", self.out.fileno()).code
        self.out.seek(0)
        return code, self.out.read().decode()

    def test_all_ok(self):
        steps = self.tmp / "steps"
        make_step(steps, "unused", update="exit 1\n", condition="exit 1\n")
        code, out = self.update(steps)
        self.assertEqual(code, 0)
        self.assertIn(" No step applies on this machine.", out)

    def test_failures_give_exit_code_1(self):
        code, out = self.update(FIXTURE_STEPS)
        self.assertEqual(code, 1)
        self.assertIn(" hausmeister · Fedora Linux 44 · ", out)
        self.assertIn(" ✘ reason · exit code 3\n   Reason: Network is down", out)
        self.assertIn(" Reboot needed (reboot).", out)

    def test_only_the_failed_steps_again(self):
        """The ids of the failed steps come back in RunEnd, and only runs just those."""
        steps = self.tmp / "steps"
        make_step(steps, "a")
        make_step(steps, "b", update="exit 1\n")
        make_step(steps, "c", update="exit 2\n")
        titles = []
        end = run_update(steps, self.os_release, self.tmp / "x", self.out.fileno(), title=titles.append)
        self.assertEqual(end.failed, ("b", "c"))
        titles.clear()
        end = run_update(steps, self.os_release, self.tmp / "x", self.out.fileno(), title=titles.append, only={"c"})
        self.assertEqual(titles, ["1/1 c", "1 failed"])
        self.assertEqual((end.code, end.failed), (1, ("c",)))

    def test_title(self):
        titles = []
        steps = self.tmp / "steps"
        make_step(steps, "a")
        make_step(steps, "b")
        run_update(steps, self.os_release, self.tmp / "x", self.out.fileno(), title=titles.append)
        self.assertEqual(titles, ["1/2 a", "2/2 b", "done"])
        titles.clear()
        run_update(FIXTURE_STEPS, self.os_release, self.tmp / "x", self.out.fileno(), title=titles.append)
        self.assertRegex(titles[-1], r"^\d+ failed$")

    def test_ctrl_c_after_the_last_step(self):
        """A press after the last step still gives the overview."""

        def title(text):
            if text in ("done", "1 failed"):
                os.kill(os.getpid(), signal.SIGINT)

        steps = self.tmp / "steps"
        make_step(steps, "a")
        run_update(steps, self.os_release, self.tmp / "x", self.out.fileno(), title=title)
        self.out.seek(0)
        self.assertIn(" ok        a ", self.out.read().decode())

    def test_tmux_window_name(self):
        bin_dir = self.tmp / "bin"
        log = self.tmp / "tmux.log"
        write(bin_dir / "tmux", f'#!/bin/sh\necho "$*" >> {log}\n', executable=True)
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "TMUX": "/tmp/tmux-1000/default,1,0", "TMUX_PANE": "%3"}
        with mock.patch.dict(os.environ, env):
            tmux_window_name("2/7 dnf")
        self.assertEqual(log.read_text(), "rename-window -t %3 2/7 dnf\n")
        with mock.patch.dict(os.environ, {"PATH": env["PATH"]}, clear=True):
            tmux_window_name("outside of tmux")
        self.assertEqual(log.read_text(), "rename-window -t %3 2/7 dnf\n")

    def test_refuses_root(self):
        with mock.patch.object(os, "geteuid", return_value=0), mock.patch("hausmeister.cli.run_update") as update:
            self.assertEqual(main(["update"]), 2)
        update.assert_not_called()

    def test_no_command_shows_help(self):
        with (
            mock.patch("sys.stdout", new=self.enterContext(tempfile.TemporaryFile(mode="w+"))) as out,
            mock.patch("hausmeister.cli.run_update") as update,
        ):
            self.assertEqual(main([]), 0)
            out.seek(0)
            self.assertIn("usage: hausmeister", out.read())
        update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
