"""The rules of steps/README.md, for all built-in step folders."""

import dataclasses
import datetime
import os
import re
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from support import ROOT, write

from hausmeister.steps import PHASE_FOLDER, About, folders, load_steps
from hausmeister.system import is_executable_file

STEPS = ROOT / "steps"
SRC = ROOT / "src" / "hausmeister"
FORBIDDEN = ("system-upgrade", "offline-upgrade", "rpm-ostree rebase", "do-release-upgrade", "--releasever")


class BuiltinStepsTest(unittest.TestCase):
    def folders(self):
        """The step folders, in their phase folders. README.md is no step."""
        found = [step.path for step in load_steps(STEPS)]
        self.assertTrue(found)
        return found

    def test_phase_folders(self):
        """Each folder in steps/ is a phase, or load_steps() would skip it
        without a word. Each phase name and each step id comes once: two
        folders of one phase would run as one, at the place of the first,
        and [select] and after know only the id."""
        for folder in folders(STEPS):
            with self.subTest(phase=folder.name):
                self.assertTrue(PHASE_FOLDER.fullmatch(folder.name))
        steps = load_steps(STEPS)
        phases = {(s.phase_folder, s.phase) for s in steps}
        self.assertEqual(len(phases), len({phase for _, phase in phases}), "a phase name is in two folders")
        ids = [step.name for phase in folders(STEPS) for step in folders(phase)]
        self.assertEqual(len(ids), len(set(ids)), "a step id is in two phases")

    def test_each_step_is_valid(self):
        for step in load_steps(STEPS):
            folder = step.path
            with self.subTest(step=step.id):
                with (folder / "about.toml").open("rb") as f:
                    self.assertIsInstance(tomllib.load(f).get("description"), str)  # for the selection list
                self.assertEqual(step.broken, "")
                self.assertEqual(step.warnings, [])
                self.assertTrue(is_executable_file(folder / "update"))
                if (folder / "condition").exists():
                    self.assertTrue(is_executable_file(folder / "condition"))

    def test_only_the_files_of_the_contract(self):
        """about.toml, condition and update, nothing else."""
        for folder in self.folders():
            with self.subTest(step=folder.name):
                self.assertLessEqual({p.name for p in folder.iterdir()}, {"about.toml", "condition", "update"})

    def test_same_header(self):
        """Each script starts the same way: -u finds a typo in a variable, and
        pipefail makes a failed command in a pipe fail the step. No -e: steps
        look at exit codes themselves, e.g. fwupdmgr returns 2 for nothing to do."""
        for path in sorted(STEPS.glob("*/*/*")):
            if path.name in ("condition", "update"):
                with self.subTest(file=str(path.relative_to(ROOT))):
                    self.assertEqual(path.read_text().splitlines()[:2], ["#!/usr/bin/env bash", "set -uo pipefail"])

    def test_steps_readme_is_complete(self):
        """steps/README.md is the reference for step authors: every key of
        about.toml and every variable that the core gives a step."""
        text = (STEPS / "README.md").read_text()
        variables = set(re.findall(r"\b(HAUSMEISTER_[A-Z_]+)=", "".join(p.read_text() for p in SRC.glob("*.py"))))
        self.assertTrue(variables)
        for name in [f.name for f in dataclasses.fields(About)] + sorted(variables | {"SUDO"}):
            with self.subTest(name=name):
                self.assertTrue(f"`{name}`" in text, f"{name} is missing in steps/README.md")

    def test_order(self):
        """The snapshot first, then the system, the toolchains, the tools, and
        the cleanup. A tool that uses another tool runs after it: cargo needs
        the new toolchain of rustup. Within a phase that is the id order."""
        steps = load_steps(STEPS)
        ids = [s.id for s in steps]
        self.assertEqual(ids[:6], ["btrfs-snapshot", "apt", "dnf", "fwupd", "rpm-ostree", "rustup"])
        self.assertEqual(ids[-2:], ["flatpak-system-unused", "flatpak-user-unused"])
        self.assertEqual({s.phase for s in steps[6:-2]}, {"tools"})
        for first, second in (("rustup", "cargo"), ("claude", "claude-plugins")):
            with self.subTest(first=first):
                self.assertLess(ids.index(first), ids.index(second))

    def test_readme_lists_all_steps_in_run_order(self):
        rows = re.findall(r"^\| `([a-z0-9-]+)` \|", (ROOT / "README.md").read_text(), re.M)
        steps_table = [r for r in rows if r in {p.name for p in self.folders()}]
        self.assertEqual(steps_table, [s.id for s in load_steps(STEPS)])

    def test_no_release_upgrade(self):
        for folder in self.folders():
            for path in folder.iterdir():
                with self.subTest(file=str(path.relative_to(ROOT))):
                    text = path.read_text()
                    for word in FORBIDDEN:
                        self.assertNotIn(word, text)


