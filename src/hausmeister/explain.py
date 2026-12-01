"""Which steps run, in which order, and why the others don't: `hausmeister
steps`. skip_reason() is the one place that decides whether a step runs:
update.py and the list of `hausmeister steps --select` use it too. The layout
helpers here are shared with that list, so that both look the same. Pure text,
like overview.py.

A new reason why a step does not run goes into skip_reason().
"""

from hausmeister.steps import PHASES, State, Step
from hausmeister.system import BUILTIN_STEPS, short_path
from hausmeister.term import BOLD, DIM, GREEN, RED, YELLOW, paint


def skip_reason(step: Step, selection: dict[str, bool] | None) -> str:
    """Why the step does not run, "" if it runs. selection is the [select]
    table, None if there is none: then the steps with preselect = true run.
    A step that is installed and does not run is your choice."""
    if step.state == State.BROKEN:
        return f"broken: {step.detail}"
    if step.state == State.NOT_INSTALLED:
        return f"not installed, {step.detail}"
    if step.state == State.NOT_IN_USE:
        return "not in use here, its condition says no"
    if selection is None:
        return "" if step.preselect else "not preselected"
    if step.id not in selection:
        return "new, not selected yet"
    return "" if selection[step.id] else "not selected"


def reason_colour(step: Step) -> str:
    """Red: something is wrong. Dim: not on this machine. Yellow: your choice, you can change it."""
    if step.state == State.BROKEN:
        return RED
    return DIM if step.state != State.INSTALLED else YELLOW


def tags(step: Step, running: list[str]) -> list[str]:
    """after, sudo and own step. after names the steps that do not run: the
    step still runs, `after` only orders."""
    found = [f"after {other}" + ("" if other in running else ", which does not run") for other in step.after.split()]
    if step.sudo:
        found.append("sudo")
    if not step.path.is_relative_to(BUILTIN_STEPS):
        found.append(f"own step in {short_path(step.path.parent)}/")
    return found


# The layout that hausmeister steps and its --select list share.


def by_phase(steps: list[Step]) -> list[tuple[str, list[Step]]]:
    """All phases in run order, with their steps, also when there are none."""
    return [(phase, [s for s in steps if s.phase == phase]) for phase in PHASES]


def widths(steps: list[Step], texts: list[str]) -> tuple[int, int]:
    """The width of the id column, and of the text column after which the tags line up."""
    return max([14, *(len(s.id) for s in steps)]) + 2, min(44, max([4, *map(len, texts)])) + 2


def gap(text: str, width: int) -> str:
    """The spaces between a text and its tags: at least two."""
    return " " * max(2, width - len(text))


def render_steps(
    steps: list[Step], selection: dict[str, bool] | None, distro_name: str, config_file: str, colours: bool
) -> str:
    """All steps by phase, in run order. A step that runs has its number in
    the run, the others say why they don't run. config_file is where the
    selection comes from."""
    reasons = {s.id: skip_reason(s, selection) for s in steps}
    running = [s.id for s in steps if not reasons[s.id]]
    number = {step_id: n for n, step_id in enumerate(running, 1)}
    id_width, text_width = widths(steps, [reason or "runs" for reason in reasons.values()])
    if selection is None:
        source = f"No selection in {config_file} yet, so the preselected steps run."
    else:
        source = f"The selection is in {config_file}."
    heading = f"{paint('Run order', BOLD, colours)} on {distro_name}: {len(running)} of {len(steps)} steps run."
    out = [f" {heading}", f" {source}", ""]
    for phase, in_phase in by_phase(steps):
        out.append(f" {paint(phase, BOLD, colours)}")
        if not in_phase:
            out.append(paint("        no steps", DIM, colours))
        for step in in_phase:
            if reason := reasons[step.id]:
                head = paint(" –", DIM, colours) + "  " + paint(step.id.ljust(id_width), DIM, colours)
                status = paint(reason, reason_colour(step), colours)
            else:
                head = paint(f"{number[step.id]:>2}", GREEN + BOLD, colours) + "  " + step.id.ljust(id_width)
                status = paint("runs", GREEN, colours)
            line = f"   {head}{status}"
            if extra := " · ".join(tags(step, running)):
                line += gap(reason or "runs", text_width) + paint(extra, DIM, colours)
            out.append(line)
        out.append("")
    if any(reasons[s.id] and s.state == State.INSTALLED for s in steps):
        out.append(" Choose the steps with: hausmeister steps --select")
    return "\n".join(out).rstrip() + "\n"
