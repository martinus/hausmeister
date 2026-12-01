"""The selection UI: a checkbox list in curses, and a numbered text list when
curses cannot start. The logic is in Selection, without curses, so that the
tests can use it. A new key goes into Selection first, then into the curses
loop and the text fallback."""

import curses
import os
import sys
from collections.abc import Callable
from typing import TextIO

from hausmeister.steps import State, Step

UI_KEYS = " ↑↓/jk move · space toggle · a all · n none · enter save · q cancel"


def state_text(step: Step) -> str:
    return f"broken: {step.detail}" if step.state == State.BROKEN else str(step.state or "")


def initial_selection(steps: list[Step], selection: dict[str, bool] | None) -> set[str]:
    """What the UI shows as selected: the saved selection, or on the first run
    the steps that apply and have preselect = true."""
    if selection is None:
        return {s.id for s in steps if s.state == State.INSTALLED and s.preselect}
    return {step_id for step_id, value in selection.items() if value}


class Selection:
    """Cursor and selection of the UI, without curses."""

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

    def lines(self) -> list[str]:
        id_width = max([14] + [len(s.id) for s in self.steps]) + 2
        state_width = max(len(state) for state in State) + 2
        lines = []
        for s in self.steps:
            box = "x" if s.id in self.selected else " "
            about = "" if s.state == State.BROKEN else s.description  # the reason is longer than the column
            lines.append(f"[{box}] {s.id:<{id_width}}{state_text(s):<{state_width}}{about}".rstrip())
        return lines

    def result(self) -> dict[str, bool]:
        return {s.id: s.id in self.selected for s in self.steps}


def curses_select(selection: Selection, title: str) -> bool:
    """The checkbox list. True if you saved, False if you cancelled."""
    os.environ.setdefault("ESCDELAY", "25")  # Esc cancels without a 1 s delay

    def ui(screen: curses.window) -> bool:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        offset = 0
        while True:
            height, width = screen.getmaxyx()
            visible = max(1, height - 5)
            offset = min(max(offset, selection.cursor - visible + 1), selection.cursor)
            screen.erase()
            rows = [(0, f" {title}", curses.A_BOLD)]
            for i, line in enumerate(selection.lines()[offset : offset + visible]):
                index = offset + i
                step = selection.steps[index]
                attr = curses.A_NORMAL if step.state == State.INSTALLED else curses.A_DIM
                if index == selection.cursor:
                    attr |= curses.A_BOLD
                rows.append((2 + i, f" {'>' if index == selection.cursor else ' '} {line}", attr))
            current = selection.current
            rows.append((height - 2, f"   {current.description if current else ''}", curses.A_NORMAL))
            rows.append((height - 1, UI_KEYS, curses.A_DIM))
            for y, text, attr in rows:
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
        for i, line in enumerate(selection.lines(), 1):
            print(f" {i:>3} {line}", file=out)
        print(" Numbers to toggle (e.g. 1 3), a all, n none, empty line saves, q cancels.", file=out)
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
