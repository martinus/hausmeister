"""tmux re-exec and the end menu. The tests use a fake tmux
script and fake exec and run functions: nothing starts the real tmux,
systemctl."""

import io
import os
import pty
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import write

from hausmeister.cli import finish, main, run_again
from hausmeister.history import run_lock_path
from hausmeister.power import RunEnd, end_menu, menu_text
from hausmeister.system import SCRIPT, try_lock
from hausmeister.term import read_key
from hausmeister.tmux import show_run_in_progress, start_tmux


class Exec(Exception):
    pass


def fake_exec(calls):
    def exec_fn(file, argv):
        calls.append((file, argv))
        raise Exec

    return exec_fn


class StartTmuxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.tmp / "tmux.log"
        self.bin = self.tmp / "bin"
        self.tmux = write(
            self.bin / "tmux",
            f'#!/bin/sh\necho "$*" >> {self.log}\n[ "$1" = has-session ] && exit "$HAS_SESSION_RC"\n'
            '[ "$1" = display-message ] && echo "$CURRENT_SESSION"\nexit 0\n',
            executable=True,
        )
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin"}
        # tmux runs with the environment of hausmeister
        self.enterContext(mock.patch.dict(os.environ, HAS_SESSION_RC="1", CURRENT_SESSION="mine"))
        self.calls = []

    def start(self, stdin_is_tty=True):
        return start_tmux(self.env, stdin_is_tty, fake_exec(self.calls))

    def tmux_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def in_tmux(self, session):
        self.env.update(TMUX="/tmp/tmux-1000/default,1,0", TMUX_PANE="%1")
        os.environ["CURRENT_SESSION"] = session

    def test_already_in_tmux(self):
        self.in_tmux("mine")
        self.assertEqual(self.start(), "")
        self.assertEqual((self.calls, self.tmux_calls()), ([], []))

    def show(self, stdin_is_tty=True):
        return show_run_in_progress(self.env, stdin_is_tty, fake_exec(self.calls))

    def test_show_run_in_progress(self):
        os.environ["HAS_SESSION_RC"] = "0"
        with self.assertRaises(Exec):
            self.show()
        self.assertEqual(self.calls, [(str(self.tmux), [str(self.tmux), "attach-session", "-t", "=hausmeister"])])

    def test_show_run_in_progress_from_own_tmux(self):
        os.environ["HAS_SESSION_RC"] = "0"
        self.in_tmux("mine")
        with self.assertRaises(Exec):
            self.show()
        self.assertEqual(self.calls, [(str(self.tmux), [str(self.tmux), "switch-client", "-t", "=hausmeister"])])

    def test_run_in_progress_that_cannot_be_shown(self):
        """Only a note: no session, no terminal, a second window
        of the run itself, or tmux does not answer."""
        self.assertEqual(self.show(), "another run is in progress.")
        os.environ["HAS_SESSION_RC"] = "0"
        self.assertEqual(self.show(stdin_is_tty=False), "another run is in progress.")
        for session in ("hausmeister", ""):
            self.in_tmux(session)
            self.assertEqual(self.show(), "another run is in progress.")
        self.assertEqual(self.calls, [])

    def test_exec_that_fails(self):
        def exec_fn(file, argv):
            raise FileNotFoundError(file)

        self.assertEqual(start_tmux(self.env, True, exec_fn), "could not start tmux, running in this terminal.")

    def test_not_a_terminal(self):
        self.assertIn("not a terminal", self.start(stdin_is_tty=False))
        self.assertEqual(self.calls, [])

    def test_not_installed(self):
        self.env["PATH"] = str(self.tmp / "empty")
        self.assertEqual(self.start(), "tmux is not installed, running in this terminal.")
        self.assertEqual(self.calls, [])

    def test_new_session(self):
        with self.assertRaises(Exec):
            self.start()
        self.assertEqual(self.tmux_calls(), ["has-session -t =hausmeister"])
        file, argv = self.calls[0]
        self.assertEqual(file, str(self.tmux))
        self.assertEqual(
            argv,
            [
                str(self.tmux),
                "new-session",
                "-s",
                "hausmeister",
                "-e",
                f"PATH={self.env['PATH']}",
                "-e",
                "HAUSMEISTER_UPDATED=1",
                sys.executable,
                str(SCRIPT),
                "update",
            ],
        )

    def test_new_session_keeps_the_options(self):
        with self.assertRaises(Exec):
            start_tmux(self.env, True, fake_exec(self.calls), ("update", "--then", "reboot"))
        self.assertEqual(self.calls[0][1][-3:], ["update", "--then", "reboot"])

    def test_attach_to_running_session(self):
        os.environ["HAS_SESSION_RC"] = "0"
        with self.assertRaises(Exec):
            self.start()
        self.assertEqual(self.calls, [(str(self.tmux), [str(self.tmux), "attach-session", "-t", "=hausmeister"])])

    def test_exec_that_returns(self):
        note = start_tmux(self.env, True, lambda file, argv: None)
        self.assertEqual(note, "could not start tmux, running in this terminal.")


