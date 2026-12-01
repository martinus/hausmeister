"""config.toml: the [general] settings. Everything that reads the config
file goes here. hausmeister never writes it.

A new setting is a new field in General.
"""

import dataclasses
import tomllib
from pathlib import Path
from typing import Any

from hausmeister.system import TYPE_NAMES, config_dir


@dataclasses.dataclass
class General:
    """The [general] table and its defaults."""

    tmux: bool = True
    self_update: bool = True


@dataclasses.dataclass
class Config:
    """The whole config file, read by load_config()."""

    general: General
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
    """The [general] table. A value of the wrong type keeps its default. An
    unknown key gives a warning, e.g. a typo, or [select] of v0.7.0."""
    warnings = [f"config: unknown key {key!r}. Ignoring it." for key in config if key != "general"]
    table = config.get("general", {})
    general = General()
    if isinstance(table, dict):
        known = {f.name for f in dataclasses.fields(General)}
        warnings += [f"config: unknown key general.{key}. Ignoring it." for key in table if key not in known]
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


def load_config(path: Path) -> Config:
    """Read the whole config. Each problem becomes a warning, never an error."""
    raw, message = read_config(path)
    general, warnings = read_general(raw)
    return Config(general, [message] * bool(message) + warnings)
