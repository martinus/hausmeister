"""The command line: argparse and main(), with the commands update, steps
(and steps --select) and log. `hausmeister update` goes through
these phases, in this order:

1. config: read config.toml
2. the run lock: if another process runs, show it and stop
3. self-update: may restart the process with the new code
4. tmux: may replace the process with tmux, which runs it again
5. first run: choose the steps before the first update
6. the run itself, in update.py
7. the end: --then, or the menu

A new command is a new subparser in build_parser() and a function here. Its
logic goes into a module of its own, below this one in LAYERS.
"""

import argparse
import os
import sys
from pathlib import Path

from hausmeister.config import CannotRewrite, Config, config_path, load_config, save_selection
from hausmeister.explain import render_steps
from hausmeister.history import run_lock_path, runs_dir_path, show_log
from hausmeister.power import THEN_CHOICES, RunEnd, end_menu, no_note, power, run_then, systemctl, systemctl_unattended
from hausmeister.selection import choose_steps, initial_selection
from hausmeister.selfupdate import SELF_VAR, UPDATED_VAR, RestartFailed, SelfUpdate, self_update, version
from hausmeister.steps import Status, user_steps_dir
from hausmeister.system import BUILTIN_STEPS, SCRIPT, short_path, try_lock, warn
from hausmeister.term import cbreak, key_within, read_key, use_colours
from hausmeister.tmux import show_run_in_progress, start_tmux, tmux_window_name
from hausmeister.update import discover, run_update


def steps_dirs() -> list[Path]:
    """The built-in steps, then yours: a folder of yours replaces one of them."""
    return [BUILTIN_STEPS, user_steps_dir()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hausmeister", description="Update the system and your tools.")
    parser.add_argument("-v", "--version", action="store_true", help="show the version and stop")
    commands = parser.add_subparsers(dest="command")
    update_parser = commands.add_parser("update", help="run all selected steps that apply, then show an overview")
    update_parser.add_argument("--config", action="store_true", help=argparse.SUPPRESS)  # up to v0.3.0
    update_parser.add_argument(
        "--then",
        choices=THEN_CHOICES,
        help="when the run is done: reboot, power off, or reboot only when a step needs it. "
        "Not when a step failed. A countdown of 30 s lets you cancel it.",
    )
    steps_parser = commands.add_parser("steps", help="show the steps in run order: which run, and why the others don't")
    steps_parser.add_argument("--select", action="store_true", help="choose the steps, save them in config.toml")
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
    if args.command == "update" and args.config:
        warn("update --config is now: hausmeister steps --select")
        return select_command()
    if args.command == "steps":
        return select_command() if args.select else steps_command()
    if args.command == "update":
        return update_command(args, argv)
    parser.print_help()
    return 0


def steps_command() -> int:
    """hausmeister steps: what hausmeister update would run, and in which order. Changes nothing."""
    path, config = read_config()
    distro, steps, _ = discover(steps_dirs())
    print(render_steps(steps, config.selection, distro.name, short_path(path), use_colours(1, os.environ)), end="")
    return 0


def select_and_save(path: Path, selection: dict[str, bool] | None, title_prefix: str) -> dict[str, bool] | None:
    """Show the selection UI and save the result. None if cancelled. If it
    cannot be saved, it still holds for this run."""
    distro, steps, _ = discover(steps_dirs())
    title = f"{title_prefix} · {distro.name} · saves to {short_path(path)}"
    chosen = choose_steps(steps, initial_selection(steps, selection), title, os.isatty(0))
    if chosen is None:
        return None
    # Keep the entries of steps that are not here now, e.g. an own folder you moved away.
    merged = chosen | {k: v for k, v in (selection or {}).items() if k not in chosen}
    try:
        save_selection(path, merged)
    except CannotRewrite as e:
        warn(f"cannot save the selection: {e}.")
    except OSError as e:
        warn(f"cannot save the selection in {path}: {e.strerror}.")
    else:
        print(f"Saved the selection in {short_path(path)}.")
    return merged


def run_self_update(use_self_update: bool, argv: list[str]) -> SelfUpdate | None:
    """The self-update, or why it does not run. May restart the process."""
    if os.environ.get(UPDATED_VAR) == "1":
        # Restarted after the self-update or by tmux: show what the first process did.
        return SelfUpdate.decode(os.environ.get(SELF_VAR, ""))
    if not use_self_update:
        return SelfUpdate(Status.SKIPPED, "self_update = false in the config")
    return self_update(SCRIPT, argv, os.execv)


def refuse_root() -> bool:
    """True, with a warning, when hausmeister runs as root."""
    if os.geteuid() == 0:
        warn("do not run hausmeister as root. Steps that need root use sudo.")
        return True
    return False


def read_config() -> tuple[Path, Config]:
    """config.toml and what it says. Each problem is a warning."""
    path = config_path()
    config = load_config(path)
    for message in config.warnings:
        warn(message)
    return path, config


def select_command() -> int:
    """hausmeister steps --select: choose the steps and save them in config.toml."""
    if refuse_root():
        return 2
    path, config = read_config()
    if select_and_save(path, config.selection, "hausmeister · select steps") is None:
        print(f"Nothing saved, {short_path(path)} is as it was.")
    return 0


def update_command(args: argparse.Namespace, argv: list[str]) -> int:
    if refuse_root():
        return 2

    path, config = read_config()

    interactive = os.isatty(0)
    # One run at a time. The lock is not inherited by exec: the restarted
    # process, and the one in tmux, take it again.
    with try_lock(run_lock_path()) as held:
        if not held:
            warn(show_run_in_progress(os.environ, interactive, os.execv))
            return 1
        try:
            self_result = run_self_update(config.general.self_update, argv)
        except RestartFailed as e:
            warn(str(e))
            return 1
        note = start_tmux(os.environ, config.general.tmux, interactive, os.execv, tuple(argv), self_result)
        if note:
            warn(note)

        selection = config.selection
        end = None
        if selection is None and interactive:
            # The first run: choose the steps before the first update.
            selection = select_and_save(path, None, "hausmeister · first run · select steps")
            if selection is None:
                print("Nothing saved, nothing updated. Run hausmeister update again to choose the steps.")
        if selection is not None or not interactive:
            end = run_update(
                steps_dirs(),
                runs_dir=runs_dir_path(),
                selection=selection,
                self_result=self_result,
                running_version=version(),
                title=tmux_window_name,
                ask=(lambda: read_key(0)) if interactive else None,
            )
    return finish(end, args.then, interactive)


def finish(end: RunEnd | None, then: str | None, interactive: bool) -> int:
    """--then, else the menu when you are there. Returns the exit code."""
    if end and then:
        with cbreak(0):
            if run_then(then, end, 1, lambda timeout: key_within(0, timeout), systemctl_unattended):
                return end.code
    if interactive:
        note = end.note if end else no_note
        end_menu(
            lambda: read_key(0),
            lambda action: power(action, "from the menu", note, systemctl),
            1,
            use_colours(1, os.environ),
        )
    return end.code if end else 0
