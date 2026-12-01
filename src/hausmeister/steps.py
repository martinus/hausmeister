"""The step folders: the contract with about.toml, condition and update, loading
the folders, and finding out which steps apply on this machine.

steps/ has a folder NN_name per phase, and in it a folder per step. The run
order is the order of the folder names: the phases, and the ids in a phase.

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

    description: str = ""  # what it updates, for the people who read the folder
    when_installed: str = ""  # programs in PATH. "a b": all of them, "a | b": one of them
    sudo: bool = False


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

    if not step.update.exists():
        step.broken = "no update file"
    elif not is_executable_file(step.update):
        step.broken = "update is not executable"
    elif step.condition.exists() and not is_executable_file(step.condition):
        step.broken = f"{CONDITION} is not executable"
    return step


def load_steps(root: Path) -> list[Step]:
    """Load the steps of all phase folders in root, in run order: by phase
    folder, then by id. Other entries of root, like README.md, are not phases."""
    steps: list[Step] = []
    for phase_dir in folders(root.absolute()):  # condition and update run in the home folder
        if PHASE_FOLDER.fullmatch(phase_dir.name):
            steps += map(load_step, folders(phase_dir))
    return steps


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
