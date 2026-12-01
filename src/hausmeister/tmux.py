"""tmux: the run happens in the session "hausmeister". Start it, show a run
that is in progress, and show the progress in the name of the window. Every
call of the tmux program goes here."""

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping

from hausmeister.selfupdate import SELF_VAR, UPDATED_VAR, ExecFn, SelfUpdate
from hausmeister.system import QUICK_TIMEOUT, SCRIPT, run_quiet

SESSION = "hausmeister"


def tmux_path(env: Mapping[str, str]) -> str | None:
    return shutil.which("tmux", path=env.get("PATH"))


def tmux_pane(env: Mapping[str, str]) -> tuple[str, str] | None:
    """(tmux, pane) if this process runs in a tmux pane."""
    tmux, pane = tmux_path(env), env.get("TMUX_PANE")
    return (tmux, pane) if env.get("TMUX") and tmux and pane else None


def tmux_window_name(name: str) -> None:
    """Rename the tmux window of this pane: the status line at the bottom
    shows it instead of "python3". Does nothing outside tmux."""
    if in_pane := tmux_pane(os.environ):
        tmux, pane = in_pane
        run_quiet([tmux, "rename-window", "-t", pane, name])


def has_session(tmux: str) -> bool:
    return run_quiet([tmux, "has-session", "-t", f"={SESSION}"])


def current_session(env: Mapping[str, str]) -> str:
    """The name of the tmux session this process runs in, "" outside tmux or
    when tmux does not answer."""
    if not (in_pane := tmux_pane(env)):
        return ""
    tmux, pane = in_pane
    try:
        proc = subprocess.run(
            [tmux, "display-message", "-p", "-t", pane, "#{session_name}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=QUICK_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def exec_or_note(exec_fn: ExecFn, command: list[str], note: str) -> str:
    """Replace this process with command. Returns the note if that fails."""
    try:
        exec_fn(command[0], command)
    except OSError:
        pass
    return note


def show_run_in_progress(env: Mapping[str, str], stdin_is_tty: bool, exec_fn: ExecFn) -> str:
    """Another process runs the steps. Show its tmux session instead of
    starting a second run. Returns only if that is not possible, with a note."""
    note = "another run is in progress."
    tmux = tmux_path(env)
    if not (stdin_is_tty and tmux and has_session(tmux)):
        return note
    if not env.get("TMUX"):
        return exec_or_note(exec_fn, [tmux, "attach-session", "-t", f"={SESSION}"], note)
    if current_session(env) in ("", SESSION):
        return note  # unknown, or a second window of the run itself
    return exec_or_note(exec_fn, [tmux, "switch-client", "-t", f"={SESSION}"], note)


def start_tmux(
    env: Mapping[str, str],
    use_tmux: bool,
    stdin_is_tty: bool,
    exec_fn: ExecFn,
    argv: tuple[str, ...] = ("update",),
    self_result: SelfUpdate | None = None,
) -> str:
    """Replace this process with a new tmux session that runs `hausmeister
    <argv>`. Returns only if the run stays in the current terminal, with a
    note why (empty if already in tmux). self_result goes to the new process,
    so that its overview shows what the self-update did."""
    if env.get("TMUX"):
        return ""
    if not use_tmux:
        return "tmux = false in the config, running in this terminal."
    if not stdin_is_tty:
        return "stdin is not a terminal, running without tmux."
    tmux = tmux_path(env)
    if not tmux:
        return "tmux is not installed, running in this terminal."
    note = "could not start tmux, running in this terminal."
    if has_session(tmux):
        # A session of an older version that does not take the run lock.
        return exec_or_note(exec_fn, [tmux, "attach-session", "-t", f"={SESSION}"], note)
    # A running tmux server gives a new session its own environment, not the
    # one of this shell. -e PATH keeps tools in ~/.cargo/bin and ~/.local/bin.
    command = [tmux, "new-session", "-s", SESSION, "-e", f"PATH={env.get('PATH', '')}", "-e", f"{UPDATED_VAR}=1"]
    if self_result:
        command += ["-e", f"{SELF_VAR}={self_result.encode()}"]
    return exec_or_note(exec_fn, [*command, sys.executable, str(SCRIPT), *argv], note)
