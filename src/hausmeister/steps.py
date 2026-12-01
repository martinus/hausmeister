"""The step folders: the contract with about.toml, condition and update, loading
the folders, and finding out which steps apply on this machine.

steps/README.md describes the contract. A new key in about.toml is a new
field in About. A new variable for the steps goes into base_env(), or for update only
into runner.py.
"""

import concurrent.futures
import dataclasses
import enum
import os
import re
import shutil
import signal
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from hausmeister.distro import Distro
from hausmeister.system import TYPE_NAMES, config_dir, is_executable_file

CONTRACT = 1
CHECK_TIMEOUT = 5.0
ABOUT = "about.toml"  # sorts before condition and update
CONDITION = "condition"
PHASES = ("prepare", "system", "tools", "cleanup")  # in run order


class State(enum.StrEnum):
    """Whether a step applies on this machine. evaluate() sets it."""

    INSTALLED = "installed"
    NOT_INSTALLED = "not installed"  # a program from when_installed is missing
    NOT_IN_USE = "not in use"  # the condition failed
    BROKEN = "broken"  # the folder is wrong, Step.broken says why


class Status(enum.StrEnum):
    """How a step that ran ended. The self-update line can also be skipped."""

    OK = "ok"
    FAILED = "FAILED"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


@dataclasses.dataclass
class About:
    """The keys of about.toml and their defaults. The file is optional. A new
    key is a new field here, with a row in the tables of PLAN.md and
    steps/README.md. The folder name is the name of the step."""

    description: str = ""  # what it updates, shown in the selection list
    when_installed: str = ""  # programs in PATH. "a b": all of them, "a | b": one of them
    phase: str = "tools"  # one of PHASES
    after: str = ""  # ids of steps that run before this one, if they run at all
    sudo: bool = False
    services: str = ""  # systemd services that download for the step, e.g. "rpm-ostreed.service"
    preselect: bool = True  # selected on the first run, if it applies
    contract: int = CONTRACT


ABOUT_KEYS: dict[str, type] = {field.name: field.type for field in dataclasses.fields(About)}  # type: ignore[misc]
# Step folders of v0.3.0 and before still work, with a warning: migrate()
# and current_name(). To drop them, delete these and the two functions.
OLD_NAMES = {ABOUT: "info.toml", CONDITION: "check"}
RENAMED_KEYS = {"needs": "when_installed", "default": "preselect"}


def phase_from_order(order: object) -> str:
    """The phase for the order of a step of v0.3.0: the system package
    managers had 10, a step before them runs in prepare, one at the end in cleanup."""
    if type(order) is not int:
        return "tools"
    return "prepare" if order < 10 else "system" if order == 10 else "cleanup" if order > 90 else "tools"


@dataclasses.dataclass(kw_only=True)
class Step(About):
    """One step folder: its about.toml, where it is, and whether it applies here."""

    id: str
    path: Path
    broken: str = ""  # why the folder cannot run, from load_step()
    warnings: list[str] = dataclasses.field(default_factory=list)
    state: State | None = None  # from evaluate()
    detail: str = ""  # why the step does not apply
    condition_name: str = CONDITION  # "check" in an old step

    @property
    def update(self) -> Path:
        return self.path / "update"

    @property
    def condition(self) -> Path:
        return self.path / self.condition_name


def user_steps_dir() -> Path:
    return config_dir() / "steps"


def load_step(path: Path) -> Step:
    """Load one step folder. Problems go into step.broken, never raise."""
    step = Step(id=path.name, path=path)
    name = current_name(path, ABOUT, step.warnings)
    step.condition_name = current_name(path, CONDITION, step.warnings)
    try:
        with (path / name).open("rb") as f:
            about = tomllib.load(f)
    except FileNotFoundError:
        about = {}  # all defaults
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        step.broken = f"{name}: {e}"
        return step

    about, warnings = migrate(about, name)
    step.warnings += warnings
    for key, value in about.items():
        expected = ABOUT_KEYS.get(key)
        if expected is None:
            step.warnings.append(f"unknown key {key!r} in {name}")
            continue
        # type() and not isinstance(): in Python, True is also an int.
        if type(value) is not expected:
            step.broken = f"{name}: {key} must be {TYPE_NAMES[expected]}"
            return step
        setattr(step, key, value)

    if step.phase not in PHASES:
        step.broken = f"{name}: phase must be one of {', '.join(PHASES)}"
        step.phase = "tools"  # where it shows, broken
    elif step.contract != CONTRACT:
        step.broken = f"unknown contract {step.contract}, this hausmeister knows contract {CONTRACT}"
    elif not step.update.exists():
        step.broken = "no update file"
    elif not is_executable_file(step.update):
        step.broken = "update is not executable"
    elif step.condition.exists() and not is_executable_file(step.condition):
        step.broken = f"{step.condition_name} is not executable"
    return step


def current_name(path: Path, name: str, warnings: list[str]) -> str:
    """The name of a file of the step folder, or its old name in an old step."""
    old = OLD_NAMES[name]
    if not (path / name).exists() and (path / old).exists():
        warnings.append(f"rename {old} to {name}, the old name will stop working")
        return old
    return name


