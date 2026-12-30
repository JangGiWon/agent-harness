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
2. Otherwise ask five questions:
   - Should the agent ask before `git commit` and `git push`? If yes, add a rule:
     `{"name": "commit-push", "tools": "Bash", "pattern": "\\bgit\\b[^;&|\\n]*\\b(commit|push)\\b", "effect": "ask", "message": "<their commit policy>"}`
   - Do they keep agent memory somewhere other than the agent's local memory folder? If yes,
     `"block_local_memory": true`, and ask where.
   - Is there something the agent should do at the start of every session (e.g. read a memory list)?
     That text goes in `"session_start"`. Keep it short: it is added to every session.
   - May another vendor's agent review their code? A cross review sends the diff and the files it reads to that
     provider. List the ones they accept: `"reviewers": ["codex", "claude"]`. Without it, each review needs their approval.
   - Should Claude Code and Codex remember lessons from earlier sessions in a repository and share them? Notes stay on this PC,
     but a recalled note goes to the provider of the agent that recalls it. If yes, `"learning": {"enabled": true}`.
     In a container, `~/.agent-harness/` must be on a mounted volume, or the notes are lost with the container.
3. Show the draft. Write it only after the user agrees. If every answer was no, write nothing.
4. If the settings did not come from a place every PC can reach, suggest keeping a copy there, so the next PC
   reads it in step 1 instead of answering again.
5. Claude Code only: offer the same policy as Claude Code's own permission rules in `~/.claude/settings.json`. They keep working
   when the hook is off (no Python, a hook error) and Claude Code maintains their parsing; the harness rules stay
   for what they miss (`git -c x=y push`, `sudo git push`). Merge into `permissions`, keep what is there:
   - commit asks: `"ask": ["Bash(git commit)", "Bash(git commit *)"]`; push blocked: `"deny": ["Bash(git push)", "Bash(git push *)"]`
   - secrets that are never test data: `"Read(//**/.env)"`, `"Read(//**/id_rsa)"`, `"Read(//**/id_dsa)"`,
     `"Read(//**/id_ecdsa)"`, `"Read(//**/id_ed25519)"`, `"Read(//**/.netrc)"`, `"Read(//**/.pgpass)"`, `"Read(~/.codex/auth.json)"`.
     Not `*.pem` or `*.key`: deny beats allow, so a test certificate could not be let through.
   - with `block_local_memory`: `"Edit(~/.claude/projects/*/memory/**)"` in `deny`.
   - with `learning`: `"allow": ["Bash(python3 <plugin folder>/skills/harness-memory/scripts/memory.py *)"]`, or each note
     asks for approval. Use the folder this skill is in, with the version replaced by `*`. It also lets the agent edit and
     delete notes without asking; say so.
   Show the lines first; editing this file asks the user.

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
   - `profile`: leave out for `standard`. `strict` when a mistake here is costly (money, auth, data migration): it also
     asks for a cross review before finishing. `lightweight` when `verify` should not run.
   - `rules`: only for "do not do X" items found in the docs, one rule each:
     `{"name": "...", "tools": "Edit|Write|MultiEdit" or "Bash", "pattern": "<regex>", "message": "<what to do instead>"}`.
     Add `"effect": "ask"` when the user should confirm rather than be blocked.
   - `deny_commands`: only commands the docs forbid. `allow_paths`: test keys or certificates that look like secrets
     (`*.pem`, `*.key`, `*.p12`, `*.pfx` inside the project; other files only work in `~/.agent-harness.json`).
4. Show the draft to the user with one line per key on why it is there, and what you did not find (no test
   command, unsure folders). Ask: write it as is, and commit it or keep it local to this PC? Wait for the answer.
5. Write `.harness.json` at the repository root. If it stays local, add `.harness.json` to `.git/info/exclude`.
   In Claude Code, also offer the protected paths and the project's key files as Claude Code deny rules in
   `.claude/settings.local.json` (not committed; add it to `.git/info/exclude` if `.gitignore` does not cover it):
   `"Edit(<folder>/**)"` per protected path, `"Read(**/<key file>)"` per key file. They hold without the hook.
6. If you wrote a `verify`, run it once. Report whether it passed and how long it took; if it slows every turn,
   suggest leaving it out. If it fails, tell the user; do not change the config yourself (you can't), suggest
   the line to change.
7. If the repository has no `AGENTS.md`, offer the short one from this plugin's `templates/AGENTS.md`.
