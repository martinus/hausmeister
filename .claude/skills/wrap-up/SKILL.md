---
name: wrap-up
description: End a work session on hausmeister. Reflects on what cost time, lands the fixes in tests, scripts and the agent files (CLAUDE.md, steps/README.md, skills), trims those files against Anthropic's guidance, and leaves the repository clean and ready for /clear. Use when the user says wrap up, end the session, or runs /wrap-up.
argument-hint: "[what to look at most]"
disable-model-invocation: true
---

# Wrap up the session

Run these four parts in order. Make each fix yourself; ask only for a decision that is the user's. Write in the plain, short style of CLAUDE.md.

## 1. Find what cost time

Go through this session, and `git log` and `git diff` of its work. List each thing that cost time or tokens, with its cause:

- a command or test that failed, and why: a wrong assumption, a missing fact, a flaky test, a slow check
- files read more than once, or read in full to find one thing
- something the user had to correct, or explain twice
- review findings (/code-review, /simplify) that a rule or a test could have prevented
- work that was done and then undone

If `$ARGUMENTS` names a topic, look at it first. Skip one-off accidents with no lesson in them.

## 2. Land each fix where it holds best

For each cause, pick the first place that fits:

1. **A test or a check** that fails when it happens again, e.g. in `tests/test_architecture.py` or `tests/test_builtin_steps.py`. This holds without anyone reading anything.
2. **A script** in `scripts/` for a sequence that was typed by hand more than once. `scripts/check.sh` runs all checks of CI.
3. **A hook** in the project settings, .claude/settings.json, for what must happen every time. Ask the user before you add one.
4. **A line in an agent file**, only for a fact that Claude cannot see in the code: where something goes, why it is the way it is, what is easy to break. CLAUDE.md for what every session needs, steps/README.md for step authors, docs/design.md for design decisions and their reasons.
5. **A skill** in `.claude/skills/` for a procedure of several steps that comes back.

Then run `scripts/check.sh` until it passes.

## 3. Trim the agent files

Run `${CLAUDE_SKILL_DIR}/scripts/agent_files_report.py`. It reports what a program can check: the length, names of files and functions that no longer exist, shouting, and AGENTS.md. Fix each point.

Then read CLAUDE.md and steps/README.md against Anthropic's guidance (https://code.claude.com/docs/en/memory.md, https://code.claude.com/docs/en/best-practices.md):

- At most 200 lines per CLAUDE.md, less is better: each line costs attention in every session.
- Keep only what Claude needs in every session and cannot work out from the code: commands, where things go, conventions, decisions, traps. Cut what the code, a docstring or a test already says.
- Be concrete: `scripts/check.sh`, not "test your changes".
- Plain words, no shouted words in capitals: emphasis makes Claude over-apply a rule. If a rule is still missed, it belongs in a test or a hook.
- A procedure of many steps belongs in a skill, not in CLAUDE.md.
- No duplicates: say each thing in one file, and point to it from the others.

A skill: `description` says first what it does and when to use it. The body stays under 500 lines, with the most important part first.

## 4. Leave the repository ready for /clear

- `scripts/check.sh` passes.
- All work is committed, with a commit message that says why. When the user works with pull requests: on a branch, pushed, and the pull request opened or updated.
- Nothing is left behind: no temporary files in the repository, no processes started by the session.
- What is not done is written down where the next session finds it: in the pull request, or with the `/handoff` skill if the user has it. Never only in the conversation: `/clear` loses it.

## Report

End with a short report:

- what cost time, and the fix for each, with the file it went into
- what you skipped, and why
- the state: checks, branch, pull request, open work

Then tell the user that the repository is ready for `/clear`.
