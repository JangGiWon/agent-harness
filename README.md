# agent-harness

A small harness for coding agents. Claude Code and Codex get the same guards, the same check before they say "done", and a way to review each other's work. [한국어](README.ko.md)

**Less orchestration. More autonomy. Verified results.** Plain code, no extra model calls for policy checks, no background process, no dependency beyond Python and git.

| Part | What it does |
|---|---|
| Command guard | Blocks `rm -rf /`, `git push --force`, `git reset --hard`, `git clean -f`, `git checkout -- .`, `DROP TABLE` and similar, and names the alternative |
| Secret guard | Blocks reading, writing or passing `.env`, `*.pem`, `*.key`, `id_rsa` and similar files |
| Project rules | Protected paths, denied commands, regex rules that block or ask, legacy encodings (EUC-KR etc.) kept |
| Completion check | At the end of a turn, sends the agent back once for newly skipped tests, stubs, deleted tests and credentials written in files |
| Verify | Runs your build/test command when the agent changed files. A failure sends it back, at most 3 times, and is then reported as `unverified` |
| `cross-review` skill | The other agent reviews the change, read-only, and returns structured findings |
| `harness-init` skill | Drafts the settings with you |

## Philosophy

A harness does not replace the model's intelligence. It helps the model use the intelligence it has.

- **The better models get, the less the harness should step in.** Rules and tools made for the limits of past models are not permanent features.
- **Every part is built to be removable.** Removing a feature is progress as much as adding one.
- **Flexible in how the work is done, strict in how the result is verified.** What the model can judge is left to the model. Only what must hold is enforced, by code, hooks and tests.
- **People define the purpose and the success criteria**, not the method.

The ideal harness is not the one with the most features. It is the one that steps in least and still gives results you can trust.

## Quick start

You need Python 3.6+, `git` and `sh`.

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

- Exit code 0: approved. 1: changes requested. 2: no review, with a `reason` (`not_installed`, `auth`, `rate_limit`, `network`, `timeout`, `bad_response`, `incomplete`, `too_large`, `consent`, `round_limit`, `state`, `internal`, ...) and what to do `next`. A failure is never reported as an approval.
- The reviewer gets the requirements, check results and diff, not the conversation. It can read the repository but not change it.
- **Consent.** A review sends code to the reviewer's provider. The script refuses until you agree (`--user-approved`) or list the reviewer in `"reviewers"` in `~/.agent-harness.json`. A project's `"reviewers"` can only narrow that; `[]` forbids it.
- **Limits.** At most 3 reviewer runs per base commit within 2 hours, 9 minutes each (`--timeout`), 300,000 characters of diff. A reviewer cannot start another review.
- Secret-named files are left out of the diff and known credential formats are redacted; both are reported. The Claude reviewer is also denied secret-named files. The Codex reviewer can read any file its read-only sandbox allows. It runs without your `config.toml`, so without your MCP servers and default model; pass `--model` to choose one.
- In Codex, the command needs network access, so Codex asks you to approve it. Its automatic approval mode (`--approve-for-me`) refuses unless you explicitly authorized sending the code.

## Settings

Two JSON files with the same keys. Lists add up, a `true` stays `true`, and other project values win over yours.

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
| `allow_paths` | Test data that looks like a secret |
| `keep_encoding` | Report files that were not UTF-8 and became UTF-8, or gained broken characters |
| `rules` | First match wins. `tools`: regex for the whole tool name. `pattern`: searched in the command, file path or input JSON. `effect`: `block` (default) or `ask` |
| `profile`, `reviewers` | See above |
| `session_start` | Text added to the agent's context when a session starts. Keep it short |
| `block_local_memory` | Block writes to Claude Code's local memory folder, for people who keep memory elsewhere |

The settings that apply are those of the file being changed, not of the folder the agent was opened in. An agent can create a first config but never change one. Check a config with `python3 guard/core.py <project folder>`.

## Claude Code and Codex differ

- **`ask`**: Claude Code shows a confirmation. Codex hooks cannot ask (Codex would run the command anyway), so there `ask` blocks and the agent tells you what to run.
- **Files**: Codex edits with `apply_patch`; every file in the patch is checked, and rules for `Edit` or `Write` apply to it. Codex reads files through the shell, so the secret guard sees the command's arguments.
- **Commit and push** are not blocked by default. Add the `commit-push` rule above (`harness-init` offers it).

## Limits

This prevents mistakes. It is not a security boundary, and it does not stop an agent that sets out to get around it. Keep the agents' own sandbox and permissions on.

- **A project's `.harness.json` is code.** Its `verify` runs in your shell. Read it before you use an agent in a repository you do not trust, as you would a Makefile.
- Shell commands are read by a small parser. It follows `sudo`, `env`, `bash -c`, `git -C` and the like. It does not see paths built from variables, or what `python -c`, `find -exec` or a script does. The end-of-turn check catches changes to protected paths made that way.
- The end-of-turn check covers the session's repository and those the agent wrote to or entered with `cd`. If you edit files while the agent works, your edits count as the agent's.
- Only well-known credential formats are recognized in file contents. A reviewer sees text that is not UTF-8 as replacement characters.
- If a hook crashes or Python is missing, the tool call goes through and you see a message.
- Turn state is kept in the system's temporary folder, readable only by you. The review count and last result are in `.git/agent-harness-review.json`.

| Environment | Status |
|---|---|
| Linux, WSL2 | Tested: Python 3.12, Claude Code 2.1.358, Codex 0.180.0 |
| SSH remote, Podman, Docker | Expected to work when agent, Python and git are on the same side. Not tested |
| macOS | Expected to work. Not tested |
| Windows (Git Bash) | Guard paths tested by simulation only. `verify` runs in Git Bash. Codex hooks and cross review not tested |

## Troubleshooting

| You see | Do |
|---|---|
| Nothing is blocked in Codex | Run `/hooks` and trust the agent-harness hooks |
| `no Python 3.6+ found: guards are OFF` | Install Python; on Windows, not the Microsoft Store stub |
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

A marketplace that distributes only skills, such as Agensi (checked December 2026), cannot install hooks. The guards, `verify` and profiles need the plugin installation above, and a listing must say so. It must also list Python 3.6+, git and a signed-in Codex or Claude Code CLI as requirements.

## Development

```bash
python3 -m unittest discover -s tests   # fake agents, no model calls
```

Add both a blocked and an allowed example for every new rule. `guard/core.py` decides, `guard/hook.py` talks to the agents, `skills/cross-review/scripts/review.py` runs reviews.

## License

[MIT](LICENSE). There are no third-party dependencies.
