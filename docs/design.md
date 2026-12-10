# hausmeister design

How hausmeister works, and why. The other documents say what it does:

- [README.md](../README.md) for users: install, commands, the steps.
- [steps/README.md](../steps/README.md) for step authors: the folder, `about.toml`, the variables.
- [CLAUDE.md](../CLAUDE.md) for the code: the modules, their layers, where new code goes.

This document has the parts that the code does not show: the mechanisms that are easy to break, and the reasons for
each decision. When you decide something new, add a row to [Decisions](#decisions).

## Scope

`hausmeister update` updates the system packages and the tools of one machine with one command, like topgrade. It
updates itself first, runs in tmux, asks for the sudo password once, runs each step in turn, and ends with an
overview of what failed and why.

It does not do these things yet. Each one is a step folder or a small part of the core when it comes:

- More cleanup: caches, old kernels. Now only unused Flatpak runtimes.
- Health checks: disk space, failed units. Now only "Reboot needed".
- Snapshots of `/home`, or with snapper. Now only `/` on btrfs.
- Desktop notifications, parallel steps, more than one machine over SSH.
- More steps: Helix grammars, tmux plugins, toolbox containers, `git pull` in a list of repositories.

## Principles

**The core knows no tool.** Each step is a folder with an `update` script, in any language. The core finds the
folders, decides which ones apply, runs them and reports. A new tool or a new distribution is a new folder, with no
change to the core. Steps have the names of tools (`dnf`, `flatpak-user`), never of distributions.

**No dependencies.** The core uses only the standard library of Python 3.11, the Python of Debian 12 and Raspberry
Pi OS, the oldest supported system. Steps use only the tool they update, bash and coreutils. git is needed for the
install and the self-update. tmux is optional.

**Never a release upgrade.** No Fedora 44 to 45, no Ubuntu 24.04 to 26.04: that can break things, so you do it
yourself. No step calls `system-upgrade`, `offline-upgrade`, `rpm-ostree rebase` or `do-release-upgrade`, or sets
`--releasever`, and a test checks the built-in steps for these words. After each step, the core reads `VERSION_ID`
again. If it changed, the step failed: "The distribution release changed."

**Run as yourself.** Never as root. A step that needs root uses `$SUDO`. User tools like rustup and pipx must run as
you, or they end up in root's home.

**Never hang.** You may not be there. `$SUDO` is `sudo -n`, so it fails at once when the cache is gone. A `condition`
is stopped after 5 seconds. Each `subprocess.run` in the core has a timeout, or a comment why not, and a test checks
it.

**A failure does not stop the run.** The next step runs, and the overview says what failed and why. Only you stop a
run: `Ctrl-C` twice, or `q` at the sudo prompt.

## A run

```mermaid
flowchart LR
    A[self-update] --> B[tmux] --> C[find the steps] --> D[sudo, once] --> E[steps, one by one] --> F[overview] --> G{menu or --then}
```

### Self-update

hausmeister is a git clone at a `v*` tag. Before each run it fetches, checks out the newest tag, and restarts itself
with `os.execv`, with the same PID and arguments. One checkout changes the core and the built-in steps together, so
they always come from the same release.

It skips the self-update when the clone has local changes, when HEAD is on a branch or not exactly at a tag (a
development checkout), and without network (after 30 s). `HAUSMEISTER_UPDATED=1` in the
environment stops a loop. A failed self-update does not stop the run: it goes on with the current version, and the
overview says so.

What makes the restart safe:

- Python has read all modules of the core before the checkout. So no module may import another inside a function:
  it would load the module of the other release. A test checks it.
- The launcher sets `sys.dont_write_bytecode`. Python checks a `.pyc` by the time and size of its source, so a
  module of the same size, checked out in the same second, would run the old code.
- The step files are read only when they run, so the self-update comes before the first step.
- The run lock (see [History](#history-and-the-run-lock)) is taken before it, so it never changes files under a
  running run.

### tmux

The run goes into a tmux session `hausmeister`, so you can detach with `Ctrl-b d` and come back with
`hausmeister update`. When the session exists, `hausmeister update` attaches to it instead of starting a second run.
Inside tmux already, the run stays in the current pane. Without tmux or without a terminal, it runs in the current
terminal.

The new session gets `-e PATH=$PATH -e HAUSMEISTER_UPDATED=1` and the result of the self-update. A running tmux
server gives a new session its own environment, not the one of your shell: tools in `~/.cargo/bin` would be missing,
and the self-update would run twice. The re-exec needs no hidden option, because it checks `$TMUX`.

The window name shows the progress: `2/7 dnf`, then `done`, `1 failed` or `stopped`.

### Which steps run

1. Load the step folders, in `steps/<NN_phase>/<id>/`.
2. Check `when_installed`, then run the `condition` files, in parallel threads. Each step that applies runs.
3. Sort by phase, in the order of the phase folders, then by id.

This comes before the sudo prompt, so hausmeister asks for the password only when a step that runs needs it.
`hausmeister steps` shows the same decisions, from the same `skip_reason()`.

### sudo

First `sudo -n -k true`: when it works, sudo needs no password (`NOPASSWD` in sudoers), and there is no prompt and no
keep-alive. Else `sudo -v` once, then a thread runs `sudo -n -v` every 60 s to keep the cache. When sudo gets no
password, hausmeister asks: `a` try again, `c` continue without the sudo steps (they fail with "No sudo password"), or
`q` quit. Up to v0.9.0 try again was `r`, but in the end menu `r` reboots: the same habit must never reboot.

On Fedora and Ubuntu, sudo keeps the cache per terminal (`timestamp_type=tty`). That is why the prompt comes inside
tmux, and why a step must keep the controlling terminal of hausmeister: in a terminal of its own, `sudo -n` in the
step fails with "a password is required".

### Running a step

- stdout and stderr go to a new pseudo-terminal (`pty.openpty`), so progress bars work. stdin and the controlling
  terminal stay those of hausmeister, so prompts, sudo and `Ctrl-C` work. Never `pty.spawn`: it gives the step a new
  controlling terminal, and breaks sudo.
- The output goes to the screen and to `<step>.log`. The last 40 lines stay in memory for the overview, as the
  terminal shows them: `screen.py` follows the cursor moves, so a program that redraws its lines (claude) reads right.
- A header line shows the time, the position and the id: `── 04:19:26 · 5/7 · rustup ──`. When you attach later, you
  see what runs and since when.
- `Ctrl-C` reaches the step from the terminal, and the step is "cancelled". hausmeister only notes the time of each
  press: two within 2 s stop the run, also between two steps. No `KeyboardInterrupt` reaches the code between steps.
- The step tells the core more through three files: a reason, a note, and a reboot flag.

### The overview

```text
 hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23

                                                                                time
 ok        self            v0.3.0 → v0.4.0                                        1s
 ok        dnf                                                                3m 05s
 ok        flatpak-user                                                           9s
 ok        fwupd           Firmware updates available. Run: fwupdmgr update       4s
 FAILED    rustup                                                                 6s
 ok        pipx                                                                  12s
 ───────────────────────────────────────────────────────────────────────────────────
 total                                                                        3m 37s

 Not in use: flatpak-system. Not installed: apt, snap, npm.

 Reboot needed (dnf).

 ✘ rustup · exit code 1
   Reason: A download failed. Check the network and run again.
   > error: could not download file from 'https://static.rust-lang.org/...'
   Full log: ~/.local/state/hausmeister/runs/2026-11-06T04-19-26/rustup.log

 [a] again · [r] reboot · [p] power off · [q] quit
```

The time is right aligned, so the long steps stand out. The time in the header includes the checks and the sudo
prompt.

The reason of a failure comes from the reason file of the step, else from `core_reason()`, rules for all steps:
"sudo: a password is required" in the output, exit code 127 and 126, a signal, `Ctrl-C`. Without one, there is no
"Reason" line. Below it come up to 5 lines of output: lines with `error`, `failed` or `E:`, else the last ones.

### The end of a run

A menu: `a` again, `r` reboot, `p` power off, `q` quit. Without a terminal, hausmeister ends with exit code 1 if a
step failed. `a` is there only when a step failed. It runs the failed steps once more, without the self-update, as a
run of its own with its own folder and overview, and then shows the menu again. It takes the run lock first. The
exit code is the one of the last run. Each key is read in cbreak mode, and `setcbreak` flushes: a key typed into a
step that hung is dropped, and cannot reboot.

`--then reboot`, `poweroff` or `reboot-if-needed` acts without the menu, for a run that nobody watches. Never after a
failure or a stop: that stays on the screen. A countdown of 30 s, which any key cancels, is the last chance to stop
it. The reboot is noted in the overview of the run before it starts, since nothing can be written after. It runs
`sudo -n systemctl reboot`, which works over ssh while the cache lives, then `systemctl --no-ask-password reboot`,
which polkit allows in a local session. Nothing may ask for a password: nobody may be there.

While the steps run, `systemd-inhibit --what=sleep:idle` keeps a laptop from suspending in the middle of
`dnf upgrade`.

### History and the run lock

Each run has a folder `~/.local/state/hausmeister/runs/<date>T<time>/` with `<step>.log`, `overview.txt` and
`summary.txt`, and `runs/last` points to the newest. The last 10 stay. `overview.txt` is written at the start and
before each step too, with "Not finished: dnf started at 04:19:31". After a crash or a hang, `hausmeister log` shows
how far the run came.

Only one run at a time: `hausmeister update` takes a lock on `run.lock` in the state folder before the self-update.
If another process has it, it attaches to that run or says that one is in progress. The kernel drops the lock when
the process ends, also after a crash.

## Decisions

| Question | Decision | Reason |
| --- | --- | --- |
| Format of a step? | A folder per step: optional `about.toml` and `condition`, required `update`. Any language. | You can test a step by hand. Contributors need no Python. |
| Names of steps? | After the tool (`dnf`, `apt`), not after the distribution | A new distribution needs only new folders. No distribution variants in the files. |
| A new release out? | `new-release` reports it in a note with a link to the guide of the distribution. Fails when it cannot download the list. | You decide when to upgrade. The one step with distribution variants: each distribution has its own list of releases. |
| Format of `about.toml`? | TOML | In the standard library, has comments. YAML is not in the standard library. |
| Install and self-update? | git clone. Self-update to the newest `v*` tag. | Simpler than a download with a hash check. A rollback is the old tag on a branch of its own, which the self-update leaves alone. |
| Install with one line? | `curl ... scripts/install.sh \| bash`. A shell script, not a command of the core. It never touches a clone that is already there. | Four commands with a tag to pick were too much for a new machine. A `hausmeister install` would be a command you use once, and needs the clone first. The self-update keeps the clone new, so the script only has to do the first clone and the link. |
| What does the self-update change? | The whole clone: the core and the steps | The core and the steps always come from the same release. |
| Self-update from tags or from `main`? | Tags | A broken commit on `main` cannot break all your machines. |
| Own steps? | No. Up to v0.5.1 a folder in `~/.config/hausmeister/steps/<id>/` added a step or replaced a built-in one. Now all steps are in the clone. A new step is a pull request. | Not needed, and it cost code: a second place to load from, the rule for replacing, and the keys of old steps kept alive with warnings. The steps in the clone always match the core of the same release. |
| Checks for bad step folders? | Only what keeps a run going: a broken step shows red and does not run. No `contract` version. `test_builtin_steps` finds the rest before a release. | All steps are in the clone, so a mistake in a step folder comes from a commit here, and the tests are the place to find it. |
| Choose the steps? | No. Each step that applies runs. Up to v0.7.0 `hausmeister steps --select` showed a checkbox list in curses and saved the choice in `[select]` of the config, and the key `preselect` said what the first run selected. | A step applies only when its tool is installed, so the list was a second answer to the same question. It cost a curses UI, a byte-preserving rewrite of the config, the first-run flow and a rule for new steps. To turn a step off, remove its tool. |
| Count the downloads of each step? | No. From v0.3.0 to v0.7.0 each step ran in a systemd scope with `IPAccounting=yes`, and the overview had a column in MB. | It was the most fragile part of the core: a transient slice through `sudo busctl`, a process to keep it alive, each step held on a pipe until it was moved into its scope, `systemd-run` behind `$SUDO`, and the key `services` for steps that download in a daemon. It needed root and cgroup v2, and missed distrobox. The time of a step says enough. |
| Options? | Only `--then`. No dry run. | `hausmeister steps` shows what would run. The tests cover the core, and you can run each step by hand. |
| `apt-get full-upgrade` or `upgrade`? | `full-upgrade` | Both stay in the current release. You watch the run in tmux and can stop it. |
| Install firmware updates? | No. `fwupd` only reports them. | Firmware updates can need a reboot, so you install them yourself. |
| A `pip` step? | No | `pip install --user` fails on Ubuntu 24.04 (PEP 668). pipx and uv cover your own Python tools. |
| Oldest Python? | 3.11 | Debian 12 and Raspberry Pi OS ship it. CI tests 3.11, and ruff and mypy check for 3.11. |
| End of a run? | A menu: again, reboot, power off, quit | Useful after a kernel update, like in topgrade. Up to v0.2.0 it also had `s` for a shell in the pane. Nobody used it. |
| Retry a failed step? | `a` again in the end menu: only the failed steps, no self-update | A download that timed out often works the second time. `a` is far from `r` and `p` on the keyboard, so a slip cannot reboot instead. The steps that worked are done. |
| Reboot when nobody is there? | `--then`, an option per run. Not after a failure. A countdown of 30 s. | You decide each time when you can leave the machine. A failure stays on the screen. The countdown is the last chance to stop it. |
| Keep the logs of more than one run? | The last 10, each in its own folder with the overview | After a reboot from the end menu, the overview on the screen is gone. `hausmeister log` shows it again. |
| Config file? | No. Up to v0.8.0 `~/.config/hausmeister/config.toml` had `[general]` with `tmux` and `self_update`, and up to v0.7.0 `[select]`. An old file is ignored. | Both settings said again what hausmeister finds out itself. The self-update already skips a clone on a branch, so a branch keeps an old release. The run stays out of tmux inside tmux, without tmux and without a terminal. The file cost a module, warnings for wrong types and unknown keys, and a place to look when a run behaves differently. |
| Name of the step's metadata file? | `about.toml`. Up to v0.3.0 it was `info.toml`. | Sorted by name, it comes first, before `condition` and `update`, in every locale. |
| A `name` for each step? | No, up to v0.3.0 there was one. The folder name is the only name, and `about.toml` is optional. | The names mostly said the id again, e.g. `dnf` and "System packages (dnf)". The `description` says what a step updates. A step can be just an `update` script. |
| Same header in each step script? | Yes: `#!/usr/bin/env bash` and `set -uo pipefail`, checked by a test. No `-e`. The core does not add it. | `-u` finds typos, `pipefail` failed pipes. Steps check exit codes themselves, e.g. `fwupdmgr` returns 2 for nothing to do. A step must also run by hand and in any language, so the core cannot wrap it. |
| Run order? | Phases, and the id within a phase. Up to v0.3.0 it was a number per step, `order`. Up to v0.7.0 the key `after` ordered steps within a phase. | The numbers were magic, and a rule like "cargo after rustup" only lived in a test. Phases say why a step runs early or late, e.g. a snapshot before any update. Only `cargo` needed `after`, so `rustup` got a phase, `toolchains`, and the code for the order (a topological sort, cycles, warnings for a later phase) went away. |
| Where is the phase of a step? | In the folder: `steps/02_system/dnf/`. The phases run in the order of the folder names. Up to v0.5.1 it was the key `phase` in `about.toml`, with a fixed list of phases in the code. | `ls steps/*` shows the run order. A new phase is a new folder, not a change of the code. The numbers are back, but only on a few folders you see, and they order phases, not steps. A test checks the names, so a typo can't hide a step. |
| Names of the keys? | `when_installed` and the file `condition`, up to v0.3.0 `needs` and `check`. | `needs` sounded like an order between steps. `when_installed` says it is about programs, and matches the state "not installed". `check` could mean "check for updates". |
| Where do the snapshots go? | On the top level of the btrfs, next to the root subvolume, in `hausmeister-snapshots/`. `btrfs-snapshot` mounts the top level for the time of the step. | Not under `/`: `du`, backups and `locate` would walk 7 copies of the system, and after a rollback the snapshots would stay inside the old root. Next to `root`, a rollback is a rename. |
| Does a failed snapshot stop the run? | No. Like any failed step, it shows in the overview, and the updates run. | No special rule for one phase. A broken snapshot step would otherwise block every update. |
| License? | MIT | Short and permissive, the same as the other projects. |
| One file for the core? | No. Up to v0.3.0 it was one file. Since then it is a package in `src/hausmeister/`, and `hausmeister.py` only starts it. | At 1900 lines, nobody could read the one file at once, and nothing kept its sections apart. Now each module has one concern, and a test checks the layers. The install and the symlink stay the same. |
| A plan and a design document? | Up to v0.4.0 there was PLAN.md, the plan for version 1, with the step contract, the steps table, milestones and the test list. Now there is this document. | The plan repeated README.md, steps/README.md and CLAUDE.md, and its milestones and file lists went stale. This document keeps only what is nowhere else: how a run works, and why. |
| Ask for the password when sudo needs none? | No. `sudo -n -k true` comes first, and when it works there is no prompt and no keep-alive. | With `NOPASSWD`, `sudo -v` may still ask for the password, e.g. when another sudoers line for you has no `NOPASSWD`. `-k` ignores a cached password: it would expire during the run, without a keep-alive. |
| The log tail in the overview? | The lines as a terminal shows them: `screen.py` follows cursor moves and erases. Up to v0.13.1 it only dropped escape sequences and kept the text after the last `\r`. | claude redraws its lines: it moves the cursor up, writes only the cells that changed, and jumps over blanks. Without the moves, letters and spaces were missing. |
