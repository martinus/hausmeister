import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import FEDORA_44, make_step, write

from hausmeister.downloads import Downloads, parse_ingress
from hausmeister.update import run_update


class FakeSystemd:
    """Stands in for subprocess.run: busctl moves the process by writing its
    cgroup file, systemctl show gives the counters that the test sets."""

    def __init__(self, proc: Path, ok=True, moves=True):
        self.proc = proc
        self.ok = ok
        self.moves = moves
        self.calls = []
        self.ingress = {}  # unit: bytes, or (invocation, bytes)

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        if command[:2] == ["systemctl", "show"]:
            blocks = []
            for unit in command[command.index("--") + 1 :]:
                value = self.ingress.get(unit, ("", "[no data]"))
                invocation, count = value if isinstance(value, tuple) else ("1", value)
                blocks.append(f"Id={unit}\nInvocationID={invocation}\nIPIngressBytes={count}")
            return subprocess.CompletedProcess(command, 0, "\n\n".join(blocks) + "\n", "")
        if "StartTransientUnit" in command and self.ok and self.moves:
            scope = command[command.index("StartTransientUnit") + 2]
            pid = command[command.index("PIDs") + 3]
            write(self.proc / pid / "cgroup", f"0::/{scope.split('_')[0]}_x.slice/{scope}\n")
        return subprocess.CompletedProcess(command, 0 if self.ok else 1, "", "")


class DownloadsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.proc = self.tmp / "proc"
        self.cgroup = self.tmp / "cgroup"
        write(self.cgroup / "cgroup.controllers", "cpu io memory pids\n")

    def start(self, systemd):
        downloads = self.downloads(systemd)
        self.addCleanup(downloads.stop)
        return downloads if downloads.start(self.cgroup) else None

    def downloads(self, systemd):
        return Downloads("hausmeister_42", systemd, wait=0.2, proc=self.proc)

    def test_start(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.start(systemd)
        self.assertIsNotNone(downloads)
        command = systemd.calls[0]
        self.assertEqual(command[:4], ["sudo", "-n", "busctl", "call"])
        self.assertIn("hausmeister_42_0.scope", command)
        self.assertEqual(
            command[command.index("PIDs") : command.index("PIDs") + 4], ["PIDs", "au", "1", str(downloads.anchor.pid)]
        )
        self.assertIn("IPAccounting", command)
        self.assertIn("StopWhenUnneeded", command)
        self.assertEqual(
            downloads.sudo(), "sudo -n systemd-run --scope --quiet --collect --slice=hausmeister_42.slice --"
        )
        anchor = downloads.anchor
        downloads.stop()
        self.assertIsNotNone(anchor.returncode)

    def test_start_fails(self):
        self.assertIsNone(self.start(FakeSystemd(self.proc, ok=False)))

    def test_process_was_not_moved(self):
        self.assertIsNone(self.start(FakeSystemd(self.proc, moves=False)))

    def test_no_cgroup_v2(self):
        (self.cgroup / "cgroup.controllers").unlink()
        systemd = FakeSystemd(self.proc)
        self.assertIsNone(self.start(systemd))
        self.assertEqual(systemd.calls, [])

    def test_move_on_hybrid_cgroups(self):
        # The cgroup v2 line is not the first one.
        systemd = FakeSystemd(self.proc, moves=False)
        write(self.proc / "7" / "cgroup", "12:pids:/user.slice\n0::/hausmeister_42.slice/hausmeister_42_0.scope\n")
        self.assertTrue(self.downloads(systemd).move(7))

    def test_failed_move_stops_counting(self):
        downloads = self.downloads(FakeSystemd(self.proc, moves=False))
        self.assertFalse(downloads.move(7))
        self.assertFalse(downloads.ok)
        self.assertIsNone(downloads.received_since({"hausmeister_42.slice": ("1", 0)}))

    def test_steps_get_their_own_scope(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.downloads(systemd)
        self.assertTrue(downloads.move(7))
        self.assertTrue(downloads.move(8))
        self.assertIn("hausmeister_42_1.scope", systemd.calls[1])

    def test_received(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.downloads(systemd)
        systemd.ingress["hausmeister_42.slice"] = 1000
        before = downloads.counters([])
        systemd.ingress["hausmeister_42.slice"] = 5_000_000
        self.assertEqual(downloads.received_since(before), 4_999_000)

    def test_slice_stopped(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.downloads(systemd)
        systemd.ingress["hausmeister_42.slice"] = ("a", 1000)
        before = downloads.counters([])
        systemd.ingress["hausmeister_42.slice"] = ("b", 5000)
        self.assertIsNone(downloads.received_since(before))

    def test_services(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.downloads(systemd)
        downloads.watch(["rpm-ostreed.service"])
        self.assertIn(
            ["sudo", "-n", "systemctl", "set-property", "--runtime", "rpm-ostreed.service", "IPAccounting=yes"],
            systemd.calls,
        )
        systemd.ingress.update({"hausmeister_42.slice": 100, "rpm-ostreed.service": ("first", 300_000_000)})
        before = downloads.counters(["rpm-ostreed.service"])
        # The daemon exited on idle and started again: its counter began at 0,
        # and ends above the counter of the run before.
        systemd.ingress.update({"hausmeister_42.slice": 150, "rpm-ostreed.service": ("second", 500_000_000)})
        self.assertEqual(downloads.received_since(before), 500_000_050)

    def test_service_not_running_before(self):
        systemd = FakeSystemd(self.proc)
        downloads = self.downloads(systemd)
        downloads.watch(["snapd.service"])
        systemd.ingress["hausmeister_42.slice"] = 0
        before = downloads.counters(["snapd.service"])
        systemd.ingress["snapd.service"] = ("run", 2_000_000)
        self.assertEqual(downloads.received_since(before), 2_000_000)

    def test_service_without_accounting_is_not_read(self):
        downloads = self.downloads(FakeSystemd(self.proc, ok=False))
        downloads.watch(["snapd.service"])
        self.assertEqual(downloads.services, set())

    def test_no_systemd(self):
        downloads = Downloads("hausmeister_42", mock.Mock(side_effect=OSError))
        self.assertEqual(downloads.counters([]), {})
        self.assertIsNone(downloads.received_since({}))

    def test_parse(self):
        text = (
            "Id=a.slice\nInvocationID=x\nIPIngressBytes=12\n\nIPIngressBytes=[no data]\nInvocationID=\nId=b.service\n"
        )
        self.assertEqual(parse_ingress(text), {"a.slice": ("x", 12), "b.service": ("", 0)})


class UpdateWithDownloadsTest(unittest.TestCase):
    """The run with a fake slice: the step downloads by writing the counter."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.os_release = write(self.tmp / "os-release", FEDORA_44)
        self.enterContext(mock.patch("hausmeister.sudo.SUDO_VALIDATE", ["true"]))
        self.enterContext(mock.patch("hausmeister.sudo.SUDO_REFRESH", ["true"]))
        self.enterContext(mock.patch("sys.stderr", new=self.enterContext(tempfile.TemporaryFile(mode="w+"))))
        self.counter = self.tmp / "counter"
        self.counter.write_text("0")
        systemd = FakeSystemd(self.tmp / "proc")

        def run(command, **kwargs):
            systemd.ingress["hausmeister_42.slice"] = int(self.counter.read_text())
            return systemd(command, **kwargs)

        downloads = Downloads("hausmeister_42", run, proc=self.tmp / "proc")
        self.enterContext(mock.patch("hausmeister.update.start_downloads", lambda: downloads))
        self.systemd = systemd

    def update(self, steps):
        with tempfile.TemporaryFile() as out:
            run_update([steps], self.os_release, self.tmp / "x", out.fileno())
            out.seek(0)
            return out.read().decode()

    def test_overview_and_sudo(self):
        steps = self.tmp / "steps"
        make_step(
            steps,
            "big",
            info='description = "Big"\nsudo = true\n',
            update=f'echo "$SUDO" > {self.tmp}/sudo\necho 412345678 > {self.counter}\n',
        )
        make_step(steps, "small", info='description = "Small"\n', update=f"echo 412445678 > {self.counter}\n")
        text = self.update(steps)
        self.assertIn("sudo -n systemd-run --scope", (self.tmp / "sudo").read_text())
        self.assertRegex(text, r"\n ok +big +0s +412\.3 MB\n")
        self.assertRegex(text, r"\n ok +small +0s +0\.1 MB\n")
        self.assertRegex(text, r"\n total +0s +412\.4 MB\n")
        # Each step went into its own scope before it ran.
        moves = [c for c in self.systemd.calls if "StartTransientUnit" in c]
        self.assertEqual(
            [c[c.index("StartTransientUnit") + 2] for c in moves], ["hausmeister_42_0.scope", "hausmeister_42_1.scope"]
        )

    def test_step_that_cannot_start(self):
        steps = self.tmp / "steps"
        make_step(steps, "bad", info='description = "Bad"\nsudo = true\n', update=None)
        write(steps / "bad" / "update", "#!/nonexistent/interpreter\n", executable=True)
        text = self.update(steps)
        # sh says why: bash exits with 126 for a bad interpreter, dash with 127.
        self.assertRegex(text, r"✘ bad · exit code 12[67]\n")
        self.assertIn("bad/update", text)


if __name__ == "__main__":
    unittest.main()
