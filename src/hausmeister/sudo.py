"""The sudo cache: ask for the password one time, then keep it alive.

sudo caches the password per terminal (timestamp_type=tty), so the steps must
keep the controlling terminal of hausmeister, see runner.spawn_update.
Everything about the password and its cache goes here.
"""

import enum
import subprocess
import threading
from collections.abc import Callable

from hausmeister.system import run_quiet, write_all
from hausmeister.term import RED, key_menu, paint

SUDO_NO_PASSWORD = ["sudo", "-n", "-k", "true"]
SUDO_VALIDATE = ["sudo", "-v"]
SUDO_REFRESH = ["sudo", "-n", "-v"]
SUDO_REFRESH_INTERVAL = 60.0
NO_SUDO = "No sudo password"


def needs_password(command: list[str] | None = None) -> bool:
    """False if sudo runs without a password, e.g. NOPASSWD in sudoers. Then
    there is nothing to ask and nothing to keep alive. -k ignores the cache:
    a password typed before in this terminal does not count, it expires."""
    return not run_quiet(command or SUDO_NO_PASSWORD)


def cache_sudo(command: list[str] | None = None) -> bool:
    """Ask for the sudo password one time. True if sudo has the password now.
    No timeout: you type the password."""
    try:
        return subprocess.run(command or SUDO_VALIDATE).returncode == 0  # no timeout: you type the password
    except (OSError, KeyboardInterrupt):
        return False


# a, as "again" in the end menu: r there reboots, so r must not mean "try again" here.
NO_PASSWORD_MENU = (("a", "try again"), ("c", "continue without them"), ("q", "quit"))
QUIT_KEYS = ("q", "", "\x03", "\x04", "\x1b")  # "" is Ctrl-C or the end of the input


class SudoAnswer(enum.Enum):
    """What get_sudo() ends with."""

    HAVE = "sudo has the password"
    WITHOUT = "go on without the steps that need root"
    QUIT = "quit, no step runs"


def get_sudo(
    root_steps: list[str], ask: Callable[[], str] | None, out_fd: int = 1, colours: bool = False
) -> SudoAnswer:
    """Ask for the sudo password. If sudo does not get it, e.g. after Ctrl-C
    at the prompt, ask what to do: ask() returns a key. Without ask (no
    terminal), go on without the steps that need root. It looks like a
    failure in the overview, and its menu like the one at the end of a run."""
    head = paint(f" ✘ sudo has no password · these steps need it: {', '.join(root_steps)}", RED, colours)
    menu = key_menu(NO_PASSWORD_MENU, colours)
    while not cache_sudo():
        if ask is None:
            return SudoAnswer.WITHOUT
        write_all(out_fd, f"\n{head}\n{menu}\n")
        while (key := ask().lower()) not in ("a", "c", *QUIT_KEYS):  # also with Caps Lock
            pass
        if key == "c":
            return SudoAnswer.WITHOUT
        if key != "a":
            return SudoAnswer.QUIT
    return SudoAnswer.HAVE


class SudoKeepAlive:
    """Refreshes the sudo cache in the background, so that a long step does not
    let it expire for the steps after it. The refresh keeps the controlling
    terminal of hausmeister, so it refreshes the same cache that the steps use.
    Use it with `with`."""

    def __init__(self, command: list[str] | None = None, interval: float | None = None):
        self.command = command or SUDO_REFRESH
        self.interval = interval or SUDO_REFRESH_INTERVAL
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sudo-keep-alive", daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            run_quiet(self.command)

    def __enter__(self) -> "SudoKeepAlive":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=15)
