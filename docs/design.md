# hausmeister design

How hausmeister works, and why. The other documents say what it does:

- [README.md](../README.md) for users: install, commands, the steps, the config.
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

**No dependencies.** The core uses only the standard library of Python 3.12, the Python of Ubuntu 24.04, the oldest
supported system. Steps use only the tool they update, bash and coreutils. git is needed for the install and the
self-update. tmux is optional.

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
development checkout), without network (after 30 s), and with `self_update = false`. `HAUSMEISTER_UPDATED=1` in the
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
Inside tmux already, the run stays in the current pane. Without tmux, without a terminal, or with `tmux = false`, it
runs in the current terminal.

The new session gets `-e PATH=$PATH -e HAUSMEISTER_UPDATED=1` and the result of the self-update. A running tmux
server gives a new session its own environment, not the one of your shell: tools in `~/.cargo/bin` would be missing,
and the self-update would run twice. The re-exec needs no hidden option, because it checks `$TMUX`.

The window name shows the progress: `2/7 dnf`, then `done`, `1 failed` or `stopped`.

### Which steps run

1. Load the step folders, in `steps/<NN_phase>/<id>/`.
2. Keep the steps selected in `[select]`. A step that is not there is new and does not run. The overview names it.
3. Check `when_installed`, then run the `condition` files, in parallel threads.
4. Sort by phase, in the order of the phase folders, and by `after` within a phase, else by id.

This comes before the sudo prompt, so hausmeister asks for the password only when a step that runs needs it.
`hausmeister steps` shows the same decisions, from the same `skip_reason()`.

### sudo

`sudo -v` once, then a thread runs `sudo -n -v` every 60 s to keep the cache. When sudo gets no password, hausmeister
asks: try again, continue without the sudo steps (they fail with "No sudo password"), or quit.

On Fedora and Ubuntu, sudo keeps the cache per terminal (`timestamp_type=tty`). That is why the prompt comes inside
tmux, and why a step must keep the controlling terminal of hausmeister: in a terminal of its own, `sudo -n` in the
step fails with "a password is required".

### Running a step

- stdout and stderr go to a new pseudo-terminal (`pty.openpty`), so progress bars work. stdin and the controlling
  terminal stay those of hausmeister, so prompts, sudo and `Ctrl-C` work. Never `pty.spawn`: it gives the step a new
  controlling terminal, and breaks sudo.
- The output goes to the screen and to `<step>.log`. The last 40 lines stay in memory for the overview.
- A header line shows the time, the position and the id: `── 04:19:26 · 5/7 · rustup ──`. When you attach later, you
  see what runs and since when.
- `Ctrl-C` reaches the step from the terminal, and the step is "cancelled". hausmeister only notes the time of each
  press: two within 2 s stop the run, also between two steps. No `KeyboardInterrupt` reaches the code between steps.
- The step tells the core more through three files: a reason, a note, and a reboot flag.

### The overview

```text
 hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23

                                                                                time    download
 ok        self            v0.3.0 → v0.4.0                                        1s
 ok        dnf                                                                3m 05s    412.3 MB
 ok        flatpak-user                                                           9s   1187.0 MB
 ok        fwupd           Firmware updates available. Run: fwupdmgr update       4s      0.1 MB
 FAILED    rustup                                                                 6s      0.0 MB
 ok        pipx                                                                  12s     23.4 MB
 ───────────────────────────────────────────────────────────────────────────────────────────────
 total                                                                        3m 37s   1622.8 MB

 Not in use: flatpak-system. Not installed: apt, snap, npm.

 Reboot needed (dnf).

 ✘ rustup · exit code 1
   Reason: A download failed. Check the network and run again.
   > error: could not download file from 'https://static.rust-lang.org/...'
   Full log: ~/.local/state/hausmeister/runs/2026-11-06T04-19-26/rustup.log

 [r] reboot · [p] power off · [q] quit
```

Time and download are right aligned, so the long and the big steps stand out. MB is 1 000 000 bytes, with one
decimal, so the points line up. The time in the header includes the checks and the sudo prompt.

The reason of a failure comes from the reason file of the step, else from `core_reason()`, rules for all steps:
"sudo: a password is required" in the output, exit code 127 and 126, a signal, `Ctrl-C`. Without one, there is no
"Reason" line. Below it come up to 5 lines of output: lines with `error`, `failed` or `E:`, else the last ones.

### Downloads

Only the traffic of the steps counts, not a video stream or a Steam download at the same time. That needs the IP
accounting of systemd, which counts per cgroup:

1. After `sudo -v`, hausmeister makes a slice `hausmeister_<pid>.slice` with `IPAccounting=yes`, through
   `StartTransientUnit` with `sudo -n busctl`. A `cat` that only waits keeps it alive between the steps, and when
   hausmeister ends, also after a crash, `cat` ends and the slice goes away. No `-` in the name: it would make a parent
   slice.