class EndMenuTest(unittest.TestCase):
    def menu(self, keys, ok=True, again=False):
        keys = iter(keys)
        self.runs = []
        out = self.enterContext(tempfile.TemporaryFile())

        def run(action):
            self.runs.append(action)
            return ok

        self.chose_again = end_menu(lambda: next(keys), run, out.fileno(), again=again)
        out.seek(0)
        return out.read().decode()

    def test_quit(self):
        for key in ("q", "\n", "\r", "", "\x03", "\x04", "\x1b"):
            with self.subTest(key=key):
                self.assertEqual(self.menu([key]), " [r] reboot · [p] power off · [q] quit\n")
                self.assertEqual(self.runs, [])
                self.assertFalse(self.chose_again)

    def test_again(self):
        out = self.menu(["a"], again=True)
        self.assertEqual(out, " [a] again · [r] reboot · [p] power off · [q] quit\n")
        self.assertTrue(self.chose_again)
        self.assertEqual(self.runs, [])

    def test_no_again_without_a_failure(self):
        self.menu(["a", "A", "q"])
        self.assertFalse(self.chose_again)

    def test_only_a_lower_case_a_is_again(self):
        self.menu(["A", "q"], again=True)
        self.assertFalse(self.chose_again)

    def test_colours(self):
        keys = iter(["p", "q"])
        with tempfile.TemporaryFile() as out:
            end_menu(lambda: next(keys), lambda action: False, out.fileno(), colours=True)
            out.seek(0)
            text = out.read().decode()
        cap = "\x1b[1;7m"
        menu = f" {cap} r \x1b[0m reboot   {cap} p \x1b[0m power off   {cap} q \x1b[0m quit"
        self.assertEqual(text, f"{menu}\n systemctl poweroff failed.\n{menu}\n")
        self.assertEqual(menu_text(False), " [r] reboot · [p] power off · [q] quit")
        again = f" {cap} a \x1b[0m again   {cap} r \x1b[0m reboot"
        self.assertTrue(menu_text(True, again=True).startswith(again))

    def test_other_keys_are_ignored(self):
        self.menu(["x", "R", "s", "\x1b[A", "q"])  # s was the shell, up to v0.2.0. Then an arrow key.
        self.assertEqual(self.runs, [])

    def test_reboot(self):
        self.menu(["r"])
        self.assertEqual(self.runs, ["reboot"])

    def test_power_off_that_fails(self):
        out = self.menu(["p", "q"], ok=False)
        self.assertEqual(self.runs, ["poweroff"])
        self.assertIn(" systemctl poweroff failed.\n", out)


class MainTest(unittest.TestCase):
    """main() with update, start_tmux and end_menu replaced, so nothing real runs."""

    def run_main(self, stdin_is_tty):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(tmp), TERM="xterm"))
        os.environ.pop("NO_COLOR", None)
        self.enterContext(mock.patch.object(os, "geteuid", return_value=1000))
        self.enterContext(mock.patch.object(os, "isatty", return_value=stdin_is_tty))
        self.enterContext(mock.patch("sys.stderr", new=self.enterContext(tempfile.TemporaryFile(mode="w+"))))
        start_tmux = self.enterContext(mock.patch("hausmeister.cli.start_tmux", return_value=""))
        self.enterContext(mock.patch("hausmeister.cli.run_self_update", return_value=None))
        self.enterContext(mock.patch("hausmeister.cli.version", return_value="v0.0.0"))
        update = self.enterContext(mock.patch("hausmeister.cli.run_update", return_value=RunEnd(1, False)))
        end_menu = self.enterContext(mock.patch("hausmeister.cli.end_menu", return_value=False))
        self.assertEqual(main(["update"]), 1)
        update.assert_called_once()
        self.assertEqual(update.call_args.kwargs["runs_dir"], tmp / "hausmeister" / "runs")
        return start_tmux, end_menu

    def test_tmux_arguments(self):
        start_tmux, _ = self.run_main(stdin_is_tty=False)
        self.assertEqual(start_tmux.call_args.args[1:], (False, os.execv))
        self.assertEqual(start_tmux.call_args.kwargs, {"argv": ("update",), "self_result": None})

    def test_menu_only_on_a_terminal(self):
        _, end_menu = self.run_main(stdin_is_tty=True)
        end_menu.assert_called_once()
        self.assertTrue(end_menu.call_args.args[3])  # colours: isatty is True, TERM is set in run_main
        _, end_menu = self.run_main(stdin_is_tty=False)
        end_menu.assert_not_called()


