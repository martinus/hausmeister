"""Power: no sleep while the steps run, and the end of a run: the menu
(again, reboot, power off, quit) and --then (reboot or power off on its own).
A new action at the end of a run goes here, cli.finish() calls it."""

import contextlib
import dataclasses
import datetime
import os
import signal
import subprocess
from collections.abc import Callable, Iterator

from hausmeister.system import run_quiet, write_all
from hausmeister.term import KEY_CAP, KEY_CAP_END

# Idle sleep would stop a run that you left alone, e.g. in the middle of dnf.
INHIBIT = ("systemd-inhibit", "--what=sleep:idle", "--who=hausmeister", "--why=Updating", "sleep", "infinity")


@contextlib.contextmanager
def no_sleep(command: tuple[str, ...] | list[str] = INHIBIT) -> Iterator[None]:
    """Hold a systemd inhibitor lock while the steps run. Without systemd or
    without the permission, the run goes on without it."""
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        proc = None
    try:
        yield
    finally:
        if proc:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)  # also the sleep under systemd-inhibit
            proc.wait()


Note = Callable[[str, str], None]


def no_note(line: str, short: str) -> None:
    pass


@dataclasses.dataclass
class RunEnd:
    """What the end of a run needs to know about it."""

    code: int  # 1 if a step failed or the run was stopped, else 0
    reboot: bool  # a step needs a reboot
    # note(line, short) saves the overview and the summary of the run again,
    # with one more line in the overview and one more part in the summary.
    note: Note = no_note
    failed: tuple[str, ...] = ()  # the ids of the steps that failed, for "again" in the menu


POWER_WORDS = {"reboot": "Reboot", "poweroff": "Power off"}
PowerFn = Callable[[str], bool]  # systemctl(action) -> True on success


def power(action: str, how: str, note: Note, run: PowerFn) -> bool:
    """Reboot or power off with run(action) -> True on success. The run folder
    gets the note first: after the reboot started, nothing can be written."""
    word = POWER_WORDS[action]
    clock = f"{datetime.datetime.now():%H:%M}"
    note(f"{word} at {clock} ({how}).", f"{word.lower()} at {clock}")
    if run(action):
        return True
    note(f"{word} at {clock} ({how}) failed: systemctl {action} failed.", f"{action} failed")
    return False


def systemctl(action: str) -> bool:
    """For the menu: you are there, polkit may ask for the password."""
    try:
        return subprocess.run(["systemctl", action]).returncode == 0  # no timeout: polkit may ask you
    except OSError:
        return False


# Nobody may be there to type a password. sudo -n works while the sudo cache of
# the steps is still alive, e.g. over ssh. In a local session, polkit allows
# systemctl reboot without a password.
UNATTENDED = (["sudo", "-n", "systemctl"], ["systemctl", "--no-ask-password"])


def systemctl_unattended(action: str) -> bool:
    """systemctl reboot or poweroff that never asks for a password."""
    return any(run_quiet([*prefix, action]) for prefix in UNATTENDED)


# ---------------------------------------------------------------------------
# The menu after the overview
# ---------------------------------------------------------------------------

# a is far from r and p on the keyboard: a slip can't reboot instead of retry.
AGAIN_ITEM = ("a", "again")
MENU_ITEMS = (("r", "reboot"), ("p", "power off"), ("q", "quit"))
MENU_ACTIONS = {"r": "reboot", "p": "poweroff"}  # key: systemctl action
QUIT_KEYS = ("q", "Q", "\r", "\n", "", "\x03", "\x04", "\x1b")  # "\x1b" is Esc, not an arrow key


def menu_text(colours: bool, again: bool = False) -> str:
    """The menu line, with "again" first when a step failed. With colours,
    each key looks like a key cap."""
    items = ((AGAIN_ITEM,) if again else ()) + MENU_ITEMS
    if not colours:
        return " " + " · ".join(f"[{key}] {label}" for key, label in items)
    return " " + "   ".join(f"{KEY_CAP} {key} {KEY_CAP_END} {label}" for key, label in items)


def end_menu(
    read: Callable[[], str], power_fn: PowerFn, out_fd: int, colours: bool = False, again: bool = False
) -> bool:
    """The menu after the overview. read() returns a key, power_fn("reboot" or
    "poweroff") True on success. With again, the menu offers to run the failed
    steps again: returns True when you chose that."""
    menu = menu_text(colours, again)
    write_all(out_fd, menu + "\n")
    while True:
        key = read()
        if again and key == AGAIN_ITEM[0]:
            return True
        if action := MENU_ACTIONS.get(key):
            if power_fn(action):
                return False
            write_all(out_fd, f" systemctl {action} failed.\n{menu}\n")
        elif key in QUIT_KEYS:
            return False


# ---------------------------------------------------------------------------
# --then: reboot or power off when the run is done
# ---------------------------------------------------------------------------

THEN_CHOICES = ("reboot", "poweroff", "reboot-if-needed")
COUNTDOWN = 30


def then_action(then: str, end: RunEnd) -> tuple[str, str]:
    """The systemctl action for --then, or "" and why it does not run."""
    action = "poweroff" if then == "poweroff" else "reboot"
    if end.code != 0:
        return "", f"--then {then}: a step failed or the run was stopped, so no {POWER_WORDS[action].lower()}."
    if then == "reboot-if-needed" and not end.reboot:
        return "", f"--then {then}: no step needs a reboot."
    return action, ""


def countdown(seconds: int, text: str, wait: Callable[[float], bool], out_fd: int) -> bool:
    """Count down on one line. wait(timeout) is True when a key came. Returns
    True when the time ran out, False when a key or Ctrl-C cancelled it."""
    try:
        for left in range(seconds, 0, -1):
            write_all(out_fd, f"\r {text} in {left:>2} s. Press any key to cancel.")
            if wait(1.0):
                break
        else:
            write_all(out_fd, "\n")
            return True
    except KeyboardInterrupt:
        pass
    write_all(out_fd, "\n Cancelled.\n")
    return False


def run_then(then: str, end: RunEnd, out_fd: int, wait: Callable[[float], bool], run: PowerFn) -> bool:
    """--then after the overview. True if the reboot or power off started."""
    action, why = then_action(then, end)
    if not action:
        write_all(out_fd, f" {why}\n")
        return False
    if not countdown(COUNTDOWN, POWER_WORDS[action], wait, out_fd):
        return False
    if power(action, f"--then {then}", end.note, run):
        return True
    write_all(out_fd, f" systemctl {action} failed, also with sudo -n.\n")
    return False
