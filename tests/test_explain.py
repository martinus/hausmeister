"""hausmeister steps: the run order, and why a step does not run."""

import io
import os
import unittest
from unittest import mock

from support import DISTRO, fake_step

from hausmeister.cli import main
from hausmeister.config import config_path
from hausmeister.explain import render_steps, skip_reason
from hausmeister.steps import State
from hausmeister.term import DIM, GREEN, RED

step = fake_step


class SkipReasonTest(unittest.TestCase):
    def test_reasons(self):
        cases = [
            (step("a"), ""),
            (step("a", State.NOT_INSTALLED, detail="missing apt-get"), "not installed, missing apt-get"),
            (step("a", State.NOT_IN_USE), "not in use here, its condition says no"),
            (step("a", State.BROKEN, detail="update is not executable"), "broken: update is not executable"),
        ]
        for s, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(skip_reason(s), reason)


class RenderStepsTest(unittest.TestCase):
    def steps(self):
        return [
            step("snapshot", phase="01_prepare"),
            step("dnf", phase="02_system", sudo=True),
            step("apt", State.NOT_INSTALLED, phase="02_system", sudo=True, detail="missing apt-get"),
            step("rustup"),
            step("cargo", after="rustup"),
            step("uv", State.NOT_IN_USE),
            step("mine", State.BROKEN, detail="update is not executable"),
        ]

    def test_text(self):
        self.assertEqual(
            render_steps(self.steps(), DISTRO.name, colours=False),
            "\n".join(
                [
                    " Run order on Fedora Linux 44: 4 of 7 steps run.",
                    "",
                    " prepare",
                    "    1  snapshot        runs",
                    "",
                    " system",
                    "    2  dnf             runs                                    sudo",
                    "    –  apt             not installed, missing apt-get          sudo",
                    "",
                    " tools",
                    "    3  rustup          runs",
                    "    4  cargo           runs                                    after rustup",
                    "    –  uv              not in use here, its condition says no",
                    "    –  mine            broken: update is not executable",
                    "",
                ]
            ),
        )

    def test_colours(self):
        """Green runs, red is broken, dim is not on this machine."""
        text = render_steps(self.steps(), DISTRO.name, colours=True)
        self.assertIn(f"{GREEN}runs", text)
        self.assertIn(f"{RED}broken: update is not executable", text)
        self.assertIn(f"{DIM}not installed, missing apt-get", text)

    def test_after_a_step_that_does_not_run(self):
        """cargo still runs: after only orders."""
        steps = [step("rustup", State.NOT_INSTALLED, detail="missing rustup"), step("cargo", after="rustup")]
        text = render_steps(steps, DISTRO.name, colours=False)
        self.assertIn("    1  cargo           runs                           after rustup, which does not run", text)


class StepsCommandTest(unittest.TestCase):
    def test_main(self):
        with (
            mock.patch("hausmeister.cli.discover", return_value=(DISTRO, [step("a")], {})),
            mock.patch("sys.stdout", new=io.StringIO()) as out,
            mock.patch.dict(os.environ, TERM="dumb"),
        ):
            self.assertEqual(main(["steps"]), 0)
        self.assertIn("    1  a ", out.getvalue())
        self.assertFalse(config_path().exists())  # it only shows, it saves nothing


if __name__ == "__main__":
    unittest.main()
