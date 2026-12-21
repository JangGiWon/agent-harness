"""Claude Code hook adapter: reads the hook JSON on stdin, asks core.py, blocks with exit 2.

usage: claude_hook.py pre    (PreToolUse, every tool: built-in guards, then .harness.json rules)
       claude_hook.py post   (PostToolUse: Edit, Write, MultiEdit; encoding check)
       claude_hook.py start  (SessionStart: add the configured session_start text to the agent's context)
       claude_hook.py prompt (UserPromptSubmit: remember the work tree at the start of the turn)
       claude_hook.py stop   (Stop: completion check and verify, only if the agent changed the tree this turn)
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402


def file_path(tool_input):
    return core.slash(tool_input.get("file_path") or tool_input.get("notebook_path") or "")


def target(event, cwd):
    """(file the tool acts on, whether it writes it). Its project's .harness.json applies, not the one
    around cwd: the session may be opened in home while the file is in a repo. A shell command: its first write."""
    tool, ti = event.get("tool_name", ""), event.get("tool_input") or {}
    if tool == "Bash":
        w = core.bash_writes(ti.get("command", ""), cwd)
        return (w[0], True) if w else (None, False)
    p = file_path(ti) or (core.slash(ti.get("path") or "") if tool == "Grep" else "")
    return (core.full(os.path.join(cwd, p)), tool in core.FILE_TOOLS) if p else (None, False)


def pre(event, root, config):
    """Returns (effect, message): effect is 'block' or 'ask'; (None, None) allows.
    Order: built-in blocks, then asks for the agent's own config, then .harness.json rules."""
    tool, ti = event.get("tool_name", ""), event.get("tool_input", {})
    cwd = event.get("cwd") or os.getcwd()
    if tool == "Bash":
        command = ti.get("command", "")
        writes = core.bash_writes(command, cwd)
        why = core.check_command(command, config, cwd)
        for p in writes:
            why = why or core.check_write(p, root, config)
        if why:
            return "block", why
        for p in writes:
            why = core.check_agent_config(p)
            if why:
                return "ask", why
        hit = core.check_rules(tool, core._strip_heredocs(command), config)  # heredoc text is data (a file, a script)
        for words, _, _ in core._segments(command):  # without wrappers and git options: `git -c a=b push` is `git push`
            hit = hit or core.check_rules(tool, " ".join(words), config)
        for p in writes:
            hit = hit or core.check_rules_file(p, config)
        return hit or (None, None)
    path = file_path(ti) or (core.slash(ti.get("path") or "") if tool == "Grep" else "")
    if path:
        if tool in ("Read", "Grep"):
            why = core.check_secret(path, config)
        elif tool in core.FILE_TOOLS:
            why = core.check_write(path, root, config)
        else:
            why = None
        if why:
            return "block", why
        if tool in core.FILE_TOOLS:
            why = core.check_agent_config(path)
            if why:
                return "ask", why
    subject = file_path(ti) or json.dumps(ti, ensure_ascii=False)[:20000]
    return core.check_rules(tool, subject, config) or (None, None)


