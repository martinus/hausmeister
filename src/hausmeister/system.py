"""What all other modules need from the operating system: the paths of the
install and of the XDG folders, messages, file writes, quiet subprocesses and
locks. A helper goes here only when it knows nothing about hausmeister itself."""

import contextlib
import fcntl
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

# The git clone. hausmeister.py is the file that the symlink in ~/.local/bin
# points to, and the file that tmux and the self-update start again.
REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "hausmeister.py"
BUILTIN_STEPS = REPO / "steps"

# For a command that answers at once. Nothing may hang, see docs/design.md.
QUICK_TIMEOUT = 10.0

# For messages about a value of the wrong type in a TOML file.
TYPE_NAMES = {str: "a string", bool: "true or false", int: "an integer"}


def xdg_dir(variable: str, fallback: str) -> Path:
    """The folder of hausmeister in an XDG base folder, e.g.
    $XDG_CONFIG_HOME/hausmeister, or ~/.config/hausmeister without it."""
    base = os.environ.get(variable) or str(Path.home() / fallback)
    return Path(base) / "hausmeister"


def config_dir() -> Path:
    return xdg_dir("XDG_CONFIG_HOME", ".config")


def state_dir() -> Path:
    return xdg_dir("XDG_STATE_HOME", ".local/state")


def warn(message: str) -> None:
    print(f"hausmeister: {message}", file=sys.stderr)


def write_all(fd: int, data: bytes | str) -> None:
    """Write everything to fd. Errors are ignored: e.g. stdout is a closed
    pipe. A step keeps running."""
    if isinstance(data, str):
        data = data.encode()
    try:
        while data:
            data = data[os.write(fd, data) :]
    except OSError:
        pass


def write_atomic(path: Path, text: str, mode: int = 0o644) -> None:
    """Write a temporary file, then os.replace: a crash cannot leave a
    half-written file, and a reader sees the old or the new text. A symlink,
    e.g. into a dotfiles repository, stays: the file it points to changes."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def first_line(path: Path) -> str:
    """The first line of a file, "" if it cannot be read."""
    try:
        with path.open(errors="replace") as f:
            return f.readline().strip()
    except OSError:
        return ""


def short_path(path: Path) -> str:
    """~/.local/state/... instead of /home/me/.local/state/..."""
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def run_quiet(command: Sequence[str], timeout: float = QUICK_TIMEOUT) -> bool:
    """Run a command without input and output. True if it exits with 0 in
    time, False also if it cannot start."""
    try:
        proc = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


@contextlib.contextmanager
def try_lock(path: Path) -> Iterator[bool]:
    """Hold an exclusive lock on path while inside. Gives False if another
    process holds it. The kernel drops the lock when the process ends, also
    after a crash. If the file cannot be opened, gives True: no lock is better
    than no run."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    except OSError:
        yield True
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        yield False
        return
    try:
        yield True
    finally:
        os.close(fd)
