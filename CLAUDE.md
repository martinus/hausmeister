# hausmeister: guide for agents

`hausmeister update` updates the system packages and your tools with one command, like topgrade. The core is plain
Python 3.12 without dependencies, in `src/hausmeister/`. Each update step is a folder in `steps/` with small scripts.

Read this file first. Then read only what the task needs:

* [PLAN.md](PLAN.md) is the design contract: the step folder contract, the run flow, and the decisions with their
  reasons. Read the section you change.
* [README.md](README.md) is for users. Keep it in sync when behaviour or a table changes.

## Commands

```bash
scripts/check.sh                                                 # everything CI runs, in one go
python3 -m unittest discover -s tests                            # all tests, about 20 s
python3 -m unittest discover -s tests -p test_architecture.py    # the shape rules below, under 1 s
python3 -m unittest test_runner.RunnerTest -v                    # one class (run from tests/)
ruff check . && ruff format --check .                            # lint and format, settings in pyproject.toml
mypy                                                             # strict, on src/hausmeister
shellcheck steps/*/condition steps/*/update
./hausmeister.py --help
```

CI runs all of them: run `scripts/check.sh` before you say that a change is done. At the end of a session, `/wrap-up`
turns what cost time into tests, scripts and lines here, and leaves the repository ready for `/clear`.

## Layout

```text
hausmeister.py          the launcher. Its path is fixed: the symlink in ~/.local/bin, tmux and the
                        self-update of older versions start it. It only calls cli.main.
src/hausmeister/        the core, one module per concern, in layers (table below)
steps/<id>/             the built-in steps: about.toml, update, optional condition. steps/README.md is the
                        contract for step authors
tests/test_*.py         unittest. tests/support.py puts src/ on sys.path
tests/fixtures/         small sample steps for the tests. No test runs a real package manager.
```

## Modules

Lowest layer first. A module imports only modules above it in this table. The order is `LAYERS` in
`src/hausmeister/__init__.py`, and `tests/test_architecture.py` checks that this table matches it.

| Module | What it does | Tests |
| --- | --- | --- |
| `system.py` | Paths of the clone and the XDG folders, `warn`, `write_all`, `write_atomic`, `run_quiet` | all |
| `term.py` | Colours, cbreak mode, reading keys | `test_tmux_menu`, `test_then` |
| `distro.py` | `/etc/os-release`, `VERSION_ID`, Fedora Atomic | `test_distro` |
| `steps.py` | The step contract: `About` (about.toml keys), `Step`, `State`, `Status`, loading, `when_installed`, conditions, the run order (`phase`, `after`), `base_env` | `test_steps`, `test_builtin_steps` |
| `explain.py` | `hausmeister steps`: the run order, and `skip_reason()`, the one place that decides if a step runs | `test_explain` |
| `config.py` | config.toml: `General` (the `[general]` settings), `[select]`, the rewrite of `[select]` | `test_config_select`, `test_tmux_menu` |
| `selfupdate.py` | git fetch and checkout of the newest `v*` tag, restart with `exec` | `test_self_update` |
| `tmux.py` | Start or attach the tmux session, window name, run in progress | `test_tmux_menu`, `test_self_update` |
| `sudo.py` | `sudo -v` once, the question when sudo gets no password (`get_sudo`), keep the cache alive | `test_sudo` |
| `downloads.py` | Count the downloads per step with systemd IP accounting | `test_downloads` |
| `runner.py` | `Runner`: run each update on its own pty, Ctrl-C, reasons, `Result` | `test_runner`, `test_overview_logs` |
| `overview.py` | `RunInfo`, the overview text and the summary line. Pure text. | `test_runner`, `test_overview_logs` |
| `history.py` | The run folders, `RunRecord` (overview.txt, summary.txt), `hausmeister log` | `test_run_history` |
| `power.py` | No sleep during the run, reboot, power off, the end menu, `--then`, `RunEnd` | `test_then`, `test_tmux_menu` |
| `selection.py` | The checkbox UI in curses and the text fallback. Logic in `Selection` | `test_config_select` |
| `update.py` | One update run: discover, choose, root access, run, overview | `test_runner`, `test_sudo`, `test_downloads` |
| `cli.py` | argparse, `main()`, the phases of `hausmeister update` | `test_tmux_menu`, `test_config_select`, `test_then` |

## Where new code goes

