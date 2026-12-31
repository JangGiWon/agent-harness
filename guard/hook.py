"""Hook adapter for Claude Code and Codex (same hooks.json, same JSON on stdin): asks core.py, blocks with exit 2.

usage: hook.py pre    (PreToolUse, every tool: built-in guards, then .harness.json rules)
       hook.py post   (PostToolUse: Edit, Write, MultiEdit, apply_patch; encoding check)
       hook.py start  (SessionStart: add the configured session_start text, and pinned memory, to the agent's context)
       hook.py prompt (UserPromptSubmit: remember the work tree at the start of the turn; recall related memory)
       hook.py stop   (Stop: completion check and verify, only if the agent changed the tree this turn)
"""
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core  # noqa: E402

CODEX = bool(os.environ.get("PLUGIN_ROOT"))  # Codex sets it for plugin hooks; Claude Code only sets CLAUDE_PLUGIN_ROOT
AGENT = "codex" if CODEX else "claude-code"


def file_path(tool_input):
    return core.slash(tool_input.get("file_path") or tool_input.get("notebook_path") or "")


def places(event, cwd):
    """([files the tool acts on], [folders a shell command works in]), absolute. Each one's own .harness.json applies:
    the session may be opened in home while the file is in a repo."""
    tool, ti = event.get("tool_name", ""), event.get("tool_input") or {}
    if tool == "Bash":
        return core.bash_writes(ti.get("command", ""), cwd), core.bash_dirs(ti.get("command", ""), cwd)
    if tool == "apply_patch":  # Codex edits files with it, several in one call
        return core.patch_files(ti.get("command", ""), cwd), []
    p = file_path(ti) or (core.slash(ti.get("path") or "") if tool == "Grep" else "")
    return [core.full(os.path.join(cwd, p))] if p else [], []


def pre(event, cwd, files, found):
    """Returns (effect, message): effect is 'block' or 'ask'; (None, None) allows. A block wins over an ask.
    found: {place: find_config(place)}. A command must pass the config of every project it works in or writes to."""
    tool, ti = event.get("tool_name", ""), event.get("tool_input", {})
    configs = list({root: config for root, config, _ in found.values()}.values())
    hits = []
    if tool == "Bash":
        command = ti.get("command", "")
        hits += [("block", why) for why in (core.check_command(command, c, cwd) for c in configs) if why]
        # heredoc text is data (a file, a script); without wrappers and git options `git -c a=b push` is `git push`
        subjects = [core._strip_heredocs(command)] + [" ".join(words) for words, _, _ in core._segments(command)]
    elif tool == "apply_patch":
        subjects = ["\n".join(files)]
    else:
        subjects = [file_path(ti) or json.dumps(ti, ensure_ascii=False)[:20000]]
    writes = files if tool in ("Bash", "apply_patch") + core.FILE_TOOLS else []
    for p in writes:
        hits.append(("block", core.check_write(p, *found[p][:2])))
        hits.append(("ask", core.check_agent_config(p)))
    if tool in ("Read", "Grep"):
        hits += [("block", core.check_secret(p, found[p][1])) for p in files]
    hits = [h for h in hits if h[1]]
    hits += [core.check_rules(tool, s, c) for c in configs for s in subjects]
    if tool in ("Bash", "apply_patch"):
        hits += [core.check_rules_file(p, found[p][1]) for p in writes]
    return core.strictest(hits) or (None, None)


def post(files, found):
    return next(filter(None, (post_file(p, *found[p][:2]) for p in files)), None)