class FinishTest(unittest.TestCase):
    """The loop of the end menu: again runs the failed steps, then the menu comes back."""

    def finish(self, choices, ends):
        menu = self.enterContext(mock.patch("hausmeister.cli.end_menu", side_effect=choices))
        ends = iter(ends)
        self.again_calls = []

        def again(failed):
            self.again_calls.append(failed)
            return next(ends)

        code = finish(RunEnd(1, False, failed=("claude",)), None, True, again)
        return code, [c.kwargs["again"] for c in menu.call_args_list]

    def test_again_until_it_works(self):
        code, offered = self.finish([True, True, False], [RunEnd(1, False, failed=("claude",)), RunEnd(0, False)])
        self.assertEqual(code, 0)
        self.assertEqual(self.again_calls, [("claude",), ("claude",)])
        self.assertEqual(offered, [True, True, False])  # nothing failed in the last run: no again

    def test_another_run_holds_the_lock(self):
        code, offered = self.finish([True, False], [None])
        self.assertEqual(code, 1)  # the run before, which failed
        self.assertEqual(offered, [True, True])

    def test_run_again_takes_the_lock(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(tmp)))
        stderr = self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))
        update = self.enterContext(mock.patch("hausmeister.cli.run_update", return_value=RunEnd(0, False)))
        self.enterContext(mock.patch("hausmeister.cli.version", return_value="v0.0.0"))
        with try_lock(run_lock_path()) as held:
            self.assertTrue(held)
            self.assertIsNone(run_again(("claude",)))
        update.assert_not_called()
        self.assertIn("another run is in progress", stderr.getvalue())
        self.assertEqual(run_again(("claude",)), RunEnd(0, False))
        self.assertEqual(update.call_args.kwargs["only"], ("claude",))
        self.assertIsNone(update.call_args.kwargs["self_result"])  # no self-update line


class RunLockTest(unittest.TestCase):
    def test_another_run_holds_the_lock(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(tmp)))
        self.enterContext(mock.patch.object(os, "geteuid", return_value=1000))
        self.enterContext(mock.patch.object(os, "isatty", return_value=False))
        stderr = self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))
        self_update = self.enterContext(mock.patch("hausmeister.cli.run_self_update"))
        update = self.enterContext(mock.patch("hausmeister.cli.run_update"))
        with try_lock(run_lock_path()) as held:
            self.assertTrue(held)
            self.assertEqual(main(["update"]), 1)
        update.assert_not_called()
        self_update.assert_not_called()  # never change the step files under a run
        self.assertIn("another run is in progress", stderr.getvalue())


class ReadKeyTest(unittest.TestCase):
    def test_arrow_key_is_one_key(self):
        """All bytes of an arrow key come in one read: its Esc alone would quit the menu."""
        master, slave = pty.openpty()
        result = []
        reader = threading.Thread(target=lambda: result.append(read_key(slave)), daemon=True)
        try:
            reader.start()
            time.sleep(0.2)  # cbreak drops what came before it, so type when read_key waits
            os.write(master, b"\x1b[A")
            reader.join(timeout=2)
        finally:
            os.close(master)  # ends a read that still waits, so the test cannot hang
            reader.join(timeout=2)
            os.close(slave)
        self.assertEqual(result, ["\x1b[A"])

    def test_keys_typed_before_are_dropped(self):
        """An r typed into a step that hung must not reboot from the menu after it."""
        master, slave = pty.openpty()
        result = []
        reader = threading.Thread(target=lambda: result.append(read_key(slave)), daemon=True)
        try:
            os.write(master, b"r")  # typed during the run
            time.sleep(0.1)
            reader.start()
            time.sleep(0.2)
            os.write(master, b"a")  # typed when the menu waits
            reader.join(timeout=2)
        finally:
            os.close(master)  # ends a read that still waits, so the test cannot hang
            reader.join(timeout=2)
            os.close(slave)
        self.assertEqual(result, ["a"])

    def test_one_key_without_enter(self):
        master, slave = pty.openpty()
        try:
            before = termios.tcgetattr(slave)
            result = []
            reader = threading.Thread(target=lambda: result.append(read_key(slave)), daemon=True)
            reader.start()
            time.sleep(0.2)  # read_key has switched off the line mode and waits
            os.write(master, b"r")  # one key, no Enter
            reader.join(timeout=2)
            still_waiting = reader.is_alive()
            after = None if still_waiting else termios.tcgetattr(slave)
        finally:
            os.close(master)  # ends a read that still waits, so the test cannot hang
            reader.join(timeout=2)
            os.close(slave)
        self.assertFalse(still_waiting)
        self.assertEqual(result, ["r"])
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