| You want to | Change |
| --- | --- |
| Update one more tool | Only a new folder `steps/<id>/`, see [steps/README.md](steps/README.md). Add a row to the steps table in README.md, in run order (a test checks it), and to the table in PLAN.md. The core knows nothing about specific tools. |
| Add a key to about.toml | A field in `About` in `steps.py`. Loading and type checks follow from it. Rows in PLAN.md and steps/README.md (a test checks it). |
| Give the steps a new variable | `base_env()` in `steps.py` for check and update, `Runner.run_step()` for update only. Rows in PLAN.md and steps/README.md (a test checks it). |
| Add a `[general]` setting | A field in `General` in `config.py`, then use `config.general.<name>` in `cli.py`. The config section of README.md. |
| Explain a failure for all steps | `core_reason()` in `runner.py` |
| Add a reason why a step does not run | `skip_reason()` in `explain.py`. `hausmeister steps` and the run both use it. |
| Show something in the overview | `render_overview()` in `overview.py`. The tests compare the whole text. |
| Keep something per run | `RunRecord` in `history.py` |
| Do something at the end of a run | `power.py`, called from `finish()` in `cli.py` |
| Add a command or an option | `build_parser()` and a function in `cli.py`. Its logic goes into a module of its own. |
| Add a module | A docstring that says what goes in it, a place in `LAYERS` (the lowest where all its imports are above it), a row in the table above, tests |

## Rules

Checked by `tests/test_architecture.py`:

1. **Layers.** Imports go down in `LAYERS` only. If two modules need the same code, move it down. If a low module
   needs to call a high one, pass a function in (see `title` in `run_update`, `exec_fn` in `start_tmux`).
2. **Standard library only.** The core runs with the Python of Ubuntu 24.04 (3.12) and Fedora.
3. **No imports inside functions.** The self-update checks out new files under the running process and then
   restarts it. A late import could load a module of the other release.
4. **Never hang.** Each `subprocess.run` has a `timeout=`, or a comment `# no timeout: why` on its line (the sudo
   password prompt, systemctl reboot that polkit may ask for).
5. **Each module has a docstring** that says what it is for and where new code of its kind goes. Public classes have
   one too.
6. **At most 400 lines per module.** Split by concern before that.
7. **`hausmeister.py` stays a launcher** of at most 25 lines, at its path.

Conventions:

* Import names, not modules: `from hausmeister.steps import Step`. Tests patch a name where it is used:
  `mock.patch("hausmeister.cli.run_update")`, not where it is defined.
* `tests/support.py` points `XDG_CONFIG_HOME` and `XDG_STATE_HOME` at a temporary folder. A test that clears the
  environment must keep them, or it writes into your real home folder.
* Side effects come in as parameters, so tests can pass fakes: `exec_fn`, `run`, `wait`, `read`, `power_fn`, and the
  paths `os_release`, `ostree_booted`, `runs_dir`. No test may run the real sudo, systemctl, tmux or a package
  manager.
* Enums for fixed sets of values: `State`, `Status`. They are `StrEnum`, so they print as their text.
* Plain, short sentences in comments, messages and docs, as they are now. Messages are part of the behaviour: tests
  compare them, and README.md shows them.
* `ruff format` decides the format. Line length 120.

## Things that are easy to break

* **sudo is cached per terminal.** A step must keep the controlling terminal of hausmeister, so `spawn_update` puts
  only stdout and stderr on a new pty. Never `pty.spawn`: `sudo -n` in the step would then fail.
* **Ctrl-C.** The step gets SIGINT from the terminal itself. During the run, `CtrlC` only notes the time of each
  press; two within 2 s stop the run. No `KeyboardInterrupt` reaches the code between the steps.
* **The self-update** skips when the clone has any untracked file that `.gitignore` does not cover. The launcher
  sets `sys.dont_write_bytecode`: a `.pyc` is checked by the time and size of its source, so after a checkout in
  the same second the restarted process could run the old code. `RestartEndToEndTest` catches that.
* **One run at a time.** `update_command` takes `run.lock` in the state folder (`try_lock`) before the self-update.
  Without it, it shows the run in progress (`show_run_in_progress`) and stops: no self-update under a running run, no
  second run. exec drops the lock, and the restarted process takes it again.
* **tmux** gives a new session the environment of its server. `start_tmux` passes `PATH`, `HAUSMEISTER_UPDATED` and
  the self-update result (`HAUSMEISTER_SELF`) with `-e`.
* **Step scripts start with `#!/usr/bin/env bash` and `set -uo pipefail`.** No `-e`: steps handle exit codes
  themselves. `test_builtin_steps` checks the header, and that a step folder has only `about.toml`, `condition`, `update`.
* **Never a release upgrade.** No step may call `dnf system-upgrade`, `rpm-ostree rebase`, `do-release-upgrade` or
  set `--releasever`. `test_builtin_steps` looks for these words, and the runner fails a step that changed
  `VERSION_ID`.
