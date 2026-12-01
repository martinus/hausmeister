"""The selection UI of `hausmeister steps --select`: the steps by phase, in run order,
like `hausmeister steps`, with a checkbox each. A list in curses, and a
numbered text list when curses cannot start. The logic is in Selection,
without curses, so that the tests can use it. A new key goes into Selection
first, then into the curses loop and the text fallback."""

import curses
import dataclasses
import enum
import os
import sys
from collections.abc import Callable
from typing import TextIO

from hausmeister.explain import phase_of, skip_reason, tags
from hausmeister.steps import PHASES, State, Step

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
        return {s.id for s in steps if s.state == State.INSTALLED and s.preselect}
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
        """The phases with their steps, like hausmeister steps. A step that
        applies shows its description, the others why they do not apply."""
        running = [s.id for s in self.steps if s.state == State.INSTALLED and s.id in self.selected]
        id_width = max([14, *(len(s.id) for s in self.steps)]) + 2
        texts = {s.id: s.description if s.state == State.INSTALLED else skip_reason(s, None) for s in self.steps}
        text_width = min(48, max([0, *(len(t) for t in texts.values())])) + 2
        rows: list[Row] = []
        for phase in PHASES:
            if rows:
                rows.append(Row("", Look.OFF))  # an empty line between the phases, as in hausmeister steps
            rows.append(Row(phase, Look.PHASE))
            in_phase = [i for i, s in enumerate(self.steps) if phase_of(s) == phase]
            if not in_phase:
                rows.append(Row("    no steps", Look.OFF))
            for i in in_phase:
                s = self.steps[i]
                box = "x" if s.id in self.selected else " "
                text, extra = texts[s.id], " · ".join(tags(s, running))
                line = f"[{box}] {s.id:<{id_width}}{text}" + (
                    " " * max(2, text_width - len(text)) + extra if extra else ""
                )
                look = {State.INSTALLED: Look.STEP, State.BROKEN: Look.BROKEN}.get(s.state or State.BROKEN, Look.OFF)
                rows.append(Row(line.rstrip(), look, i))
        return rows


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


def text_select(selection: Selection, title: str, read_line: Callable[[], str], out: TextIO) -> bool:
    """The numbered list, when curses cannot start or stdin is no terminal."""
    while True:
        print(f" {title}\n", file=out)
        for row in selection.rows():
            if row.look == Look.PHASE:
                print(f" {row.text}", file=out)
            elif row.text:
                number = "" if row.index is None else row.index + 1
                print(f"  {number:>3}  {row.text.strip()}", file=out)
            else:
                print(file=out)
        print("\n Numbers to toggle (e.g. 1 3), a all, n none, empty line saves, q cancels.", file=out)
        try:
            answer = read_line().strip()
        except (EOFError, KeyboardInterrupt):
            return False
        if not answer:
            return True
        if answer == "q":
            return False
        if answer == "a":
            selection.select_all()
            continue
        if answer == "n":
            selection.select_none()
            continue
        for word in answer.replace(",", " ").split():
            if word.isdigit() and 1 <= int(word) <= len(selection.steps):
                selection.toggle(int(word) - 1)
            else:
                print(f" Not a step number: {word}", file=out)


def choose_steps(steps: list[Step], selected: set[str], title: str, stdin_is_tty: bool) -> dict[str, bool] | None:
    """Show the UI. Returns the selection of all steps, or None if cancelled."""
    selection = Selection(steps, selected)
    saved = None
    if stdin_is_tty:
        try:
            saved = curses_select(selection, title)
        except curses.error:
            pass  # e.g. TERM is unknown. Use the text list.
    if saved is None:
        saved = text_select(selection, title, input, sys.stdout)
    return selection.result() if saved else None
