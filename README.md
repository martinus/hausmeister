# hausmeister

[![CI](https://github.com/martinus/hausmeister/actions/workflows/ci.yml/badge.svg)](https://github.com/martinus/hausmeister/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**One command updates your system packages and all your tools.** Like [topgrade](https://github.com/topgrade-rs/topgrade), but the core is plain Python without dependencies, and each update step is a small script you can read in a minute.

```text
 hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23

                                                     time    download
 ok        self            v0.3.0 → v0.4.0             1s
 ok        dnf             System packages (dnf)   3m 05s    412.3 MB
 ok        flatpak-user    Flatpak apps (user)         9s   1187.0 MB
 FAILED    rustup          Rust toolchains             6s      0.0 MB
 ────────────────────────────────────────────────────────────────────
 total                                             3m 21s   1599.3 MB

 Reboot needed (dnf).

 ✘ rustup · exit code 1
   > error: could not download file from 'https://static.rust-lang.org/...'
   Full log: ~/.local/state/hausmeister/runs/2026-11-29T04-19-26/rustup.log

 [r] reboot · [p] power off · [q] quit
```

- **Safe.** It never upgrades to a new distribution release, and a failed step does not stop the others.
- **One password.** sudo asks once, and the password is kept alive for the whole run.
- **In tmux.** Detach with `Ctrl-b d`. `hausmeister update` takes you back to the run.
- **Clear overview.** Time and download per step, and why a step failed. The downloads of other programs don't count.
- **Unattended.** `--then reboot-if-needed` reboots when it's done. No sleep while it runs.
- **Self-updating.** It updates itself to the newest release before each run.

Made for Fedora, Fedora Atomic and Ubuntu 24.04+. Needs Python 3.12+ and git. tmux is optional.

## Install

```bash
git clone https://github.com/martinus/hausmeister ~/.local/share/hausmeister
cd ~/.local/share/hausmeister
git checkout "$(git tag --list 'v*' --sort=-v:refname | head -n 1)"
ln -s ~/.local/share/hausmeister/hausmeister.py ~/.local/bin/hausmeister
```

> [!IMPORTANT]
> Check out the newest tag as shown. On a branch, hausmeister counts as a development checkout and doesn't update itself.

## Use

```bash
hausmeister update                          # update everything you selected
hausmeister update --config                 # choose the steps, then stop
hausmeister update --then reboot-if-needed  # reboot when done, if a step needs it
hausmeister log                             # the overview of the last run (log 2: the one before)
hausmeister log --list                      # one line per kept run
```

The first run shows the list of steps before it starts. The steps that apply to your machine are selected. Run it as yourself, not with sudo.

```mermaid
flowchart LR
    A[self-update] --> B[tmux] --> C[sudo, once] --> D[steps, one by one] --> E[overview] --> F{menu or --then}
```

> [!TIP]
> `--then` takes `reboot`, `poweroff` or `reboot-if-needed`. It counts down 30 s, and any key cancels it. It does nothing when a step failed.

## Steps

<details>
<summary><b>19 built-in steps</b>, in run order. A step runs only when its program is installed and it applies here.</summary>

| Step | Runs |
| --- | --- |
| `apt` | `sudo apt-get update`, `sudo apt-get full-upgrade -y` |
| `dnf` | `sudo dnf upgrade --refresh -y` |
| `rpm-ostree` | `sudo rpm-ostree upgrade`, Fedora Atomic only |
| `snap` | `sudo snap refresh` |
| `flatpak-system` | `sudo flatpak update --system -y` |
| `flatpak-user` | `flatpak update --user -y` |
| `fwupd` | `fwupdmgr get-updates`, only reports. You install firmware with `fwupdmgr update`. |
| `rustup` | `rustup update` |
| `cargo` | `cargo install-update -a --git`, needs [cargo-update](https://github.com/nabijaczleweli/cargo-update) |
| `pipx` | `pipx upgrade-all --include-injected` |
| `uv` | `uv tool upgrade --all` |
| `npm` | `npm update -g`, only when the global folder belongs to you |
| `claude` | `claude update` |
| `claude-plugins` | `claude plugin marketplace update` |
| `gh-extensions` | `gh extension upgrade --all` |
| `gh-skills` | `gh skill update --all` |
| `micro` | `micro -plugin update` |
| `distrobox` | `distrobox upgrade --all` |
| `tldr` | `tldr --update` |

</details>

> [!WARNING]
> No step ever upgrades to a new release: no Fedora 44 → 45, no Ubuntu 24.04 → 26.04. You do that yourself. A step that changes `VERSION_ID` fails.

## Own steps

Add a folder in `~/.config/hausmeister/steps/<id>/`, in any language. A folder with the id of a built-in step replaces it.

```text
my-backup/
├── info.toml   # required
├── check       # optional: exit code 0 means the step applies here
└── update      # required: exit code 0 means success
```

```toml
name = "Backup dotfiles"
description = "Copies the dotfiles to the NAS"
needs = "rsync"   # programs that must be installed: "a b" both, "a | b" one of them
sudo = false      # true if update uses $SUDO
order = 95        # lower runs first
services = ""     # systemd services that download for the step, e.g. "snapd.service"
```

<details>
<summary>Variables that <code>update</code> gets, and how to test a step by hand</summary>

`update` runs in your home folder.

| Variable | Value |
| --- | --- |
| `SUDO` | Use it for root commands: `$SUDO dnf upgrade -y`. It is `sudo -n`, and runs the command in the download counter's scope when hausmeister counts downloads. Don't add options of sudo. |
| `HAUSMEISTER_DISTRO` | `fedora`, `fedora-atomic`, `ubuntu`, or the `ID` from `/etc/os-release` |
| `HAUSMEISTER_VERSION_ID` | `VERSION_ID` from `/etc/os-release` |
| `HAUSMEISTER_REASON` | A file. Write one line into it to explain a failure. |
| `HAUSMEISTER_NOTE` | A file. One line in it shows up next to the step in the overview. |
| `HAUSMEISTER_REBOOT` | A file. Create it when the update needs a reboot. |
| `HAUSMEISTER_STEP_DIR` | The step folder, for helper files. |

```bash
export SUDO=sudo HAUSMEISTER_DISTRO=fedora HAUSMEISTER_REASON=/tmp/reason
export HAUSMEISTER_NOTE=/tmp/note HAUSMEISTER_REBOOT=/tmp/reboot
./steps/dnf/check && ./steps/dnf/update
```

</details>

## Config

`~/.config/hausmeister/config.toml`. `hausmeister update --config` rewrites only `[select]`, your comments stay.

```toml
[general]
tmux = true          # false: run in the current terminal
self_update = true   # false: stay at the version you checked out

[select]             # written by hausmeister update --config
dnf = true
flatpak-user = false
```

## More

<details>
<summary><b>Logs.</b> The last 10 runs, also after a crash.</summary>

Each run has a folder in `~/.local/state/hausmeister/runs/` with `<step>.log` and `overview.txt`. `runs/last` points to the newest one. The overview is also written before each step, so after a crash `hausmeister log` shows how far the run came. A reboot or power off is noted in it.

</details>

<details>
<summary><b>Downloads.</b> Counted per step with systemd, so other programs don't count.</summary>

Each step runs in a scope of its own systemd slice with `IPAccounting=yes`. A video or a Steam download at the same time doesn't count. The numbers include TLS and packet headers, and MB is 1,000,000 bytes.

- It needs root, so the column only shows up when a step uses sudo.
- `rpm-ostree` and `snap` download in a daemon. Their traffic counts through `services` in `info.toml`.
- Downloads inside `distrobox` containers don't count.

</details>

<details>
<summary><b>Self-update and going back.</b></summary>

Before each run, hausmeister checks out the newest `v*` tag and restarts with it. It skips this when the clone has local changes, is on a branch, has no network, or another run is in progress. If a release is broken, go back, and set `self_update = false` until a fix is out:

```bash
git -C ~/.local/share/hausmeister checkout v0.3.0
```

</details>

## Development

```bash
python3 -m unittest discover -s tests && ruff check . && ruff format --check . && mypy
```

[CLAUDE.md](CLAUDE.md) is the map of the code: what each module does and where new code goes. [PLAN.md](PLAN.md) has the design and the decisions. [MIT](LICENSE) license.
