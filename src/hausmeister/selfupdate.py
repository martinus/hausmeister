"""The self-update: check out the newest v* tag of the clone and restart with
the new code. The core and the built-in steps always come from one release.

Python reads all modules of hausmeister at the start, so the running process
does not need the files on disk after the checkout. Thus a module must never
import another module of hausmeister inside a function.
"""

import dataclasses
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from hausmeister.steps import Status
from hausmeister.system import QUICK_TIMEOUT, REPO, SCRIPT

FETCH_TIMEOUT = 30.0

# The restarted process, also the one in tmux, gets these.
UPDATED_VAR = "HAUSMEISTER_UPDATED"  # "1": do not update again
SELF_VAR = "HAUSMEISTER_SELF"  # SelfUpdate.encode() of the first process

ExecFn = Callable[[str, list[str]], object]  # os.execv, or a fake in the tests


class RestartFailed(Exception):
    """The new release is checked out, but this process could not restart
    with it. It must not run the steps of the new release with the old core."""


@dataclasses.dataclass
class SelfUpdate:
    """What the self-update did. It becomes the first line of the overview."""

    status: Status  # ok, skipped or FAILED
    text: str
    duration: float = 0.0

    def encode(self) -> str:
        """For SELF_VAR, so that the restarted process can show it."""
        return f"{self.status}\t{self.text}\t{self.duration:.3f}"

    @staticmethod
    def decode(value: str) -> "SelfUpdate | None":
        parts = value.split("\t")
        if len(parts) != 3 or parts[0] not in (Status.OK, Status.SKIPPED, Status.FAILED):
            return None
        try:
            return SelfUpdate(Status(parts[0]), parts[1], float(parts[2]))
        except ValueError:
            return None


def git(repo: Path, *args: str, timeout: float = QUICK_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def first_error(proc: subprocess.CompletedProcess[str]) -> str:
    lines = (proc.stderr or proc.stdout or "").strip().splitlines()
    return lines[0] if lines else f"exit code {proc.returncode}"


def version(repo: Path = REPO) -> str:
    """The version of the clone: "v0.1.0" at a release tag, "v0.1.0-3-gdae12fd"
    after it, with "-dirty" for local changes, "unknown" without git."""
    try:
        proc = git(repo, "describe", "--tags", "--match", "v*", "--always", "--dirty")
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def self_update(script: Path, argv: list[str], exec_fn: ExecFn) -> SelfUpdate:
    """Update the clone of hausmeister to the newest v* tag and restart with
    exec_fn(file, argv). Returns only if there is no restart. Raises
    RestartFailed if the restart does not work."""
    start = time.monotonic()
    repo = script.parent

    def result(status: Status, text: str) -> SelfUpdate:
        return SelfUpdate(status, text, time.monotonic() - start)

    try:
        status = git(repo, "status", "--porcelain")
        if status.returncode != 0:
            return result(Status.SKIPPED, f"not a git clone: {first_error(status)}")
        if status.stdout.strip():
            return result(Status.SKIPPED, "local changes in the clone")
        # On a branch, also at a tagged commit, or not exactly at a v* tag: you develop here.
        on_branch = git(repo, "symbolic-ref", "-q", "HEAD").returncode == 0
        describe = git(repo, "describe", "--tags", "--exact-match", "--match", "v*", "HEAD")
        if on_branch or describe.returncode != 0:
            return result(Status.SKIPPED, "development checkout")
        current = describe.stdout.strip()

        try:
            # --force: a tag that was moved on GitHub does not make the fetch fail.
            fetch = git(repo, "fetch", "--tags", "--force", "--quiet", "origin", timeout=FETCH_TIMEOUT)
            fetched = fetch.returncode == 0
        except subprocess.TimeoutExpired:
            fetched = False
        if not fetched:
            return result(Status.SKIPPED, f"{current}, git fetch failed (no network?)")

        tags = git(repo, "tag", "--list", "v*", "--sort=-v:refname").stdout.split()
        newest = tags[0] if tags else current
        if newest == current:
            return result(Status.OK, f"{current}, the newest")

        checkout = git(repo, "checkout", "--quiet", "--detach", newest)
        if checkout.returncode != 0:
            return result(Status.FAILED, f"git checkout {newest}: {first_error(checkout)}")
    except (OSError, subprocess.TimeoutExpired) as e:
        return result(Status.FAILED, f"git: {e}")

    done = result(Status.OK, f"{current} → {newest}")
    os.environ[UPDATED_VAR] = "1"  # the new process does not update again
    os.environ[SELF_VAR] = done.encode()
    try:
        exec_fn(sys.executable, [sys.executable, str(script), *argv])
        error = "exec returned"
    except OSError as e:
        error = str(e)
    raise RestartFailed(f"could not restart after the update to {newest}: {error}. Run hausmeister update again.")


def run_self_update(argv: list[str]) -> SelfUpdate | None:
    """The self-update, or why it does not run. May restart the process."""
    if os.environ.get(UPDATED_VAR) == "1":
        # Restarted after the self-update or by tmux: show what the first process did.
        return SelfUpdate.decode(os.environ.get(SELF_VAR, ""))
    return self_update(SCRIPT, argv, os.execv)
