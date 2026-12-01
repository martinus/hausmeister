"""Run the update files of the selected steps, one after the other, each with
its output on a new pseudo-terminal, and collect a Result for each.

A new variable for update goes into Runner.run_step, with a row in the tables
of PLAN.md and README.md. A new reason that holds for all steps goes into
core_reason().
"""

import contextlib
import dataclasses
import datetime
import errno
import fcntl
import itertools
import os
import pty
import re
import select
import signal
import subprocess
import tempfile
import termios
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType
from typing import BinaryIO

from hausmeister.distro import OS_RELEASE, version_id
from hausmeister.downloads import Downloads
from hausmeister.steps import Status, Step
from hausmeister.sudo import NO_SUDO
from hausmeister.system import first_line, write_all

TAIL_BYTES = 64 * 1024
KEEP_LINES = 40
SUDO_EXPIRED = "sudo: a password is required"
SECOND_CTRL_C = 2.0  # two presses within this time stop the run
POLL = 0.2  # a step that ended and gave no output for this time is done
AFTER_EXIT = 1.0  # a child in the background may write this long after the step ended


@dataclasses.dataclass
class Result:
    """How one step ended, for the overview and the run folder."""

    step: Step
    status: Status
    exit_code: int
    duration: float
    reason: str = ""
    note: str = ""
    reboot: bool = False
    tail: list[str] = dataclasses.field(default_factory=list)
    ran: bool = True
    log: Path | None = None
    received: int | None = None  # bytes from the network while the step ran

    @property
    def failed(self) -> bool:
        return self.status not in (Status.OK, Status.SKIPPED)


BeforeStep = Callable[[Step, str, list[Result]], None]


class CtrlC:
    """Counts the Ctrl-C presses during the run. The step is in the foreground
    process group and gets the SIGINT from the terminal itself. hausmeister
    only notes the time and goes on, wherever it is at the moment."""

    def __init__(self) -> None:
        self.times: list[float] = []

    def press(self, signum: int = signal.SIGINT, frame: FrameType | None = None) -> None:
        self.times.append(time.monotonic())

    def twice(self) -> bool:
        """Two presses within SECOND_CTRL_C: stop the run."""
        return any(b - a <= SECOND_CTRL_C for a, b in itertools.pairwise(self.times))

    @contextlib.contextmanager
    def counting(self) -> Iterator[None]:
        """Count instead of KeyboardInterrupt while inside. Can be nested."""
        old = signal.signal(signal.SIGINT, self.press)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, old)


def write_log(log: BinaryIO | None, data: bytes) -> None:
    if log:
        try:
            log.write(data)
        except OSError:
            pass  # e.g. a full disk. The step goes on.


def copy_window_size(src_fd: int, dst_fd: int) -> None:
    try:
        size = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, size)
    except OSError:
        pass


# Waits for a line on the pipe with the file descriptor $1, then runs the step.
# In the meantime, hausmeister moves the process into its scope. If exec
# fails, sh says why and exits with 127 or 126, like the step would.
HOLD = 'read -r _ <&"$1"; shift; exec "$@"'


def spawn_update(
    argv: list[str],
    env: dict[str, str],
    cwd: Path,
    out_fd: int,
    log: BinaryIO | None = None,
    move: Callable[[int], object] | None = None,
) -> tuple[int, bytes]:
    """Run argv with stdout and stderr on a new pseudo-terminal, and copy its
    output to out_fd and to the binary file log. Returns the exit code and
    the end of the output.

    stdin and the controlling terminal stay the ones of hausmeister. sudo caches
    the password per terminal (timestamp_type=tty), so `sudo -n` in the step
    finds the password from `sudo -v` in the same terminal. Ctrl-C reaches the
    step directly, because it is in the foreground process group.

    With move, the step waits until move(pid) is done, e.g. Downloads.move.
    """
    master, slave = pty.openpty()
    copy_window_size(out_fd, slave)
    hold = os.pipe() if move else None
    if hold:
        argv = ["sh", "-c", HOLD, "sh", str(hold[0]), *argv]
    try:
        proc = subprocess.Popen(argv, stdout=slave, stderr=slave, env=env, cwd=cwd, pass_fds=(hold[0],) if hold else ())
    except OSError as e:
        for fd in (master, slave, *(hold or ())):
            os.close(fd)
        message = f"hausmeister: cannot run {argv[0]}: {e.strerror}\n".encode()
        write_all(out_fd, message)
        write_log(log, message)
        return (127 if e.errno == errno.ENOENT else 126), message
    os.close(slave)
    try:
        if hold and move:
            os.close(hold[0])
            try:
                move(proc.pid)  # if it fails, the step runs anyway
            finally:
                with contextlib.suppress(OSError):  # sh is gone, e.g. after Ctrl-C
                    os.write(hold[1], b"\n")
                os.close(hold[1])
        tail = copy_output(master, proc, out_fd, log)
    finally:
        os.close(master)
    return proc.wait(), tail


