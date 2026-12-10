"""What a terminal shows after a stream of output: its lines as text, without
colours and cursor moves. The log tail in the overview comes from here.

Some programs redraw their lines like a full screen program: claude moves the
cursor up, writes only the cells that changed, and jumps over blanks with
ESC[nG. Without the cursor moves, letters and spaces go missing.

The screen has no width and no height: a long line does not wrap, and moves to
an absolute position (ESC[H) or a clear of the whole screen do nothing. A new
escape sequence that moves the cursor or erases text goes into Screen.csi().
All other escape sequences are dropped.
"""

import re

TOKEN = re.compile(
    r"\x1b\[([0-9;?<>=]*)[ -/]*([@-~])"  # CSI: parameters and the final byte
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC, ends with BEL or ST (systemd sends ESC]3008;...ESC\ around sudo)
    r"|\x1b[ -/]*[0-~]?"  # other escape sequences: ESC 7, ESC 8, ESC ( B
    r"|[\x00-\x1f\x7f]"  # one control character
    r"|[^\x00-\x1f\x7f]+"  # text
)
TAB = 8


class Screen:
    """The lines and the cursor of a terminal, fed with the output of a step."""

    def __init__(self) -> None:
        self.lines: list[list[str]] = [[]]
        self.row = 0
        self.col = 0
        self.saved = (0, 0)

    def feed(self, text: str) -> None:
        for match in TOKEN.finditer(text):
            token = match.group()
            if match.group(2):
                self.csi(match.group(1), match.group(2))
            elif token[0] not in "\x1b\x7f" and token[0] >= " ":
                self.write(token)
            elif token == "\r":
                self.col = 0
            elif token == "\n":
                self.move_to(self.row + 1, 0)
            elif token == "\b":
                self.col = max(0, self.col - 1)
            elif token == "\t":
                self.col = (self.col // TAB + 1) * TAB
            elif token == "\x1b7":
                self.saved = (self.row, self.col)
            elif token == "\x1b8":
                self.move_to(*self.saved)

    def csi(self, params: str, final: str) -> None:
        if params[:1] in ("?", "<", ">", "="):  # private modes: cursor visible, mouse, keyboard
            return
        number = int(params.split(";")[0] or 0)
        count = max(number, 1)
        if final == "A":
            self.move_to(self.row - count, self.col)
        elif final == "B":
            self.move_to(self.row + count, self.col)
        elif final == "C":
            self.col += count
        elif final == "D":
            self.col = max(0, self.col - count)
        elif final == "E":
            self.move_to(self.row + count, 0)
        elif final == "F":
            self.move_to(self.row - count, 0)
        elif final in "G`":
            self.col = count - 1
        elif final == "K":
            self.erase_in_line(number)
        elif final == "J" and number == 0:
            self.erase_in_line(0)
            del self.lines[self.row + 1 :]

    def move_to(self, row: int, col: int) -> None:
        self.row = max(0, row)
        self.col = col
        while len(self.lines) <= self.row:
            self.lines.append([])

    def write(self, text: str) -> None:
        line = self.lines[self.row]
        if len(line) < self.col:
            line.extend(" " * (self.col - len(line)))
        line[self.col : self.col + len(text)] = text
        self.col += len(text)

    def erase_in_line(self, mode: int) -> None:
        line = self.lines[self.row]
        if mode == 0:
            del line[self.col :]
        elif mode == 1:
            line[: self.col + 1] = " " * min(self.col + 1, len(line))
        elif mode == 2:
            line.clear()

    def text_lines(self) -> list[str]:
        return ["".join(line).rstrip() for line in self.lines]


def screen_lines(text: str) -> list[str]:
    """The lines a terminal shows after this output, without trailing blanks."""
    screen = Screen()
    screen.feed(text)
    return screen.text_lines()
