"""The command line: argparse and main(), with the commands update, steps
and log. `hausmeister update` goes through these phases, in this order:

1. the run lock: if another process runs, show it and stop
2. self-update: may restart the process with the new code
3. tmux: may replace the process with tmux, which runs it again
4. the run itself, in update.py
5. the end: --then, or the menu. "again" in the menu runs the failed steps
   once more, as a run of their own, and shows the menu again

A new command is a new subparser in build_parser() and a function here. Its
logic goes into a module of its own, below this one in LAYERS.
"""

import argparse
import os
import sys
from collections.abc import Callable, Collection

from hausmeister.explain import render_steps
from hausmeister.history import run_lock_path, runs_dir_path, show_log
from hausmeister.power import THEN_CHOICES, RunEnd, end_menu, power, run_then, systemctl, systemctl_unattended
from hausmeister.selfupdate import RestartFailed, SelfUpdate, run_self_update, version
from hausmeister.system import BUILTIN_STEPS, try_lock, warn
from hausmeister.term import cbreak, key_within, read_key, use_colours
from hausmeister.tmux import show_run_in_progress, start_tmux, tmux_window_name
from hausmeister.update import discover, run_update


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hausmeister", description="Update the system and your tools.")
    parser.add_argument("-v", "--version", action="store_true", help="show the version and stop")
    commands = parser.add_subparsers(dest="command")
    update_parser = commands.add_parser("update", help="run every step that applies, then show an overview")
    update_parser.add_argument(
        "--then",
        choices=THEN_CHOICES,
        help="when the run is done: reboot, power off, or reboot only when a step needs it. "
        "Not when a step failed. A countdown of 30 s lets you cancel it.",
    )
    commands.add_parser("steps", help="show the steps in run order: which run, and why the others don't")
    log_parser = commands.add_parser("log", help="show the overview of an earlier run")
    log_parser.add_argument("run", nargs="?", type=int, default=1, help="1 is the last run (default), 2 the one before")
    log_parser.add_argument("--list", action="store_true", help="show one line per kept run")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(f"hausmeister {version()}")
        return 0
    if args.command == "log":
        return show_log(runs_dir_path(), args.run, args.list)
    if args.command == "steps":
        return steps_command()
    if args.command == "update":
        return update_command(args, argv)
    parser.print_help()
    return 0


def steps_command() -> int:
    """hausmeister steps: what hausmeister update would run, and in which order. Changes nothing."""
    distro, steps, _ = discover(BUILTIN_STEPS)
    print(render_steps(steps, distro.name, use_colours(1, os.environ)), end="")
    return 0


def refuse_root() -> bool:
    """True, with a warning, when hausmeister runs as root."""
    if os.geteuid() == 0:
        warn("do not run hausmeister as root. Steps that need root use sudo.")
        return True
    return False


def update_command(args: argparse.Namespace, argv: list[str]) -> int:
    if refuse_root():
        return 2

    interactive = os.isatty(0)
    # One run at a time. The lock is not inherited by exec: the restarted
    # process, and the one in tmux, take it again.
    with try_lock(run_lock_path()) as held:
        if not held:
            warn(show_run_in_progress(os.environ, interactive, os.execv))
            return 1
        try:
            self_result = run_self_update(argv)
        except RestartFailed as e:
            warn(str(e))
            return 1
        note = start_tmux(os.environ, interactive, os.execv, argv=tuple(argv), self_result=self_result)
        if note:
            warn(note)
        end = run_steps(interactive, self_result)
    return finish(end, args.then, interactive)


def run_steps(interactive: bool, self_result: SelfUpdate | None = None, only: Collection[str] | None = None) -> RunEnd:
    return run_update(
        BUILTIN_STEPS,
        runs_dir=runs_dir_path(),
        self_result=self_result,
        running_version=version(),
        title=tmux_window_name,
        ask=(lambda: read_key(0)) if interactive else None,
        only=only,
    )


def run_again(failed: Collection[str]) -> RunEnd | None:
    """For "again" in the menu: the failed steps once more, without the
    self-update. None when another run holds the lock."""
    with try_lock(run_lock_path()) as held:
        if not held:
            warn("another run is in progress, so the failed steps do not run again.")
            return None
        return run_steps(True, only=failed)


def finish(
    end: RunEnd,
    then: str | None,
    interactive: bool,
    again: Callable[[Collection[str]], RunEnd | None] = run_again,
) -> int:
    """--then, else the menu when you are there. Returns the exit code of the
    last run."""
    if then:
        with cbreak(0):
            if run_then(then, end, 1, lambda timeout: key_within(0, timeout), systemctl_unattended):
                return end.code
    while interactive and show_menu(end):
        end = again(end.failed) or end
    return end.code


def show_menu(end: RunEnd) -> bool:
    """The end menu for this run. True when you chose to run the failed steps again."""
    return end_menu(
        lambda: read_key(0),
        lambda action: power(action, "from the menu", end.note, systemctl),
        1,
        use_colours(1, os.environ),
        again=bool(end.failed),
    )
