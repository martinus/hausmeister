#!/usr/bin/env bash
# All checks that CI runs, in one command, the fast ones first. Stops at the
# first one that fails. Run it before you say that a change is done.
set -euo pipefail
cd "$(dirname "$0")/.."
ruff check .
ruff format --check .
mypy
grep -l '^#!/usr/bin/env bash' steps/*/*/* scripts/* tests/fixtures/*/*/*/* | xargs shellcheck
python3 -m unittest discover -s tests
echo "All checks passed."
