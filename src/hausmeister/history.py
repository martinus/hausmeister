"""The run history: each run gets a folder in ~/.local/state/hausmeister/runs/
with the log of each step, overview.txt and summary.txt. runs/last points to
the newest one. `hausmeister log` shows them. Anything that is kept about a
run, or that finds an earlier run, goes here."""

import dataclasses
import datetime
import itertools
import os
import re
import shutil
from pathlib import Path

from hausmeister.overview import RunInfo, Stop, render_overview, summary_line
from hausmeister.runner import Result
from hausmeister.system import first_line, short_path, state_dir, warn, write_atomic

KEEP_RUNS = 10
RUN_NAME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})(?:-(\d+))?")
OVERVIEW_FILE = "overview.txt"
SUMMARY_FILE = "summary.txt"
LAST_LINK = "last"


def runs_dir_path() -> Path:
    return state_dir() / "runs"


def run_lock_path() -> Path:
    """Held by the process that runs the steps, see cli.update_command."""
    return state_dir() / "run.lock"


def list_runs(runs_dir: Path) -> list[Path]:
    """The folders of the kept runs, newest first. Nothing else in runs_dir counts."""
    try:
        found = [
            (m, p)
            for p in runs_dir.iterdir()
            if (m := RUN_NAME.fullmatch(p.name)) and p.is_dir() and not p.is_symlink()
        ]
    except OSError:
        return []
    found.sort(key=lambda mp: (mp[0][1], int(mp[0][2] or 1)), reverse=True)
    return [p for _, p in found]


def new_run_dir(runs_dir: Path, now: datetime.datetime, keep: int = KEEP_RUNS) -> Path | None:
    """Create the folder of this run, point runs/last to it, and remove the
    oldest runs so that `keep` remain. Returns None if it cannot be used."""
    name = f"{now:%Y-%m-%dT%H-%M-%S}"
    try:
        runs_dir.mkdir(parents=True, exist_ok=True)
        for n in itertools.count(1):
            run_dir = runs_dir / (name if n == 1 else f"{name}-{n}")
            try:
                run_dir.mkdir()
                break
            except FileExistsError:
                pass
        link = runs_dir / f".{LAST_LINK}.new"
        link.unlink(missing_ok=True)
        link.symlink_to(run_dir.name)
        os.replace(link, runs_dir / LAST_LINK)
    except OSError as e:
        warn(f"cannot use {runs_dir}: {e.strerror}. Running without step logs.")
        return None
    for old in list_runs(runs_dir)[keep:]:
        shutil.rmtree(old, ignore_errors=True)
    remove_last_run(runs_dir.parent / "last-run")
    return run_dir


def remove_last_run(folder: Path) -> None:
    """Up to v0.1.2, hausmeister kept only the last run, in last-run/. Remove its
    logs, and the folder when nothing else is in it."""
    try:
        for log in folder.glob("*.log"):
            if log.is_file():
                log.unlink()
        folder.rmdir()
    except OSError:
        pass


@dataclasses.dataclass
class RunRecord:
    """overview.txt and summary.txt of one run. They are written at the start,
    before each step and at the end, so that they show how far a run came that
    never ended, e.g. after a crash."""

    folder: Path | None  # None: the run has no folder, save() does nothing
    info: RunInfo

    def save(
        self, results: list[Result], stopped: Stop | None, now: datetime.datetime, line: str = "", short: str = ""
    ) -> None:
        """Write both files, with one more line in the overview and one more
        part in the summary."""
        if not self.folder:
            return
        text = render_overview(self.info, results, now, stopped, extra_notes=[line] if line else [])
        try:
            write_atomic(self.folder / OVERVIEW_FILE, text + "\n")
            write_atomic(self.folder / SUMMARY_FILE, summary_line(results, self.info.started, now, short) + "\n")
        except OSError:
            pass  # e.g. a full disk. The run goes on.


def show_log(runs_dir: Path, number: int, list_only: bool) -> int:
    """hausmeister log: print the overview of run `number`, 1 is the last one."""
    runs = list_runs(runs_dir)
    if not runs:
        print(f"No run yet in {short_path(runs_dir)}.")
        return 1
    if list_only:
        for i, run in enumerate(runs, 1):
            print(f" {i:>2}  {first_line(run / SUMMARY_FILE) or run.name}")
        return 0
    if not 1 <= number <= len(runs):
        noun = "run is" if len(runs) == 1 else "runs are"
        warn(f"there is no run {number}. {len(runs)} {noun} kept, see hausmeister log --list.")
        return 2
    run = runs[number - 1]
    try:
        print((run / OVERVIEW_FILE).read_text(errors="replace"), end="")
    except OSError:
        print(" No overview: the run stopped before it could write one.\n")
    print(f" Logs: {short_path(run)}/")
    return 0
