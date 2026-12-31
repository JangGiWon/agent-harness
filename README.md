# agent-harness

[![CI](https://github.com/JangGiWon/agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JangGiWon/agent-harness/actions/workflows/ci.yml)

A small harness for coding agents. Claude Code and Codex get the same guards, the same check before they say "done", and a way to review each other's work. [한국어](README.ko.md)

**Less orchestration. More autonomy. Verified results.** Plain code, no extra model calls for policy checks, no background process, no dependency beyond Python and git.

| Part | What it does |
|---|---|
| Command guard | Blocks `rm -rf /`, `git push --force`, `git reset --hard`, `git clean -f`, `git checkout -- .`, `git restore <file>`, `DROP TABLE` and similar, and names the alternative |
| Secret guard | Blocks reading, writing or passing `.env`, `*.pem`, `*.key`, `id_rsa` and similar files |
| Project rules | Protected paths, denied commands, regex rules that block or ask, legacy encodings (EUC-KR etc.) kept |
| Completion check | At the end of a turn, sends the agent back once for newly skipped tests, stubs, deleted tests and credentials written in files |
| Verify | Runs your build/test command when the agent changed files. A failure sends it back, at most 3 times, and is then reported as `unverified` |
| `cross-review` skill | The other agent reviews the change, read-only, and returns structured findings |
| `harness-init` skill | Drafts the settings with you |
| `harness-memory` skill | Off by default. Lessons from earlier sessions, shared by both agents |

## Philosophy

A harness does not replace the model's intelligence. It helps the model use the intelligence it has.

- **The better models get, the less the harness should step in.** Rules and tools made for the limits of past models are not permanent features.
- **Every part is built to be removable.** Removing a feature is progress as much as adding one.
- **Flexible in how the work is done, strict in how the result is verified.** What the model can judge is left to the model. Only what must hold is enforced, by code, hooks and tests.
- **People define the purpose and the success criteria**, not the method.

The ideal harness is not the one with the most features. It is the one that steps in least and still gives results you can trust.

## Quick start

You need Python 3.6+ (3.8+ on Windows), `git` and `sh`.

**Claude Code**

```
/plugin marketplace add JangGiWon/agent-harness
/plugin install agent-harness@agent-harness
```

**Codex**

```bash
codex plugin marketplace add JangGiWon/agent-harness
codex plugin add agent-harness@agent-harness
```

Then start Codex and trust the hooks with `/hooks`. **Until you do, Codex skips them and no guard is active.** Codex asks again after an update.

Each agent works without the other. Only a cross review needs both CLIs, signed in. The command and secret guards work at once; for the rest, ask the agent to run the `harness-init` skill in your project.

| | Claude Code | Codex |
|---|---|---|
| Update | `/plugin marketplace update agent-harness` | `codex plugin marketplace upgrade agent-harness`, then `codex plugin add agent-harness@agent-harness` |
| Remove | `/plugin uninstall agent-harness@agent-harness` | `codex plugin remove agent-harness@agent-harness` |

Installing twice is safe. Removing leaves your `~/.agent-harness.json` and `.harness.json` files alone.

## Profiles

Set `"profile"` in a config file, or for one session: `AGENT_HARNESS_PROFILE=strict claude`.

| Profile | Guards and completion check | `verify` | Cross review |
|---|---|---|---|
| `lightweight` | yes | no | when you or the agent choose |
| `standard` (default) | yes | yes | when you or the agent choose |
| `strict` | yes | yes | asked for once before finishing; the result says whether exactly the final content was reviewed |

## Cross review

Say "cross review" to either agent, or run the script yourself:

```bash
# Claude Code wrote it, Codex reviews
python3 skills/cross-review/scripts/review.py --reviewer codex --requirements "average([]) returns 0"
# Codex wrote it, Claude Code reviews
python3 skills/cross-review/scripts/review.py --reviewer claude --requirements "average([]) returns 0"
```

```json
{
  "status": "changes_requested",
  "findings": [{
    "severity": "high", "file": "stats.py", "line": 2,
    "problem": "Using len(xs) - 1 as the divisor produces incorrect means ...",
    "evidence": "average([2, 4]) returns 6.0 instead of 3.0 ...",
    "suggestion": "Restore `return sum(xs) / len(xs) if xs else 0`.",
    "verification": "confirmed"
  }],
  "not_checked": [], "reviewer": "codex", "run": "1/3", "not_sent": [], "redacted": 0
}
```

- Exit code 0: approved. 1: changes requested. 2: no review, with a `reason` (`not_installed`, `auth`, `rate_limit`, `network`, `timeout`, `bad_response`, `incomplete`, `too_large`, `consent`, `round_limit`, `changing`, `state`, `internal`, ...) and what to do `next`. A failure is never reported as an approval.
- The reviewer gets the requirements, check results and diff, not the conversation. It can read the repository but not change it.
- **Consent.** A review sends code to the reviewer's provider. The script refuses until you agree (`--user-approved`) or list the reviewer in `"reviewers"` in `~/.agent-harness.json`. A project's `"reviewers"` can only narrow that; `[]` forbids it.
- **Limits.** At most 3 reviewer runs per base commit within 2 hours, 9 minutes each (`--timeout`), 300,000 characters of diff. A reviewer cannot start another review.
- Secret-named files are left out of the diff and known credential formats are redacted; both are reported. The Claude reviewer is also denied secret-named files. The Codex reviewer can read any file its read-only sandbox allows. It runs without your `config.toml`, so without your MCP servers and default model; pass `--model` to choose one.
- In Codex, the command needs network access, so Codex asks you to approve it. Its automatic approval mode (`--approve-for-me`) refuses unless you explicitly authorized sending the code.

## Experience memory

Off by default. When it is on, a problem Claude Code solved today can help Codex next week, and the other way round.

```json
{"learning": {"enabled": true}}
```

Put it in `~/.agent-harness.json` or in a project's `.harness.json`. **Turning it on means that a note written with one agent is also sent to the other agent's model provider** when it is recalled there. Notes stay on your disk otherwise.

1. **Record.** The working agent writes a short lesson (problem, cause, solution) with the `harness-memory` skill. A session starts with one line telling it when: a failure that took real diagnosis, or your correction of a wrong assumption. No model is called for this, and no extra turn is forced.
2. **Verify.** A lesson starts as `UNVERIFIED`. When your `verify` passes at the end of the turn, the hook marks the lessons recorded in that turn. The agent cannot do this itself. Without a `verify` command, only `--user-said` (you confirmed it) lifts the label.
3. **Recall.** Your prompt, or the output of a failed `verify`, is matched with the notes by plain code. A match needs a shared file name, function or error code, or at least two words (three for `verify` output), not counting general ones like "build" or "error". At most 3 notes are added, each once per session. No match adds nothing.
4. **Report.** The agent reports whether a note worked. Notes that failed more often than they worked are no longer shown. A note whose `files` changed is shown with `RECHECK`.

Ask the agent in your own words ("remember this for the project", "what do you remember about the build", "forget number 12", "tidy the memory"), or run it yourself inside the repository:

```bash
python3 skills/harness-memory/scripts/memory.py list      # also: search TEXT, used, stats, curate, list archived
python3 skills/harness-memory/scripts/memory.py pin 12    # also: unpin, archive, restore, delete, worked, failed, edit
```

| `learning` key | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Everything below |
| `auto_capture` | `true` | The line at session start that asks the agent to record |
| `auto_recall` | `true` | Add pinned notes at session start and related notes to prompts and failed `verify` output |
| `max_recall` | `3` | Notes per prompt, at most 5 |
| `context_budget` | `1000` | Estimated tokens per prompt, at most 1500 |

- **Where.** One SQLite file per project in `~/.agent-harness/memory/` (`AGENT_HARNESS_MEMORY` overrides), readable only by you. The project is identified by its origin URL, not its path, so clones, worktrees and containers get the same ID; it is kept in `.git/agent-harness-project`. In a container, mount that folder or it is lost with the container. Do not write to it from Windows and Linux at the same time: file locks are unreliable across that boundary.
- **Projects do not see each other's notes.** `--global` stores one for all projects, when you ask for it.
- **Upkeep.** Repeated lessons are counted, not stored twice. Notes unused for 180 days, and those above 1,000, are archived; `restore` brings them back. Pinned notes stay. The oldest archived notes are deleted above 1,000.
- **Skills.** After a note worked in 3 sessions the agent may suggest a skill and show a draft. It writes no skill without your approval.
- **Not stored:** prompts, conversations, logs, diffs. Text that looks like a credential, connection string, e-mail address, phone or ID number, or an instruction to get around rules is refused. This recognizes known patterns only.
- **Claude Code asks before each note** unless you allow the command; `harness-init` offers the rule.
- **Codex's sandbox** cannot write there, so the note waits in the temporary folder and the Stop hook stores it.
- **Turn off:** remove `learning`. **Remove:** delete `skills/harness-memory/` and `~/.agent-harness/memory/`; the rest works without them.

Not done automatically: noticing a build the agent ran and fixed by itself (Codex hooks do not report exit codes, so this relies on the agent), and merging similar notes (`curate` lists them, you decide).

## Settings

Two JSON files with the same keys. Lists add up, a `true` stays `true`, and the stricter `profile` applies, so a project cannot lower yours. A project's `allow_paths` open only `*.pem`, `*.key`, `*.p12` and `*.pfx` files inside that project; anything else, such as `.env` or `id_rsa`, needs yours. Other project values win over yours.

| File | For |
|---|---|
| `~/.agent-harness.json` | Your own policy, for every project |
| `.harness.json` in the project root | That project's rules |

```json
{
  "profile": "standard",
  "verify": "make && make test",
  "verify_paths": ["src/", "tests/", "Makefile"],
  "protected_paths": ["vendor/", "third_party/"],
  "allow_paths": ["tests/certs/*.pem"],
  "rules": [
    {"name": "commit-push", "tools": "Bash", "pattern": "\\bgit\\b[^;&|\\n]*\\b(commit|push)\\b", "effect": "ask",
     "message": "The user commits and pushes."},
    {"name": "generated", "tools": "Edit|Write", "pattern": "include/generated\\.h$",
     "message": "Generated file. Change the generator in gen/ and run it."}
  ]
}
```

| Key | Meaning |
|---|---|
| `verify` | Command run in the project root at the end of a turn that changed files. Nothing runs unless you set it |
| `verify_timeout` | Seconds, default 600, at most 840 |
| `verify_paths` | Run `verify` only when one of these paths or globs changed |
| `protected_paths` | Paths or globs the agent may not change |
| `deny_commands` | Command prefixes to block, e.g. `"git push"` |
| `allow_paths` | Test data that looks like a secret. In `.harness.json`: only certificates and keys inside the project |
| `keep_encoding` | Report files that were not UTF-8 and became UTF-8 or got UTF-8 text added, or gained broken characters |
| `rules` | A matching `block` wins over a matching `ask`, whatever the order. `tools`: regex for the whole tool name. `pattern`: searched in the command, file path or input JSON. `effect`: `block` (default) or `ask` |
| `profile`, `reviewers` | See above |
| `session_start` | Text added to the agent's context when a session starts. Keep it short |
| `block_local_memory` | Block writes to Claude Code's local memory folder, for people who keep memory elsewhere |
| `learning` | See Experience memory |

The settings that apply are those of the file being changed, not of the folder the agent was opened in. A shell command must pass the settings of every project it works in or writes to. An agent can create a first config but never change one. Check a config with `python3 guard/core.py <project folder>`.

## Claude Code and Codex differ

- **`ask`**: Claude Code shows a confirmation. Codex hooks cannot ask (Codex would run the command anyway), so there `ask` blocks and the agent tells you what to run.
- **Files**: Codex edits with `apply_patch`; every file in the patch is checked, and rules for `Edit` or `Write` apply to it. Codex reads files through the shell, so the secret guard sees the command's arguments.
- **Commit and push** are not blocked by default. Add the `commit-push` rule above (`harness-init` offers it).

## Limits

This prevents mistakes. It is not a security boundary, and it does not stop an agent that sets out to get around it. Keep the agents' own sandbox and permissions on.

- **A project's `.harness.json` is code.** Its `verify` runs in your shell. Read it before you use an agent in a repository you do not trust, as you would a Makefile. Its `allow_paths` can also open a real `*.pem` or `*.key` kept inside the project.
- Shell commands are read by a small parser. It follows `sudo`, `env`, `bash -c` (also `bash -lc`), `git -C`, shell keywords (`if ...; then`, `do`, `{`) and the like. It does not see paths built from variables, or what `python -c`, `find -exec` or a script does. The end-of-turn check catches changes to protected paths made that way.
- The end-of-turn check covers the session's repository and those the agent wrote to or entered with `cd`. It sees what changed during the turn, not who changed it: an edit you or another agent makes meanwhile is checked too, and the agent is told to leave it alone. A turn that only read or searched is not checked. Two agents that work at the same time are best given a git worktree each.
- Only well-known credential formats are recognized in file contents. A reviewer sees text that is not UTF-8 as replacement characters.
- If a hook crashes or Python is missing, the tool call goes through and you see a message.
- Turn state is kept in the system's temporary folder, readable only by you. The review count and last result are in `.git/agent-harness-review.json`.

| Environment | Automated tests (CI, no login or model calls) | Used with the real agents |
|---|---|---|
| Linux, WSL2 | Pass on Ubuntu 24.04 with Python 3.8 to 3.15, and in containers with 3.6 and 3.7. WSL2 is not in CI | Python 3.12, Claude Code 2.1.358, Codex 0.180.0 |
| SSH remote, Podman, Docker | Not in CI | Not tested. Expected to work when agent, Python and git are on the same side |
| macOS | Pass with Python 3.8 and 3.15 | Not tested. Expected to work |
| Windows (Git Bash) | Pass with Python 3.8 and 3.15, except the tests that need Unix features, which are skipped. `verify` runs in Git Bash | Not tested |

## Troubleshooting

| You see | Do |
|---|---|
| Nothing is blocked in Codex | Run `/hooks` and trust the agent-harness hooks |
| `no Python 3.6+ (Windows: 3.8+) found: guards are OFF` | Install Python; on Windows, not the Microsoft Store stub |
| `config problem, fix it` | Run `python3 guard/core.py <project folder>`. The valid parts still apply |
| `unverified: ... still failing` | `verify` failed 3 times. Run it yourself to see the cause |
| `unverified: no independent review` | Strict profile, and the final content was not reviewed. Ask for a cross review |
| Review `failed` | Follow `next` in its output |
| `internal error` | The guards were skipped for that call. Please open an issue with the message |

## Skill marketplaces

`cross-review` works on its own: one `SKILL.md` and one script. After committing, package it with

```bash
git archive --format=zip --prefix=cross-review/ -o cross-review.zip HEAD:skills/cross-review
```

A marketplace that distributes only skills, such as Agensi (checked December 2026), cannot install hooks. The guards, `verify` and profiles need the plugin installation above, and a listing must say so. It must also list Python 3.6+ (3.8+ on Windows), git and a signed-in Codex or Claude Code CLI as requirements.

## Development

```bash
python3 -m unittest discover -s tests   # fake agents, no model calls
```

Add both a blocked and an allowed example for every new rule. `guard/core.py` decides, `guard/hook.py` talks to the agents, `skills/cross-review/scripts/review.py` runs reviews, `skills/harness-memory/scripts/memory.py` keeps the lessons.

## License

[MIT](LICENSE). There are no third-party dependencies.
