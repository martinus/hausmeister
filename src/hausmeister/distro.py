"""The distribution, from /etc/os-release. The core uses it only for the
environment of the steps, the header of the overview and the release check.
Anything the core needs to know about the distribution goes here. What a
step needs to know, it finds out itself."""

import dataclasses
import shlex
from pathlib import Path

OS_RELEASE = Path("/etc/os-release")
OSTREE_BOOTED = Path("/run/ostree-booted")
KNOWN_DISTROS = ("debian", "fedora", "fedora-atomic", "raspbian", "ubuntu")


@dataclasses.dataclass
class Distro:
    """What the core knows about the distribution."""

    id: str
    version_id: str
    name: str


def read_os_release(path: Path) -> dict[str, str]:
    """Parse an os-release file. Returns an empty dict if it cannot be read."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return {}
    result = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            result[key.strip()] = " ".join(shlex.split(value))
        except ValueError:
            continue
    return result


def version_id(os_release: Path) -> str:
    """VERSION_ID: a step that changes it did a release upgrade."""
    return read_os_release(os_release).get("VERSION_ID", "")


def detect_distro(os_release: Path = OS_RELEASE, ostree_booted: Path = OSTREE_BOOTED) -> Distro:
    info = read_os_release(os_release)
    distro_id = info.get("ID") or "linux"
    if ostree_booted.exists():
        distro_id = "fedora-atomic"
    version = info.get("VERSION_ID", "")
    name = f"{info.get('NAME') or 'Linux'} {version}".strip()
    return Distro(distro_id, version, name)
