# hausmeister

`hausmeister update` updates the system packages and your tools with one command. It works like [topgrade](https://github.com/topgrade-rs/topgrade), but the core is plain Python without dependencies, and each update step is a small folder with a script that you can read in a minute.

```text
 hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23

                                                                                time    download
 ok        self            v0.3.0 → v0.4.0                                        1s
 ok        dnf             System packages (dnf)                              3m 05s    412.3 MB
 ok        flatpak-user    Flatpak apps (user)                                    9s   1187.0 MB
 ok        fwupd           Firmware updates available. Run: fwupdmgr update       4s      0.1 MB
 FAILED    rustup          Rust toolchains                                        6s      0.0 MB
 ───────────────────────────────────────────────────────────────────────────────────────────────
 total                                                                        3m 25s   1599.4 MB

 Not in use: flatpak-system. Not installed: apt, snap, npm.

 Reboot needed (dnf).

 ✘ rustup · exit code 1
   > error: could not download file from 'https://static.rust-lang.org/...'
   Full log: ~/.local/state/hausmeister/runs/2026-11-29T04-19-26/rustup.log

 [r] reboot · [p] power off · [q] quit
```

What it does:

* Updates the system packages with `dnf`, `rpm-ostree` or `apt`, but never to a new distribution release. No Fedora 44 to 45, no Ubuntu 24.04 to 26.04. You do that yourself.
* Updates your tools: Flatpak, Snap, rustup, cargo, pipx, uv, npm, Claude Code, gh extensions, ... See [Steps](#steps).
* Asks for the sudo password one time, and keeps it alive during the run. If you press Ctrl-C at the prompt, it asks whether to try again, go on without the steps that need root, or quit.
* Runs inside tmux. Detach with `Ctrl-b d`, run `hausmeister update` again to see it. The tmux status line shows the progress, e.g. `2/7 dnf`.
* Can reboot or power off when it is done, e.g. `hausmeister update --then reboot-if-needed`. While it runs, the machine does not go to sleep when idle.
* A failed step does not stop the others. The overview at the end shows what failed, why, and where the log is.
* The overview shows how long each step took and how much it downloaded. Only the downloads of the steps count, not a video or a game download at the same time. See [Downloads](#downloads).
* Keeps the overview and the logs of the last 10 runs. After a reboot, `hausmeister log` shows what happened.
* Updates itself to the newest release before each run.

It is made for Fedora (also Fedora Atomic) and Ubuntu 24.04 or newer. It needs Python 3.12 or newer and git. tmux is optional.

## Install

```bash
git clone https://github.com/martinus/hausmeister ~/.local/share/hausmeister
cd ~/.local/share/hausmeister
git checkout "$(git tag --list 'v*' --sort=-v:refname | head -n 1)"
ln -s ~/.local/share/hausmeister/hausmeister.py ~/.local/bin/hausmeister
```

The checkout of the newest tag is important. On a branch, hausmeister treats the clone as a development checkout and does not update itself.

## Use

```bash
hausmeister update            # update everything you selected
hausmeister update --config   # choose the steps, save them, and stop
hausmeister update --then reboot-if-needed   # reboot when done, only if a step needs it
hausmeister update --then poweroff           # power off when done
hausmeister log               # show the overview of the last run
hausmeister log 2             # the run before it
hausmeister log --list        # one line per kept run
hausmeister -v                # show the version
```

On the first run, `hausmeister update` shows the list of steps before it starts. The steps that apply to your machine are selected. Space toggles a step, Enter saves. A step that comes later, e.g. with a new release, does not run until you select it with `hausmeister update --config`. The overview tells you about it.

Run it as your normal user, not with sudo. The steps that need root use `sudo` themselves.

### Reboot or power off when done

With `--then`, you can start the update and leave:

| `--then` | When the run is done |
| --- | --- |
| `reboot` | Reboot. |
| `poweroff` | Power off. |
| `reboot-if-needed` | Reboot only when a step needs it, e.g. after a new kernel or a new rpm-ostree image. |

* Before it acts, it counts down 30 seconds. Press any key to cancel, then the menu comes.
* It does nothing when a step failed or you stopped the run. Then the overview and the menu stay on the screen.
* The overview of the run notes the reboot, so `hausmeister log` shows it afterwards.
* It runs `sudo -n systemctl reboot` while the sudo password of the steps is still cached, else `systemctl --no-ask-password reboot`. It never waits for a password.
* If a run is already in progress, `hausmeister update --then ...` only attaches to it, and the `--then` of that run stays as it was.

## Steps

| Step | Updates | Runs |
| --- | --- | --- |
| `apt` | System packages (apt) | `sudo apt-get update`, `sudo apt-get full-upgrade -y` |
| `dnf` | System packages (dnf) | `sudo dnf upgrade --refresh -y` |
| `rpm-ostree` | System image (rpm-ostree), Fedora Atomic | `sudo rpm-ostree upgrade` |
| `snap` | Snap packages | `sudo snap refresh` |
| `flatpak-system` | Flatpak apps (system) | `sudo flatpak update --system -y` |
| `flatpak-user` | Flatpak apps (user) | `flatpak update --user -y` |
| `fwupd` | Firmware, only reports | `fwupdmgr get-updates`. Install firmware yourself with `fwupdmgr update`, it can need a reboot. |
| `rustup` | Rust toolchains | `rustup update` |
| `cargo` | Cargo programs | `cargo install-update -a --git`, needs [cargo-update](https://github.com/nabijaczleweli/cargo-update) |
| `pipx` | pipx apps | `pipx upgrade-all --include-injected` |
| `uv` | uv tools | `uv tool upgrade --all` |
| `npm` | npm global packages | `npm update -g`, only when the global folder belongs to you |
| `claude` | Claude Code | `claude update` |
| `claude-plugins` | Claude Code plugins | `claude plugin marketplace update` |
| `gh-extensions` | gh extensions | `gh extension upgrade --all` |
| `gh-skills` | gh skills | `gh skill update --all` |
| `micro` | micro plugins | `micro -plugin update` |
| `distrobox` | Distrobox containers | `distrobox upgrade --all` |
| `tldr` | tldr pages | `tldr --update` |

A step only runs when its program is installed and it applies, e.g. `dnf` does not run on Fedora Atomic. The steps run in this order.

## Own steps

A step is a folder in `steps/`. You can add your own in `~/.config/hausmeister/steps/<id>/`, in any language:

```text
~/.config/hausmeister/steps/my-backup/
├── info.toml     # required
├── check         # optional executable: exit code 0 means the step applies here
└── update        # required executable: exit code 0 means success
```

```toml
name = "Backup dotfiles"
description = "Copies the dotfiles to the NAS"
needs = "rsync"     # programs that must be installed. "a b" means both, "a | b" one of them
sudo = false        # true if update uses $SUDO
order = 95          # lower runs first
services = ""       # systemd services that download for the step, e.g. "snapd.service"
```

A folder with the same id as a built-in step replaces the built-in folder as a whole. `update` runs in your home folder and gets these variables:

| Variable | Value |
| --- | --- |
| `SUDO` | `sudo -n`, followed by `systemd-run --scope ... --` when hausmeister counts the downloads. Use it for root commands, without options of sudo: `$SUDO dnf upgrade -y` |
| `HAUSMEISTER_DISTRO` | `fedora`, `fedora-atomic`, `ubuntu`, or the `ID` from `/etc/os-release` |
| `HAUSMEISTER_VERSION_ID` | `VERSION_ID` from `/etc/os-release` |
| `HAUSMEISTER_REASON` | A file. Write one line into it to explain a failure. |
| `HAUSMEISTER_NOTE` | A file. One line in it shows up next to the step in the overview. |
| `HAUSMEISTER_REBOOT` | A file. Create it when the update needs a reboot. |
| `HAUSMEISTER_STEP_DIR` | The step folder, for helper files. |

You can test a step without hausmeister:

```bash
export SUDO=sudo HAUSMEISTER_DISTRO=fedora HAUSMEISTER_REASON=/tmp/reason
export HAUSMEISTER_NOTE=/tmp/note HAUSMEISTER_REBOOT=/tmp/reboot
./steps/dnf/check && ./steps/dnf/update
```

## Config

`~/.config/hausmeister/config.toml`:

```toml
[general]
tmux = true          # false: run in the current terminal
self_update = true   # false: stay at the version you checked out

[select]             # written by hausmeister update --config
dnf = true
flatpak-user = false
rustup = true
```

`hausmeister update --config` rewrites only the `[select]` table. The rest of the file, with your comments, stays as it is.

## Logs

Each run has its own folder in `~/.local/state/hausmeister/runs/`, e.g. `runs/2026-11-29T04-19-26/`, with the output of each step in `<step>.log` and the overview in `overview.txt`. `runs/last` points to the newest run. hausmeister keeps the last 10 runs.

hausmeister also writes the overview before each step. If the machine crashes during a run, `hausmeister log` shows which steps were done and which step was running. A reboot or power off, from the menu or from `--then`, is noted in the overview.

## Downloads

hausmeister counts the downloads of each step with the IP accounting of systemd. Each step starts in a scope of its own slice, `hausmeister_<pid>.slice`, and `$SUDO` starts each root command in a scope of the same slice. The slice counts only the traffic of these processes: a video stream or a Steam download at the same time does not count. The number has the TLS and the packet headers, so it is a few percent more than the size of the files. MB is 1 000 000 bytes.

* It needs root to start the scope, so it works only when a step needs sudo, e.g. `dnf` or `apt`. Without one, the overview has no download column.
* `rpm-ostree` and `snap` download in a daemon. hausmeister turns on the IP accounting of `rpm-ostreed.service` and `snapd.service` until the next reboot, and adds their traffic to the step. Your own step does the same with `services = "..."` in its `info.toml`.
* The downloads inside the containers of `distrobox` do not count, because podman runs them in its own cgroups.

## Updates and going back

Before each run, hausmeister fetches the tags from GitHub, checks out the newest `v*` tag and restarts with it. The core and the built-in steps always come from the same release. It does not update itself when the clone has local changes, is on a branch, or has no network.

If a new version is broken, go back and stop the self-update until a fix is out:

```bash
git -C ~/.local/share/hausmeister checkout v0.1.0
```

and set `self_update = false` in the config.

## Development

```bash
python3 -m unittest discover -s tests
ruff check . && ruff format --check . && mypy
shellcheck steps/*/check steps/*/update
```

The tests run sample steps from `tests/fixtures/`, never a real package manager. [CLAUDE.md](CLAUDE.md) is the map of the code: which module does what, where new code goes, and the rules that `tests/test_architecture.py` checks. [PLAN.md](PLAN.md) describes the design and the decisions.

## License

[MIT](LICENSE)
