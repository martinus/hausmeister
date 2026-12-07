# hausmeister

[![CI](https://github.com/martinus/hausmeister/actions/workflows/ci.yml/badge.svg)](https://github.com/martinus/hausmeister/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**One command updates your system packages and all your tools.** Like [topgrade](https://github.com/topgrade-rs/topgrade), but the core is plain Python without dependencies, and each update step is a small script you can read in a minute.

```text
 hausmeister v0.4.0 · Fedora Linux 44 · 04:19 to 04:23

                                               time
 ok        self            v0.3.0 → v0.4.0       1s
 ok        dnf                               3m 05s
 ok        flatpak-user                          9s
 FAILED    rustup                                6s
 ──────────────────────────────────────────────────
 total                                       3m 21s

 Reboot needed (dnf).

 ✘ rustup · exit code 1
   > error: could not download file from 'https://static.rust-lang.org/...'
   Full log: ~/.local/state/hausmeister/runs/2026-11-29T04-19-26/rustup.log

 [a] again · [r] reboot · [p] power off · [q] quit
```

- **Safe.** It never upgrades to a new distribution release, and a failed step does not stop the others. When a new release is out, it tells you.
- **One password.** sudo asks once, and the password is kept alive for the whole run. No password, if your sudo needs none.
- **In tmux.** Detach with `Ctrl-b d`. `hausmeister update` takes you back to the run.
- **Clear overview.** The time of each step, and why a step failed.
- **Unattended.** `--then reboot-if-needed` reboots when it's done. No sleep while it runs.
- **Self-updating.** It updates itself to the newest release before each run.

Made for Fedora, Fedora Atomic, Ubuntu 24.04+ and Debian 12+, Raspberry Pi OS included. Needs Python 3.11+ and git. tmux is optional.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/martinus/hausmeister/main/scripts/install.sh | bash
```

Run it as yourself, not with sudo. It clones hausmeister to `~/.local/share/hausmeister`, checks out the newest release, and links `~/.local/bin/hausmeister` to it. From then on, hausmeister updates itself. [scripts/install.sh](scripts/install.sh) is short, so read it first if you like.

<details>
<summary>The same by hand</summary>

```bash
git clone https://github.com/martinus/hausmeister ~/.local/share/hausmeister
cd ~/.local/share/hausmeister
git checkout "$(git tag --list 'v*' --sort=-v:refname | head -n 1)"
ln -s ~/.local/share/hausmeister/hausmeister.py ~/.local/bin/hausmeister
```

Check out the newest tag as shown. On a branch, hausmeister counts as a development checkout and doesn't update itself.

</details>

## Use

```bash
hausmeister update                          # run every step that applies here
hausmeister steps                           # what would run, in which order, and why not
hausmeister update --then reboot-if-needed  # reboot when done, if a step needs it
hausmeister log                             # the overview of the last run (log 2: the one before)
hausmeister log --list                      # one line per kept run
```

Each step that applies to your machine runs: its tool is installed, and its condition says yes. Run it as yourself, not with sudo.

```mermaid
flowchart LR
    A[self-update] --> B[tmux] --> C[sudo, once] --> D[steps, one by one] --> E[overview] --> F{menu or --then}
```

After the overview, a menu: `a` runs the failed steps again, `r` reboots, `p` powers off, `q` quits.

> [!TIP]
> `--then` takes `reboot`, `poweroff` or `reboot-if-needed`. It counts down 30 s, and any key cancels it. It does nothing when a step failed.

## Steps

<details>
<summary><b>23 built-in steps</b>, in run order: a snapshot first, then the system, the toolchains, your tools, and the cleanup. A step runs only when its program is installed and it applies here.</summary>

| Step | Runs |
| --- | --- |
| `btrfs-snapshot` | `sudo btrfs subvolume snapshot -r /` when `/` is on btrfs, see [Rollback](#rollback) |
| `apt` | `sudo apt-get update`, `sudo apt-get full-upgrade -y` |
| `dnf` | `sudo dnf upgrade --refresh -y` |
| `fwupd` | `fwupdmgr get-updates`, only reports. You install firmware with `fwupdmgr update`. |
| `new-release` | Checks for a new release of Fedora, Ubuntu, Debian or Raspberry Pi OS, only reports. You upgrade yourself, the note links to the guide. |
| `rpm-ostree` | `sudo rpm-ostree upgrade`, Fedora Atomic only |
| `rustup` | `rustup update` |
| `cargo` | `cargo install-update -a --git`, needs [cargo-update](https://github.com/nabijaczleweli/cargo-update) |
| `claude` | `claude update` |
| `claude-plugins` | `claude plugin marketplace update` |
| `distrobox` | `distrobox upgrade --all` |
| `flatpak-system` | `sudo flatpak update --system -y` |
| `flatpak-user` | `flatpak update --user -y` |
| `gh-extensions` | `gh extension upgrade --all` |
| `gh-skills` | `gh skill update --all` |
| `micro` | `micro -plugin update` |
| `npm` | `npm update -g`, only when the global folder belongs to you |
| `pipx` | `pipx upgrade-all --include-injected` |
| `snap` | `sudo snap refresh` |
| `tldr` | `tldr --update` |
| `uv` | `uv tool upgrade --all` |
| `flatpak-system-unused` | `sudo flatpak uninstall --unused --system -y` |
| `flatpak-user-unused` | `flatpak uninstall --unused --user -y` |

</details>

> [!WARNING]
> No step ever upgrades to a new release: no Fedora 44 → 45, no Ubuntu 24.04 → 26.04. You do that yourself, and `new-release` tells you when one is out. A step that changes `VERSION_ID` fails.

## Rollback

When `/` is a btrfs subvolume, like `root` on Fedora, `btrfs-snapshot` makes a read-only snapshot of it before the updates. It keeps the snapshots of the last 7 days, and always the newest 3. They are on the top level of the btrfs, next to `root`, in `hausmeister-snapshots/`, so they do not show up under `/`. The overview names the new one.

To go back to a snapshot, make a new `root` from it, and reboot:

```bash
sudo mount -o subvolid=5 "$(findmnt -nvo SOURCE /)" /mnt
sudo mv /mnt/root /mnt/root.broken
sudo btrfs subvolume snapshot /mnt/hausmeister-snapshots/root.2026-12-01T10-15-00 /mnt/root
sudo umount /mnt && systemctl reboot
```

After the reboot, delete the old one with `sudo btrfs subvolume delete /mnt/root.broken`, with the top level mounted again.

> [!NOTE]
> Only `/` goes back, not `/home`. `/boot` is a partition of its own on Fedora: if the update brought a new kernel, the snapshot has no modules for it. Choose the kernel before it in the boot menu. A snapshot keeps the old blocks of every file that changes in `/`, also of VM images in `/var/lib/libvirt`, for 7 days.

## A new step

A step is a folder with an `update` script, in any language. The folder name is its name. The steps are in this repository, in a folder per phase. The phases run in the order of the folder names:

```text
steps/
├── 01_prepare/
├── 02_system/
├── 03_toolchains/
├── 04_tools/
│   └── micro/
│       ├── about.toml   # optional: when_installed = "micro"
│       ├── condition    # optional: exit code 0 means the step applies here
│       └── update       # exit code 0 means success
└── 05_cleanup/
```

A tool that is missing is welcome as a pull request. [steps/README.md](steps/README.md) shows how to write a step: the keys of `about.toml`, the variables a step gets, and what it can tell the overview.

## More

<details>
<summary><b>Logs.</b> The last 10 runs, also after a crash.</summary>

Each run has a folder in `~/.local/state/hausmeister/runs/` with `<step>.log` and `overview.txt`. `runs/last` points to the newest one. The overview is also written before each step, so after a crash `hausmeister log` shows how far the run came. A reboot or power off is noted in it.

</details>

<details>
<summary><b>Self-update and going back.</b></summary>

Before each run, hausmeister checks out the newest `v*` tag and restarts with it. It skips this when the clone has local changes, is on a branch, has no network, or another run is in progress. If a release is broken, go back to an older tag on a branch of its own, so the self-update leaves it there until a fix is out:

```bash
git -C ~/.local/share/hausmeister switch -C stay v0.3.0
```

Later, `git -C ~/.local/share/hausmeister switch --detach v0.3.0` hands it back to the self-update.

</details>

## Development

```bash
scripts/check.sh   # the tests, ruff, mypy and shellcheck, as in CI
```

[CLAUDE.md](CLAUDE.md) is the map of the code: what each module does and where new code goes. [docs/design.md](docs/design.md) has how a run works, and why. [MIT](LICENSE) license.
