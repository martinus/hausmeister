"""The selection UI of `hausmeister steps --select`: the steps by phase, in run order,
like `hausmeister steps`, with a checkbox each, in curses. Without it, you
edit [select] in config.toml by hand. The logic is in Selection, without
curses, so that the tests can use it. A new key goes into Selection first,
then into the curses loop."""

import curses
import dataclasses
import enum
import os

from hausmeister.explain import gap, skip_reason, tags, widths
from hausmeister.steps import State, Step, by_phase

UI_KEYS = " ↑↓/jk move · space toggle · a all · n none · enter save · q cancel"


class Look(enum.Enum):
    """How a row looks. The curses UI turns it into an attribute."""

    PHASE = "phase"  # bold
    STEP = "step"  # plain: the step applies here
    OFF = "off"  # dim: not installed or not in use here
    BROKEN = "broken"  # red


@dataclasses.dataclass
class Row:
    """One line of the list: a phase, or a step with its index in Selection.steps."""

    text: str
    look: Look
    index: int | None = None


def initial_selection(steps: list[Step], selection: dict[str, bool] | None) -> set[str]:
    """What the UI shows as selected: the saved selection, or on the first run
    the steps that apply and have preselect = true."""
    if selection is None:
        return {s.id for s in steps if not skip_reason(s, None)}
    return {step_id for step_id, value in selection.items() if value}


class Selection:
    """Cursor and selection of the UI, without curses. steps are in run order."""

    def __init__(self, steps: list[Step], selected: set[str]):
        self.steps = steps
        self.selected = {s.id for s in steps if s.id in selected}
        self.cursor = 0

    @property
    def current(self) -> Step | None:
        return self.steps[self.cursor] if self.steps else None

    def move(self, delta: int) -> None:
        if self.steps:
            self.cursor = max(0, min(len(self.steps) - 1, self.cursor + delta))

    def toggle(self, index: int | None = None) -> None:
        index = self.cursor if index is None else index
        if 0 <= index < len(self.steps):
            self.selected ^= {self.steps[index].id}

    def select_all(self) -> None:
        self.selected |= {s.id for s in self.steps if s.state == State.INSTALLED}

    def select_none(self) -> None:
        self.selected.clear()

    def result(self) -> dict[str, bool]:
        return {s.id: s.id in self.selected for s in self.steps}

    def rows(self) -> list[Row]:
        """The phases with their steps, laid out like hausmeister steps. A step
        that applies shows its description, the others why they do not apply."""
        selection = self.result()
        running = [s.id for s in self.steps if not skip_reason(s, selection)]
        texts = {s.id: s.description if s.state == State.INSTALLED else skip_reason(s, None) for s in self.steps}
        id_width, text_width = widths(self.steps, list(texts.values()))
        index = {s.id: i for i, s in enumerate(self.steps)}
        rows: list[Row] = []
        for phase, in_phase in by_phase(self.steps):
            if rows:
                rows.append(Row("", Look.OFF))  # an empty line between the phases, as in hausmeister steps
            rows.append(Row(phase, Look.PHASE))
            for s in in_phase:
                box = "x" if s.id in self.selected else " "
                text = texts[s.id]
                if extra := " · ".join(tags(s, running)):
                    text += gap(text, text_width) + extra
                rows.append(Row(f"[{box}] {s.id:<{id_width}}{text}", look_of(s), index[s.id]))
        return rows


def look_of(step: Step) -> Look:
    if step.state == State.INSTALLED:
        return Look.STEP
    return Look.BROKEN if step.state == State.BROKEN else Look.OFF


def curses_select(selection: Selection, title: str) -> bool:
    """The checkbox list. True if you saved, False if you cancelled."""
    os.environ.setdefault("ESCDELAY", "25")  # Esc cancels without a 1 s delay

    def ui(screen: curses.window) -> bool:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        try:
            curses.use_default_colors()  # the background of the terminal, not grey or black
            curses.init_pair(1, curses.COLOR_RED, -1)
            red = curses.color_pair(1)
        except curses.error:
            red = curses.A_BOLD  # no colours: broken still stands out
        looks = {Look.PHASE: curses.A_BOLD, Look.STEP: curses.A_NORMAL, Look.OFF: curses.A_DIM, Look.BROKEN: red}
        offset = 0
        while True:
            height, width = screen.getmaxyx()
            rows = selection.rows()
            at = next((n for n, row in enumerate(rows) if row.index == selection.cursor), 0)
            visible = max(1, height - 5)
            if at < offset:
                offset = max(0, at - 1)  # one more line, so that the heading of the phase shows
            elif at >= offset + visible:
                offset = at - visible + 1
            screen.erase()
            lines = [(0, f" {title}", curses.A_BOLD)]
            for i, row in enumerate(rows[offset : offset + visible]):
                marker = ">" if row.index is not None and row.index == selection.cursor else " "
                prefix = f" {marker} " if row.look != Look.PHASE else " "
                attr = looks[row.look] | (curses.A_BOLD if marker == ">" else 0)
                lines.append((2 + i, prefix + row.text, attr))
            current = selection.current
            lines.append((height - 2, f"   {current.description if current else ''}", curses.A_NORMAL))
            lines.append((height - 1, UI_KEYS, curses.A_DIM))
            for y, text, attr in lines:
                if 0 <= y < height:
                    try:
                        screen.addnstr(y, 0, text, max(1, width - 1), attr)
                    except curses.error:
                        pass
            screen.refresh()

            key = screen.getch()
            if key in (curses.KEY_UP, ord("k")):
                selection.move(-1)
            elif key in (curses.KEY_DOWN, ord("j")):
                selection.move(1)
            elif key == ord(" "):
                selection.toggle()
            elif key == ord("a"):
                selection.select_all()
            elif key == ord("n"):
                selection.select_none()
            elif key in (curses.KEY_ENTER, 10, 13):
                return True
            elif key in (ord("q"), 27):
                return False
            # KEY_RESIZE and other keys: draw again.

    return curses.wrapper(ui)


class CannotShow(Exception):
    """The list cannot show: no terminal, or curses cannot start."""


def choose_steps(steps: list[Step], selected: set[str], title: str, stdin_is_tty: bool) -> dict[str, bool] | None:
    """Show the list. Returns the selection of all steps, or None if cancelled."""
    if not stdin_is_tty:
        raise CannotShow("stdin is not a terminal")
    selection = Selection(steps, selected)
    try:
        saved = curses_select(selection, title)
    except curses.error as e:  # e.g. TERM is unknown
        raise CannotShow(f"curses cannot start: {e}") from e
    return selection.result() if saved else None