def post_file(path, root, config):
    if not (config.get("keep_encoding") and root and path and os.path.isfile(path)):
        return None
    rel = core.slash(os.path.relpath(os.path.abspath(path), root))
    r = subprocess.run(["git", "-C", root, "show", "HEAD:" + rel], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    old = r.stdout if r.returncode == 0 else None
    with open(path, "rb") as f:
        return core.check_encoding(old, f.read())


# Tools that change no file. A turn with only these is idle: what changed meanwhile is the user's or another agent's.
READ_ONLY = ("Read", "Grep", "Glob", "WebFetch", "WebSearch", "ToolSearch", "Skill")
MAX_VERIFY_BLOCKS = 3  # then let the agent stop and tell the user, instead of looping forever
HOOK_TIMEOUT = 900    # Stop hook timeout in hooks.json; verify must end before it
MAX_SCAN = 1000000    # bytes: larger files are skipped by the completion check


def git(root, *args, raw=False):
    # quotepath=off: git would print a Korean file name as "\354\227...", which is no path on disk
    r = subprocess.run(["git", "-C", root, "-c", "core.quotepath=off"] + list(args),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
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
    # Codex hashes the installed checkout including .git/index. Even git diff can refresh it
    # and invalidate every hook. Never track the plugin itself as a work repo.
    if out and CODEX and core._rel(core.full(out.strip(), True), core.full(os.environ["PLUGIN_ROOT"], True)) == ".":
        return None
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
    tmp = "{}.{}".format(state_file(event), os.getpid())  # tool hooks run in parallel: never leave a half-written file
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, state_file(event))


@contextlib.contextmanager
def locked(event):
    """One hook process of the session at a time. The system drops the lock when the process dies."""
    with open(state_file(event) + ".lock", "w") as f:
        if core.WINDOWS:
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def head_of(top):
    """The HEAD commit, or the empty tree in a repo without a commit."""
    return (git(top, "rev-parse", "--verify", "-q", "HEAD") or git(top, "hash-object", "-t", "tree", "--stdin") or "").strip()


def baseline(top):
    head = head_of(top)
    return {"head": head, "dirty": dirty(top, head)}


def prompt(event, cwd):
    """UserPromptSubmit: remember HEAD and the files the user had already changed, as the turn's baseline.
    Other repos get theirs on the agent's first write there (note_work)."""
    state = load_state(event)
    top = toplevel(cwd)
    base = top and baseline(top)
    state["turns"] = {top: base} if base else {}
    state["acted"] = False
    state["began"], state["passed"] = time.time(), []  # repos whose verify passed this turn, for the lessons recorded in it
    save_state(event, state)


def known_top(folder, turns):
    """The git root of folder. Found by its .git, without running git, when it is already in turns.
    A worktree or clone inside a known repo is a repo of its own."""
    d = core.full(folder)
    while not os.path.lexists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)
    return d if d in turns else toplevel(d)


def note_work(event, folders):
    """PreToolUse of a tool that may change files: the turn is no longer idle, and each repo it works in gets its
    baseline now, before the tool runs, so that Stop checks it too (the session may be opened in another folder)."""
    state = load_state(event)
    if "turns" not in state:
        return  # no prompt seen: Stop falls back to cwd's repo
    tops = {known_top(f, state["turns"]) for f in folders} - set(state["turns"]) - {None}
    bases = {top: baseline(top) for top in tops}
    if bases or not state.get("acted"):
        with locked(event):  # tool hooks run in parallel
            state = load_state(event)
            state["acted"] = True
            state["turns"] = dict(bases, **state.get("turns", {}))
            save_state(event, state)


def agent_changes(top, turn):
    """(base commit, files that changed since the turn began). Without a baseline: HEAD and every uncommitted file."""
    base = turn.get("head")
    if not base or git(top, "cat-file", "-e", base) is None:
        base = head_of(top)
        return base, set(dirty(top, base))
    start, now = turn.get("dirty", {}), dirty(top, base)
    changed = {p for p, h in now.items() if start.get(p) != h}         # new or changed since the turn began
    changed |= {p for p in start if p not in now}                       # a change from before the turn was reverted
    return base, changed


def stop_all(event, cwd):
    """Stop: check every repo the agent wrote this turn, each with its own .harness.json.
    Returns (block_reason, user_message, config errors)."""
    state = load_state(event)
    here = toplevel(cwd)
    tops = list(state["turns"]) if "turns" in state else [here]
    why, msgs, errors = None, [], []
    sid = event.get("session_id", "x")
    for top in filter(None, tops):
        root, config, errs = core.find_config(cwd if top == here else top)
        errors += errs
        why, msg = stop(event, state, top, root, config)
        msgs += [msg] if msg else []
        refused = memory(config, "settle", top, sid, AGENT, state.get("began", 0) if top in state.get("passed", []) else None)
        msgs += ["[agent-harness] memory: " + m for m in refused or []]
        if why:
            break
    return why, " | ".join(msgs) or None, list(dict.fromkeys(errors))


