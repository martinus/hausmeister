"""The samples in README.md and docs/design.md are what the code prints. When the
output changes, the test shows the new text: put it into the file."""

import datetime
import unittest
from pathlib import Path

from support import DISTRO, ROOT, fake_step

from hausmeister.overview import RunInfo, render_overview
from hausmeister.power import MENU
from hausmeister.runner import Result
from hausmeister.selection import UI_KEYS, Look, Selection
from hausmeister.steps import State, Step, load_steps
from hausmeister.system import BUILTIN_STEPS

LOG = str(Path.home() / ".local/state/hausmeister/runs/{}/rustup.log")


def block(path: Path, first_line: str) -> str:
    """The text of the ```text block in path whose first line is first_line."""
    text = path.read_text()
    start = text.index(f"```text\n{first_line}\n") + len("```text\n")
    return text[start : text.index("\n```", start)]


def overview(rows: list[tuple], run: str) -> str:
    """The overview of a run that took 4 minutes, with the end menu."""
    steps = [fake_step(step_id) for step_id, *_ in rows]
    results = [Result(fake_step("self"), "ok", 0, 1.2, note="v0.3.0 → v0.4.0")]
    for s, (_, status, seconds, received, extra) in zip(steps, rows, strict=True):
        log = Path(LOG.format(run)) if status == "FAILED" else None
        results.append(Result(s, status, int(status != "ok"), seconds, received=received, log=log, **extra))
    started = datetime.datetime(2026, 11, 6, 4, 19)
    info = RunInfo(DISTRO, steps, started, version="v0.4.0")
    text = render_overview(info, results, started + datetime.timedelta(minutes=4), None)
    return f"{text.rstrip()}\n\n{MENU}"


RUSTUP_FAILS = {"tail": ["error: could not download file from 'https://static.rust-lang.org/...'"]}


class DocsTest(unittest.TestCase):
    def test_readme_overview(self):
        rows = [
            ("dnf", "ok", 185.4, 412_345_678, {"reboot": True}),
            ("flatpak-user", "ok", 9.2, 1_187_012_345, {}),
            ("rustup", "FAILED", 6.1, 12_000, RUSTUP_FAILS),
        ]
        first = " hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23"
        self.assertEqual(block(ROOT / "README.md", first), overview(rows, "2026-11-29T04-19-26"))

    def test_design_overview(self):
        rows = [
            ("dnf", "ok", 185.4, 412_345_678, {"reboot": True}),
            ("flatpak-user", "ok", 9.2, 1_187_012_345, {}),
            ("fwupd", "ok", 4.1, 123_000, {"note": "Firmware updates available. Run: fwupdmgr update"}),
            (
                "rustup",
                "FAILED",
                6.1,
                12_000,
                RUSTUP_FAILS | {"reason": "A download failed. Check the network and run again."},
            ),
            ("pipx", "ok", 12.3, 23_412_000, {}),
        ]
        expected = overview(rows, "2026-11-06T04-19-26")
        # The steps that do not apply on this machine.
        expected = expected.replace(
            " Reboot needed (dnf).",
            " Not in use: flatpak-system. Not installed: apt, snap, npm.\n\n Reboot needed (dnf).",
        )
        first = " hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23"
        self.assertEqual(block(ROOT / "docs" / "design.md", first), expected)

    def test_design_selection_list(self):
        builtin = {s.id: s for s in load_steps([BUILTIN_STEPS])}
        states = {"apt": State.NOT_INSTALLED, "flatpak-user": State.NOT_IN_USE}
        steps = []
        for step_id in ("apt", "dnf", "fwupd", "flatpak-system", "flatpak-user", "rustup", "cargo"):
            builtin[step_id].state = states.get(step_id, State.INSTALLED)
            builtin[step_id].detail = "missing apt-get" if step_id == "apt" else ""
            steps.append(builtin[step_id])
        own = Path.home() / ".config/hausmeister/steps/my-backup"
        steps.append(
            Step(id="my-backup", path=own, state=State.BROKEN, detail="update is not executable", phase="cleanup")
        )
        selection = Selection(steps, {"dnf", "fwupd", "flatpak-system", "rustup", "cargo"})
        selection.cursor = 1
        title = " hausmeister · select steps · Fedora Linux 44 · saves to ~/.config/hausmeister/config.toml"
        lines = [title, ""]
        for row in selection.rows():  # as curses_select draws them
            marker = ">" if row.index == selection.cursor else " "
            lines.append(f" {row.text}" if row.look == Look.PHASE else f" {marker} {row.text}".rstrip())
        lines += ["", f"   {builtin['dnf'].description}", UI_KEYS]
        self.assertEqual(block(ROOT / "docs" / "design.md", title), "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
