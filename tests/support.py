"""Shared helpers of the tests. Import it before hausmeister: it puts src/ on
sys.path, as hausmeister.py does."""

import atexit
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# Never move the test process into a systemd scope with the real sudo, e.g.
# when the sudo password is still cached. For all tests: DownloadsTest uses fakes.
mock.patch("hausmeister.update.start_downloads", lambda: None).start()

# No test may touch the real config, logs or lock in your home folder. Tests
# that need these folders set their own.
_XDG = tempfile.mkdtemp(prefix="hausmeister-tests-")
atexit.register(shutil.rmtree, _XDG, ignore_errors=True)
os.environ["XDG_CONFIG_HOME"] = os.path.join(_XDG, "config")
os.environ["XDG_STATE_HOME"] = os.path.join(_XDG, "state")

from hausmeister.distro import Distro  # noqa: E402
from hausmeister.steps import State, Step  # noqa: E402
from hausmeister.system import BUILTIN_STEPS  # noqa: E402

DISTRO = Distro("fedora", "44", "Fedora Linux 44")
FIXTURE_STEPS = Path(__file__).resolve().parent / "fixtures" / "steps"
TOOLS = "03_tools"  # the phase folder of the test steps

FEDORA_44 = 'NAME="Fedora Linux"\nVERSION="44 (Workstation Edition)"\nID=fedora\nVERSION_ID=44\n'


def write(path: Path, text: str, executable: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_step(
    root: Path,
    step_id: str,
    info: str | None = 'description = "Test"\n',
    update: str | None = "exit 0\n",
    condition: str | None = None,
    phase: str = TOOLS,
) -> Path:
    """A step folder in the phase folder root/phase."""
    folder = root / phase / step_id
    folder.mkdir(parents=True)
    if info is not None:
        write(folder / "about.toml", info)
    if update is not None:
        write(folder / "update", "#!/usr/bin/env bash\n" + update, executable=True)
    if condition is not None:
        write(folder / "condition", "#!/usr/bin/env bash\n" + condition, executable=True)
    return folder


def fake_step(step_id: str, state=None, phase: str = TOOLS, **kwargs):
    """A step that was not loaded from a folder. Default: it applies here.
    phase is the phase folder, its path says the phase."""
    return Step(id=step_id, path=BUILTIN_STEPS / phase / step_id, state=state or State.INSTALLED, **kwargs)


def env_with_path(path: str) -> dict[str, str]:
    return dict(os.environ, PATH=path)
