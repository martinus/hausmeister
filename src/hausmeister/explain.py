"""Which steps run, in which order, and why the others don't: `hausmeister
steps`. skip_reason() is the one place that decides whether a step runs, and
update.py uses it too. Pure text, like overview.py.

A new reason why a step does not run goes into skip_reason().
"""

from pathlib import Path

from hausmeister.steps import PHASES, State, Step
from hausmeister.system import BUILTIN_STEPS
from hausmeister.term import BOLD, DIM, GREEN, RED, RESET, YELLOW

NEW = "new, not selected yet"


def skip_reason(step: Step, selection: dict[str, bool] | None) -> str:
    """Why the step does not run, "" if it runs. selection is the [select]
    table, None if there is none: then the steps with preselect = true run."""
    if step.state == State.BROKEN:
        return f"broken: {step.detail}"
    if step.state == State.NOT_INSTALLED:
        return f"not installed, {step.detail}"
    if step.state == State.NOT_IN_USE:
        return "not in use here, its condition says no"
    if selection is None:
        return "" if step.preselect else "not preselected"
    if step.id not in selection:
        return NEW
    return "" if selection[step.id] else "not selected"


CHOICES = (NEW, "not selected", "not preselected")  # you can change these with hausmeister steps --select


def phase_of(step: Step) -> str:
    """The phase in which to show a step. A wrong phase makes it broken, it shows in tools."""
    return step.phase if step.phase in PHASES else "tools"


def reason_colour(reason: str) -> str:
    """Red: something is wrong. Yellow: your choice, you can change it. Dim: not on this machine."""
    if reason.startswith("broken"):
        return RED
    if reason in CHOICES:
        return YELLOW
    return DIM


def tags(step: Step, running: list[str]) -> list[str]:
    """after, sudo and own step. after names the steps that do not run: the
    step still runs, `after` only orders."""
    found = [f"after {other}" + ("" if other in running else ", which does not run") for other in step.after.split()]
    if step.sudo:
        found.append("sudo")
    if not step.path.is_relative_to(BUILTIN_STEPS):
        found.append(f"own step in {short_dir(step.path)}")
    return found


def short_dir(path: Path) -> str:
    try:
        return "~/" + str(path.parent.relative_to(Path.home())) + "/"
    except ValueError:
        return str(path.parent) + "/"


def render_steps(
    steps: list[Step], selection: dict[str, bool] | None, distro_name: str, config_file: str, colours: bool
) -> str:
    """All steps by phase, in run order. A step that runs has its number in
    the run, the others say why they don't run. config_file is where the
    selection comes from."""

    def paint(text: str, colour: str) -> str:
        return f"{colour}{text}{RESET}" if colours and colour else text

    reasons = {s.id: skip_reason(s, selection) for s in steps}
    running = [s.id for s in steps if not reasons[s.id]]
    id_width = max([12, *(len(s.id) for s in steps)]) + 2
    status_width = min(40, max([4, *(len(r) for r in reasons.values())])) + 2  # the tags line up after it
    if selection is None:
        source = f"No selection in {config_file} yet, so the preselected steps run."
    else:
        source = f"The selection is in {config_file}."
    out = [f" {paint('Run order', BOLD)} on {distro_name}: {len(running)} of {len(steps)} steps run.", f" {source}", ""]
    for phase in PHASES:
        in_phase = [s for s in steps if phase_of(s) == phase]
        out.append(f" {paint(phase, BOLD)}")
        if not in_phase:
            out.append(paint("        no steps", DIM))
        for step in in_phase:
            reason = reasons[step.id]
            if reason:
                number, name = paint(" –", DIM), paint(step.id.ljust(id_width), DIM)
                status = paint(reason, reason_colour(reason))
            else:
                number = paint(f"{running.index(step.id) + 1:>2}", GREEN + BOLD)
                name, status = step.id.ljust(id_width), paint("runs", GREEN)
            line = f"   {number}  {name}{status}"
            if extra := " · ".join(tags(step, running)):
                line += " " * max(2, status_width - len(reason or "runs")) + paint(extra, DIM)
            out.append(line)
        out.append("")
    if any(reasons[s.id] in CHOICES for s in steps):
        out.append(" Choose the steps with: hausmeister steps --select")
    return "\n".join(out).rstrip() + "\n"