def post(event, root, config):
    path = file_path(event.get("tool_input", {}))
    if not (config.get("keep_encoding") and root and path and os.path.isfile(path)):
        return None
    rel = core.slash(os.path.relpath(os.path.abspath(path), root))
    r = subprocess.run(["git", "-C", root, "show", "HEAD:" + rel], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    old = r.stdout if r.returncode == 0 else None
    with open(path, "rb") as f:
        return core.check_encoding(old, f.read())


MAX_VERIFY_BLOCKS = 3  # then let the agent stop and tell the user, instead of looping forever
HOOK_TIMEOUT = 900    # Stop hook timeout in hooks.json; verify must end before it
MAX_SCAN = 1000000    # bytes: larger files are skipped by the completion check


def git(root, *args, raw=False):
    # quotepath=off: git would print a Korean file name as "\354\227...", which is no path on disk
    r = subprocess.run(["git", "-C", root, "-c", "core.quotepath=off"] + list(args),
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        return None
    return r.stdout if raw else r.stdout.decode("utf-8", "replace")


def lines_of(out):
    return [p for p in (out or "").splitlines() if p]


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except (OSError, UnicodeError):
        return None


def as_text(b):
    if b is None or len(b) > MAX_SCAN or b"\0" in b[:8000]:  # skip missing, huge and binary files
        return ""
    return b.decode("utf-8", "replace")


def file_hash(path):
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except (OSError, UnicodeError):
        return "missing"
    return h.hexdigest()


def toplevel(d):
    while d and not os.path.isdir(d) and os.path.dirname(d) != d:  # a Write into a folder not made yet
        d = os.path.dirname(d)
    out = git(d or ".", "rev-parse", "--show-toplevel")
    return core.slash(out.strip()) if out else None


def dirty(top, base):
    """{path: content hash} of files that differ from commit base, untracked files included."""
    names = set(lines_of(git(top, "diff", base, "--name-only")))
    names |= set(lines_of(git(top, "ls-files", "--others", "--exclude-standard")))
    return {p: file_hash(os.path.join(top, p)) for p in names}


def state_file(event):
    return os.path.join(tempfile.gettempdir(), "agent-harness-{}.json".format(event.get("session_id", "x")))


def load_state(event):
    try:
        with open(state_file(event), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(event, state):
    with open(state_file(event), "w", encoding="utf-8") as f:
        json.dump(state, f)


def baseline(top):
    head = git(top, "rev-parse", "HEAD")
    return head and {"head": head.strip(), "dirty": dirty(top, "HEAD")}


def prompt(event, cwd):
    """UserPromptSubmit: remember HEAD and the files the user had already changed, as the turn's baseline.
    Other repos get theirs on the agent's first write there (note_repo)."""
    state = load_state(event)
    top = toplevel(cwd)
    base = top and baseline(top)
    state["turns"] = {top: base} if base else {}
    save_state(event, state)


def note_repo(event, folder):
    """PreToolUse of a write, or of a shell command run in folder: the session may have been opened outside
    the repo (e.g. in home), so that repo gets its baseline now, before the tool runs, and Stop checks it too."""
    state = load_state(event)
    turns = state.get("turns")
    if turns is None or any(core._rel(core.full(folder), t) for t in turns):
        return  # no prompt seen (Stop falls back to cwd's repo), or the repo is already known
    top = toplevel(core.full(folder))
    base = top and baseline(top)
    if base:
        turns[top] = base
        save_state(event, state)


def agent_changes(top, turn):
    """(base commit, files the agent changed this turn). Without a baseline: HEAD and every uncommitted file."""
    head = git(top, "rev-parse", "HEAD")
    if not head:
        return None, set()
    base = turn.get("head")
    if not base or git(top, "cat-file", "-e", base + "^{commit}") is None:
        return head.strip(), set(dirty(top, "HEAD"))
    start, now = turn.get("dirty", {}), dirty(top, base)
    changed = {p for p, h in now.items() if start.get(p) != h}         # new or changed since the turn began
    changed |= {p for p in start if p not in now}                       # the agent reverted the user's change
    return base, changed


def stop_all(event, cwd):
    """Stop: check every repo the agent wrote this turn, each with its own .harness.json.
    Returns (block_reason, user_message, config errors)."""
    state = load_state(event)
    here = toplevel(cwd)
    tops = list(state["turns"]) if "turns" in state else [here]
    why, msgs, errors = None, [], []
    for top in filter(None, tops):
        root, config, errs = core.find_config(cwd if top == here else top)
        errors += errs
        why, msg = stop(event, state, top, root, config)
        msgs += [msg] if msg else []
        if why:
            break
    return why, " | ".join(msgs) or None, list(dict.fromkeys(errors))


def stop(event, state, top, root, config):
    """Returns (block_reason, user_message). Either may be None."""
    base, changed = agent_changes(top, state.get("turns", {}).get(top, {}))
    if not changed:
        return None, None  # the agent changed nothing this turn: a question, or only the user's own edits
    sig = hashlib.sha1(json.dumps([base] + sorted((p, file_hash(os.path.join(top, p))) for p in changed)).encode()).hexdigest()
    checks = state.setdefault("checks", {})
    check = checks.get(top, {})
    if check.get("sig") == sig and check.get("done"):
        return None, None  # already checked this exact result
    if check.get("sig") != sig:
        check = {"sig": sig, "fails": 0, "warned": False}
    checks[top] = check

    def save():
        save_state(event, state)

    files = sorted(changed)
    in_base = set(lines_of(git(top, "ls-tree", "-r", "--name-only", base, "--", *files))) if files else set()
    added = core.parse_added(git(top, "diff", base, "--unified=0", "--no-color", "--", *sorted(in_base)) or "") if in_base else {}
    deleted = []
    for p in files:
        cur = read_bytes(os.path.join(top, p))
        if cur is None:
            deleted.append(p)
        elif p not in in_base:
            added[p] = as_text(cur).splitlines()  # new file: every line is added
    soft = core.completion_issues(added, deleted)
    hard = []
    if config.get("keep_encoding"):
        for p in sorted(in_base):
            cur = read_bytes(os.path.join(top, p))
            why = cur is not None and core.check_encoding(git(top, "show", "{}:{}".format(base, p), raw=True), cur)
            if why:
                hard.append("{}: {}".format(p, why))

    if soft and not check["warned"]:
        check["warned"] = True
        save()
        return ("Completion check: " + "; ".join(soft[:10]) +
                ". Finish the work instead. If it is truly intended, tell the user why in your reply."), None
    note = (" (completion check warnings left in place: " + "; ".join(soft[:5]) + ")") if soft else ""

    def fail(what, detail):
        check["fails"] += 1
        if check["fails"] > MAX_VERIFY_BLOCKS:
            check["done"] = True
            save()
            return None, "[agent-harness] unverified: {} still failing after {} tries".format(what, MAX_VERIFY_BLOCKS) + note
        save()
        return "{} (try {}/{}). {}".format(what, check["fails"], MAX_VERIFY_BLOCKS, detail), None

    # PreToolUse cannot see every write (patch, git apply, scripts), so protected paths are checked again here
    prot = [p for p in files if root and core.in_paths(core._rel(core.full(os.path.join(top, p)), core.full(root)) or "",
                                                        config.get("protected_paths", []))]
    if prot:
        return fail("Protected path changed", "Restore {} (git diff shows the change): .harness.json protected_paths.".format(", ".join(prot[:5])))
    if hard:
        return fail("Encoding damaged", "; ".join(hard[:5]))
    cmd = config.get("verify")
    if not cmd:
        check["done"] = True
        save()
        return None, ("[agent-harness]" + note) if note else None  # no verify is a choice: the user builds
    scope = config.get("verify_paths")
    if scope and not any(core.in_paths(core._rel(core.full(os.path.join(top, p)), core.full(root)) or "", scope) for p in files):
        check["done"] = True
        save()
        return None, None  # nothing the build depends on changed (docs, notes)
    timeout = min(config.get("verify_timeout", 600), HOOK_TIMEOUT - 60)
    try:
        r = subprocess.run(shell_argv(cmd), cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        ok, out = r.returncode == 0, r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        ok, out = False, "timed out after {}s".format(timeout)
    if ok:
        check["done"] = True
        save()
        return None, "[agent-harness] verified: `{}` passed".format(cmd) + note
    return fail("Verify failed: `{}`".format(cmd),
                "Fix the cause, not the test. Last output:\n" + "\n".join(out.splitlines()[-40:]))


def shell_argv(cmd):
    """Run verify with bash like the agent's own shell. On Windows that is Git Bash, not cmd.exe
    (and not System32\\bash.exe, which starts WSL)."""
    if not core.WINDOWS:
        return ["/bin/sh", "-c", cmd]
    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")]
    git_exe = shutil.which("git")
    if git_exe:  # <Git>/cmd/git.exe -> <Git>/bin/bash.exe
        cands.append(os.path.join(os.path.dirname(os.path.dirname(git_exe)), "bin", "bash.exe"))
    cands += [r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash") or ""]
    for c in cands:
        if c and os.path.isfile(c) and "system32" not in c.lower():
            return [c, "-c", cmd]
    return ["cmd", "/c", cmd]


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))  # not the locale codec (CP949 on Korean Windows)
        cwd = event.get("cwd") or os.getcwd()
        path, writes = target(event, cwd)
        root, config, errors = core.find_config(path or cwd)  # a file or folder: find_config walks up from it
        msg, why, effect, context = None, None, "block", None
        if mode == "start":
            context = config.get("session_start", "").strip() or None
            if not os.path.isfile(core.user_config_path()):  # a new PC: the user's own settings are not here yet
                msg = "[agent-harness] no {} on this PC: run /harness-init to bring in your settings".format(core.user_config_path())
        elif mode == "prompt":
            prompt(event, cwd)
        elif mode == "stop":
            why, msg, errors = stop_all(event, cwd)
        elif mode == "pre":
            effect, why = pre(event, root, config)
            folders = [os.path.dirname(core.full(path))] if writes else []
            if event.get("tool_name") == "Bash":  # python -c, patch, make: writes PreToolUse cannot see
                folders += core.bash_dirs(event.get("tool_input", {}).get("command", ""), cwd)
            for f in folders:
                note_repo(event, f)
        else:
            why = post(event, root, config)
    except Exception as e:  # a harness bug must not stop the agent, but must be seen
        print(json.dumps({"systemMessage": "[agent-harness] internal error in '{}' hook, guards skipped: {!r}".format(mode, e)}))
        return
    if errors:  # bad config: the valid parts and built-in guards still apply
        msg = "[agent-harness] config problem, fix it: " + "; ".join(errors) + ((" | " + msg) if msg else "")
    out = {"systemMessage": msg} if msg else {}
    if context:
        out["hookSpecificOutput"] = {"hookEventName": "SessionStart", "additionalContext": context}
    if why and effect == "ask":
        out["hookSpecificOutput"] = {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                     "permissionDecisionReason": "[agent-harness] " + why}
        why = None
    if out:
        print(json.dumps(out))
    if why:
        sys.stderr.buffer.write(("[agent-harness] " + why + "\n").encode("utf-8"))
        sys.stderr.flush()
        sys.exit(2)


if __name__ == "__main__":
    main()
