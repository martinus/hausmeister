"""One `hausmeister update` run, from finding the steps to the overview:
discover the steps, get root access, run the ones that apply, write the run
folder and show the overview. cli.py does what comes before (self-update,
tmux) and after (--then, the menu)."""

import contextlib
import datetime
import functools
from collections.abc import Callable, Collection, Iterator
from pathlib import Path

from hausmeister.distro import KNOWN_DISTROS, OS_RELEASE, OSTREE_BOOTED, Distro, detect_distro
from hausmeister.explain import skip_reason
from hausmeister.history import RunRecord, new_run_dir
from hausmeister.overview import RunInfo, Stop, product, render_overview
from hausmeister.power import RunEnd, no_sleep
from hausmeister.runner import CtrlC, Result, Runner
from hausmeister.selfupdate import SelfUpdate
from hausmeister.steps import Status, Step, base_env, evaluate, load_steps
from hausmeister.sudo import SudoAnswer, SudoKeepAlive, get_sudo, needs_password
from hausmeister.system import SCRIPT, warn, write_all
from hausmeister.term import use_colours


def discover(
    steps_dir: Path, os_release: Path = OS_RELEASE, ostree_booted: Path = OSTREE_BOOTED
) -> tuple[Distro, list[Step], dict[str, str]]:
    """Detect the distribution, load the steps and find their state."""
    distro = detect_distro(os_release, ostree_booted)
    if distro.id not in KNOWN_DISTROS:
        warn(f"unknown distribution {distro.id!r}. Only the steps that apply run.")
    steps = load_steps(steps_dir)
    for step in steps:
        for message in step.warnings:
            warn(f"{step.id}: {message}")
    env = base_env(distro)
    evaluate(steps, env)
    return distro, steps, env


@contextlib.contextmanager
def root_access(
    to_run: list[Step], ask: Callable[[], str] | None, out_fd: int = 1, colours: bool = False
) -> Iterator[SudoAnswer]:
    """Ask for the sudo password if a step needs it, and keep it alive until
    the end. ask() reads a key when sudo has no password, see get_sudo().
    No question when sudo needs no password."""
    root_steps = [s.id for s in to_run if s.sudo]
    if not root_steps or not needs_password():
        yield SudoAnswer.HAVE
        return
    answer = get_sudo(root_steps, ask, out_fd, colours)
    with SudoKeepAlive() if answer == SudoAnswer.HAVE else contextlib.nullcontext():
        yield answer


def self_line(self_result: SelfUpdate) -> Result:
    """The self-update as the first line of the overview."""
    step = Step(id="self", path=SCRIPT.parent)
    reason = self_result.text if self_result.status == Status.FAILED else ""
    return Result(step, self_result.status, 0, self_result.duration, reason, self_result.text)


def run_update(
    steps_dir: Path,
    os_release: Path = OS_RELEASE,
    ostree_booted: Path = OSTREE_BOOTED,
    out_fd: int = 1,
    runs_dir: Path | None = None,
    self_result: SelfUpdate | None = None,
    running_version: str = "",
    title: Callable[[str], None] | None = None,
    ask: Callable[[], str] | None = None,
    only: Collection[str] | None = None,
) -> RunEnd:
    """Run the steps that apply. With runs_dir, the run gets its own
    folder there, see history.py. title(text) shows the progress, e.g.
    "2/7 dnf", and at the end "done". ask() reads a key when you are at the
    terminal, see get_sudo(). only has the ids of the steps to run, for
    "again" in the end menu: the others that apply do not run."""
    show = title or (lambda text: None)
    distro, steps, env = discover(steps_dir, os_release, ostree_booted)
    write_all(out_fd, f"{product(running_version)} · {distro.name}\n")

    started = datetime.datetime.now()
    to_run = [s for s in steps if not skip_reason(s) and (only is None or s.id in only)]
    info = RunInfo(distro, steps, started, running_version)
    record = RunRecord(new_run_dir(runs_dir, started) if runs_dir else None, info)
    first = [self_line(self_result)] if self_result else []
    record.save(first, None, started, "Not finished: no step has started.", "not finished")

    def before_step(step: Step, position: str, results: list[Result]) -> None:
        show(f"{position} {step.id}")
        now = datetime.datetime.now()
        line = f"Not finished: {step.id} started at {now:%H:%M:%S} and has not ended."
        record.save(first + results, None, now, line, "not finished")

    # Ctrl-C only stops steps, until the overview is saved and shown: also a
    # press right after the last step must not end hausmeister without it.
    # The sudo prompt comes before: there, Ctrl-C only cancels the prompt.
    ctrl_c = CtrlC()
    with root_access(to_run, ask, out_fd, use_colours(out_fd, env)) as sudo, ctrl_c.counting():
        if sudo == SudoAnswer.QUIT:
            results: list[Result] = []
            stopped: Stop | None = Stop.AT_SUDO
        else:
            with no_sleep():
                runner = Runner(
                    env, out_fd, os_release, record.folder, have_sudo=sudo == SudoAnswer.HAVE, ctrl_c=ctrl_c
                )
                results, ended_early = runner.run_steps(to_run, before_step)
            stopped = Stop.CTRL_C if ended_early else None
        failed_ids = tuple(r.step.id for r in results if r.failed)  # without the self-update
        results = first + results
        ended = datetime.datetime.now()
        record.save(results, stopped, ended)
        overview = render_overview(info, results, ended, stopped, use_colours(out_fd, env))
        write_all(out_fd, "\n" + overview + "\n")
        failed = sum(r.failed for r in results)
        show("stopped" if stopped else f"{failed} failed" if failed else "done")
    code = 1 if stopped or failed else 0
    note = functools.partial(record.save, results, stopped, ended)
    return RunEnd(code, any(r.reboot for r in results), note, failed_ids)
