"""Count the bytes that each step downloads, with the IP accounting of systemd.
Other programs, e.g. a video stream or Steam, do not count. PLAN.md, "Show the
overview", explains why it works this way. Other measurements of a step with
systemd, e.g. CPU time, would go here too."""

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from hausmeister.system import QUICK_TIMEOUT

SYSTEMD_MANAGER = ("org.freedesktop.systemd1", "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager")
SYSTEMD_JOB_WAIT = 5.0
CGROUP_ROOT = Path("/sys/fs/cgroup")

Counters = dict[str, tuple[str, int]]  # unit: (InvocationID, IPIngressBytes)
RunFn = Callable[..., subprocess.CompletedProcess[str]]  # subprocess.run, or a fake in the tests


class Downloads:
    """Each step starts in its own scope in a slice with IPAccounting=yes, and
    $SUDO starts each root command in a scope of the same slice, because sudo
    would else move it into a new session of root. hausmeister itself stays in
    its session: outside of it, polkit asks for a password to reboot. A step
    that downloads in a daemon, like rpm-ostree, names the daemon in
    `services`. It needs root: the IP accounting of the user manager has no data.
    """

    def __init__(
        self, unit: str, run: RunFn = subprocess.run, wait: float = SYSTEMD_JOB_WAIT, proc: Path = Path("/proc")
    ):
        self.unit = unit
        self.slice = f"{unit}.slice"
        self.run = run
        self.wait = wait
        self.proc = proc
        self.services: set[str] = set()
        self.scopes = 0
        self.anchor: subprocess.Popen[bytes] | None = None
        self.ok = True  # False after a move failed: then the steps run without a count

    def start(self, cgroup_root: Path = CGROUP_ROOT) -> bool:
        """Start the slice. False if that does not work, e.g. without systemd,
        without cgroup v2 or without sudo."""
        if not (cgroup_root / "cgroup.controllers").exists():
            return False
        if not (shutil.which("busctl") and shutil.which("systemd-run")):
            return False
        # A process that only waits keeps the slice alive between the steps.
        # It ends with hausmeister: then cat reads the end of its input. In its
        # own session, Ctrl-C does not reach it.
        try:
            self.anchor = subprocess.Popen(
                ["cat"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return False
        # The slice stops when its last scope is gone, at the end of the run.
        slice_unit = ["1", self.slice, "3", "IPAccounting", "b", "true", "StopWhenUnneeded", "b", "true"]
        slice_unit += ["CollectMode", "s", "inactive-or-failed"]
        if not self.move(self.anchor.pid, slice_unit):
            self.stop()
            return False
        return True

    def move(self, pid: int, aux: list[str] | None = None) -> bool:
        """Move the process pid into a new scope of the slice. If that does
        not work, self.ok becomes False."""
        scope = f"{self.unit}_{self.scopes}.scope"
        self.scopes += 1
        command = ["sudo", "-n", "busctl", "call", *SYSTEMD_MANAGER, "StartTransientUnit", "ssa(sv)a(sa(sv))"]
        command += [scope, "fail", "3", "PIDs", "au", "1", str(pid), "Slice", "s", self.slice]
        command += ["CollectMode", "s", "inactive-or-failed", *(aux or ["0"])]
        self.ok = self.ok and self.call(command) and self.moved(pid, scope)
        return self.ok

    def moved(self, pid: int, scope: str) -> bool:
        """busctl returns when the job is queued. The move comes when it runs."""
        deadline = time.monotonic() + self.wait
        while time.monotonic() < deadline:
            try:
                lines = (self.proc / str(pid) / "cgroup").read_text().splitlines()
            except OSError:
                return False
            if any(line.startswith("0::") and line.endswith(f"/{scope}") for line in lines):
                return True
            time.sleep(0.02)
        return False

    def stop(self) -> None:
        if self.anchor:
            if self.anchor.stdin:
                self.anchor.stdin.close()
            self.anchor.wait()
            self.anchor = None

    def _run(self, command: list[str]) -> subprocess.CompletedProcess[str] | None:
        try:
            return self.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=QUICK_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def call(self, command: list[str]) -> bool:
        proc = self._run(command)
        return proc is not None and proc.returncode == 0

    def sudo(self) -> str:
        """The value of $SUDO. The -- makes an option of sudo, e.g. $SUDO -u
        postgres, fail instead of being an option of systemd-run."""
        return f"sudo -n systemd-run --scope --quiet --collect --slice={self.slice} --"

    def watch(self, services: list[str]) -> None:
        """Turn on the IP accounting of the services, until the next reboot."""
        for service in services:
            if service not in self.services and self.call(
                ["sudo", "-n", "systemctl", "set-property", "--runtime", service, "IPAccounting=yes"]
            ):
                self.services.add(service)

    def counters(self, services: list[str]) -> Counters:
        """The run and the bytes received so far by the slice and the services."""
        return self.read([self.slice, *(s for s in services if s in self.services)])

    def read(self, units: list[str]) -> Counters:
        proc = self._run(["systemctl", "show", "--property=Id,InvocationID,IPIngressBytes", "--", *units])
        return parse_ingress(proc.stdout) if proc else {}

    def received_since(self, before: Counters) -> int | None:
        """The bytes received since counters() gave before."""
        if not self.ok or self.slice not in before:
            return None
        after = self.read(list(before))
        if after.get(self.slice, ("", 0))[0] != before[self.slice][0]:
            return None  # the slice stopped, its counter is gone
        total = 0
        for unit, (invocation, value) in after.items():
            old_invocation, old_value = before.get(unit, ("", 0))
            # A service that started again, e.g. after its idle exit, counts from 0.
            total += max(0, value - old_value) if invocation == old_invocation else value
        return total


def parse_ingress(text: str) -> Counters:
    """The output of systemctl show --property=Id,InvocationID,IPIngressBytes:
    one block per unit. "[no data]" is a unit that is not running: 0 bytes."""
    counters = {}
    for block in text.split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if "Id" in fields and "IPIngressBytes" in fields:
            value = fields["IPIngressBytes"]
            counters[fields["Id"]] = (fields.get("InvocationID", ""), int(value) if value.isdigit() else 0)
    return counters


def start_downloads() -> Downloads | None:
    """Count the downloads of the steps, None if that does not work here.
    The name has no "-": a "-" would make a parent slice hausmeister.slice."""
    downloads = Downloads(f"hausmeister_{os.getpid()}")
    return downloads if downloads.start() else None