2. Each step starts as a small `sh` that waits for a line on a pipe. hausmeister moves it into a new scope of the
   slice, waits until `/proc/<pid>/cgroup` shows it, writes the line, and `exec` runs `update` with the same PID and
   terminal. hausmeister itself stays where it is: in a system scope it would lose its session, and polkit would ask
   for a password for the reboot.
3. `pam_systemd` moves a sudo command into a session of root, out of the slice. So `$SUDO` becomes
   `sudo -n systemd-run --scope --quiet --collect --slice=... --`, which runs the command in a scope of the slice, with
   the same terminal, exit code and `Ctrl-C`.
4. `systemctl show` reads the counter before and after each step, without root.
5. A step that downloads in a daemon names it in `services`, e.g. `rpm-ostreed.service`. Its accounting is turned on
   until the next reboot, and its counter adds to the step.

Why not something simpler: the counters in `/sys/class/net` count all traffic of the machine, and the user manager
can't attach BPF to a cgroup. So the column needs root and cgroup v2, and comes only when a step uses sudo. The
traffic inside distrobox containers does not count.

### The end of a run

A menu: `r` reboot, `p` power off, `q` quit. Without a terminal, hausmeister ends with exit code 1 if a step failed.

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

## Choosing the steps

`hausmeister steps --select` shows all steps by phase, with checkboxes, and saves the choice in `config.toml`. It does
not start an update.

```text
 hausmeister · select steps · Fedora Linux 44 · saves to ~/.config/hausmeister/config.toml

 prepare
   [x] btrfs-snapshot  A read-only btrfs snapshot of / before the updates. Keeps the last 7 days.  sudo

 system
   [ ] apt             not installed, missing apt-get                sudo
 > [x] dnf             System packages, with dnf upgrade. Stays in the current release.  sudo
   [x] fwupd           Checks for firmware updates, installs nothing  sudo

 tools
   [x] flatpak-system  Flatpak apps installed for all users          sudo
   [ ] flatpak-user    not in use here, its condition says no
   [x] rustup          Rust toolchains
   [x] cargo           Programs installed with cargo install, with cargo-update  after rustup

   System packages, with dnf upgrade. Stays in the current release.
 ↑↓/jk move · space toggle · a all · n none · enter save · q cancel
```

- A step is "installed", "not installed" (`when_installed`), "not in use" (`condition`) or "broken". You can select a
  step that does not apply, so it runs when it applies later.
- The first run opens the list before the first update, with the steps selected that apply and have
  `preselect = true`. Without a terminal, those run, and nothing is saved.
- A step that is not in `[select]` is new, from a new release. It does not run until you
  select it: an update never starts something you did not choose.
- Without a terminal, or when curses cannot start, it says so: then you edit `[select]` by hand. Up to v0.6.0 a
  numbered text list took its place.

The config is yours, with your comments. `--select` rewrites only the text of the `[select]` table, from its header
to the next table, and only if the new file reads back with the same selection. All other lines stay byte for byte.
It writes a temporary file and renames it, so a crash cannot leave half a config, and a symlink into your dotfiles
stays a symlink.

## Decisions