class DnfRebootTest(unittest.TestCase):
    """dnf/update with a fake dnf and rpm: a reboot is needed when a core
    package was installed after the boot."""

    def run_step(self, rpm_output):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_dir = tmp / "bin"
        write(bin_dir / "dnf", f'#!/bin/sh\necho "dnf $*" >> {tmp / "calls"}\n', executable=True)
        write(bin_dir / "rpm", f"#!/bin/sh\nprintf '{rpm_output}'\n", executable=True)
        reboot = tmp / "reboot"
        env = dict(os.environ, PATH=f"{bin_dir}:/usr/bin:/bin", SUDO="", HAUSMEISTER_REBOOT=str(reboot))
        result = subprocess.run([STEPS / "02_system" / "dnf" / "update"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((tmp / "calls").read_text(), "dnf upgrade --refresh -y\n")  # no needs-restarting
        return reboot.exists()

    def test_installed_after_the_boot(self):
        self.assertTrue(self.run_step("package udev is not installed\\n1\\n4102444800\\n"))  # the year 2100

    def test_all_older_than_the_boot(self):
        self.assertFalse(self.run_step("1\\npackage udev is not installed\\n2\\n"))

    def test_nothing_installed(self):
        self.assertFalse(self.run_step(""))


class BtrfsSnapshotTest(unittest.TestCase):
    """btrfs-snapshot/update with a fake findmnt, mount and btrfs. The top
    level of the btrfs is a folder, and a snapshot is a folder in it."""

    def run_step(self, *names):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        top = tmp / "top"
        snapshots = top / "hausmeister-snapshots"
        for name in names:
            (snapshots / name).mkdir(parents=True)
        bin_dir = tmp / "bin"
        calls = tmp / "calls"
        findmnt = 'case "$*" in *SOURCE*) echo /dev/fake;; *FSROOT*) echo /root;; esac\n'
        write(bin_dir / "findmnt", f"#!/bin/sh\n{findmnt}", executable=True)
        write(bin_dir / "mktemp", f"#!/bin/sh\necho {top}\n", executable=True)
        for program in ("mount", "umount"):
            write(bin_dir / program, f'#!/bin/sh\necho "{program} $*" >> {calls}\n', executable=True)
        # Like btrfs, the fake prints the path, through the temporary mount.
        btrfs = 'echo "btrfs $*"; case "$2" in snapshot) mkdir "$5";; delete) rmdir "$3";; esac\n'
        write(bin_dir / "btrfs", f"#!/bin/sh\n{btrfs}", executable=True)
        note = tmp / "note"
        env = dict(os.environ, PATH=f"{bin_dir}:/usr/bin:/bin", SUDO="", HAUSMEISTER_NOTE=str(note))
        result = subprocess.run(
            [STEPS / "01_prepare" / "btrfs-snapshot" / "update"], env=env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls.read_text(), f"mount -o subvolid=5 /dev/fake {top}\numount {top}\n")
        self.assertNotIn(str(top), result.stdout)  # it is gone after the step
        self.output = result.stdout
        new = [n for n in sorted(p.name for p in snapshots.iterdir()) if n not in names]
        self.assertEqual(len(new), 1)
        self.assertRegex(new[0], r"^root\.\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d$")
        return sorted(p.name for p in snapshots.iterdir() if p.name != new[0]), note.read_text()

    def recent(self, days):
        return "root." + (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H-%M-%S")

    def test_keeps_the_last_7_days(self):
        old = [f"root.2020-01-0{day}T04-00-00" for day in range(1, 6)]
        recent = [self.recent(6), self.recent(1)]
        kept, note = self.run_step(*old, *recent)
        self.assertEqual(kept, sorted(recent))
        self.assertTrue(note.endswith(", 3 kept\n"), note)

    def test_keeps_at_least_3(self):
        """After a month without a run, the old snapshots are all there is."""
        old = [f"root.2020-01-0{day}T04-00-00" for day in range(1, 6)]
        kept, note = self.run_step(*old)
        self.assertEqual(kept, old[3:])
        self.assertIn("Deleting the old snapshot root.2020-01-01T04-00-00\n", self.output)
        self.assertTrue(note.endswith(", 3 kept\n"), note)

    def test_deletes_only_its_own_snapshots(self):
        others = ["home.2020-01-01T04-00-00", "root.2020-01-01", "root.before-the-upgrade", "mine"]
        old = [f"root.2020-01-0{day}T04-00-00" for day in range(1, 6)]
        kept, _ = self.run_step(*others, *old)
        self.assertEqual(kept, sorted(others + old[3:]))


if __name__ == "__main__":
    unittest.main()
