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


GENERAL_KEYS: dict[str, type] = {field.name: field.type for field in dataclasses.fields(General)}  # type: ignore[misc]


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
    """The [general] table. A value of the wrong type keeps its default, an
    unknown key gives a warning."""
    general, warnings = General(), []
    table = config.get("general", {})
    for key, value in table.items() if isinstance(table, dict) else ():
        expected = GENERAL_KEYS.get(key)
        if expected is None:
            warnings.append(f"config: unknown key general.{key}. Ignoring it.")
        elif type(value) is not expected:  # type(), not isinstance(): True is also an int
            default = getattr(general, key)
            shown = str(default).lower() if isinstance(default, bool) else repr(default)
            warnings.append(f"config: {key} must be {TYPE_NAMES[expected]}. Using {shown}.")
        else:
            setattr(general, key, value)
    return general, warnings


def load_config(path: Path) -> Config:
    """Read the whole config. Each problem becomes a warning, never an error."""
    raw, message = read_config(path)
    general, warnings = read_general(raw)
    # [general] is the only table. Another one is a typo, or [select] of v0.7.0.
    unknown = [f"config: unknown key {key}. Ignoring it." for key in raw if key != "general"]
    return Config(general, [message] * bool(message) + unknown + warnings)
