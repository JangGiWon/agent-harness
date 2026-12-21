---
name: harness-init
description: >
  Set up agent-harness: the user's own settings (~/.agent-harness.json) on a PC that has none, and a
  repository's first .harness.json (verify command, protected paths, encoding, rules). Use when the user says
  "harness init", "하네스 설정", "하네스 붙여", /harness-init, after installing the plugin on a new PC, or after
  /init in a repository that has no .harness.json.
---

The harness lets an agent write `~/.agent-harness.json` and `.harness.json` only when they do not exist yet.
After that, only the user can change them. So get them right with the user before writing.

## User settings (`~/.agent-harness.json`)

Do this first, whether or not the repository already has a `.harness.json`. Skip it if the file exists.

1. Ask where the user keeps these settings, if anywhere (a notes vault, a dotfiles repository, a file from
   another PC). If they have them, read them from there and go to step 3.
2. Otherwise ask three questions:
   - Should the agent ask before `git commit` and `git push`? If yes, add a rule:
     `{"name": "commit-push", "tools": "Bash", "pattern": "\\bgit\\b[^;&|\\n]*\\b(commit|push)\\b", "effect": "ask", "message": "<their commit policy>"}`
   - Do they keep agent memory somewhere other than the agent's local memory folder? If yes,
     `"block_local_memory": true`, and ask where.
   - Is there something the agent should do at the start of every session (e.g. read a memory list)?
     That text goes in `"session_start"`. Keep it short: it is added to every session.
3. Show the draft. Write it only after the user agrees. If every answer was no, write nothing.
4. If the settings did not come from a place every PC can reach, suggest keeping a copy there, so the next PC
   reads it in step 1 instead of answering again.

## Repository settings (`.harness.json`)

1. Go to the repository root (`git rev-parse --show-toplevel`). If a `.harness.json` exists there or in any
   parent folder, stop: say where it is and that the user edits it.
2. Look at the project, briefly. Read what is there, do not guess:
   - `AGENTS.md`, `CLAUDE.md`, `README*`: build and test commands, "do not touch" folders and files, rules.
   - Build and test files: `Makefile`, `CMakeLists.txt`, `package.json`, `go.mod`, `pyproject.toml`, CI config.
   - Vendored, third-party and generated code (`third_party/`, `vendor/`, `node_modules/`, generated headers).
   - Source files that are not UTF-8: `git ls-files | xargs file --mime-encoding | grep -v -e utf-8 -e us-ascii -e binary`.
3. Draft the config. Leave a key out when there is nothing for it:
   - `verify`: it runs at the end of every turn that changes files under `verify_paths`, so decide from the
     project whether that is worth it. Include it when there is a build-and-test command a person runs before
     saying "done" and it finishes in a few minutes (prefer the fast test target; include the install step if
     tests link what the build installs). Leave it out when the build is slow, needs a machine or service this
     PC does not have, or the docs say people build by hand. Either way, say in step 4 which you chose and why.
   - `verify_timeout`: seconds, at most 840. `verify_paths`: the folders the build depends on (e.g. `["src/", "tests/"]`).
   - `protected_paths`: vendored, third-party and generated code, and folders the docs say not to touch.
   - `keep_encoding`: `true` if step 2 found non-UTF-8 source files.
   - `rules`: only for "do not do X" items found in the docs, one rule each:
     `{"name": "...", "tools": "Edit|Write|MultiEdit" or "Bash", "pattern": "<regex>", "message": "<what to do instead>"}`.
     Add `"effect": "ask"` when the user should confirm rather than be blocked.
   - `deny_commands`: only commands the docs forbid. `allow_paths`: test keys or certificates that look like secrets.
4. Show the draft to the user with one line per key on why it is there, and what you did not find (no test
   command, unsure folders). Ask: write it as is, and commit it or keep it local to this PC? Wait for the answer.
5. Write `.harness.json` at the repository root. If it stays local, add `.harness.json` to `.git/info/exclude`.
6. If you wrote a `verify`, run it once. Report whether it passed and how long it took; if it slows every turn,
   suggest leaving it out. If it fails, tell the user; do not change the config yourself (you can't), suggest
   the line to change.
7. If the repository has no `AGENTS.md`, offer the short one from this plugin's `templates/AGENTS.md`.
