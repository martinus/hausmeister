# hausmeister — Plan for Version 1

## Goal and scope

Version 1 of `hausmeister` updates the system and the selected tools with one command: `hausmeister update`. It works like `topgrade`, but the core is plain Python without dependencies, and each update step is a small folder with executable scripts.

Version 1 does these things:

- Update the system packages on Fedora and Ubuntu, but never to a new distribution release.
- Update a set of user tools (for example Flatpak, rustup, pipx).
- Make a btrfs snapshot of `/` before the updates, and remove unused Flatpak runtimes after them.
- Let you add or replace steps with your own scripts, in any language.
- Let you select the steps in a terminal UI (`hausmeister steps --select`), and save the selection in a config file.
- Update itself with git before each run: the core file and the built-in steps together.
- Run inside tmux by default.
- Ask for the sudo password one time only.
- Continue when a step fails. At the end, show an overview of what failed and why.

Version 1 does not do these things. They come later:

- More cleanup (caches, old kernels). Version 1 only removes unused Flatpak runtimes.
- Health checks (disk space, failed units). Version 1 only shows "Reboot needed".
- Snapshots of `/home`, or with snapper. Version 1 only snapshots `/` on btrfs.
- Desktop notifications.
- Parallel steps.
- Runs on more than one machine over SSH.

## Requirements and constraints

The core uses only the Python standard library. The steps use only the tools that they update, plus bash and coreutils.

- **No dependencies.** The core uses only the standard library: `argparse`, `curses`, `tomllib`, `subprocess`, `pty`, `shutil`, `threading`, `concurrent.futures`, `pathlib`.
- **git is required.** You install hausmeister as a git clone, and the self-update uses git.
- **Ubuntu 24.04 is the lowest supported version.** It has Python 3.12, so the core needs Python 3.12 or later. All supported Fedora releases have 3.12 or newer.
- **Never upgrade to a new distribution release.** For example, no Fedora 44 to 45, and no Ubuntu 24.04 to 26.04. A release upgrade can break things, so you do it yourself. No step calls `dnf system-upgrade`, `dnf offline-upgrade`, `rpm-ostree rebase` or `do-release-upgrade`, and no step sets `--releasever`. `dnf upgrade`, `apt-get full-upgrade` and `rpm-ostree upgrade` stay in the current release.
- **Fedora and Ubuntu first.** Another distribution needs only new step folders for its package manager, for example `pacman/`.
- **Run as the normal user.** Do not run hausmeister as root. A step that needs root uses `$SUDO`. User tools such as rustup or pipx must run as you, not as root.
- **Never hang.** `$SUDO` is `sudo -n`: if the sudo cache is gone, the command fails at once. A `condition` script has a timeout of 5 seconds.

## Architecture: Python core plus step folders

The Python core knows nothing about specific tools. Each update step is a folder with one TOML file and one or two executable files. The core finds the folders, decides which steps apply, runs them and reports the result.

### The step folder

```text
steps/flatpak-user/
├── about.toml    # optional: metadata
├── condition     # optional executable: does the step apply here?
└── update        # required executable: do the update
```

[steps/README.md](steps/README.md) is the short version of this contract for step authors. The folder name is the step id, and the only name of the step: the overview and the selection UI show it. Steps have the names of the tools that they update (`dnf`, `apt`, `rpm-ostree`, `flatpak-user`), not of the distribution. `condition` and `update` can be in any language: bash, Python or anything else with a shebang line and the executable bit set.

### about.toml

```toml
description = "Programs installed with cargo install, with cargo-update"
when_installed = "cargo cargo-install-update"
after = "rustup"
```

