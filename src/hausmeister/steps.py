"""The step folders: the contract with about.toml, check and update, loading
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

from hausmeister.distro import Distro
from hausmeister.system import TYPE_NAMES, config_dir, is_executable_file

CONTRACT = 1
CHECK_TIMEOUT = 5.0
ABOUT = "about.toml"  # sorts before check and update
OLD_ABOUT = "info.toml"  # its name up to v0.3.0, still read


class State(enum.StrEnum):
    """Whether a step applies on this machine. evaluate() sets it."""

    INSTALLED = "installed"
    NOT_INSTALLED = "not installed"  # a program from needs is missing
    NOT_IN_USE = "not in use"  # the check failed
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
    needs: str = ""  # "a b": all of them, "a | b": one of them
    sudo: bool = False
    services: str = ""  # systemd services that download for the step, e.g. "rpm-ostreed.service"
    order: int = 50
    default: bool = True
    contract: int = CONTRACT


ABOUT_KEYS: dict[str, type] = {field.name: field.type for field in dataclasses.fields(About)}  # type: ignore[misc]
GONE_KEYS = {"name": "name is not used any more: the folder name is the name of the step"}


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
    def check(self) -> Path:
        return self.path / "check"


def user_steps_dir() -> Path:
    return config_dir() / "steps"


def load_step(path: Path) -> Step:
    """Load one step folder. Problems go into step.broken, never raise."""
    step = Step(id=path.name, path=path)
    name = ABOUT
    if not (path / ABOUT).exists() and (path / OLD_ABOUT).exists():
        name = OLD_ABOUT
        step.warnings.append(f"rename {OLD_ABOUT} to {ABOUT}, the old name will stop working")
    try:
        with (path / name).open("rb") as f:
            about = tomllib.load(f)
    except FileNotFoundError:
        about = {}  # all defaults
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        step.broken = f"{name}: {e}"
        return step

    for key, value in about.items():
        expected = ABOUT_KEYS.get(key)
        if key in GONE_KEYS:
            step.warnings.append(f"{name}: {GONE_KEYS[key]}")
            continue
        if expected is None:
            step.warnings.append(f"unknown key {key!r} in {name}")
            continue
        # type() and not isinstance(): in Python, True is also an int.
        if type(value) is not expected:
            step.broken = f"{name}: {key} must be {TYPE_NAMES[expected]}"
            return step
        setattr(step, key, value)

    if step.contract != CONTRACT:
        step.broken = f"unknown contract {step.contract}, this hausmeister knows contract {CONTRACT}"
    elif not step.update.exists():
        step.broken = "no update file"
    elif not is_executable_file(step.update):
        step.broken = "update is not executable"
    elif step.check.exists() and not is_executable_file(step.check):
        step.broken = "check is not executable"
    return step


def load_steps(dirs: list[Path]) -> list[Step]:
    """Load the step folders of all dirs. A folder in a later dir replaces a
    folder with the same id in an earlier dir as a whole."""
    steps: dict[str, Step] = {}
    for d in dirs:
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or not entry.is_dir():
                continue
            steps[entry.name] = load_step(entry)
    return sorted(steps.values(), key=lambda s: (s.order, s.id))


def parse_needs(needs: str) -> list[list[str]]:
    """'cargo cargo-install-update' -> [['cargo'], ['cargo-install-update']]
    'hx | helix' -> [['hx', 'helix']]"""
    needs = re.sub(r"\s*\|\s*", "|", needs.strip())
    groups = [[alt for alt in group.split("|") if alt] for group in needs.split()]
    return [g for g in groups if g]


def missing_needs(needs: str, path: str | None) -> list[str]:
    return [" | ".join(group) for group in parse_needs(needs) if not any(shutil.which(alt, path=path) for alt in group)]


def base_env(distro: Distro) -> dict[str, str]:
    """The environment of check and update. runner.py adds the files that
    only update gets."""
    return dict(os.environ, SUDO="sudo -n", HAUSMEISTER_DISTRO=distro.id, HAUSMEISTER_VERSION_ID=distro.version_id)


def run_check(step: Step, env: dict[str, str], timeout: float = CHECK_TIMEOUT) -> bool:
    """True if the check exits with 0 within the timeout."""
    env = dict(env, HAUSMEISTER_STEP_DIR=str(step.path))
    try:
        proc = subprocess.Popen(
            [str(step.check)],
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
        # The check runs in its own session, so this also stops its children.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        return False


def evaluate(steps: list[Step], env: dict[str, str], timeout: float = CHECK_TIMEOUT) -> None:
    """Set step.state and step.detail of each step. The checks run in parallel."""
    pending = []
    for step in steps:
        if step.broken:
            step.state, step.detail = State.BROKEN, step.broken
        elif missing := missing_needs(step.needs, env.get("PATH")):
            step.state, step.detail = State.NOT_INSTALLED, "missing " + ", ".join(missing)
        elif step.check.exists():
            pending.append(step)
        else:
            step.state = State.INSTALLED
    if not pending:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(pending))) as pool:
        results = list(pool.map(lambda s: run_check(s, env, timeout), pending))
    for step, applies in zip(pending, results, strict=True):
        step.state = State.INSTALLED if applies else State.NOT_IN_USE
