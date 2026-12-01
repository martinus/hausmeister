# Writing a step

A step is a folder with a small script that updates one tool. The folder name is the step id. hausmeister finds the folders, runs `check` to see if the step applies, and runs `update` in a terminal of its own.

- Built-in steps are here, in `steps/<id>/`.
- Your own steps go in `~/.config/hausmeister/steps/<id>/`. A folder with the id of a built-in step replaces it as a whole.

```text
my-backup/
├── about.toml   # optional: what the step is
├── check        # optional, executable: does the step apply here?
└── update       # required, executable: do the update
```

## Quick start

A folder with an `update` script is a complete step. The folder name is its name. Make the script executable with `chmod +x update`:

```bash
#!/usr/bin/env bash
set -uo pipefail
rsync -a ~/.dotfiles/ nas:/backup/dotfiles/
```

Add an `about.toml` to say what it updates, and what it needs:

```toml
description = "My dotfiles, copied to the NAS"
needs = "rsync"
```

Run `hausmeister update --config` to select it.

## about.toml

| Key | Type, default | Meaning |
| --- | --- | --- |
| `description` | string | One line: what the step updates. Shown in the selection list. |
| `needs` | string | Programs that must be in `PATH`. `"a b"`: all of them. `"a \| b"`: one of them. If one is missing, the step is "not installed". |
| `sudo` | bool, `false` | `true` if `update` uses `$SUDO`. hausmeister asks for the password only when a selected step that applies has `sudo = true`. |
| `services` | string | systemd services that download for the step, e.g. `"snapd.service"`. Their downloads count for the step. |
| `order` | int, `50` | Lower runs first. Ties run in id order. |
| `default` | bool, `true` | Selected on the first run when it applies. |
| `contract` | int, `1` | The version of this contract. Leave it out. |

Every key is optional, and so is the file. An unknown key gives a warning, so a typo does not stay hidden. A wrong type makes the step "broken". There is no `name`: the folder name is the name.

The built-in steps use these orders: system packages 10, snap 20, Flatpak 30, firmware 35, Rust 40, Python tools 50, npm 52, Claude Code 60, gh 70, editors 80, containers 85, docs 90.

## check

Optional. Without it, the step applies when `needs` is met.

- **Exit code 0**: the step applies here. Anything else: "not in use", e.g. `flatpak-user` without a user remote.
- **Must be quick and change nothing.** After 5 seconds it is stopped. No sudo.
- stdin is `/dev/null`, and the output is thrown away.

## update

- **Exit code 0** means success, anything else is a failure. A failure doesn't stop the other steps.
- **Output** goes to a terminal, so progress bars work. The last lines of a failed step show up in the overview, and the full output goes to `<step>.log` of the run.
- **stdin** is the terminal of hausmeister, so a prompt works. Better to ask for nothing: you may not be there.
- **Handle the special cases of your tool.** E.g. `fwupdmgr` returns 2 for "nothing to do": `fwupd/update` turns that into 0.

It can tell hausmeister more by writing to these files:

| Write to | When | The overview shows |
| --- | --- | --- |
| `$HAUSMEISTER_REASON` | On failure: one line, why. | `Reason: ...` under the failure. Without it, hausmeister guesses, e.g. "command not found" for exit code 127. |
| `$HAUSMEISTER_NOTE` | Anytime: one line. | The line next to the step, e.g. "Firmware updates available. Run: fwupdmgr update". |
| `$HAUSMEISTER_REBOOT` | Create it when a reboot is needed. | "Reboot needed", and `--then reboot-if-needed` reboots. |

## Variables

`check` and `update` run in your home folder and get:

| Variable | Value |
| --- | --- |
| `SUDO` | Use it for every root command: `$SUDO dnf upgrade -y`. It is `sudo -n`, so it fails at once instead of asking. When hausmeister counts downloads, it is followed by `systemd-run --scope ... --`, so don't put options of sudo after it. |
| `HAUSMEISTER_DISTRO` | `fedora`, `fedora-atomic`, `ubuntu`, or the `ID` from `/etc/os-release`. |
| `HAUSMEISTER_VERSION_ID` | `VERSION_ID` from `/etc/os-release`, e.g. `44` or `24.04`. |
| `HAUSMEISTER_STEP_DIR` | The step folder, for helper files. |
| `HAUSMEISTER_REASON`, `HAUSMEISTER_NOTE`, `HAUSMEISTER_REBOOT` | The files above. Only for `update`. |

## Rules

- **Start each bash script with these two lines.** A test checks it for the built-in steps.

  ```bash
  #!/usr/bin/env bash
  set -uo pipefail
  ```

  `-u` stops at a typo in a variable name. `pipefail` makes a failed command in a pipe fail the step. There is no `-e` on purpose: a step looks at exit codes itself, with `cmd || exit 1` or `rc=$?`.
- **Never upgrade to a new release.** No `dnf system-upgrade`, `rpm-ostree rebase`, `do-release-upgrade`, `--releasever`. A step that changes `VERSION_ID` fails.
- **Root only through `$SUDO`.** Tools of your user, like rustup or pipx, run as you.
- **Any language works.** It needs a shebang line and the executable bit.

## Try it by hand

```bash
export SUDO=sudo HAUSMEISTER_DISTRO=fedora HAUSMEISTER_VERSION_ID=44
export HAUSMEISTER_REASON=/tmp/reason HAUSMEISTER_NOTE=/tmp/note HAUSMEISTER_REBOOT=/tmp/reboot
./check && ./update; echo "exit code $?"
```

## A new built-in step

Besides the folder, add a row to the steps table in the [main README](../README.md), in run order, and to the table in [PLAN.md](../PLAN.md). Then run `python3 -m unittest discover -s tests` and `shellcheck steps/*/check steps/*/update`.
