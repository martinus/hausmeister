#!/usr/bin/env python3
"""Report on the agent files of this repository, for the wrap-up skill.

Checks what can be checked by a program, against Anthropic's guidance for
CLAUDE.md and skills: the length, references to files and functions that do
not exist any more, shouting (IMPORTANT, MUST, ...), and that AGENTS.md still
points to CLAUDE.md. Exit code 1 if there is something to fix.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip())
LIMITS = {"CLAUDE.md": 200, "SKILL.md": 500}  # lines: code.claude.com/docs/en/memory.md and /skills.md
SHOUTING = re.compile(r"\b(IMPORTANT|MUST|NEVER|ALWAYS|CRITICAL)\b")
CODE = re.compile(r"`([^`\n]+)`")
PATH = re.compile(r"^[\w.~-]*/?[\w./-]*\.(py|md|toml|sh|yml|json)$|^[\w-]+/[\w./<>-]*$")
FUNCTION = re.compile(r"^([A-Za-z_][\w.]*)\(\)$")


def agent_files() -> list[Path]:
    files = [ROOT / "CLAUDE.md", ROOT / "AGENTS.md", ROOT / "steps" / "README.md"]
    return [f for f in [*files, *sorted(ROOT.glob(".claude/skills/*/SKILL.md"))] if f.exists()]


def defined_names() -> set[str]:
    """Functions and classes of the Python code, as name and module.name."""
    names = set()
    for path in ROOT.glob("**/*.py"):
        if ".git" in path.parts:
            continue
        for match in re.finditer(r"^\s*(?:def|class)\s+(\w+)", path.read_text(errors="replace"), re.M):
            names |= {match[1], f"{path.stem}.{match[1]}"}
    return names


def tracked_files() -> tuple[set[str], set[str]]:
    """The paths in git, and their file names."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True).stdout.split()
    return set(out), {Path(p).name for p in out}


def stale(file: Path, names: set[str]) -> list[str]:
    """Backticked paths and name() that point to nothing. A name without a
    folder may be anywhere in the repository. Lines about old versions
    ("up to v0.3.0") name old files on purpose and are skipped."""
    paths, basenames = tracked_files()
    found = []
    for line_number, line in enumerate(file.read_text().splitlines(), 1):
        if re.search(r"\bv\d+\.\d+", line):
            continue
        for code in CODE.findall(line):
            code = code.strip()
            if (match := FUNCTION.match(code)) and match[1].split(".")[-1] not in names and match[1] not in names:
                found.append(f"{line_number}: `{code}` is not defined")
            elif PATH.match(code) and not any(c in code for c in "<>*~$") and not code.startswith(("http", "-")):
                if "/" not in code:
                    exists = code in basenames
                else:
                    exists = (ROOT / code).exists() or (file.parent / code).exists()
                if not exists and code.rstrip("/") not in {Path(p).parent.as_posix() for p in paths}:
                    found.append(f"{line_number}: `{code}` does not exist")
    return found


def main() -> int:
    names = defined_names()
    problems = 0
    for file in agent_files():
        rel = file.relative_to(ROOT)
        lines = file.read_text().splitlines()
        limit = LIMITS.get(file.name)
        size = f"{len(lines)} lines" + (f" of at most {limit}" if limit else "")
        notes = []
        if limit and len(lines) > limit:
            notes.append(f"too long: trim it to {limit} lines or less")
        points_to_claude = file.is_symlink() and file.resolve().name == "CLAUDE.md"
        if file.name == "AGENTS.md" and not points_to_claude and "@CLAUDE.md" not in file.read_text():
            notes.append("AGENTS.md should be a symlink to CLAUDE.md, or import it with @CLAUDE.md")
        notes += [f"{n}: shouting: {line.strip()}" for n, line in enumerate(lines, 1) if SHOUTING.search(line)]
        if not file.is_symlink():
            notes += stale(file, names)
        problems += len(notes)
        print(f"{rel}: {size}{' (symlink)' if file.is_symlink() else ''}")
        for note in notes:
            print(f"    {note}")
    print("\nNothing to fix." if not problems else f"\n{problems} things to fix.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
