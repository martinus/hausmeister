"""The sudo cache: ask for the password one time, then keep it alive.

sudo caches the password per terminal (timestamp_type=tty), so the steps must
keep the controlling terminal of hausmeister, see runner.spawn_update.
Everything about the password and its cache goes here.
"""

import subprocess
import threading

from hausmeister.system import run_quiet

SUDO_VALIDATE = ["sudo", "-v"]
SUDO_REFRESH = ["sudo", "-n", "-v"]
SUDO_REFRESH_INTERVAL = 60.0
NO_SUDO = "No sudo password"


def cache_sudo(command: list[str] | None = None) -> bool:
    """Ask for the sudo password one time. True if sudo has the password now.
    No timeout: you type the password."""
    try:
        return subprocess.run(command or SUDO_VALIDATE).returncode == 0  # no timeout: you type the password
    except (OSError, KeyboardInterrupt):
        return False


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