# Stop sees what changed, not who did it. The agent knows that from its own turn.
NOT_YOURS = "Leave a change you did not make (the user's or another agent's) as it is, and tell the user."


def stop(event, state, top, root, config):
    """Returns (block_reason, user_message). Either may be None."""
    if not state.get("acted", True):
        return None, None  # a question: whatever changed meanwhile is not this agent's
    base, changed = agent_changes(top, state.get("turns", {}).get(top, {}))
    if not changed:
        return None, None  # nothing changed this turn, or only the user's edits from before it
    sig = hashlib.sha1(json.dumps([base] + sorted((p, file_hash(os.path.join(top, p))) for p in changed)).encode()).hexdigest()
    checks = state.setdefault("checks", {})
    check = checks.get(top, {})
    if check.get("sig") == sig and check.get("done"):
        return None, None  # already checked this exact result
    if check.get("sig") != sig:
        check = {"sig": sig, "fails": 0, "warned": False}
        state["passed"] = [t for t in state.get("passed", []) if t != top]
    checks[top] = check

    def save():
        save_state(event, state)

    def rel(p):  # folders resolved, the session may be opened through a symlink; the file itself may be a changed link
        return core._rel(core.full(os.path.join(core.full(top, real=True), p)), core.full(root, real=True)) or ""

    profile = os.environ.get("AGENT_HARNESS_PROFILE")
    if profile not in core.PROFILES:
        profile = config.get("profile", "standard")

    def finish(msg):
        """All checks passed. The strict profile also wants an independent review of exactly this content."""
        review = load_review() if profile == "strict" else None
        if profile == "strict" and not review:
            msg = (msg or "[agent-harness]") + " | unverified: no independent review, the cross-review skill is not installed"
        elif review:
            rec = review.load_state(top)
            fresh = (rec.get("sig") and (rec["base"] == base or git(top, "merge-base", "--is-ancestor", rec["base"], base) is not None)
                     and rec["sig"] == review.signature(top, rec["base"]))  # the review covered the agent's commits too
            if not fresh and not check.get("asked") and rec.get("runs", {}).get(base, 0) < review.MAX_RUNS:
                check["asked"] = True
                save()
                return ("Strict profile: these changes have no independent review yet. Run the cross-review skill's "
                        "review.py on the whole change, with --base {}. If it cannot run, tell the user why.").format(base), None
            msg = (msg or "[agent-harness]") + (
                " | reviewed by {}: {}, {} finding(s)".format(rec["reviewer"], rec["status"], rec["findings"]) +
                (", not shown to the reviewer: " + ", ".join(rec["not_sent"][:5]) if rec["not_sent"] else "") if fresh
                else " | unverified: no independent review of the final changes")
        check["done"] = True
        save()
        return None, msg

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
                ". Finish the work instead. If it is truly intended, tell the user why in your reply. " + NOT_YOURS), None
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
    prot = [p for p in files if root and core.in_paths(rel(p), config.get("protected_paths", []))]
    if prot:
        return fail("Protected path changed", "{}: .harness.json protected_paths. Restore what you changed (git diff shows it). {}".format(", ".join(prot[:5]), NOT_YOURS))
    if hard:
        return fail("Encoding damaged", "; ".join(hard[:5]) + " " + NOT_YOURS)
    cmd = config.get("verify") if profile != "lightweight" else None
    if not cmd:
        return finish("[agent-harness]" + note if note else None)  # no verify is a choice: the user builds
    scope = config.get("verify_paths")
    if scope and not any(core.in_paths(rel(p), scope) for p in files):
        return finish(None)  # nothing the build depends on changed (docs, notes)
    passed = "[agent-harness] verified: `{}` passed".format(cmd) + note
    if check.get("passed"):
        return finish(passed)  # the same content already passed, before the review was asked for
    timeout = min(config.get("verify_timeout", 600), HOOK_TIMEOUT - 60)
    try:
        code, out = run_verify(cmd, timeout, root)
        ok = code == 0
    except subprocess.TimeoutExpired:
        ok, out = False, "timed out after {}s".format(timeout)
    if ok:
        check["passed"] = True
        state.setdefault("passed", []).append(top)
        return finish(passed)
    tail = "\n".join(out.splitlines()[-40:])
    known = memory(config, "recall", top, event.get("session_id", "x"), AGENT, config.get("learning"), tail, 3.0)
    return fail("Verify failed: `{}`".format(cmd), "Fix the cause, not the test. " + NOT_YOURS + " Last output:\n" + tail + ("\n" + known if known else ""))