| Question | Decision | Reason |
| --- | --- | --- |
| Format of a step? | A folder per step: optional `about.toml` and `condition`, required `update`. Any language. | You can test a step by hand. Contributors need no Python. |
| Names of steps? | After the tool (`dnf`, `apt`), not after the distribution | A new distribution needs only new folders. No distribution variants in the files. |
| Format of `about.toml` and the config? | TOML | In the standard library, has comments, one format for both. YAML is not in the standard library. |
| Install and self-update? | git clone. Self-update to the newest `v*` tag. | Simpler than a download with a hash check. A rollback is a checkout of the old tag. |
| What does the self-update change? | The whole clone: the core and the steps | The core and the steps always come from the same release. |
| Self-update from tags or from `main`? | Tags | A broken commit on `main` cannot break all your machines. |
| Own steps? | No. Up to v0.5.1 a folder in `~/.config/hausmeister/steps/<id>/` added a step or replaced a built-in one. Now all steps are in the clone. A new step is a pull request. | Not needed, and it cost code: a second place to load from, the rule for replacing, and the keys of old steps kept alive with warnings. The steps in the clone always match the core of the same release. |
| Checks for bad step folders? | Only what keeps a run going: a broken step shows red and does not run. No `contract` version, a cycle in `after` breaks the rest of its phase. `test_builtin_steps` finds the rest before a release. | All steps are in the clone, so a mistake in a step folder comes from a commit here, and the tests are the place to find it. |
| A text list when curses cannot start? | No. Up to v0.6.0 a numbered list took its place. Now hausmeister says to edit `[select]` by hand. | curses comes with Python on Fedora and Ubuntu, so the list only failed with an unknown `TERM` or without a terminal. `[select]` is a short TOML table you can edit. |
| After `hausmeister steps --select`, start the update? | No. Save and stop. | You run `hausmeister update` when you want it. |
| How to choose the steps? | `hausmeister steps --select`. Up to v0.3.0 it was `update --config`. | It does not update anything. `hausmeister steps` shows the same list, by phase and in run order, to read; `--select` adds the checkboxes. Both name the file of the selection. |
| Options? | Only `--then` and `--select`. Everything else is in the config. No dry run. | `hausmeister steps` shows what would run. The tests cover the core, and you can run each step by hand. |
| `apt-get full-upgrade` or `upgrade`? | `full-upgrade` | Both stay in the current release. You watch the run in tmux and can stop it. |
| Install firmware updates? | No. `fwupd` only reports them, and is selected by default. | Firmware updates can need a reboot, so you install them yourself. |
| A `pip` step? | No | `pip install --user` fails on Ubuntu 24.04 (PEP 668). pipx and uv cover your own Python tools. |
| End of a run? | A menu: reboot, power off, quit | Useful after a kernel update, like in topgrade. Up to v0.2.0 it also had `s` for a shell in the pane. Nobody used it. |
| Reboot when nobody is there? | `--then`, an option per run, not a config setting. Not after a failure. A countdown of 30 s. | You decide each time when you can leave the machine. A failure stays on the screen. The countdown is the last chance to stop it. |
| Keep the logs of more than one run? | The last 10, each in its own folder with the overview | After a reboot from the end menu, the overview on the screen is gone. `hausmeister log` shows it again. |
| Config file? | One file. `hausmeister steps --select` rewrites only `[select]`. | Your comments and settings stay untouched. |
| Name of the step's metadata file? | `about.toml`. Up to v0.3.0 it was `info.toml`. | Sorted by name, it comes first, before `condition` and `update`, in every locale. |
| A `name` for each step? | No, up to v0.3.0 there was one. The folder name is the only name, and `about.toml` is optional. | The names mostly said the id again, e.g. `dnf` and "System packages (dnf)". The `description` says what a step updates, in the selection UI where you choose. A step can be just an `update` script. |
| Same header in each step script? | Yes: `#!/usr/bin/env bash` and `set -uo pipefail`, checked by a test. No `-e`. The core does not add it. | `-u` finds typos, `pipefail` failed pipes. Steps check exit codes themselves, e.g. `fwupdmgr` returns 2 for nothing to do. A step must also run by hand and in any language, so the core cannot wrap it. |
| Run order? | Phases, and `after` within a phase. Up to v0.3.0 it was a number per step, `order`. | The numbers were magic, and a rule like "cargo after rustup" only lived in a test. Phases say why a step runs early or late, e.g. a snapshot before any update. `after` says what a step uses. Most steps need neither. |
| Where is the phase of a step? | In the folder: `steps/02_system/dnf/`. The phases run in the order of the folder names. Up to v0.5.1 it was the key `phase` in `about.toml`, with a fixed list of phases in the code. | `ls steps/*` shows the run order. A new phase is a new folder, not a change of the code. The numbers are back, but only four, on folders you see, and they order phases, not steps. A test checks the names, so a typo can't hide a step. |
| Names of the keys? | `when_installed`, `preselect` and the file `condition`, up to v0.3.0 `needs`, `default` and `check`. `after` like `After=` in systemd. | `needs` sounded like an order between steps. `when_installed` says it is about programs, and matches the state "not installed". `check` could mean "check for updates". |
| Where do the snapshots go? | On the top level of the btrfs, next to the root subvolume, in `hausmeister-snapshots/`. `btrfs-snapshot` mounts the top level for the time of the step. | Not under `/`: `du`, backups and `locate` would walk 7 copies of the system, and after a rollback the snapshots would stay inside the old root. Next to `root`, a rollback is a rename. |
| Does a failed snapshot stop the run? | No. Like any failed step, it shows in the overview, and the updates run. | No special rule for one phase. A broken snapshot step would otherwise block every update. |
| License? | MIT | Short and permissive, the same as the other projects. |
| One file for the core? | No. Up to v0.3.0 it was one file. Since then it is a package in `src/hausmeister/`, and `hausmeister.py` only starts it. | At 1900 lines, nobody could read the one file at once, and nothing kept its sections apart. Now each module has one concern, and a test checks the layers. The install and the symlink stay the same. |
| A plan and a design document? | Up to v0.4.0 there was PLAN.md, the plan for version 1, with the step contract, the steps table, milestones and the test list. Now there is this document. | The plan repeated README.md, steps/README.md and CLAUDE.md, and its milestones and file lists went stale. This document keeps only what is nowhere else: how a run works, and why. |
