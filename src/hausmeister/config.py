"""config.toml: the [general] settings and the [select] table. Everything
that reads or writes the config file goes here.

A new setting is a new field in General. `hausmeister steps --select` rewrites only the
text of [select], all other bytes of the file stay.
"""

import dataclasses
import re
import tomllib
from pathlib import Path
from typing import Any

from hausmeister.system import TYPE_NAMES, config_dir, write_atomic


@dataclasses.dataclass
class General:
    """The [general] table and its defaults."""

    tmux: bool = True
    self_update: bool = True


@dataclasses.dataclass
class Config:
    """The whole config file, read by load_config()."""

    general: General
    selection: dict[str, bool] | None  # the [select] table, None if there is none
    warnings: list[str]


def config_path() -> Path:
    return config_dir() / "config.toml"


def read_config(path: Path) -> tuple[dict[str, Any], str]:
    """Returns the config and a warning. A missing file is an empty config."""
    try:
        with path.open("rb") as f:
            return tomllib.load(f), ""
    except FileNotFoundError:
        return {}, ""
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        return {}, f"{path}: {e}. Using the defaults."


def read_general(config: dict[str, Any]) -> tuple[General, list[str]]:
    """The [general] table. A value of the wrong type keeps its default."""
    table = config.get("general", {})
    general, warnings = General(), []
    for field in dataclasses.fields(General) if isinstance(table, dict) else ():
        if field.name not in table:
            continue
        value, default = table[field.name], getattr(general, field.name)
        if type(value) is not field.type:  # type(), not isinstance(): True is also an int
            shown = str(default).lower() if isinstance(default, bool) else repr(default)
            warnings.append(f"config: {field.name} must be {TYPE_NAMES[type(default)]}. Using {shown}.")
        else:
            setattr(general, field.name, value)
    return general, warnings


def read_selection(config: dict[str, Any]) -> tuple[dict[str, bool] | None, list[str]]:
    """The [select] table, or None if there is none. Returns warnings too."""
    table = config.get("select")
    if table is None:
        return None, []
    if not isinstance(table, dict):
        return None, ["config: select must be a table. Ignoring it."]
    selection, warnings = {}, []
    for step_id, value in table.items():
        if type(value) is bool:
            selection[step_id] = value
        else:
            warnings.append(f"config: select.{step_id} must be true or false. The step does not run.")
            selection[step_id] = False
    return selection, warnings


def load_config(path: Path) -> Config:
    """Read the whole config. Each problem becomes a warning, never an error."""
    raw, message = read_config(path)
    selection, select_warnings = read_selection(raw)
    general, general_warnings = read_general(raw)
    return Config(general, selection, [message] * bool(message) + select_warnings + general_warnings)


BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
TABLE_HEADER = re.compile(r"^[ \t]*\[")
SELECT_HEADER = re.compile(r"^[ \t]*\[[ \t]*select[ \t]*\][ \t]*(#.*)?$")


def toml_key(key: str) -> str:
    if BARE_KEY.fullmatch(key):
        return key
    escaped = "".join(
        c if c.isprintable() and c not in '"\\' else (f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}")
        for c in key
    )
    return f'"{escaped}"'


def render_select(selection: dict[str, bool]) -> str:
    lines = ["[select]"] + [f"{toml_key(k)} = {str(v).lower()}" for k, v in selection.items()]
    return "\n".join(lines) + "\n"


def rewrite_select(text: str, selection: dict[str, bool]) -> str:
    """Replace the text of the [select] table: from its header to the next
    table header or the end. All other lines stay byte for byte. Without a
    table, add it at the end."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if SELECT_HEADER.match(line.rstrip("\r\n"))), None)
    table = render_select(selection)
    if start is None:
        if text and not text.endswith("\n"):
            text += "\n"
        return text + ("\n" if text else "") + table
    end = next((i for i in range(start + 1, len(lines)) if TABLE_HEADER.match(lines[i])), len(lines))
    # Empty lines and comments at the end belong to what comes next, e.g.
    # "# tmux settings" above [general]. Keep them.
    keep = end
    while keep > start + 1 and (not lines[keep - 1].strip() or lines[keep - 1].lstrip().startswith("#")):
        keep -= 1
    rest = "".join(lines[keep:])
    if end < len(lines) and not lines[keep:end]:
        rest = "\n" + rest  # an empty line before the next table
    return "".join(lines[:start]) + table + rest


class CannotRewrite(ValueError):
    """The selection is in the file in a form that rewrite_select does not
    know, e.g. select = { dnf = true }."""


def save_selection(path: Path, selection: dict[str, bool]) -> None:
    """Rewrite [select] in the config file. Raises CannotRewrite instead of
    writing a file that tomllib cannot read back, and OSError."""
    try:
        text = path.read_text()
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        text, mode = "", 0o644
    except UnicodeDecodeError as e:
        raise CannotRewrite(f"{path} has an error: {e}. Fix it, then run hausmeister steps --select") from None
    new = rewrite_select(text, selection)
    try:
        if tomllib.loads(new).get("select") == selection:
            write_atomic(path, new, mode)
            return
    except tomllib.TOMLDecodeError:
        pass
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise CannotRewrite(f"{path} has an error: {e}. Fix it, then run hausmeister steps --select") from None
    raise CannotRewrite(
        f"{path} has the selection in a form that hausmeister cannot rewrite. "
        "Make it a [select] table, one step per line"
    )