MEMORY_ERRORS = []


def memory(config, call, *args):
    """A function of the harness-memory skill, or None: learning is off, the skill was removed, or it failed.
    A failure is reported, and the turn goes on without memory."""
    if not config.get("learning", {}).get("enabled"):
        return None
    sys.path.append(os.path.join(HERE, "..", "skills", "harness-memory", "scripts"))
    try:
        import memory as m
        return getattr(m, call)(*args)
    except ImportError:
        return None
    except Exception as e:
        MEMORY_ERRORS.append("[agent-harness] memory skipped: {}".format(e))


def load_review():
    """The cross-review skill's script, or None: the skill can be removed and everything else still works."""
    sys.path.append(os.path.join(HERE, "..", "skills", "cross-review", "scripts"))
    try:
        import review
        return review
    except ImportError:
        return None


def run_verify(cmd, timeout, cwd):
    """(exit code, output). On a timeout or an interrupt the whole build dies, not only its shell."""
    p = subprocess.Popen(shell_argv(cmd), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out = p.communicate(timeout=timeout)[0]
    except BaseException:
        if core.WINDOWS:
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
        p.wait()
        raise
    return p.returncode, out.decode("utf-8", "replace")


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
    if os.environ.get("AGENT_HARNESS_REVIEW") and mode != "pre":
        return  # a read-only reviewer: guards stay, no session text and no completion checks
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that run_verify also stops the verify command
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))  # not the locale codec (CP949 on Korean Windows)
        cwd = event.get("cwd") or os.getcwd()
        files, dirs = places(event, cwd)
        found = {p: core.find_config(p) for p in files + dirs or [cwd]}  # a file or folder: find_config walks up from it
        config = next(iter(found.values()))[1]
        errors = list(dict.fromkeys(e for _, _, errs in found.values() for e in errs))
        msg, why, effect, context = None, None, "block", None
        if mode == "start":
            context = config.get("session_start", "").strip() or None
            top = config.get("learning", {}).get("enabled") and toplevel(cwd)
            if top:
                notes = memory(config, "start", top, event.get("session_id", "x"), AGENT, config["learning"],
                               event.get("source") == "compact")
                context = "\n".join(filter(None, [context, notes])) or None
            if not os.path.isfile(core.user_config_path()):  # a new PC: the user's own settings are not here yet
                msg = "[agent-harness] no {} on this PC: run the harness-init skill to bring in your settings".format(core.user_config_path())
        elif mode == "prompt":
            prompt(event, cwd)
            top = config.get("learning", {}).get("enabled") and toplevel(cwd)
            if top:
                context = memory(config, "recall", top, event.get("session_id", "x"), AGENT, config["learning"],
                                 event.get("prompt") or "")
        elif mode == "stop":
            why, msg, errors = stop_all(event, cwd)
        elif mode == "pre":
            effect, why = pre(event, cwd, files, found)
            if effect != "block" and event.get("tool_name") not in READ_ONLY:
                note_work(event, [os.path.dirname(p) for p in files] + dirs)
        else:
            why = post(files, found)
    except Exception as e:  # a harness bug must not stop the agent, but must be seen
        print(json.dumps({"systemMessage": "[agent-harness] internal error in '{}' hook, guards skipped: {!r}".format(mode, e)}))
        return
    msg = " | ".join(filter(None, [msg] + MEMORY_ERRORS)) or None
    if errors:  # bad config: the valid parts and built-in guards still apply
        msg = "[agent-harness] config problem, fix it: " + "; ".join(errors) + ((" | " + msg) if msg else "")
    out = {"systemMessage": msg} if msg else {}
    if context:
        out["hookSpecificOutput"] = {"hookEventName": "SessionStart" if mode == "start" else "UserPromptSubmit",
                                     "additionalContext": context}
    if why and effect == "ask" and CODEX:  # Codex runs the tool anyway when a hook answers "ask"
        effect, why = "block", why + " Codex hooks cannot ask, so this is blocked: tell the user the exact command or edit to do themselves."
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
