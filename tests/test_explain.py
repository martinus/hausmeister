"""hausmeister steps: the run order, and why a step does not run."""

import io
import os
import unittest
from pathlib import Path
from unittest import mock

from support import DISTRO

from hausmeister.cli import main
from hausmeister.config import config_path
from hausmeister.explain import NEW, render_steps, skip_reason
from hausmeister.steps import State, Step
from hausmeister.system import BUILTIN_STEPS
from hausmeister.term import BOLD, DIM, GREEN, RED, RESET


def step(step_id, state=State.INSTALLED, **kwargs):
    return Step(id=step_id, path=BUILTIN_STEPS / step_id, state=state, **kwargs)


class SkipReasonTest(unittest.TestCase):
    def test_reasons(self):
        selection = {"a": True, "b": False}
        cases = [
            (step("a"), ""),
            (step("b"), "not selected"),
            (step("c"), NEW),
            (step("a", State.NOT_INSTALLED, detail="missing apt-get"), "not installed, missing apt-get"),
            (step("a", State.NOT_IN_USE), "not in use here, its condition says no"),
            (step("a", State.BROKEN, detail="update is not executable"), "broken: update is not executable"),
        ]
        for s, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(skip_reason(s, selection), reason)

    def test_without_selection_the_preselected_run(self):
        self.assertEqual(skip_reason(step("a"), None), "")
        self.assertEqual(skip_reason(step("a", preselect=False), None), "not preselected")


class RenderStepsTest(unittest.TestCase):
    def steps(self):
        own = Step(id="snapshot", path=Path.home() / "own" / "snapshot", state=State.INSTALLED, phase="prepare")
        return [
            own,
            step("dnf", phase="system", sudo=True),
            step("apt", State.NOT_INSTALLED, phase="system", sudo=True, detail="missing apt-get"),
            step("rustup"),
            step("cargo", after="rustup"),
            step("uv"),
            step("mine", State.BROKEN, detail="update is not executable"),
        ]

    def test_text(self):
        selection = {"snapshot": True, "dnf": True, "rustup": True, "cargo": True}
        self.assertEqual(
            render_steps(self.steps(), selection, DISTRO.name, colours=False),
            "\n".join(
                [
                    " Run order on Fedora Linux 44: 4 of 7 steps run.",
                    "",
                    " prepare",
                    "    1  snapshot      runs                              own step in ~/own/",
                    "",
                    " system",
                    "    2  dnf           runs                              sudo",
                    "    –  apt           not installed, missing apt-get    sudo",
                    "",
                    " tools",
                    "    3  rustup        runs",
                    "    4  cargo         runs                              after rustup",
                    "    –  uv            new, not selected yet",
                    "    –  mine          broken: update is not executable",
                    "",
                    " cleanup",
                    "        no steps",
                    "",
                    " Choose the steps with: hausmeister config",
                    "",
                ]
            ),
        )

    def test_quiet_colours(self):
        """A step that runs has a bold number, the others are dim, broken is red."""
        text = render_steps(self.steps(), {"dnf": True}, DISTRO.name, colours=True)
        self.assertIn(f"{BOLD} 1{RESET}  dnf", text)
        self.assertIn(f"{DIM}new, not selected yet", text)
        self.assertIn(f"{RED}broken: update is not executable", text)
        self.assertNotIn(GREEN, text)

    def test_after_a_step_that_does_not_run(self):
        """cargo still runs: after only orders."""
        steps = [step("rustup", State.NOT_INSTALLED, detail="missing rustup"), step("cargo", after="rustup")]
        text = render_steps(steps, {"cargo": True}, DISTRO.name, colours=False)
        self.assertIn("    1  cargo         runs                           after rustup, which does not run", text)

    def test_all_chosen_needs_no_hint(self):
        text = render_steps([step("a")], {"a": True}, DISTRO.name, colours=False)
        self.assertNotIn("hausmeister config", text)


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
