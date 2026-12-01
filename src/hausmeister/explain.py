"""Which steps run, in which order, and why the others don't: `hausmeister
steps`. skip_reason() is the one place that decides whether a step runs:
update.py uses it too. Pure text, like overview.py.

A new reason why a step does not run goes into skip_reason().
"""

import itertools

from hausmeister.steps import State, Step
from hausmeister.term import BOLD, DIM, GREEN, RED, paint


def skip_reason(step: Step) -> str:
    """Why the step does not run, "" if it runs: each step that applies runs."""
    if step.state == State.BROKEN:
        return f"broken: {step.detail}"
    if step.state == State.NOT_INSTALLED:
        return f"not installed, {step.detail}"
    if step.state == State.NOT_IN_USE:
        return "not in use here, its condition says no"
    return ""


def render_steps(steps: list[Step], distro_name: str, colours: bool) -> str:
    """All steps by phase, in run order, as load_steps() gives them. A step
    that runs has its number in
    the run, the others say why they don't run: red when the step is broken,
    dim when it is not for this machine."""
    reasons = {s.id: skip_reason(s) for s in steps}
    running = [s.id for s in steps if not reasons[s.id]]
    number = {step_id: n for n, step_id in enumerate(running, 1)}
    id_width = max([14, *(len(s.id) for s in steps)]) + 2
    text_width = min(44, max([4, *map(len, reasons.values())])) + 2  # where "sudo" lines up
    heading = f"{paint('Run order', BOLD, colours)} on {distro_name}: {len(running)} of {len(steps)} steps run."
    out = [f" {heading}", ""]
    for phase, in_phase in itertools.groupby(steps, lambda s: s.phase):  # steps are in run order
        out.append(f" {paint(phase, BOLD, colours)}")
        for step in in_phase:
            if reason := reasons[step.id]:
                head = paint(" –", DIM, colours) + "  " + paint(step.id.ljust(id_width), DIM, colours)
                status = paint(reason, RED if step.state == State.BROKEN else DIM, colours)
            else:
                head = paint(f"{number[step.id]:>2}", GREEN + BOLD, colours) + "  " + step.id.ljust(id_width)
                status = paint("runs", GREEN, colours)
            line = f"   {head}{status}"
            if step.sudo:
                line += " " * max(2, text_width - len(reason or "runs")) + paint("sudo", DIM, colours)
            out.append(line)
        out.append("")
    return "\n".join(out).rstrip() + "\n"
