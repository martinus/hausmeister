"""hausmeister updates the system and your tools with one command.

The modules form layers: each one imports only the modules listed before it
in LAYERS. tests/test_architecture.py checks this, and CLAUDE.md says what
each module is for and where new code goes.
"""

# Lowest layer first. A new module goes into this list, at the lowest place
# where all of its imports are above it.
LAYERS = (
    "system",  # paths, messages, files, quiet subprocesses
    "term",  # colours and keys on the terminal
    "distro",  # /etc/os-release
    "steps",  # the step folder contract: about.toml, condition, environment
    "explain",  # hausmeister steps: the run order, and why a step does not run
    "config",  # config.toml: [general] and [select]
    "selfupdate",  # git fetch and checkout of the newest v* tag
    "tmux",  # start or attach the tmux session
    "sudo",  # sudo -v once, keep it alive
    "downloads",  # count the downloads with systemd IP accounting
    "runner",  # run the update files on a pty, one after the other
    "overview",  # the table and the notes at the end of a run
    "history",  # the run folders: logs, overview.txt, summary.txt
    "power",  # no sleep during the run, reboot, power off, the end menu
    "selection",  # the checkbox UI to choose the steps
    "update",  # one `hausmeister update` run from start to end
    "cli",  # argparse and main()
)