def copy_output(master: int, proc: subprocess.Popen[bytes], out_fd: int, log: BinaryIO | None) -> bytes:
    """Copy the output of the step until it ended. Returns the end of the output."""
    tail = b""
    ended = None
    while True:
        if ended is None and proc.poll() is not None:
            ended = time.monotonic()
        if ended is not None and time.monotonic() - ended > AFTER_EXIT:
            break  # a child in the background keeps writing: it must not hang the run
        if not select.select([master], [], [], POLL)[0]:
            if ended is not None:
                break  # the step ended and nothing came for a moment
            continue
        try:
            data = os.read(master, 65536)
        except OSError:  # EIO: no process has the terminal open any more
            data = b""
        if not data:
            break
        write_all(out_fd, data)
        write_log(log, data)
        tail = (tail + data)[-TAIL_BYTES:]
    return tail


ANSI_ESCAPE = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def last_lines(output: bytes, count: int = KEEP_LINES) -> list[str]:
    text = ANSI_ESCAPE.sub(b"", output).decode(errors="replace")
    lines = []
    for line in text.split("\n"):
        line = line.rstrip("\r").rsplit("\r", 1)[-1].rstrip()  # keep the final state of a progress bar
        if line:
            lines.append(line)
    return lines[-count:]


def core_reason(exit_code: int, output: bytes, cancelled: bool) -> str:
    """The reason from the rules for all steps, when the step gave none."""
    if cancelled:
        return "cancelled"
    if SUDO_EXPIRED.encode() in output:
        return "The sudo cache expired, sudo asked for the password again."
    if exit_code == 127:
        return "command not found"
    if exit_code == 126:
        return "not executable"
    if exit_code < 0:
        return describe_exit(exit_code)
    return ""


def describe_exit(exit_code: int) -> str:
    if exit_code < 0:
        return f"killed by signal {-exit_code}"
    return f"exit code {exit_code}"


@dataclasses.dataclass
class Runner:
    """Runs the steps of one run. Holds what is the same for all of them."""

    env: dict[str, str]
    out_fd: int = 1
    os_release: Path = OS_RELEASE
    log_dir: Path | None = None  # the folder of the run: <step>.log
    downloads: Downloads | None = None
    have_sudo: bool = True  # False: the steps with sudo = true fail without running
    ctrl_c: CtrlC = dataclasses.field(default_factory=CtrlC)

    def run_steps(self, steps: list[Step], before_step: BeforeStep | None = None) -> tuple[list[Result], bool]:
        """Run the steps in sequence. A failure does not stop the run, two
        Ctrl-C within 2 seconds do. before_step(step, position, results) is
        called before each step starts, position is e.g. "2/7". Returns the
        results and True if the run was stopped before the last step."""
        results: list[Result] = []
        with self.ctrl_c.counting():
            for number, step in enumerate(steps, 1):
                if self.ctrl_c.twice():
                    break
                if step.sudo and not self.have_sudo:
                    results.append(Result(step, Status.FAILED, 0, 0.0, reason=NO_SUDO, ran=False))
                    continue
                position = f"{number}/{len(steps)}"
                if before_step:
                    before_step(step, position, results)
                results.append(self.run_step(step, position))
        return results, len(results) < len(steps)

    def run_step(self, step: Step, position: str = "") -> Result:
        """Run one update. position is e.g. "2/7" for the header."""
        clock = datetime.datetime.now().strftime("%H:%M:%S")
        header = " · ".join(filter(None, [clock, position, step.id, step.title]))
        write_all(self.out_fd, f"\n── {header} ──\n")
        presses = len(self.ctrl_c.times)
        release = version_id(self.os_release)  # read before each step: only the step that changed it fails
        downloads = self.downloads if self.downloads and self.downloads.ok else None  # a move failed before
        log_path = self.log_dir / f"{step.id}.log" if self.log_dir else None
        with tempfile.TemporaryDirectory(prefix=f"hausmeister-{step.id}-") as tmp, self.open_log(log_path) as log:
            files = Path(tmp)
            env = dict(
                self.env,
                HAUSMEISTER_STEP_DIR=str(step.path),
                HAUSMEISTER_REASON=str(files / "reason"),
                HAUSMEISTER_NOTE=str(files / "note"),
                HAUSMEISTER_REBOOT=str(files / "reboot"),
            )
            start = time.monotonic()
            counters = downloads.counters(step.services.split()) if downloads else {}
            move = downloads.move if downloads else None
            exit_code, output = spawn_update([str(step.update)], env, Path.home(), self.out_fd, log, move)
            result = Result(
                step=step,
                status=Status.OK if exit_code == 0 else Status.FAILED,
                exit_code=exit_code,
                duration=time.monotonic() - start,
                reason=first_line(files / "reason"),
                note=first_line(files / "note"),
                reboot=(files / "reboot").exists(),
                tail=last_lines(output),
                log=log_path if log else None,
                received=downloads.received_since(counters) if downloads else None,
            )
        cancelled = len(self.ctrl_c.times) > presses and exit_code != 0
        if cancelled:
            result.status = Status.CANCELLED
        if result.status != Status.OK and not result.reason:
            result.reason = core_reason(exit_code, output, cancelled)
        if (new_release := version_id(self.os_release)) != release:
            result.status = Status.FAILED
            result.reason = f"The distribution release changed ({release} → {new_release})."
        return result

    @staticmethod
    @contextlib.contextmanager
    def open_log(path: Path | None) -> Iterator[BinaryIO | None]:
        """The log file of a step, None without a run folder or on an error."""
        try:
            log = path.open("wb") if path else None
        except OSError:
            log = None
        try:
            yield log
        finally:
            if log:
                log.close()
