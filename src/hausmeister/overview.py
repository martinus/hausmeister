"""The overview at the end of a run: a table with one line per step, the steps
that did not apply, notes, the reboot line and a block for each failure. Also
the one-line summary for `hausmeister log --list`.

Everything here is pure text: the same text goes to the screen (with colours)
and into overview.txt (without). A new line or column of the overview goes
here; the data for it comes in a field of Result or RunInfo.
"""

import dataclasses
import datetime
import enum
import re
from collections.abc import Callable, Sequence

from hausmeister.distro import Distro
from hausmeister.runner import Result, describe_exit
from hausmeister.steps import State, Status, Step
from hausmeister.system import short_path
from hausmeister.term import BOLD, DIM, GREEN, RED
from hausmeister.term import paint as term_paint

TAIL_LINES = 5


class Stop(enum.StrEnum):
    """Why a run stopped before its last step. The value is the line in the overview."""

    CTRL_C = "Stopped with Ctrl-C. The other steps did not run."
    AT_SUDO = "Stopped at the sudo password. No step ran."


IMPORTANT_LINE = re.compile(r"error|failed|^E:", re.IGNORECASE)


@dataclasses.dataclass
class RunInfo:
    """The parts of the overview that stay the same during a run."""

    distro: Distro
    steps: list[Step]  # all steps, also the ones that do not apply
    started: datetime.datetime
    notes: list[str] = dataclasses.field(default_factory=list)
    version: str = ""  # of hausmeister, e.g. "v0.4.0"


def product(version: str) -> str:
    """ "hausmeister v0.4.0", or "hausmeister" without a version."""
    return " ".join(filter(None, ["hausmeister", version]))


def format_duration(seconds: float) -> str:
    """Whole seconds: "9s", "3m 05s", "1h 02m". Right aligned in a column, the
    long steps stand out."""
    total = round(seconds)
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def total_received(results: list[Result]) -> int | None:
    """The sum of the downloads as the rows show them, rounded to 0.1 MB.
    None if no step was counted."""
    known = [r.received for r in results if r.received is not None]
    return sum(round(n, -5) for n in known) if known else None


def format_megabytes(count: int | None) -> str:
    """Always MB with one decimal, so that the points line up: "0.1 MB",
    "412.3 MB", "1234.5 MB". "" for None."""
    return "" if count is None else f"{count / 1e6:.1f} MB"


def important_lines(lines: list[str], count: int = TAIL_LINES) -> list[str]:
    """The lines with error, failed or E: first, else the last lines."""
    important = [line for line in lines if IMPORTANT_LINE.search(line)]
    return (important or lines)[-count:]


Paint = Callable[[str, str], str]


def render_overview(
    info: RunInfo,
    results: list[Result],
    ended: datetime.datetime,
    stopped: Stop | None,
    colours: bool = False,
    extra_notes: Sequence[str] = (),
) -> str:

    def paint(text: str, colour: str) -> str:
        return term_paint(text, colour, colours)

    out = [f" {product(info.version)} · {info.distro.name} · {info.started:%H:%M} to {ended:%H:%M}", ""]

    if results:
        out += render_table(results, paint)
    elif not stopped:
        out.append(" No step applies on this machine.")
    if stopped:
        out.append(f" {stopped}")
    out.append("")

    groups = []
    for state, label in ((State.NOT_IN_USE, "Not in use"), (State.NOT_INSTALLED, "Not installed")):
        ids = [s.id for s in info.steps if s.state == state]
        if ids:
            groups.append(f"{label}: {', '.join(ids)}.")
    broken = [f"{s.id} ({s.detail})" for s in info.steps if s.state == State.BROKEN]
    if broken:
        groups.append(f"Broken: {', '.join(broken)}.")
    if groups:
        out += [" " + " ".join(groups), ""]
    for note in [*info.notes, *extra_notes]:
        out += [f" {note}", ""]

    reboot = [r.step.id for r in results if r.reboot]
    if reboot:
        out += [f" Reboot needed ({', '.join(reboot)}).", ""]

    for r in results:
        if not r.failed:
            continue
        out.append(paint(f" ✘ {r.step.id} · {describe_exit(r.exit_code) if r.ran else 'not run'}", RED))
        if r.reason:
            out.append(f"   Reason: {r.reason}")
        out += [f"   > {line}" for line in important_lines(r.tail)]
        if r.log:
            out.append(f"   Full log: {short_path(r.log)}")
        out.append("")
    return "\n".join(out)


def render_table(results: list[Result], paint: Paint) -> list[str]:
    """One line per step with its time and download, right aligned, and a
    total. Without a counted download, there is no download column."""
    id_width = max(14, *(len(r.step.id) for r in results)) + 2
    text_width = max(len(r.note) for r in results) + 3
    times = [format_duration(r.duration) if r.ran else "–" for r in results]
    total_time = format_duration(sum(round(r.duration) for r in results))  # the sum of the rows
    downloads = [format_megabytes(r.received) if r.ran else "–" for r in results]
    total_download = format_megabytes(total_received(results))
    known = bool(total_download)
    time_width = max(len("time"), len(total_time), *map(len, times))
    download_width = max(len("download"), len(total_download), *map(len, downloads)) if known else 0

    def row(status: str, step_id: str, text: str, time_text: str, download: str) -> str:
        line = f" {status}{step_id:<{id_width}}{text:<{text_width}}{time_text:>{time_width}}"
        return (line + (f"   {download:>{download_width}}" if known else "")).rstrip()

    lines = [paint(row(" " * 10, "", "", "time", "download"), DIM)]
    for r, time_text, download in zip(results, times, downloads, strict=True):
        colour = {Status.OK: GREEN, Status.SKIPPED: ""}.get(r.status, RED)
        status = paint(f"{r.status:<10}", colour) if colour else f"{r.status:<10}"
        lines.append(row(status, r.step.id, r.note, time_text, download))
    total = row(f"{'total':<10}", "", "", total_time, total_download)  # as wide as the table
    lines.append(paint(" " + "─" * (len(total) - 1), DIM))
    lines.append(paint(total, BOLD))
    return lines


def summary_line(results: list[Result], started: datetime.datetime, ended: datetime.datetime, note: str) -> str:
    """One line for hausmeister log --list."""
    parts = [f"{started:%Y-%m-%d %H:%M}", format_duration((ended - started).total_seconds())]
    if (received := total_received(results)) is not None:
        parts.append(f"{format_megabytes(received)} downloaded")
    failed = [r.step.id for r in results if r.failed]
    counts = f"{len(results) - len(failed)} ok"
    parts.append(counts + (f", {len(failed)} failed: {', '.join(failed)}" if failed else ""))
    if any(r.reboot for r in results):
        parts.append("reboot needed")
    if note:
        parts.append(note)
    return " · ".join(parts)