def migrate(about: dict[str, Any], name: str) -> tuple[dict[str, Any], list[str]]:
    """The keys of v0.3.0 and before as the keys of now, with a warning each."""
    about, warnings = dict(about), []
    if "order" in about:
        about.setdefault("phase", phase_from_order(about.pop("order")))
        warnings.append(f"{name}: order is not used any more, this step runs in phase {about['phase']}")
    if about.pop("name", None) is not None:
        warnings.append(f"{name}: name is not used any more: the folder name is the name of the step")
    for old, new in RENAMED_KEYS.items():
        if old in about:
            about.setdefault(new, about.pop(old))
            warnings.append(f"{name}: {old} is now called {new}")
    return about, warnings


def load_steps(dirs: list[Path]) -> list[Step]:
    """Load the step folders of all dirs. A folder in a later dir replaces a
    folder with the same id in an earlier dir as a whole."""
    steps: dict[str, Step] = {}
    for d in dirs:
        try:
            entries = sorted(d.absolute().iterdir())  # condition and update run in the home folder
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or not entry.is_dir():
                continue
            steps[entry.name] = load_step(entry)
    return run_order(list(steps.values()))


def run_order(steps: list[Step]) -> list[Step]:
    """The phases in their order. Within a phase, each step comes after the
    steps in its `after`, and otherwise in id order. An `after` that cannot
    hold gives a warning. The steps of a cycle are broken."""
    rank = {phase: i for i, phase in enumerate(PHASES)}
    phase_of = {s.id: rank[s.phase] for s in steps}  # load_step makes a wrong phase tools
    before: dict[str, set[str]] = {s.id: set() for s in steps}  # step: the steps that must come first
    for step in steps:
        for other in step.after.split():
            if other not in phase_of:
                step.warnings.append(f"after: there is no step {other!r}")
            elif phase_of[other] > phase_of[step.id]:
                step.warnings.append(f"after: {other} runs in a later phase, {PHASES[phase_of[other]]}")
            elif phase_of[other] == phase_of[step.id] and other != step.id:
                before[step.id].add(other)
    by_id = {s.id: s for s in steps}
    ordered: list[Step] = []
    for phase in range(len(PHASES)):
        waiting = {s.id for s in steps if phase_of[s.id] == phase}
        while waiting:
            if ready := min((i for i in waiting if not before[i] & waiting), default=None):
                waiting.remove(ready)  # one at a time, so that ties go in id order
                ordered.append(by_id[ready])
                continue
            # Nothing is ready: some steps wait for each other in a circle. Only
            # they are broken. A step that waits for one of them runs after all.
            reach = {i: reachable(i, before, waiting) for i in waiting}
            on_circle = sorted(i for i in waiting if i in reach[i])
            for step_id in on_circle:
                circle = sorted(j for j in reach[step_id] if step_id in reach[j] and j != step_id)
                by_id[step_id].broken = by_id[step_id].broken or f"after: a cycle with {', '.join(circle)}"
                ordered.append(by_id[step_id])
            waiting -= set(on_circle)
    return ordered


def reachable(start: str, before: dict[str, set[str]], within: set[str]) -> set[str]:
    """The steps that start waits for, also through other steps."""
    found: set[str] = set()
    todo = list(before[start] & within)
    while todo:
        if (step_id := todo.pop()) not in found:
            found.add(step_id)
            todo += before[step_id] & within
    return found


def parse_needs(needs: str) -> list[list[str]]:
    """'cargo cargo-install-update' -> [['cargo'], ['cargo-install-update']]
    'hx | helix' -> [['hx', 'helix']]"""
    needs = re.sub(r"\s*\|\s*", "|", needs.strip())
    groups = [[alt for alt in group.split("|") if alt] for group in needs.split()]
    return [g for g in groups if g]


def missing_needs(needs: str, path: str | None) -> list[str]:
    return [" | ".join(group) for group in parse_needs(needs) if not any(shutil.which(alt, path=path) for alt in group)]


def base_env(distro: Distro) -> dict[str, str]:
    """The environment of condition and update. runner.py adds the files that
    only update gets."""
    return dict(os.environ, SUDO="sudo -n", HAUSMEISTER_DISTRO=distro.id, HAUSMEISTER_VERSION_ID=distro.version_id)


def run_condition(step: Step, env: dict[str, str], timeout: float = CHECK_TIMEOUT) -> bool:
    """True if the condition exits with 0 within the timeout."""
    env = dict(env, HAUSMEISTER_STEP_DIR=str(step.path))
    try:
        proc = subprocess.Popen(
            [str(step.condition)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=Path.home(),
            start_new_session=True,
        )
    except OSError:
        return False
    try:
        return proc.wait(timeout=timeout) == 0
    except subprocess.TimeoutExpired:
        # The condition runs in its own session, so this also stops its children.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        return False


def evaluate(steps: list[Step], env: dict[str, str], timeout: float = CHECK_TIMEOUT) -> None:
    """Set step.state and step.detail of each step. The conditions run in parallel."""
    pending = []
    for step in steps:
        if step.broken:
            step.state, step.detail = State.BROKEN, step.broken
        elif missing := missing_needs(step.when_installed, env.get("PATH")):
            step.state, step.detail = State.NOT_INSTALLED, "missing " + ", ".join(missing)
        elif step.condition.exists():
            pending.append(step)
        else:
            step.state = State.INSTALLED
    if not pending:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(pending))) as pool:
        results = list(pool.map(lambda s: run_condition(s, env, timeout), pending))
    for step, applies in zip(pending, results, strict=True):
        step.state = State.INSTALLED if applies else State.NOT_IN_USE
