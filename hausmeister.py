#!/usr/bin/env python3
"""hausmeister updates the system and your tools with one command.

This file only starts the core in src/hausmeister/. Keep it this small and
keep its path: the symlink in ~/.local/bin, tmux and the self-update of older
versions start this file. CLAUDE.md has the map of the code.
"""

import sys
from pathlib import Path

# No .pyc files: Python checks them by the time and size of the source. After
# the self-update checks out a module of the same size in the same second, the
# restarted process would run the old code. Compiling the core takes a few ms.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from hausmeister.cli import main  # noqa: E402 - after sys.path

if __name__ == "__main__":
    sys.exit(main())
