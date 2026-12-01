"""The step check from PLAN.md, for all built-in step folders."""

import dataclasses
import os
import re
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from support import ROOT, write

from hausmeister.steps import About, load_step, load_steps
from hausmeister.system import is_executable_file

STEPS = ROOT / "steps"
SRC = ROOT / "src" / "hausmeister"
FORBIDDEN = ("system-upgrade", "offline-upgrade", "rpm-ostree rebase", "do-release-upgrade", "--releasever")


class BuiltinStepsTest(unittest.TestCase):
    def folders(self):
        folders = sorted(p for p in STEPS.iterdir() if p.is_dir())  # README.md is no step
        self.assertTrue(folders)
        return folders

    def test_each_step_is_valid(self):
        for folder in self.folders():
            with self.subTest(step=folder.name):
                with (folder / "about.toml").open("rb") as f:
                    self.assertIsInstance(tomllib.load(f).get("description"), str)  # for the selection list
                step = load_step(folder)
                self.assertEqual(step.broken, "")
                self.assertEqual(step.warnings, [])
                self.assertTrue(is_executable_file(folder / "update"))
                if (folder / "condition").exists():
                    self.assertTrue(is_executable_file(folder / "condition"))

    def test_only_the_files_of_the_contract(self):
        """about.toml, condition and update. A leftover info.toml or check would only warn."""
        for folder in self.folders():
            with self.subTest(step=folder.name):
                self.assertLessEqual({p.name for p in folder.iterdir()}, {"about.toml", "condition", "update"})

    def test_same_header(self):
        """Each script starts the same way: -u finds a typo in a variable, and
        pipefail makes a failed command in a pipe fail the step. No -e: steps
        look at exit codes themselves, e.g. fwupdmgr returns 2 for nothing to do."""
        for path in sorted(STEPS.glob("*/*")):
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
        """The system first, then the tools. A tool that uses another tool
        runs after it: cargo needs the new toolchain of rustup."""
        steps = load_steps([STEPS])
        ids = [s.id for s in steps]
        self.assertEqual(ids[:4], ["apt", "dnf", "fwupd", "rpm-ostree"])
        self.assertEqual({s.phase for s in steps[4:]}, {"tools"})
        for first, second in (("rustup", "cargo"), ("claude", "claude-plugins")):
            with self.subTest(first=first):
                self.assertLess(ids.index(first), ids.index(second))

    def test_readme_lists_all_steps_in_run_order(self):
        rows = re.findall(r"^\| `([a-z0-9-]+)` \|", (ROOT / "README.md").read_text(), re.M)
        steps_table = [r for r in rows if r in {p.name for p in self.folders()}]
        self.assertEqual(steps_table, [s.id for s in load_steps([STEPS])])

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
        result = subprocess.run([STEPS / "dnf" / "update"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((tmp / "calls").read_text(), "dnf upgrade --refresh -y\n")  # no needs-restarting
        return reboot.exists()

    def test_installed_after_the_boot(self):
        self.assertTrue(self.run_step("package udev is not installed\\n1\\n4102444800\\n"))  # the year 2100

    def test_all_older_than_the_boot(self):
        self.assertFalse(self.run_step("1\\npackage udev is not installed\\n2\\n"))

    def test_nothing_installed(self):
        self.assertFalse(self.run_step(""))


if __name__ == "__main__":
    unittest.main()
