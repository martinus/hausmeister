"""The terminal: colours, and keys without Enter. Escape sequences and raw
key input go here, the text that uses them goes to overview.py or power.py."""

import contextlib
import os
import select
import termios
import time
import tty
from collections.abc import Iterator, Mapping

GREEN, RED, BOLD, DIM, RESET = "\x1b[32m", "\x1b[31m", "\x1b[1m", "\x1b[2m", "\x1b[0m"
KEY_CAP, KEY_CAP_END = "\x1b[1;7m", "\x1b[0m"  # reverse video: a key looks like a key cap


def use_colours(fd: int, env: Mapping[str, str]) -> bool:
    return os.isatty(fd) and env.get("TERM", "dumb") != "dumb" and "NO_COLOR" not in env


def key_menu(items: tuple[tuple[str, str], ...], colours: bool) -> str:
    """A menu line from (key, label) pairs, the same in each menu: "[r] reboot
    · [q] quit", and with colours each key looks like a key cap."""
    if not colours:
        return " " + " · ".join(f"[{key}] {label}" for key, label in items)
    return " " + "   ".join(f"{KEY_CAP} {key} {KEY_CAP_END} {label}" for key, label in items)


def paint(text: str, colour: str, colours: bool) -> str:
    """text in colour, if colours are on and there is a colour."""
    return f"{colour}{text}{RESET}" if colours and colour else text


@contextlib.contextmanager
def cbreak(fd: int) -> Iterator[None]:
    """Keys come one by one, without Enter. Does nothing if fd is no terminal.
    setcbreak flushes: the keys typed before, e.g. into a step that hung, are
    dropped. So a key meant for a step never chooses in a menu after it."""
    if not os.isatty(fd):
        yield
        return
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def read_key(fd: int) -> str:
    """Read one key without Enter, with all bytes of it: an arrow key is
    "\x1b[A", Esc alone is "\x1b". Returns "" at the end of the input."""
    try:
        with cbreak(fd):
            return os.read(fd, 16).decode(errors="replace")
    except (OSError, KeyboardInterrupt):
        return ""


def key_within(fd: int, timeout: float) -> bool:
    """True if a key comes within timeout. Without a terminal, only waits."""
    if not os.isatty(fd):
        time.sleep(timeout)
        return False
    if not select.select([fd], [], [], timeout)[0]:
        return False
    os.read(fd, 64)  # all bytes of the key, e.g. of an arrow key
    return True