| Key | Type | Meaning |
| --- | --- | --- |
| `description` | string | One line: what the step updates. The selection UI shows it next to the id. |
| `when_installed` | string | Programs that must be in `PATH`. A space means "all of them": `"cargo cargo-install-update"`. A `\|` means "one of them": `"hx \| helix"`. If one is missing, the step is "not installed". |
| `phase` | string, default `"tools"` | When in the run: `prepare`, `system`, `tools` or `cleanup`, see [Run the steps](#5-run-the-steps). |
| `after` | string | Ids of steps that run before this one in the same phase, if they run at all. Ordering only, like `After=` in systemd. |
| `sudo` | boolean, default `false` | The step uses `$SUDO`. hausmeister asks for the password only if a selected step that applies has `sudo = true`. |
| `services` | string | systemd services that download for the step, separated by spaces: `"rpm-ostreed.service"`. Their traffic counts for the step, see [Show the overview](#6-show-the-overview). |
| `preselect` | boolean, default `true` | If `true`, the first-run selection selects the step when it applies. |
| `contract` | integer, default `1` | Version of this contract. The core skips a step with an unknown version and says so. |

The core shows a warning for an unknown key, so that a typo does not stay hidden. The keys of v0.3.0 still work, with a warning: `needs` and `default` are now called `when_installed` and `preselect`, `name` and `order` are ignored.

### The condition file

Like `ExecCondition=` in systemd. Up to v0.3.0 its name was `check`, which still runs, with a warning.

- Optional. Without it, the step applies when `when_installed` is met.
- Exit code 0: the step applies on this machine. Any other exit code: the step is "not in use" here.
- It must not change anything and must not use sudo.
- It must finish in 5 seconds. Else the core stops it and treats the step as "not in use".
- stdin is `/dev/null`. The core ignores its output.

### The update file

- Required. It must be executable.
- Exit code 0 means success. Any other exit code means failure.
- Its stdout and stderr are a pseudo-terminal, so progress bars work. stdin is the terminal of hausmeister, so prompts work.
- On failure, it can write one line with the reason to the file `$HAUSMEISTER_REASON`. The overview shows it.
- It can write one line to the file `$HAUSMEISTER_NOTE`, also on success. The overview shows it next to the step, for example "Firmware updates available. Run: fwupdmgr update".
- If the update needs a reboot, it creates the file `$HAUSMEISTER_REBOOT`. The overview then shows "Reboot needed". Example: `dnf/update` asks `rpm` at the end if a core package, like the kernel, glibc or systemd, was installed after the boot. That is the list of `dnf needs-restarting -r`, which dnf5 runs only after it loaded the file lists of all repositories, tens of MB. `apt/update` checks for `/var/run/reboot-required`.
- It handles its own special cases. Example: `fwupdmgr` returns 2 when there is nothing to do, so `fwupd/update` turns 2 into 0.

### Environment for check and update

| Variable | Value |
| --- | --- |
| `SUDO` | `sudo -n`. Use it for all root commands, without options of sudo: `$SUDO dnf upgrade -y`. When hausmeister counts the downloads, it is followed by `systemd-run --scope ... --`, so that an option of sudo fails. |
| `HAUSMEISTER_DISTRO` | `fedora`, `fedora-atomic`, `ubuntu`, or the `ID` from `/etc/os-release`. |
| `HAUSMEISTER_VERSION_ID` | `VERSION_ID` from `/etc/os-release`. |
| `HAUSMEISTER_REASON` | Path of the reason file. Only for `update`. |
| `HAUSMEISTER_NOTE` | Path of the note file. Only for `update`. |
| `HAUSMEISTER_REBOOT` | Path of the reboot file. Only for `update`. |
| `HAUSMEISTER_STEP_DIR` | Path of the step folder, for helper files. |

The working directory is `$HOME`.

### Built-in steps and your own steps

- Built-in steps are in `steps/` in the hausmeister repository.
- Your own steps are in `~/.config/hausmeister/steps/`.
- A folder of yours with the same id replaces the built-in folder as a whole, not file by file. Thus your `condition` never runs with a built-in `update` that expects something different.
- A folder with a wrong `about.toml`, or with an `update` that is not executable, is a "broken" step. Without `about.toml`, all keys have their defaults. The UI and the overview show it with the reason.

### What the core does

- Detect the distribution from `/etc/os-release`. If `/run/ostree-booted` exists, the distribution is `fedora-atomic`. The core uses this only for the environment, the overview header and the release check. On an unknown distribution, it shows a warning and still runs the steps that apply.
- Load all step folders, check `when_installed`, run the `condition` files, and sort the steps by `phase` and `after`.
- Run the self-update, tmux, sudo cache, steps and overview (see Run flow).
- Show the selection UI and write the config.

## Built-in steps for version 1

Version 1 ships 22 step folders. The `self` step is not a folder: it is part of the core and always runs first.

In run order. Without a `phase`, a step is in `tools`.

| Step | `when_installed` | Applies when (`condition`) | `update` runs | `sudo` | `phase`, `after` |
| --- | --- | --- | --- | --- | --- |
| `btrfs-snapshot` | `btrfs findmnt` | `/` is a btrfs subvolume below the top level, not on Fedora Atomic | `$SUDO btrfs subvolume snapshot -r /` into `hausmeister-snapshots/` on the top level, then delete its own snapshots older than 7 days, but keep the newest 3 | yes | `prepare` |
| `apt` | `apt-get` | always | `$SUDO apt-get update`, then `$SUDO apt-get full-upgrade -y` | yes | `system` |
| `dnf` | `dnf` | `/run/ostree-booted` does not exist | `$SUDO dnf upgrade --refresh -y` | yes | `system` |
| `fwupd` | `fwupdmgr` | always | `$SUDO fwupdmgr refresh --force`, then `fwupdmgr get-updates`. Only reports, installs nothing. | yes | `system` |
| `rpm-ostree` | `rpm-ostree` | `/run/ostree-booted` exists | `$SUDO rpm-ostree upgrade` | yes | `system` |
| `claude` | `claude` | always | `claude update` | no | |
| `claude-plugins` | `claude` | always | `claude plugin marketplace update` | no | after `claude` |
| `distrobox` | `distrobox` | always | `distrobox upgrade --all` | no | |
| `flatpak-system` | `flatpak` | `flatpak remotes --system` is not empty | `$SUDO flatpak update --system -y --noninteractive` | yes | |
| `flatpak-user` | `flatpak` | `flatpak remotes --user` is not empty | `flatpak update --user -y --noninteractive` | no | |
| `gh-extensions` | `gh` | `gh extension list` is not empty | `gh extension upgrade --all` | no | |
| `gh-skills` | `gh` | `gh skill --help` works (newer gh only) | `gh skill update --all` | no | |
| `micro` | `micro` | always | `micro -plugin update` | no | |
| `npm` | `npm` | the global npm folder is writable | `npm update -g` | no | |
| `pipx` | `pipx` | `pipx list --short` is not empty | `pipx upgrade-all --include-injected` | no | |
| `rustup` | `rustup` | always | `rustup update` | no | |
| `cargo` | `cargo cargo-install-update` | always | `cargo install-update -a --git` | no | after `rustup` |
| `snap` | `snap` | always | `$SUDO snap refresh` | yes | |
| `tldr` | `tldr` | always | `tldr --update` | no | |
| `uv` | `uv` | always | `uv tool upgrade --all` | no | |
| `flatpak-system-unused` | `flatpak` | `flatpak remotes --system` is not empty | `$SUDO flatpak uninstall --unused --system -y --noninteractive` | yes | `cleanup` |
| `flatpak-user-unused` | `flatpak` | `flatpak remotes --user` is not empty | `flatpak uninstall --unused --user -y --noninteractive` | no | `cleanup` |

All steps have `preselect = true`. `fwupd` only reports firmware updates and installs nothing, so it is safe to select by default. Firmware updates can need a reboot, so you install them yourself with `fwupdmgr update` when you have time.

Two examples show how small a step is. `dnf/condition`:

```bash
#!/usr/bin/env bash
set -uo pipefail
# dnf does not work on Fedora Atomic. The rpm-ostree step does the update there.
[ ! -e /run/ostree-booted ]
```

`fwupd/update`, with its special exit code and a note:

```bash
#!/usr/bin/env bash
set -uo pipefail
# Only report firmware updates. You install them yourself, because they can need a reboot.
# fwupdmgr returns 2 when there is nothing to do. That is not a failure.
$SUDO fwupdmgr refresh --force || [ $? -eq 2 ] || exit 1
fwupdmgr get-updates --no-unreported-check
rc=$?
[ $rc -eq 2 ] && exit 0
[ $rc -ne 0 ] && exit $rc
echo "Firmware updates available. Run: fwupdmgr update" > "$HAUSMEISTER_NOTE"
```

More steps can come later as folders, with no change to the core. Examples: Helix grammars, tmux plugins (tpm), toolbox containers, and `git pull` in a list of repositories. There is no `pip` step: on Ubuntu 24.04, `pip install --user` fails because of PEP 668, and pipx and uv cover your own Python tools.

## Run flow: self-update, tmux, steps, sudo, overview

`hausmeister update` first updates hausmeister itself and restarts with the new code. Then it starts tmux, finds the steps that apply, asks for the sudo password one time, runs the steps in sequence and shows an overview.

### 1. Update itself

hausmeister is a git clone. It updates itself to the newest release tag and then restarts with the new code.

One checkout updates everything in the clone: the core in `hausmeister.py` and `src/hausmeister/`, and all built-in step folders in `steps/`. Thus the core and the steps always come from the same release, and a new step contract version never meets old steps. Your own steps in `~/.config/hausmeister/steps/` are not part of the clone, so the self-update never changes them.

The restart is possible because Python reads and compiles all modules of the core at start: the running process does not need the files on disk after that. So no module may import another one inside a function. `hausmeister.py` sets `sys.dont_write_bytecode`: Python checks a `.pyc` file by the time and size of its source, and a module of the same size, checked out in the same second, would run the old code after the restart. The step files are read only when they run, so the self-update must come before the first step. After the restart, the new core runs the new steps.

1. If `self_update = false` is in the config, or `HAUSMEISTER_UPDATED=1` is in the environment, skip this part.
2. Find the repository: the folder of `Path(__file__).resolve()`. `resolve()` follows the symlink in `~/.local/bin`.
3. If `git status --porcelain` shows local changes, skip with a note. The self-update must never remove your changes. Your own steps belong in `~/.config/hausmeister/steps/`.
4. If HEAD is on a branch (`git symbolic-ref -q HEAD`), or not exactly at a `v*` tag (`git describe --tags --exact-match HEAD`), skip with the note "development checkout". Thus you can develop on a branch in the same clone, also when the branch is at a tagged commit.
5. Run `git fetch --tags --quiet origin` with a timeout of 30 seconds. If there is no network, continue with the current version.
6. Find the newest tag: the first line of `git tag --list 'v*' --sort=-v:refname`. If it is the current tag, continue with part 2.
7. Run `git checkout --quiet --detach <tag>`.
8. Set `HAUSMEISTER_UPDATED=1` and run `os.execv(sys.executable, [sys.executable, path, *sys.argv[1:]])`. The process keeps its PID and its arguments, but now runs the new code. The environment variable prevents a loop.

The overview shows the change, for example "self: v0.3.0 → v0.4.0". If the new version is broken, go back with `git -C ~/.local/share/hausmeister checkout v0.3.0`. If the self-update fails, the run continues with the current version, and the overview shows the failure.

### 2. Start tmux

1. If `$TMUX` is set, you are already in tmux. Continue in the current pane. The re-exec in item 3 uses this check too, so it needs no extra option. Only if a run is in progress in the session `hausmeister` and this pane is not in it, switch to that session (`tmux switch-client`) instead: there is never a second run, and the self-update skips too.
2. If a session with the name `hausmeister` exists, attach to it (`tmux attach -t hausmeister`). A run is already in progress, so do not start a second one.
3. Otherwise replace the process with `os.execvp`: `tmux new-session -s hausmeister -e PATH=$PATH -e HAUSMEISTER_UPDATED=1 <python> <hausmeister.py> update [options]`. The second `-e` prevents a second self-update check inside tmux. The options, e.g. `--then reboot`, go along.
4. If tmux is not installed, or `tmux = false` is in the config, or stdin is not a terminal (tmux needs one), run in the current terminal and show a short note.

Why `-e PATH=$PATH`: if a tmux server is already running, the new session gets the environment of the server, not of your shell. Then tools in `~/.cargo/bin` or `~/.local/bin` can be missing, and their steps show as "not installed".

You can detach with `Ctrl-b d`. Type `hausmeister update` again to attach to the running update.

The window name in the status line at the bottom shows the progress: `2/7 dnf` while a step runs, and `done`, `1 failed` or `stopped` at the end. hausmeister sets it with `tmux rename-window -t $TMUX_PANE`. Without it, tmux shows the program, `python3`.

### 3. Find the steps that apply

1. Load the built-in step folders and your own step folders.
2. Keep the steps that are selected in the `[select]` table. If a step is not in the table, it is new: it does not run, and the overview says "2 new steps: cargo, uv. Run `hausmeister steps --select`."
3. Check `when_installed`. If a program is missing, the step is "not installed".
4. Run the `condition` files, in parallel threads, each with a timeout of 5 seconds. If a condition fails, the step is "not in use".

This part comes before the sudo part, so that hausmeister asks for the password only when a step needs it.

### 4. Cache sudo

1. If no step that applies has `sudo = true`, skip this part.
2. Run `sudo -v` one time. This shows the password prompt. If sudo does not get the password, e.g. after `Ctrl-C` at the prompt or a wrong password, ask at once: `[r] try again · [c] continue without them · [q] quit`, and name the steps that need it. With `c`, all steps with `sudo = true` fail with the reason "No sudo password", and the other steps still run. With `q` or `Ctrl-C`, no step runs, and the overview says "Stopped at the sudo password. No step ran." Without a terminal, nobody can answer: the run goes on as with `c`.
3. Start a daemon thread. It runs `sudo -n -v` every 60 seconds to keep the cache alive. A `threading.Event` stops it at the end.
4. The steps run root commands with `$SUDO`, which is `sudo -n`, or `sudo -n systemd-run --scope ...` to count the downloads.

This part runs inside tmux. On Fedora and Ubuntu, sudo stores the cache per terminal (`timestamp_type=tty`), and a tmux pane is a new terminal. A password typed before the tmux start does not apply in the pane. For the same reason, a step must keep the controlling terminal of hausmeister: in its own terminal, `sudo -n` fails with "a password is required".

### 5. Run the steps

1. Read `VERSION_ID` from `/etc/os-release` and remember it.
2. Run the steps that apply in their order: the phases `prepare`, `system`, `tools` and `cleanup`, one after the other. Within a phase, a step comes after the steps in its `after`, else in id order. `after` that points to a later phase gives a warning and is ignored. The steps of a cycle are "broken".
3. Show a header line with the clock time, the position and the step id, for example `── 04:19:26 · 5/7 · rustup ──`. When you attach to tmux later, you see when each step started and which one is still running.
4. Run `update` with stdout and stderr on a new pseudo-terminal (`pty.openpty`), so progress bars work. stdin and the controlling terminal stay the ones of hausmeister, so prompts and `Ctrl-C` reach the step directly. Do not use `pty.spawn`: it makes the new pseudo-terminal the controlling terminal of the step, and then `sudo -n` does not find the cached password (see part 4). The output goes directly to the screen. hausmeister also copies it to `<step>.log` in the folder of the run (see [Run history](#run-history)) and keeps the last 40 lines in memory.
5. Record the exit code (`os.waitstatus_to_exitcode`), the duration, the first line of the reason file, the first line of the note file, and if the reboot file exists.
6. If the step fails, continue with the next step. Do not ask.
7. `Ctrl-C` stops the current step and marks it as "cancelled". A second `Ctrl-C` in 2 seconds stops the full run, also when it comes in the next step or between two steps: most tools end on the first one. The overview comes in both cases. hausmeister only notes the time of each press, the step gets the signal from the terminal itself.
8. After each step, read `VERSION_ID` again. If it changed, mark the step as failed with the reason "The distribution release changed." This must never happen, so this check finds a wrong step at once.

### 6. Show the overview

The overview shows one line per step that ran, then one short line for the steps that did not apply, then a block for each failure with its reason, and at the end a menu.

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

A step line shows the id and the note of the step, if there is one. Then its time in whole seconds and its download, both right aligned, so that the long and the big steps stand out. The last line is the sum of both columns, as they are shown. The time in the header, from 04:19 to 04:23, also has the checks and the sudo prompt.

The download is always in MB (1 000 000 bytes) with one decimal, so that the points line up. It comes from the IP accounting of systemd (`IPAccounting=yes`), which counts per cgroup with BPF. Only the traffic of the steps counts, not a video stream or a Steam download at the same time:

1. After `sudo -v`, hausmeister starts a `cat` that only waits, in its own session so that `Ctrl-C` does not reach it, and calls `StartTransientUnit` with `sudo -n busctl`: a scope `hausmeister_<pid>_0.scope` with the PID of `cat`, in a new slice `hausmeister_<pid>.slice` with `IPAccounting=yes` and `StopWhenUnneeded=yes`. The `cat` keeps the slice and its counter alive between the steps. At the end, hausmeister closes the input of `cat`, also when it crashes: `cat` ends, and the slice stops. The name has no `-`, because a `-` would make a parent slice `hausmeister.slice`.
2. Each step starts as `sh -c 'read -r _ <&"$1"; shift; exec "$@"' sh <fd> update`: it waits for a line on a pipe. In the meantime, hausmeister moves it into a new scope `hausmeister_<pid>_<n>.scope` of the slice, again with `StartTransientUnit`, and waits until `/proc/<pid>/cgroup` shows the scope. Then it writes the line, and `exec` runs `update` with the same PID and terminal. If a move fails, the later steps run without the wait and without a count. hausmeister itself stays where it is: in a system scope, it would have no session, and polkit would ask for a password for the reboot from the menu.
3. `sudo` runs `pam_systemd`, which moves a root command into a new session of root, `user-0.slice/session-cN.scope`, out of the slice. So `$SUDO` becomes `sudo -n systemd-run --scope --quiet --collect --slice=hausmeister_<pid>.slice --`: the root command runs in a new scope of the slice. `systemd-run --scope` executes the command itself, so the terminal, the exit code and `Ctrl-C` stay the same.
4. Before and after each step, `systemctl show --property=Id,InvocationID,IPIngressBytes` reads the counter of the slice. Reading needs no root.
5. A step that downloads in a daemon names it in `services`, e.g. `rpm-ostreed.service` and `snapd.service`. hausmeister turns on its accounting with `sudo -n systemctl set-property --runtime <service> IPAccounting=yes`, until the next reboot, and adds the counter of the service to the step. A service with a new `InvocationID`, e.g. after its idle exit during the step, counts from 0.

Why not something simpler:

- The counters of the network interfaces in `/sys/class/net` count all traffic of the machine.
- The IP accounting of the user manager (`systemd-run --user -p IPAccounting=yes`) has no data: attaching BPF to a cgroup needs root.
- Root is needed at the start and for each step, and hausmeister has it only when a step needs sudo. It also needs cgroup v2. Without them, the overview has no download column, and `$SUDO` stays `sudo -n`. The self-update runs before the sudo prompt, so its line has no download.
- Rootless podman still works from a step in the slice: it starts its containers through the user manager. The traffic inside the containers of `distrobox` does not count.

The reason comes from the first of these sources that gives one:

1. The reason file of the step (`$HAUSMEISTER_REASON`).
2. Rules in the core for all steps: "sudo: a password is required" in the output means the sudo cache expired. Exit code 127 means "command not found". 126 means "not executable". A signal means "killed by signal N". `Ctrl-C` means "cancelled".
3. If there is no reason, show no "Reason" line.

Under the reason, show up to 5 lines from the output: lines with `error`, `failed` or `E:` first, else the last 5 lines. Use green and red when the terminal has colours, else plain text.

The line "Reboot needed" comes when a step created its reboot file. It names the steps that did so.

The menu at the end comes when stdin is a terminal:

- `r` runs `systemctl reboot`.
- `p` runs `systemctl poweroff`.
- `q` or `Enter` ends hausmeister. In tmux mode, the pane then closes.

Without a terminal, hausmeister ends at once. The exit code is 1 if a step failed, else 0.

With `--then reboot`, `--then poweroff` or `--then reboot-if-needed`, hausmeister acts without the menu:

1. If a step failed or the run was stopped, do nothing, say why, and show the menu. `reboot-if-needed` also does nothing when no step created its reboot file.
2. Count down 30 seconds on one line: "Reboot in 30 s. Press any key to cancel." A key or `Ctrl-C` cancels, then the menu comes. Without a terminal, it only waits.
3. Note it in `overview.txt` and `summary.txt` of the run, before it acts: "Reboot at 04:23 (--then reboot-if-needed)." Both files are rendered again from the results, with the note under the other notes. After the reboot started, nothing can be written. A reboot from the menu is noted the same way.
4. Run `sudo -n systemctl reboot`. It works while the sudo cache of the steps is alive, also over ssh. If it fails, run `systemctl --no-ask-password reboot`: polkit allows it in a local session. Nobody may be there to type a password, so neither may ask.

`--then` goes through the tmux re-exec. When a run is in progress, `hausmeister update --then ...` only attaches to it.

While the steps run, hausmeister holds an inhibitor lock: `systemd-inhibit --what=sleep:idle sleep infinity` in its own process group, stopped after the last step. A laptop that you leave alone does not suspend in the middle of `dnf upgrade`. Without systemd or without the permission, the run goes on without it.

### Run history

Each run gets its own folder, `~/.local/state/hausmeister/runs/<date>T<time>/`, for example `runs/2026-11-06T04-19-26/`. `runs/last` is a symlink to the newest one. The folder has:

- `<step>.log`: the output of each step that ran.
- `overview.txt`: the overview, without colours and without the menu.
- `summary.txt`: one line for `hausmeister log --list`, for example `2026-11-06 04:19 · 4m 12s · 1622.8 MB downloaded · 5 ok, 1 failed: rustup · reboot needed`.

hausmeister writes `overview.txt` and `summary.txt` at the start of the run and before each step too, with a note like "Not finished: dnf started at 04:19:31 and has not ended." When the machine crashes or hangs during a run, the overview shows how far it came. At the end of the run, the full overview replaces it.

Only one run at a time: `hausmeister update` takes a lock on `~/.local/state/hausmeister/run.lock` before the self-update, and holds it until the run ends. If another process holds it, it attaches to the tmux session of that run, or says that a run is in progress and stops. So the self-update never changes the step files under a running run, also from another window of the tmux session. The kernel drops the lock when the process ends, also after a crash.

hausmeister keeps the last 10 runs and removes the older folders. Only folders with a run name count, other files in `runs/` stay. Up to v0.1.2, hausmeister kept only the last run in `last-run/`. The first run with the new version removes the logs there, and the folder when it is empty.

## Selection UI and config file

`hausmeister steps --select` opens a checkbox list in `curses`, saves your selection in `~/.config/hausmeister/config.toml` and stops. It does not start an update.

### The selection UI

```text
 hausmeister · select steps · Fedora Linux 44 · saves to ~/.config/hausmeister/config.toml

 prepare
       no steps

 system
   [ ] apt             not installed, missing apt-get                sudo
 > [x] dnf             System packages, with dnf upgrade. Stays in the current release.  sudo
   [x] fwupd           Checks for firmware updates, installs nothing  sudo

 tools
   [x] flatpak-system  Flatpak apps installed for all users          sudo
   [ ] flatpak-user    not in use here, its condition says no
   [x] rustup          Rust toolchains
   [x] cargo           Programs installed with cargo install, with cargo-update  after rustup

 cleanup
   [ ] my-backup       broken: update is not executable              own step in ~/.config/hausmeister/steps/

   System packages, with dnf upgrade. Stays in the current release.
 ↑↓/jk move · space toggle · a all · n none · enter save · q cancel
```

- Show all steps by phase, in run order, like `hausmeister steps`: the `description` of a step that applies, else why it does not apply, and the tags. The line above the keys shows the whole `description` of the step under the cursor, in case the line cuts it off.
- Each step has one of four states: "installed", "not installed" (from `when_installed`), "not in use" (from `condition`) or "broken" (with the reason). Steps that do not apply are dim. You can still select them, so they run when they apply later.
- The UI runs the `condition` files in parallel threads, so it opens fast.
- Keys: `↑` `↓` or `j` `k` to move, `Space` to toggle, `a` to select all steps that apply, `n` to select none, `Enter` to save, `q` or `Esc` to cancel.
- Use `curses.wrapper`, so the terminal is always restored, also after an error. Handle `KEY_RESIZE`. If the terminal has no colours, show the state as text only.
- Fallback: if `curses` cannot start, or stdin is not a terminal, show a numbered list. You type numbers to toggle and an empty line to save.
- First run: if the config has no `[select]` table and stdin is a terminal, open the UI before the first update. The steps that apply and have `preselect = true` are selected. Without a terminal, the steps that apply and have `preselect = true` run, and the overview says that no selection is saved.

### The config file

```toml
# hausmeister config. "hausmeister steps --select" rewrites only the [select] table.

[general]
tmux = true
self_update = true

[select]
dnf = true
flatpak-system = true
flatpak-user = false
rustup = true
fwupd = true
```

- Location: `$XDG_CONFIG_HOME/hausmeister/config.toml`. If `$XDG_CONFIG_HOME` is not set, use `~/.config`.
- Read with `tomllib`.
- `[select]` has one line per step: the step id and `true` or `false`.
- `hausmeister steps --select` rewrites only the text of the `[select]` table, and only if the new file reads back with the same selection. A selection in another form, e.g. `select = { dnf = true }`, stays as it is, with a warning.
- It rewrites only the text of the `[select]` table: from the `[select]` line to the next table header or the end of the file. Empty lines and comments at the end of that part belong to the next table and stay. All other lines, with your comments, stay byte for byte. If the table is missing, add it at the end.
- An entry for a step that is not there now, e.g. an own folder that you moved away, stays in `[select]`.
- Write to a temporary file, then `os.replace`. A crash cannot leave a half-written config. If `config.toml` is a symlink, e.g. into a dotfiles repository, the file it points to changes.
- A step that is not in `[select]` is new, for example from a new release or a new folder of yours. It does not run until you select it.

## CLI

Version 1 has three commands: `update` with one option, `steps` to see what would run and `--select` to choose the steps, and `log` to look at earlier runs. All other settings are in the config file. `hausmeister` without a command shows the help.

| Command | What it does |
| --- | --- |
| `hausmeister update` | Update hausmeister itself, then run all selected steps that apply. Continue on failures, then show the overview. |
| `hausmeister steps --select` | The same list with checkboxes: choose the steps, save them in `config.toml`, and stop. |
| `hausmeister update --then ACTION` | Like `hausmeister update`, then `reboot`, `poweroff` or `reboot-if-needed` after a countdown of 30 seconds, not when a step failed. See [Show the overview](#6-show-the-overview). |
| `hausmeister steps` | Show all steps in run order, by phase, and the file the selection comes from: the number of each step that runs, why each other step does not run (not selected, new, not installed with the missing program, not in use, broken), and `after`, `sudo` and own steps. In colour on a terminal: green runs, yellow is your choice, red is broken, dim is not on this machine. Changes nothing. |
| `hausmeister log [N]` | Show the overview of the last run, or of the N-th last run, and the folder of its logs. Works after a reboot. |
| `hausmeister log --list` | Show one line per kept run, with its number for `hausmeister log N`. |
| `hausmeister -v`, `--version` | Show the version: `git describe --tags --match 'v*' --always --dirty` of the clone, e.g. `v0.1.0`. `hausmeister update` shows it in its first line and in the overview header. |

There are no other options. The tmux re-exec needs no hidden option, because it checks `$TMUX`. Without a dry run, the tests must cover the logic of the core, and you can test each step by hand (see Tests).

## Repository layout, install and tests

The repository holds the core file, the step folders and the tests.

```text
hausmeister/
├── hausmeister.py          # the launcher: puts src/ on sys.path and calls cli.main
├── src/hausmeister/        # the core, one module per concern, see CLAUDE.md
├── steps/
│   ├── dnf/
│   │   ├── about.toml
│   │   ├── check
│   │   └── update
│   ├── apt/
│   │   ├── about.toml
│   │   └── update
│   └── ...                 # 19 folders in version 1
├── tests/
│   ├── test_*.py
│   └── fixtures/steps/     # small sample steps for the core tests
├── README.md
└── LICENSE
```

The core is a package with one module per concern, in layers: each module uses only the modules below it. `LAYERS` in `src/hausmeister/__init__.py` has the order, [CLAUDE.md](CLAUDE.md) says what each module does and where new code goes, and `tests/test_architecture.py` checks the layers and the other rules of the code.

**Install.** Clone the repository, check out the newest release tag and add a symlink:

```bash
git clone https://github.com/martinus/hausmeister ~/.local/share/hausmeister
cd ~/.local/share/hausmeister
git checkout "$(git tag --list 'v*' --sort=-v:refname | head -n 1)"
ln -s ~/.local/share/hausmeister/hausmeister.py ~/.local/bin/hausmeister
```

The checkout of a tag is necessary: on a branch, the self-update treats the clone as a development checkout and skips.

**Release.** A release is a `vX.Y.Z` tag on `main`. There are no release files. CI runs the tests, `shellcheck` on all bash step files and the step check below.

**Tests of the core.** Use `unittest` from the standard library. `tests/support.py` puts `src/` on `sys.path`, the tests import from `hausmeister.<module>`.

- Distribution detection: sample `/etc/os-release` files for Fedora, Fedora Atomic (with a fake `ostree-booted` path), Ubuntu 24.04, Linux Mint and an unknown system.
- Step loader: `when_installed` with spaces and `|`, `phase` and `after`, the keys of v0.3.0, a folder of yours replaces a built-in folder as a whole, broken folders (wrong TOML, a key of the wrong type, `update` not executable, unknown `contract`), a folder without `about.toml`, the warning for an unknown key and for `name`.
- `condition`: exit 0, exit 1, and a condition that runs too long (with a short timeout in the test).
- Runner, with the sample steps in `tests/fixtures/steps/`: success, a failure that does not stop the run, the reason file, the note file, the reboot file, exit code 127, a changed `VERSION_ID` (with a fake `os-release` path).
- Config: the rewrite of `[select]` keeps all other bytes. A missing table is added at the end. New steps are found.
- Self-update: a local bare repository with the tags `v0.1.0` and `v0.2.0`. A clone at `v0.1.0` updates to `v0.2.0`, and both the core and the step folders change. A fake replaces `os.execv`. The skip rules work: local changes, a branch, a remote that is not reachable.
- The UI logic (cursor, toggle, all, none) is in a pure class without `curses`.

**Step check.** A test for all built-in step folders: each has a valid `about.toml` with a `description`, an executable `update`, and an executable `condition` if the file exists. No file contains `system-upgrade`, `offline-upgrade`, `rpm-ostree rebase`, `do-release-upgrade` or `--releasever`.

**Test a step by hand.** Each step runs without the core:

```bash
export SUDO=sudo HAUSMEISTER_DISTRO=fedora HAUSMEISTER_REASON=/tmp/reason
export HAUSMEISTER_NOTE=/tmp/note HAUSMEISTER_REBOOT=/tmp/reboot
./steps/dnf/condition && ./steps/dnf/update
```

## Milestones

Build version 1 in seven steps. Each step gives a tool that you can use.

- [ ] **1. Core and system steps.** Distribution detection, step loader, `needs`, `check` (now `when_installed`, `condition`), runner with `pty`, a simple overview, the `update` subcommand, the release check, and the steps `dnf`, `rpm-ostree` and `apt`. Done when a real run updates a Fedora and an Ubuntu 24.04 VM.
- [ ] **2. Sudo cache.** `sudo -v`, the keep-alive thread, `$SUDO`. Done when a run with a long system update asks for the password one time only.
- [ ] **3. tmux.** Re-exec, attach to a running session, `-e PATH`, `tmux = false`, the end menu. Done when you can detach, attach again with `hausmeister update`, and see the overview.
- [ ] **4. All built-in steps and the full overview.** The other 16 step folders, reasons, notes, the reboot line, clock times in the header lines, step logs. Done when a failed step does not stop the other steps, the overview gives the reason, and the step check and `shellcheck` pass.
- [ ] **5. Config, selection UI, own steps.** `hausmeister steps --select`, the four step states, the first-run UI, the `[select]` rewrite, new-step note, your folders in `~/.config/hausmeister/steps/`. Done when the selection survives a restart and your own step replaces a built-in step.
- [ ] **6. Self-update.** git fetch, newest tag, the skip rules, `os.execv`. Done when a clone at an old tag updates to a newer tag from a local test repository and finishes the run with the new code and the new steps.
- [ ] **7. Release.** README in plain language, CI, the first tag `v0.1.0`. Done when a fresh Fedora and a fresh Ubuntu 24.04 VM install with the four commands above and run without extra installs (except git and tmux).

## Decisions

All decisions are made.

| Question | Decision | Reason |
| --- | --- | --- |
| Format of a step? | A folder per step: optional `about.toml` and `condition`, required `update`. Any language. | You can test a step by hand. Contributors need no Python. |
| Names of steps? | After the tool (`dnf`, `apt`), not after the distribution | A new distribution needs only new folders. No distribution variants in the files. |
| Format of `about.toml` and the config? | TOML | In the standard library, has comments, one format for both. YAML is not in the standard library. |
| Install and self-update? | git clone. Self-update to the newest `v*` tag. | Simpler than a download with a hash check. A rollback is a checkout of the old tag. |
| What does the self-update change? | The whole clone: the core and the built-in steps | The core and the steps always come from the same release. Your own steps are outside the clone. |
| Self-update from tags or from `main`? | Tags | A broken commit on `main` cannot break all your machines. |
| Own steps? | `~/.config/hausmeister/steps/<id>/` replaces the built-in folder as a whole | Your `condition` never runs with a built-in `update`. |
| After `hausmeister steps --select`, start the update? | No. Save and stop. | You run `hausmeister update` when you want it. |
| How to choose the steps? | `hausmeister steps --select`. Up to v0.3.0 it was `update --config`, which still works, with a hint. | It does not update anything. `hausmeister steps` shows the same list, by phase and in run order, to read; `--select` adds the checkboxes. Both name the file of the selection. |
| `apt-get full-upgrade` or `upgrade`? | `full-upgrade` | Both stay in the current release. You watch the run in tmux and can stop it. |
| Install firmware updates? | No. `fwupd` only reports them, and is selected by default. | Firmware updates can need a reboot, so you install them yourself. |
| A `pip` step? | No | `pip install --user` fails on Ubuntu 24.04 (PEP 668). pipx and uv cover your own Python tools. |
| End of a run? | A menu: reboot, power off, quit | Useful after a kernel update, like in topgrade. Up to v0.2.0 it also had `s` for a shell in the pane. Nobody used it. |
| Reboot when nobody is there? | `--then`, an option per run, not a config setting. Not after a failure. A countdown of 30 s. | You decide each time when you can leave the machine. A failure stays on the screen. The countdown is the last chance to stop it. |
| Keep the logs of more than one run? | The last 10, each in its own folder with the overview | After a reboot from the end menu, the overview on the screen is gone. `hausmeister log` shows it again. |
| Config file? | One file. `hausmeister steps --select` rewrites only `[select]`. | Your comments and settings stay untouched. |
| Name of the step's metadata file? | `about.toml`. Up to v0.3.0 it was `info.toml`, which is still read, with a warning. | Sorted by name, it comes first, before `condition` and `update`, in every locale. |
| A `name` for each step? | No, up to v0.3.0 there was one. The folder name is the only name, and `about.toml` is optional. `name` in an own step gives a warning. | The names mostly said the id again, e.g. `dnf` and "System packages (dnf)". The `description` says what a step updates, in the selection UI where you choose. A step can be just an `update` script. |
| Same header in each step script? | Yes: `#!/usr/bin/env bash` and `set -uo pipefail`, checked by a test. No `-e`. The core does not add it. | `-u` finds typos, `pipefail` failed pipes. Steps check exit codes themselves, e.g. `fwupdmgr` returns 2 for nothing to do. A step must also run by hand and in any language, so the core cannot wrap it. |
| Run order? | Four phases, `prepare`, `system`, `tools`, `cleanup`, and `after` within a phase. Up to v0.3.0 it was a number, `order`. | The numbers were magic, and a rule like "cargo after rustup" only lived in a test. Phases say why a step runs early or late, e.g. a snapshot before any update. `after` says what a step uses. Most steps need neither. |
| Names of the keys? | `when_installed`, `preselect` and the file `condition`, up to v0.3.0 `needs`, `default` and `check`. `phase` and `after` like targets and `After=` in systemd. | `needs` sounded like an order between steps. `when_installed` says it is about programs, and matches the state "not installed". `check` could mean "check for updates". The old names still work, with a warning. |
| Where do the snapshots go? | On the top level of the btrfs, next to the root subvolume, in `hausmeister-snapshots/`. `btrfs-snapshot` mounts the top level for the time of the step. | Not under `/`: `du`, backups and `locate` would walk 7 copies of the system, and after a rollback the snapshots would stay inside the old root. Next to `root`, a rollback is a rename. |
| Does a failed snapshot stop the run? | No. Like any failed step, it shows in the overview, and the updates run. | No special rule for one phase. A broken snapshot step would otherwise block every update. |
| License? | MIT | Short and permissive, the same as the other projects. |
| One file for the core? | No. Up to v0.3.0 it was one file. Since then it is a package in `src/hausmeister/`, and `hausmeister.py` only starts it. | At 1900 lines, nobody could read the one file at once, and nothing kept its sections apart. Now each module has one concern, and a test checks the layers. The install and the symlink stay the same. |
