"""The step folders: the contract with about.toml, condition and update, loading
the folders, and finding out which steps apply on this machine.

steps/ has a folder NN_name per phase, and in it a folder per step. The phases
run in the order of their folder names.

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

from hausmeister.distro import Distro
from hausmeister.system import TYPE_NAMES, is_executable_file

CONTRACT = 1
CHECK_TIMEOUT = 5.0
ABOUT = "about.toml"  # sorts before condition and update
CONDITION = "condition"
PHASE_FOLDER = re.compile(r"\d\d_([a-z][a-z0-9-]*)")  # 02_system: the phase system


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
    key is a new field here, with a row in the table of
    steps/README.md. The folder name is the name of the step."""

    description: str = ""  # what it updates, shown in the selection list
    when_installed: str = ""  # programs in PATH. "a b": all of them, "a | b": one of them
    after: str = ""  # ids of steps that run before this one, if they run at all
    sudo: bool = False
    services: str = ""  # systemd services that download for the step, e.g. "rpm-ostreed.service"
    preselect: bool = True  # selected on the first run, if it applies
    contract: int = CONTRACT


ABOUT_KEYS: dict[str, type] = {field.name: field.type for field in dataclasses.fields(About)}  # type: ignore[misc]


@dataclasses.dataclass(kw_only=True)
class Step(About):
    """One step folder: its about.toml, where it is, and whether it applies here."""

    id: str
    path: Path
    broken: str = ""  # why the folder cannot run, from load_step()
    warnings: list[str] = dataclasses.field(default_factory=list)
    state: State | None = None  # from evaluate()
    detail: str = ""  # why the step does not apply

    @property
    def update(self) -> Path:
        return self.path / "update"

    @property
    def condition(self) -> Path:
        return self.path / CONDITION

    @property
    def phase_folder(self) -> str:
        """02_system. The names of the phase folders give the run order."""
        return self.path.parent.name

    @property
    def phase(self) -> str:
        """system, from the phase folder 02_system."""
        return self.phase_folder.partition("_")[2]


def load_step(path: Path) -> Step:
    """Load one step folder. Problems go into step.broken, never raise."""
    step = Step(id=path.name, path=path)
    try:
        with (path / ABOUT).open("rb") as f:
            about = tomllib.load(f)
    except FileNotFoundError:
        about = {}  # all defaults
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        step.broken = f"{ABOUT}: {e}"
        return step

    for key, value in about.items():
        expected = ABOUT_KEYS.get(key)
        if expected is None:
            step.warnings.append(f"unknown key {key!r} in {ABOUT}")
            continue
        # type() and not isinstance(): in Python, True is also an int.
        if type(value) is not expected:
            step.broken = f"{ABOUT}: {key} must be {TYPE_NAMES[expected]}"
            return step
        setattr(step, key, value)

    if step.contract != CONTRACT:
        step.broken = f"unknown contract {step.contract}, this hausmeister knows contract {CONTRACT}"
    elif not step.update.exists():
        step.broken = "no update file"
    elif not is_executable_file(step.update):
        step.broken = "update is not executable"
    elif step.condition.exists() and not is_executable_file(step.condition):
        step.broken = f"{CONDITION} is not executable"
    return step


def load_steps(root: Path) -> list[Step]:
    """Load the steps of all phase folders in root, in run order. Other
    entries of root, like README.md, are not phases."""
    steps: list[Step] = []
    for phase_dir in folders(root.absolute()):  # condition and update run in the home folder
        if PHASE_FOLDER.fullmatch(phase_dir.name):
            steps += map(load_step, folders(phase_dir))
    return run_order(steps)


def folders(path: Path) -> list[Path]:
    """The folders in path, sorted by name, without hidden ones. Empty if there is no such folder."""
    try:
        return sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


def by_phase(steps: list[Step]) -> list[tuple[str, list[Step]]]:
    """The phases in run order, each with its steps in the order of steps."""
    phase_folders = sorted({s.phase_folder for s in steps})
    return [(f.partition("_")[2], [s for s in steps if s.phase_folder == f]) for f in phase_folders]


def run_order(steps: list[Step]) -> list[Step]:
    """The phases in their order. Within a phase, each step comes after the
    steps in its `after`, and otherwise in id order. An `after` that cannot
    hold gives a warning. The steps of a cycle are broken."""
    phases = by_phase(steps)
    phase_of = {s.id: i for i, (_, in_phase) in enumerate(phases) for s in in_phase}
    before: dict[str, set[str]] = {s.id: set() for s in steps}  # step: the steps that must come first
    for step in steps:
        for other in step.after.split():
            if other not in phase_of:
                step.warnings.append(f"after: there is no step {other!r}")
            elif phase_of[other] > phase_of[step.id]:
                step.warnings.append(f"after: {other} runs in a later phase, {phases[phase_of[other]][0]}")
            elif phase_of[other] == phase_of[step.id] and other != step.id:
                before[step.id].add(other)
    by_id = {s.id: s for s in steps}
    ordered: list[Step] = []
    for _, in_phase in phases:
        waiting = {s.id for s in in_phase}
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
