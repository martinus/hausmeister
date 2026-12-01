import contextlib
import tempfile
import time
import unittest
from pathlib import Path

from support import TOOLS, env_with_path, make_step, write

from hausmeister.steps import CHECK_TIMEOUT, State, evaluate, load_step, load_steps, missing_needs, parse_needs


def process_alive(pid: int) -> bool:
    """True if pid runs for one more second. A killed child can be a zombie for a moment."""
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return False
        except FileNotFoundError:
            return False
        time.sleep(0.05)
    return True


class LoadStepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self, **kwargs):
        return load_step(make_step(self.tmp, "s", **kwargs))

    def test_defaults(self):
        step = self.load()
        self.assertEqual(step.broken, "")
        self.assertEqual(
            (step.description, step.sudo, step.phase, step.after, step.preselect, step.contract),
            ("Test", False, "tools", "", True, 1),
        )

    def test_all_keys(self):
        info = (
            'description = "D"\nwhen_installed = "a b"\nafter = "x y"\nsudo = true\n'
            'services = "s.service"\npreselect = false\ncontract = 1\n'
        )
        step = self.load(info=info)
        self.assertEqual(step.broken, "")
        self.assertEqual(step.warnings, [])
        self.assertEqual(
            (step.description, step.when_installed, step.after, step.sudo, step.services, step.preselect),
            ("D", "a b", "x y", True, "s.service", False),
        )

    def test_no_about_file(self):
        """about.toml is optional: a folder with an update script is a step."""
        step = self.load(info=None)
        self.assertEqual((step.broken, step.warnings, step.phase), ("", [], "tools"))

    def test_wrong_toml(self):
        self.assertTrue(self.load(info="description = \n").broken.startswith("about.toml: "))

    def test_wrong_type(self):
        self.assertEqual(
            self.load(info='description = "N"\nsudo = "yes"\n').broken, "about.toml: sudo must be true or false"
        )

    def test_bool_is_not_an_integer(self):
        self.assertEqual(self.load(info="contract = true\n").broken, "about.toml: contract must be an integer")

    def test_unknown_contract(self):
        self.assertIn("unknown contract 2", self.load(info='description = "N"\ncontract = 2\n').broken)

    def test_no_update(self):
        self.assertEqual(self.load(update=None).broken, "no update file")

    def test_update_not_executable(self):
        folder = make_step(self.tmp, "s")
        (folder / "update").chmod(0o644)
        self.assertEqual(load_step(folder).broken, "update is not executable")

    def test_check_not_executable(self):
        folder = make_step(self.tmp, "s", condition="exit 0\n")
        (folder / "condition").chmod(0o644)
        self.assertEqual(load_step(folder).broken, "condition is not executable")

    def test_unknown_key_warns(self):
        step = self.load(info='description = "N"\nsudoo = true\n')
        self.assertEqual(step.broken, "")
        self.assertEqual(step.warnings, ["unknown key 'sudoo' in about.toml"])


class LoadStepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def order(self, **steps):
        """steps: id -> about.toml, in the phase folder TOOLS, or id ->
        (phase folder, about.toml). Returns the ids in run order, and the steps."""
        folder = self.tmp / "steps"
        for step_id, about in steps.items():
            phase, about = about if isinstance(about, tuple) else (TOOLS, about)
            make_step(folder, step_id, info=about, phase=phase)
        loaded = load_steps(folder)
        return [s.id for s in loaded], {s.id: s for s in loaded}

    def test_phases_then_id(self):
        ids, steps = self.order(
            b="", a="", c=("02_system", ""), z=("01_prepare", ""), y=("04_cleanup", ""), x=("02_system", "")
        )
        self.assertEqual(ids, ["z", "c", "x", "a", "b", "y"])
        self.assertEqual([steps[i].phase for i in ids], ["prepare", "system", "system", "tools", "tools", "cleanup"])

    def test_phase_folders_by_name(self):
        """The number orders the phases, not a list in the code: a new phase is a new folder."""
        ids, steps = self.order(a=("10_later", ""), b=("05_soon", ""), c=("07_backup", ""))
        self.assertEqual(ids, ["b", "c", "a"])
        self.assertEqual(steps["c"].phase, "backup")

    def test_relative_folder(self):
        """condition and update run in the home folder, so their paths are absolute."""
        make_step(self.tmp / "steps", "a")
        with contextlib.chdir(self.tmp):
            [step] = load_steps(Path("steps"))
        self.assertTrue(step.update.is_absolute())

    def test_not_steps(self):
        folder = self.tmp / "steps"
        make_step(folder, "a")
        write(folder / "README.md", "not a phase")
        write(folder / "03_tools" / "README", "not a step")
        make_step(folder, ".hidden")
        make_step(folder, "b", phase="tools")  # no number: not a phase
        make_step(folder, "c", phase="3_tools")
        make_step(folder, "d", phase="03_Tools")
        self.assertEqual([s.id for s in load_steps(folder)], ["a"])

    def test_missing_folder(self):
        self.assertEqual(load_steps(self.tmp / "missing"), [])

    def test_after(self):
        ids, steps = self.order(a='after = "c"\n', b="", c='after = "d"\n', d="")
        self.assertEqual(ids, ["b", "d", "c", "a"])
        self.assertEqual([s.warnings for s in steps.values()], [[], [], [], []])

    def test_after_an_earlier_phase_holds_anyway(self):
        ids, steps = self.order(a='after = "z"\n', z=("02_system", ""))
        self.assertEqual((ids, steps["a"].warnings), (["z", "a"], []))

    def test_after_that_cannot_hold(self):
        ids, steps = self.order(a=("02_system", 'after = "b missing"\n'), b="")
        self.assertEqual(ids, ["a", "b"])
        self.assertEqual(
            steps["a"].warnings, ["after: b runs in a later phase, tools", "after: there is no step 'missing'"]
        )

    def test_cycle(self):
        ids, steps = self.order(a='after = "b"\n', b='after = "c"\n', c='after = "a"\n', d="")
        self.assertEqual(ids, ["d", "a", "b", "c"])
        self.assertEqual(steps["a"].broken, "after: a cycle with b, c")
        self.assertEqual(steps["d"].broken, "")

    def test_waiting_for_a_cycle_is_no_cycle(self):
        """e only waits for a step of the cycle: e is fine, and runs after it."""
        ids, steps = self.order(a='after = "b"\n', b='after = "a"\n', e='after = "a"\n', f="")
        self.assertEqual(ids, ["f", "a", "b", "e"])
        self.assertEqual([steps[i].broken for i in "abef"], ["after: a cycle with b", "after: a cycle with a", "", ""])


class NeedsTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_needs("cargo cargo-install-update"), [["cargo"], ["cargo-install-update"]])
        self.assertEqual(parse_needs(" hx | helix  git "), [["hx", "helix"], ["git"]])
        self.assertEqual(parse_needs("a|b|c"), [["a", "b", "c"]])
        self.assertEqual(parse_needs(""), [])

    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "helix", "", executable=True)
            write(Path(tmp) / "cargo", "", executable=True)
            write(Path(tmp) / "not-executable", "")
            self.assertEqual(missing_needs("hx | helix cargo", tmp), [])
            self.assertEqual(missing_needs("cargo cargo-install-update", tmp), ["cargo-install-update"])
            self.assertEqual(missing_needs("hx | vim", tmp), ["hx | vim"])
            self.assertEqual(missing_needs("not-executable", tmp), ["not-executable"])


class EvaluateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.tmp / "bin"
        write(self.bin / "tool", "", executable=True)
        self.steps_dir = self.tmp / "steps"

    def evaluate(self, timeout=CHECK_TIMEOUT):
        steps = load_steps(self.steps_dir)
        evaluate(steps, env_with_path(f"{self.bin}:/usr/bin:/bin"), timeout)
        return {s.id: s for s in steps}

    def test_states(self):
        make_step(self.steps_dir, "no-check", info='description = "N"\nwhen_installed = "tool"\n')
        make_step(self.steps_dir, "check-0", condition="exit 0\n")
        make_step(self.steps_dir, "check-1", condition="exit 1\n")
        make_step(
            self.steps_dir,
            "missing",
            info='description = "N"\nwhen_installed = "tool hausmeister-test-missing"\n',
            condition="exit 0\n",
        )
        make_step(self.steps_dir, "broken", info="sudo = 1\n")
        steps = self.evaluate()
        self.assertEqual(steps["no-check"].state, State.INSTALLED)
        self.assertEqual(steps["check-0"].state, State.INSTALLED)
        self.assertEqual(steps["check-1"].state, State.NOT_IN_USE)
        self.assertEqual(
            (steps["missing"].state, steps["missing"].detail), (State.NOT_INSTALLED, "missing hausmeister-test-missing")
        )
        self.assertEqual(
            (steps["broken"].state, steps["broken"].detail), (State.BROKEN, "about.toml: sudo must be true or false")
        )

    def test_check_gets_environment(self):
        make_step(
            self.steps_dir, "s", condition='[ "$HAUSMEISTER_STEP_DIR" = "$(dirname "$0")" ] && [ "$PWD" = "$HOME" ]\n'
        )
        self.assertEqual(self.evaluate()["s"].state, State.INSTALLED)

    def test_check_that_runs_too_long(self):
        # The timeout must also stop the children of the check, not only bash.
        pid_file = self.tmp / "pid"
        make_step(self.steps_dir, "slow", condition=f'sleep 30 &\necho $! > "{pid_file}"\nwait\n')
        start = time.monotonic()
        steps = self.evaluate(timeout=0.5)
        self.assertEqual(steps["slow"].state, State.NOT_IN_USE)
        self.assertLess(time.monotonic() - start, 5)
        self.assertFalse(process_alive(int(pid_file.read_text())))

    def test_checks_run_in_parallel(self):
        for i in range(4):
            make_step(self.steps_dir, f"s{i}", condition="sleep 0.5\n")
        start = time.monotonic()
        steps = self.evaluate()
        self.assertTrue(all(s.state == State.INSTALLED for s in steps.values()))
        self.assertLess(time.monotonic() - start, 1.5)


if __name__ == "__main__":
    unittest.main()
