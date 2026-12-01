import contextlib
import tempfile
import time
import unittest
from pathlib import Path

from support import env_with_path, make_step, write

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
            'description = "D"\nwhen_installed = "a b"\nphase = "prepare"\nafter = "x y"\nsudo = true\n'
            'services = "s.service"\npreselect = false\ncontract = 1\n'
        )
        step = self.load(info=info)
        self.assertEqual(step.broken, "")
        self.assertEqual(step.warnings, [])
        self.assertEqual(
            (step.description, step.when_installed, step.phase, step.after, step.sudo, step.services, step.preselect),
            ("D", "a b", "prepare", "x y", True, "s.service", False),
        )

    def test_keys_of_old_steps(self):
        """Own steps of v0.3.0 and before keep working, with a warning for each old key."""
        step = self.load(info='needs = "a"\ndefault = false\norder = 10\n')
        self.assertEqual((step.broken, step.when_installed, step.preselect, step.phase), ("", "a", False, "system"))
        self.assertEqual(
            step.warnings,
            [
                "about.toml: order is not used any more, this step runs in phase system",
                "about.toml: needs is now called when_installed",
                "about.toml: default is now called preselect",
            ],
        )

    def test_old_order_keeps_its_place(self):
        """A snapshot with order 1 still runs before the system packages."""
        cases = [("1", "prepare"), ("10", "system"), ("50", "tools"), ("95", "cleanup"), ('"x"', "tools")]
        cases.append(('1\nphase = "cleanup"', "cleanup"))  # an own phase wins
        for i, (order, phase) in enumerate(cases):
            with self.subTest(order=order):
                self.assertEqual(load_step(make_step(self.tmp / str(i), "s", info=f"order = {order}\n")).phase, phase)

    def test_old_condition_name(self):
        folder = make_step(self.tmp, "s", info=None)
        write(folder / "check", "#!/bin/sh\nexit 0\n", executable=True)
        step = load_step(folder)
        self.assertEqual(step.condition, folder / "check")
        self.assertEqual(step.warnings, ["rename check to condition, the old name will stop working"])

    def test_unknown_phase(self):
        self.assertEqual(
            self.load(info='phase = "later"\n').broken,
            "about.toml: phase must be one of prepare, system, tools, cleanup",
        )

    def test_no_about_file(self):
        """about.toml is optional: a folder with an update script is a step."""
        step = self.load(info=None)
        self.assertEqual((step.broken, step.warnings, step.phase), ("", [], "tools"))

    def test_wrong_toml(self):
        self.assertTrue(self.load(info="description = \n").broken.startswith("about.toml: "))

    def test_name_is_not_used_any_more(self):
        step = self.load(info='name = "Old title"\n')
        self.assertEqual(step.broken, "")
        self.assertEqual(
            step.warnings, ["about.toml: name is not used any more: the folder name is the name of the step"]
        )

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

    def test_old_name_still_works(self):
        """Own steps of v0.3.0 and before have info.toml."""
        folder = make_step(self.tmp, "s", info=None)
        write(folder / "info.toml", 'description = "Old"\nsudo = "yes"\n')
        step = load_step(folder)
        self.assertEqual(step.warnings, ["rename info.toml to about.toml, the old name will stop working"])
        self.assertEqual(step.broken, "info.toml: sudo must be true or false")

    def test_unknown_key_warns(self):
        step = self.load(info='description = "N"\nsudoo = true\n')
        self.assertEqual(step.broken, "")
        self.assertEqual(step.warnings, ["unknown key 'sudoo' in about.toml"])


class LoadStepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def order(self, **steps):
        """steps: id -> about.toml. Returns the ids in run order, and the steps."""
        folder = self.tmp / "steps"
        for step_id, about in steps.items():
            make_step(folder, step_id, info=about)
        loaded = load_steps([folder])
        return [s.id for s in loaded], {s.id: s for s in loaded}

    def test_phases_then_id(self):
        ids, _ = self.order(
            b="", a="", c='phase = "system"\n', z='phase = "prepare"\n', y='phase = "cleanup"\n', x='phase = "system"\n'
        )
        self.assertEqual(ids, ["z", "c", "x", "a", "b", "y"])

    def test_relative_folder(self):
        """condition and update run in the home folder, so their paths are absolute."""
        make_step(self.tmp / "steps", "a")
        with contextlib.chdir(self.tmp):
            [step] = load_steps([Path("steps")])
        self.assertTrue(step.update.is_absolute())

    def test_not_steps(self):
        folder = self.tmp / "steps"
        make_step(folder, "a")
        write(folder / "README", "not a step")
        make_step(folder, ".hidden")
        self.assertEqual([s.id for s in load_steps([folder])], ["a"])

    def test_after(self):
        ids, steps = self.order(a='after = "c"\n', b="", c='after = "d"\n', d="")
        self.assertEqual(ids, ["b", "d", "c", "a"])
        self.assertEqual([s.warnings for s in steps.values()], [[], [], [], []])

    def test_after_an_earlier_phase_holds_anyway(self):
        ids, steps = self.order(a='after = "z"\n', z='phase = "system"\n')
        self.assertEqual((ids, steps["a"].warnings), (["z", "a"], []))

    def test_after_that_cannot_hold(self):
        ids, steps = self.order(a='phase = "system"\nafter = "b missing"\n', b="")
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

    def test_own_folder_replaces_builtin_as_a_whole(self):
        builtin, own = self.tmp / "builtin", self.tmp / "own"
        make_step(builtin, "x", info='description = "Built-in"\n', condition="exit 0\n")
        make_step(own, "x", info='description = "Own"\n')
        make_step(builtin, "y")
        steps = {s.id: s for s in load_steps([builtin, own, self.tmp / "missing"])}
        self.assertEqual(steps["x"].description, "Own")
        self.assertEqual(steps["x"].path, own / "x")
        self.assertFalse(steps["x"].condition.exists())  # the built-in condition does not come along
        self.assertEqual(steps["y"].path, builtin / "y")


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
        steps = load_steps([self.steps_dir])
        evaluate(steps, env_with_path(f"{self.bin}:/usr/bin:/bin"), timeout)
        return {s.id: s for s in steps}

    def test_states(self):
        make_step(self.steps_dir, "no-check", info='description = "N"\nneeds = "tool"\n')
        make_step(self.steps_dir, "check-0", condition="exit 0\n")
        make_step(self.steps_dir, "check-1", condition="exit 1\n")
        make_step(
            self.steps_dir,
            "missing",
            info='description = "N"\nneeds = "tool hausmeister-test-missing"\n',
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
