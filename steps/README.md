# Writing a step

A step is a folder with a small script that updates one tool. The folder name is the name of the step, its id. hausmeister finds the folders, runs `condition` to see if the step applies, and runs `update` in a terminal of its own.

The steps are here, in a folder per phase: `steps/<NN_phase>/<id>/`, see [Order](#order).

```text
steps/
├── 01_prepare/
├── 02_system/
├── 03_tools/
│   └── micro/
│       ├── about.toml   # optional: what the step is, what it needs
│       ├── condition    # optional, executable: does the step apply here?
│       └── update       # required, executable: do the update
└── 04_cleanup/
```

## Quick start

A folder with an `update` script is a complete step. Put it in the folder of its phase, e.g. `steps/03_tools/micro/`, and make the script executable with `chmod +x update`:

```bash
#!/usr/bin/env bash
set -uo pipefail
micro -plugin update
```

Add an `about.toml` to say what it updates and what it needs:

```toml
description = "Plugins of the micro editor"
when_installed = "micro"
```

Run `hausmeister steps --select` to select it.

## about.toml

Every key is optional, and so is the file.

| Key | Type, default | Meaning |
| --- | --- | --- |
| `description` | string | One line: what the step updates. Shown in the selection list. |
| `when_installed` | string | Programs that must be in `PATH`. `"a b"`: all of them. `"a \| b"`: one of them. If one is missing, the step is "not installed", and the selection list says which. |
| `after` | string | Ids of steps that run before this one, if they run at all. |
| `sudo` | bool, `false` | `true` if `update` uses `$SUDO`. hausmeister asks for the password only when a selected step that applies has `sudo = true`. |
| `services` | string | systemd services that download for the step, e.g. `"snapd.service"`. Their downloads count for the step. |
| `preselect` | bool, `true` | Selected on the first run when it applies. |
| `contract` | int, `1` | The version of this contract. Leave it out. |

An unknown key gives a warning, so a typo does not stay hidden. A wrong type makes the step "broken".

## Order

The folder of a step says its phase. A run goes through the phase folders in the order of their names:

| Folder | For | Steps |
| --- | --- | --- |
| `01_prepare` | What must happen before any update: a btrfs snapshot, mounting a backup disk | `btrfs-snapshot` |
| `02_system` | The system itself: the packages of the distribution, the system image, firmware | `apt`, `dnf`, `rpm-ostree`, `fwupd` |
| `03_tools` | Everything you use | the others |
| `04_cleanup` | What comes after all updates: old kernels, caches, unused runtimes | `flatpak-system-unused`, `flatpak-user-unused` |

A phase folder is two digits, `_`, and the name of the phase in lower case. A folder with another name is no phase, and its steps don't run: a test checks the names. A new phase is a new folder: renumber the others so that it comes in the right place. A step id is unique over all phases, because `[select]` and `after` only know the id.

Within a phase, the steps run in id order, unless `after` says otherwise. `after` only orders: if the other step is not installed, not selected or does not apply, this step still runs. Like `After=` in systemd, it does not pull the other step in.

```toml
# steps/03_tools/cargo/about.toml: the new toolchain first
after = "rustup"
```

- A step in an earlier phase always runs before, without `after`.
- `after` on a step of a later phase can't hold: a warning, and it is ignored.
- Steps that wait for each other in a circle are "broken".

## condition

Optional. Without it, the step applies when `when_installed` is met.

- **Exit code 0**: the step applies here. Anything else: "not in use", e.g. `flatpak-user` without a user remote.
- **Must be quick and change nothing.** After 5 seconds it is stopped. No sudo.
- stdin is `/dev/null`, and the output is thrown away.
- It runs only when `when_installed` is met, so it can use those programs.

## update

- **Exit code 0** means success, anything else is a failure. A failure doesn't stop the other steps.
- **Output** goes to a terminal, so progress bars work. The last lines of a failed step show up in the overview, and the full output goes to `<step>.log` of the run.
- **stdin** is the terminal of hausmeister, so a prompt works. Better to ask for nothing: you may not be there.
- **Handle the special cases of your tool.** E.g. `fwupdmgr` returns 2 for "nothing to do": `02_system/fwupd/update` turns that into 0.

It can tell hausmeister more by writing to these files:

| Write to | When | The overview shows |
| --- | --- | --- |
| `$HAUSMEISTER_REASON` | On failure: one line, why. | `Reason: ...` under the failure. Without it, hausmeister guesses, e.g. "command not found" for exit code 127. |
| `$HAUSMEISTER_NOTE` | Anytime: one line. | The line next to the step, e.g. "Firmware updates available. Run: fwupdmgr update". |
| `$HAUSMEISTER_REBOOT` | Create it when a reboot is needed. | "Reboot needed", and `--then reboot-if-needed` reboots. |

## Variables

`condition` and `update` run in your home folder and get:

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
./condition && ./update; echo "exit code $?"
```

## A new step

Besides the folder, add a row to the steps table in the [main README](../README.md), in run order. Then run `scripts/check.sh`: the tests, and shellcheck for the scripts.
