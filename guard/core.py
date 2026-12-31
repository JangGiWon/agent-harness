"""Agent-agnostic guard decisions. Each check returns None (allow) or a reason string (deny).

hook.py turns the hook input of Claude Code and Codex into these calls.
Python 3.6 compatible: some machines only have it. Windows needs 3.8 (see run.sh).
"""
import fnmatch
import json
import os
import re
import shlex

CONFIG_NAME = ".harness.json"

# Paths whose basename matches are treated as secrets unless allow_paths says otherwise.
SECRET_GLOBS = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_dsa",
                "id_ecdsa", "id_ed25519", "credentials.json", ".netrc", ".pgpass", "auth.json"]
PROJECT_ALLOW_GLOBS = {"*.pem", "*.key", "*.p12", "*.pfx"}  # all that a project's own allow_paths can open
SECRET_OK = [".env.example", ".env.sample", ".env.template"]

# Well-known credential formats in file contents. Copied in skills/cross-review/scripts/review.py; a test keeps them equal.
SECRET_TEXT_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|(?=\ndiff --git )|\Z)|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{36,}|"
    r"\bgithub_pat_\w{50,}|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}|\bxox[abprs]-[\w-]{10,}|\bAIza[\w-]{35}")

RM_DANGER_TARGETS = {"/", "/*", "~", "~/", "~/*", "$HOME", "$HOME/", "$HOME/*", "*", ".", "./", "..", "../"}

MEMORY_RE = re.compile(r"/\.claude/projects/[^/]+/memory/")

WINDOWS = os.name == "nt"


def slash(p):
    """Paths are compared with / everywhere: Windows gives C:\\x\\y, the agent's shell gives /c/x/y."""
    return p.replace("\\", "/")


def full(p, real=False):
    """Absolute path with / separators (real=True also resolves symlinks)."""
    if real:
        try:
            return slash(os.path.realpath(p))
        except (UnicodeError, OSError, ValueError):  # a non-UTF-8 file system encoding cannot stat a Korean name
            pass
    return slash(os.path.abspath(p))


def in_paths(rel, patterns):
    """The first pattern (a root-relative folder, file or glob) that covers rel, or None."""
    for p in patterns:
        q, g = slash(p).rstrip("/"), slash(p)
        if WINDOWS:
            q, g = q.lower(), g.lower()
        if rel == q or rel.startswith(q + "/") or fnmatch.fnmatch(rel, g):
            return p
    return None


def _rel(path, root):
    """path relative to root with /, or None when outside it. Case-insensitive on Windows."""
    a, r = path.rstrip("/"), root.rstrip("/")
    if WINDOWS:
        a, r = a.lower(), r.lower()
    if a == r:
        return "."
    return a[len(r) + 1:] if a.startswith(r + "/") else None


CONFIG_TYPES = {"deny_commands": list, "protected_paths": list, "keep_encoding": bool, "allow_paths": list,
                "verify": str, "verify_timeout": int, "verify_paths": list, "rules": list, "session_start": str,
                "block_local_memory": bool, "profile": str, "reviewers": list, "learning": dict}
LEARNING_TYPES = {"enabled": bool, "auto_capture": bool, "auto_recall": bool, "max_recall": int, "context_budget": int}
PROFILES = ("lightweight", "standard", "strict")  # from loose to strict
RULE_KEYS = {"name", "pattern", "message", "tools", "effect"}


def validate_config(cfg):
    """Returns (usable config, [errors]). Bad keys and bad rules are dropped, the rest still applies."""
    if not isinstance(cfg, dict):
        return {}, ["top level must be a JSON object"]
    out, errors = {}, []
    for k, v in cfg.items():
        if k not in CONFIG_TYPES:
            errors.append("unknown key '{}'".format(k))
        elif not isinstance(v, CONFIG_TYPES[k]):
            errors.append("'{}' must be {}".format(k, CONFIG_TYPES[k].__name__))
        else:
            out[k] = v
    for k in ("deny_commands", "protected_paths", "allow_paths", "verify_paths", "reviewers"):
        if not all(isinstance(x, str) for x in out.get(k, [])):  # would crash a check, and a crashed hook allows
            errors.append("'{}' must contain only strings".format(k))
            out[k] = [x for x in out[k] if isinstance(x, str)]
    if out.get("profile", "standard") not in PROFILES:
        errors.append("profile must be one of " + ", ".join(PROFILES))
        del out["profile"]
    if "learning" in out:
        bad = [k for k, v in out["learning"].items() if type(v) is not LEARNING_TYPES.get(k)]
        errors += ["learning: unknown key or wrong type: '{}'".format(k) for k in bad]
        out["learning"] = {k: v for k, v in out["learning"].items() if k not in bad}
    rules = []
    for i, r in enumerate(out.get("rules", [])):
        where = "rules[{}]".format(i)
        if not isinstance(r, dict):
            errors.append(where + " must be an object")
            continue
        where = "rule '{}'".format(r.get("name", i))
        bad = [k for k in r if k not in RULE_KEYS]
        if bad:
            errors.append("{}: unknown key {}".format(where, bad))
        if not all(isinstance(r.get(k), str) and r.get(k) for k in ("name", "pattern", "message")):
            errors.append(where + ": name, pattern and message are required strings")
            continue
        if r.get("effect", "block") not in ("block", "ask"):
            errors.append(where + ": effect must be block or ask")
            continue
        try:
            rules.append(dict(r, _pat=re.compile(r["pattern"]), _tools=re.compile(r.get("tools", ".*"))))
        except (re.error, TypeError) as e:
            errors.append("{}: bad regex: {}".format(where, e))
    if "rules" in out:
        out["rules"] = rules
    return out, errors


def user_config_path():
    """The user's own settings for every project: ~/.agent-harness.json (AGENT_HARNESS_USER_CONFIG overrides)."""
    return os.environ.get("AGENT_HARNESS_USER_CONFIG") or os.path.expanduser("~/.agent-harness.json")


def _load(path):
    """(usable config, [errors]) from one JSON file."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except ValueError as e:
        return {}, ["{} is not valid JSON: {}".format(path, e)]
    cfg, errors = validate_config(raw)
    return cfg, ["{}: {}".format(path, e) for e in errors]


def _merge(base, over):
    """Lists add up, true stays true and the stricter profile stays (a project cannot drop the user's rules),
    other project values win."""
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, list):
            out[k] = base.get(k, []) + [x for x in v if x not in base.get(k, [])]
        elif isinstance(v, dict):
            out[k] = dict(base.get(k, {}), **v)
        elif k == "profile":
            out[k] = max(v, base.get(k, v), key=PROFILES.index)
        else:
            out[k] = (v or base.get(k, False)) if isinstance(v, bool) else v
    return out


def find_config(start):
    """Return (project_root, usable config, [errors]). The user's ~/.agent-harness.json,
    then the project's .harness.json added to it. The project's allow_paths stay apart, as
    "_project_allow": (root, patterns), because they open less than the user's (see check_secret).
    Without .harness.json the root is None."""
    cfg, errors = {}, []
    if os.path.isfile(user_config_path()):
        cfg, errors = _load(user_config_path())
    d = os.path.abspath(start or ".")
    while True:
        p = os.path.join(d, CONFIG_NAME)
        try:
            found = os.path.isfile(p)
        except (UnicodeError, ValueError):  # a Korean folder under a non-UTF-8 file system encoding: look higher
            found = False
        if found:
            proj, perr = _load(p)
            allow = proj.pop("allow_paths", [])
            cfg = _merge(cfg, proj)
            if allow:
                cfg["_project_allow"] = (d, allow)
            return d, cfg, errors + perr
        parent = os.path.dirname(d)
        if parent == d:
            return None, cfg, errors
        d = parent


def check_rules(tool, subject, config):
    """subject: the command (shell), the file path (file tools), or the input JSON (other tools).
    Returns (effect, message) of the first matching rule that blocks, else the first that asks, or None."""
    return strictest([(r.get("effect", "block"), "rule '{}': {}".format(r["name"], r["message"]))
                      for r in config.get("rules", []) if r["_tools"].fullmatch(tool) and r["_pat"].search(subject)])


def strictest(hits):
    """hits: [(effect, message) or None]. A block wins over an ask, wherever it stands."""
    hits = [h for h in hits if h]
    return next((h for h in hits if h[0] == "block"), hits[0] if hits else None)


# Words a command can follow directly: `then rm x` runs rm.
KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "coproc"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "nice", "timeout", "command", "exec", "builtin",
            "xargs", "stdbuf", "ionice", "unbuffer", "chronic"}
WRAPPER_OPT_ARG = {"sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}, "doas": {"-u", "-C"},
                   "env": {"-u", "-C", "-S"}, "nice": {"-n"}, "timeout": {"-s", "-k"}, "ionice": {"-c", "-n"},
                   "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"}}
GIT_OPT_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
OPS = sorted(["&&", "||", ";;", ">>", ">&", "&>", ">|", "<<<", "<<", "<&", ";", "&", "|", "(", ")",
              "<", ">", "\n", "`"], key=len, reverse=True)
SEPARATORS = {"&&", "||", ";", ";;", "&", "|", "(", ")", "\n", "`"}
REDIRECT_OUT = {">", ">>", ">|", "&>", ">&"}
HEREDOC_RE = re.compile(r"(?<!<)<<-?\s*(?!<)(['\"]?)([A-Za-z_][\w-]*)\1")


def _strip_heredocs(command):
    """Drop heredoc bodies: their text is data for a command, not commands."""
    lines, out, i = command.split("\n"), [], 0
    while i < len(lines):
        out.append(lines[i])
        tags = [m.group(2) for m in HEREDOC_RE.finditer(lines[i])]
        i += 1
        for tag in tags:
            while i < len(lines) and lines[i].strip() != tag:
                i += 1
            i += 1
    return "\n".join(out)


def _tokens(command):
    """Shell-like tokens [(kind, text)]: kind 'w' (word, quotes removed) or 'op'. No expansion."""
    toks, cur, word, i, n = [], [], False, 0, len(command)

    def flush():
        if word:
            toks.append(("w", "".join(cur)))
        del cur[:]
        return False

    while i < n:
        c = command[i]
        if c in " \t\r":
            word = flush()
            i += 1
        elif c == "\\" and i + 1 < n:
            if command[i + 1] != "\n":  # backslash-newline is a line continuation
                cur.append(command[i + 1])
                word = True
            i += 2
        elif c == "'":
            j = command.find("'", i + 1)
            j = n if j < 0 else j
            cur.append(command[i + 1:j])
            word, i = True, j + 1
        elif c == '"':
            i += 1
            while i < n and command[i] != '"':
                if command[i] == "\\" and i + 1 < n and command[i + 1] in '"\\$`\n':
                    i += 1
                cur.append(command[i])
                i += 1
            word, i = True, i + 1
        elif c == "#" and not word:  # comment to end of line
            j = command.find("\n", i)
            i = n if j < 0 else j
        else:
            op = next((o for o in OPS if command.startswith(o, i)), None)
            if op is None:
                cur.append(c)
                word, i = True, i + 1
                continue
            if op[0] in "<>" and word and "".join(cur).isdigit():  # 2> : the fd number belongs to the redirect
                del cur[:]
                word = False
            word = flush()
            toks.append(("op", op))
            i += len(op)
    flush()
    return toks


def _unwrap(words):
    """Drop shell keywords, VAR=value, wrappers (sudo, env, xargs, ...) and git's global options, so rules see the real command."""
    while words:
        if words[0] == "function":  # function NAME { command
            words = words[2:]
            continue
        if words[0] in KEYWORDS or re.match(r"^[A-Za-z_]\w*=", words[0]):
            words = words[1:]
            continue
        w = os.path.basename(words[0])
        if w not in WRAPPERS:
            break
        rest, takes = words[1:], WRAPPER_OPT_ARG.get(w, set())
        while rest and rest[0].startswith("-"):
            flag = rest[0]
            rest = rest[2:] if flag in takes else rest[1:]
            if flag == "--":
                break
        if w == "timeout" and rest:
            rest = rest[1:]  # the duration
        while w in ("env", "sudo") and rest and re.match(r"^[A-Za-z_]\w*=", rest[0]):
            rest = rest[1:]
        words = rest
    if not words:
        return words
    words = [os.path.basename(words[0])] + words[1:]
    if words[0] == "git":
        rest = words[1:]
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in GIT_OPT_ARG else rest[1:]
        words = ["git"] + rest
    return words


def _segments(command, depth=0):
    """Simple commands as (words, written files, read files). bash -c "..." and eval are looked into."""
    out, cur = [], []
    for kind, v in _tokens(_strip_heredocs(command)) + [("op", ";")]:
        if kind == "op" and v in SEPARATORS:
            if cur:
                out.extend(_simple(cur, depth))
            cur = []
        else:
            cur.append((kind, v))
    return out


def _shell_c(args):
    """The command string of `bash -c`, also with other options around it (-lc, -c -l, -euo pipefail -c), or None."""
    found, i = False, 0
    while i < len(args) and args[i][:1] in ("-", "+"):
        a, i = args[i], i + 1
        if a in ("-", "--"):
            break
        if a.startswith("--"):
            i += a in ("--rcfile", "--init-file")  # these take a value
        else:
            found = found or (a[0] == "-" and "c" in a)
            i += "o" in a.lower()  # -o NAME, -O NAME
    return args[i] if found and i < len(args) else None


def _simple(toks, depth):
    words, writes, reads, i = [], [], [], 0
    while i < len(toks):
        kind, v = toks[i]
        if kind == "w":
            words.append(v)
            i += 1
            continue
        target = toks[i + 1][1] if i + 1 < len(toks) and toks[i + 1][0] == "w" else None
        if target is not None:
            if v in REDIRECT_OUT and not target.isdigit() and target != "-":
                writes.append(target)
            elif v == "<":
                reads.append(target)
        i += 2 if target is not None else 1
    words = _unwrap(words)
    inner = None
    if words and words[0] in SHELLS:
        inner = _shell_c(words[1:])
    elif words and words[0] == "eval":
        inner = " ".join(words[1:])
    if inner is not None and depth < 3:
        return _segments(inner, depth + 1) + ([([], writes, reads)] if writes or reads else [])
    return [(words, writes, reads)] if words or writes or reads else []


def _file_writes(words):
    """Files a simple command writes or takes away, by its arguments (redirects are found separately)."""
    if not words:
        return []
    cmd, args = words[0], words[1:]
    plain = [a for a in args if not a.startswith("-")]
    if cmd in ("tee", "rm", "rmdir", "unlink", "truncate", "shred", "touch"):
        return plain
    if cmd in ("sed", "perl") and any(a == "--in-place" or a.startswith("--in-place=") or
                                      re.match(r"^-[a-zA-Z]*i", a) for a in args):
        return plain  # includes the script text; it never looks like a protected path
    if cmd == "mv":
        return plain  # the sources are gone from their place too
    if cmd in ("cp", "install", "ln", "rsync"):
        if "-t" in args:
            return args[args.index("-t") + 1:][:1]
        return plain[-1:]
    if cmd == "dd":
        return [a[3:] for a in args if a.startswith("of=")]
    if cmd == "git" and args[:1] in (["rm"], ["mv"]):
        return [a for a in args[1:] if not a.startswith("-")]
    return []


def bash_writes(command, cwd):
    """Absolute paths a shell command writes: redirects, tee, sed -i, cp/mv targets, rm, ... `cd` is followed."""
    paths, cwd = [], cwd or os.getcwd()
    for words, writes, _ in _segments(command):
        if words[:1] == ["cd"] and len(words) > 1:
            cwd = _resolve(words[1], cwd)
            continue
        for p in writes + _file_writes(words):
            paths.append(_resolve(p, cwd))
    return paths


def patch_files(patch, cwd):
    """Absolute paths a Codex apply_patch call adds, updates, deletes or moves to."""
    return [full(os.path.join(cwd, p)) for p in
            re.findall(r"^\s*\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", patch, re.M)]


def bash_dirs(command, cwd):
    """Folders a shell command works in: cwd and each `cd` target. Scripts there (python -c, patch, make)
    write files bash_writes cannot see.
    shortcut: `git -C dir` and absolute paths inside scripts are not followed; add them if Stop misses such writes."""
    dirs = [cwd]
    for words, _, _ in _segments(command):
        if words[:1] == ["cd"] and len(words) > 1:
            dirs.append(_resolve(words[1], dirs[-1]))
    return dirs


def _resolve(p, cwd):
    p = os.path.expandvars(os.path.expanduser(p))
    m = re.match(r"^/([a-zA-Z])(/|$)", p)
    if WINDOWS and m:  # Git Bash /c/Users/x -> C:/Users/x
        p = m.group(1).upper() + ":/" + p[3:]
    return slash(os.path.normpath(os.path.join(cwd, p)))


def _restores_files(args):
    """git restore changes the working tree unless only --staged (-S) is given."""
    opts = args[:args.index("--")] if "--" in args else args
    short = "".join(a[1:].split("s")[0] for a in opts if re.match(r"-[^-]", a))  # -sTREE: the rest is a value
    staged = "S" in short or "--staged" in opts
    return not staged or "W" in short or any(a.startswith("--w") for a in opts)  # git takes --work for --worktree


def _dangerous(seg):
    cmd, args = seg[0], seg[1:]
    flags = "".join(a.lstrip("-") for a in args if a.startswith("-") and not a.startswith("--"))
    long_flags = [a for a in args if a.startswith("--")]
    if cmd == "rm" and ("r" in flags.lower() or "--recursive" in long_flags):
        bad = [a for a in args if a.replace("${HOME}", "$HOME") in RM_DANGER_TARGETS]
        if bad:
            return "rm -r on {} would wipe a whole tree. Delete the specific paths instead.".format(bad[0])
    if cmd == "git" and args:
        sub = args[0]
        if sub == "push" and ("--force" in args or "f" in flags or any(a.startswith("+") for a in args[1:])):
            return "git push --force rewrites shared history. Use --force-with-lease, or ask the user."
        if sub == "reset" and "--hard" in args:
            return "git reset --hard discards uncommitted work. Use git stash, or ask the user."
        if sub == "clean" and "f" in flags:
            return "git clean -f deletes untracked files for good. List them with git clean -n and ask the user."
        if sub == "checkout" and ("--" in args[1:] or "." in args[1:]):
            return "git checkout discards uncommitted changes. Ask the user first."
        if sub == "restore" and _restores_files(args[1:]):
            return "git restore discards uncommitted changes (--staged alone only unstages). Ask the user first."
    if cmd in ("mkfs", "fdisk") or cmd.startswith("mkfs."):
        return "{} formats disks. Not allowed from an agent.".format(cmd)
    if cmd == "dd" and any(a.startswith("of=/dev/") for a in args):
        return "dd to a device overwrites it. Not allowed from an agent."
    return None


def _exists(p):
    try:
        return os.path.exists(p)
    except (UnicodeError, ValueError):  # cannot tell: treat it as a file
        return True


def check_command(command, config, cwd=None):
    """Deny dangerous commands, the project's deny_commands, and commands that touch secret files.
    Files the command writes are checked separately (bash_writes + check_write).
    With cwd, only arguments naming an existing file count as secrets: `grep key.pem` searches for text."""
    if re.search(r"\bdrop\s+(table|database|schema)\b", _strip_heredocs(command), re.I):
        return "DROP TABLE/DATABASE destroys data. Ask the user to run it."
    deny = [d.split() for d in config.get("deny_commands", [])]
    for words, writes, reads in _segments(command):
        if cwd and words[:1] == ["cd"] and len(words) > 1:
            cwd = _resolve(words[1], cwd)
        if words:
            why = _dangerous(words)
            if why:
                return why
            for d in deny:
                if words[:len(d)] == d:
                    return "'{}' is denied (deny_commands in the harness config). Leave it to the user.".format(" ".join(d))
        # shortcut: only literal file arguments are checked (not globs, $VARS or paths built at runtime)
        for a in words[1:] + writes + reads:
            if a.startswith("-") or re.search(r"[*?\[$]", a):
                continue
            if cwd:
                a = _resolve(a, cwd)  # absolute, so allow_paths like *src/etc/*/cert.pem match
                if not _exists(a):
                    continue
            why = check_secret(a, config)
            if why:
                return why
    return None


def _secret_globs(path):
    """The SECRET_GLOBS that match the file name."""
    return {g for g in SECRET_GLOBS if fnmatch.fnmatch(path.rsplit("/", 1)[-1], g)}


def _project_allows(path, config):
    """A project's allow_paths open only certificate and key files inside that project, also behind a symlink."""
    root, patterns = config.get("_project_allow", (None, []))
    if not patterns:
        return False
    for real in (True, False):
        p = full(path, real)
        rel = _rel(p, full(root, real))
        if rel is None or not _secret_globs(p) <= PROJECT_ALLOW_GLOBS:
            return False
    return any(in_paths(rel, [g]) or fnmatch.fnmatch(p, slash(g)) or fnmatch.fnmatch(p.rsplit("/", 1)[-1], g)
               for g in patterns)


def check_secret(path, config):
    path = slash(path)
    base = path.rstrip("/").rsplit("/", 1)[-1]
    if not base or base in SECRET_OK:
        return None
    if not _secret_globs(path.rstrip("/")):
        return None
    if any(fnmatch.fnmatch(path, slash(g)) or fnmatch.fnmatch(base, g) for g in config.get("allow_paths", [])):
        return None
    if _project_allows(path, config) or _project_allows(path, find_config(path)[1]):  # the file's own project may differ
        return None
    return ("{} looks like a secret (key, token or credentials). Do not read or change it; "
            "ask the user. If it is test data, the user can add it to allow_paths: in .harness.json for a certificate "
            "or key (*.pem, *.key, *.p12, *.pfx) inside the project, in ~/.agent-harness.json for anything else.").format(path)


def check_write(path, root, config):
    """Deny edits to local agent memory, the harness config, and the project's protected_paths."""
    cands = {full(path), full(path, real=True)}
    if config.get("block_local_memory") and any(MEMORY_RE.search(c) for c in cands):
        return ("Do not write the agent's local memory folder (block_local_memory): it stays on this PC only. "
                "Keep memory where the user's instructions say, and project decisions in the project's docs.")
    if full(user_config_path()) in cands and os.path.lexists(path):
        return "Do not change the user's harness settings ({}). Ask the user to change them.".format(user_config_path())
    if any(c.rsplit("/", 1)[-1] == CONFIG_NAME for c in cands):
        if root is None and not os.path.lexists(path) and find_config(os.path.dirname(full(path)))[0] is None:
            return None  # a project's first config (harness-init): no rules above it to get past
        return "Do not change .harness.json to get past a check. Ask the user to change it."
    if root:
        roots = {full(root), full(root, real=True)}
        for rel in {_rel(c, r) for c in cands for r in roots} - {None}:
            p = in_paths(rel, config.get("protected_paths", []))
            if p:
                return "{} is protected in this project (.harness.json protected_paths): {}. Do not change it.".format(rel, p)
    return check_secret(path, config)


AGENT_CONFIG_RE = re.compile(r"/\.claude/(settings(\.local)?\.json$|plugins/)|/\.codex/(config\.toml|hooks\.json)$", re.I if WINDOWS else 0)


def check_agent_config(path):
    """Changing the agent's own settings or plugins can switch the harness off: the user confirms (ask)."""
    if AGENT_CONFIG_RE.search(full(path)) or AGENT_CONFIG_RE.search(full(path, real=True)):
        return "{} is the agent's own settings or plugin code; changing it can turn hooks off. The user confirms.".format(path)
    return None


FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def check_rules_file(path, config):
    """Rules written for file tools also apply to files a shell command writes."""
    for tool in FILE_TOOLS:
        hit = check_rules(tool, path, config)
        if hit:
            return hit
    return None


def _is_utf8(b):
    try:
        b.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def check_encoding(old, new):
    """old: file bytes at HEAD (None if new file), new: bytes after the edit.
    Deny when a legacy-encoded file (e.g. EUC-KR) became UTF-8 or got UTF-8 text added, or new U+FFFD appeared."""
    if old is None:
        return None
    if not _is_utf8(old) and _is_utf8(new) and re.search(rb"[\x80-\xff]", new):
        return ("This file was not UTF-8 (likely EUC-KR) and is UTF-8 now, so its non-ASCII text is converted or broken. "
                "Restore the original encoding: git diff shows the damage; redo the edit keeping the bytes as they were.")
    if new.count(b"\xef\xbf\xbd") > old.count(b"\xef\xbf\xbd"):
        return ("The edit added U+FFFD replacement characters: non-ASCII text was broken. "
                "Restore the lost text (git diff shows it) and keep the file's original encoding.")
    if not _is_utf8(old) and b"\0" not in old:
        # a run of non-ASCII bytes that is valid UTF-8 with a 3-byte character (Korean): EUC-KR Korean text never is
        runs = set(re.findall(rb"[\x80-\xff]+", new)) - set(re.findall(rb"[\x80-\xff]+", old))
        if any(_is_utf8(r) and re.search(rb"[\xe1-\xef]", r) for r in runs):
            return ("UTF-8 text was added to a file that is not UTF-8 (likely EUC-KR), so the file now mixes two encodings. "
                    "Write the added text in the file's original encoding.")
    return None


# ---- completion check: what the agent added before saying "done" ----

SKIP_RE = re.compile(r"@pytest\.mark\.skip|@unittest\.skip|\b(it|describe|test)\.skip\(|\bx(it|describe)\(|"
                     r"GTEST_SKIP\(|\bTEST(_F|_P)?\(\s*\w+\s*,\s*DISABLED_|\bt\.Skip(Now|f)?\(|#\[ignore\]")
STUB_RE = re.compile(r"raise NotImplementedError|\b(todo|unimplemented)!\(|not implemented['\"]", re.I)
TEST_PATH_RE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_|spec_)[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$|Test\.java$")


def parse_added(diff_text):
    """{path: [added lines]} from `git diff --unified=0` output."""
    added, cur = {}, None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
        elif cur and line.startswith("+"):
            added.setdefault(cur, []).append(line[1:])
    return added


def completion_issues(added, deleted):
    """added: {path: [lines]}, deleted: [paths]. Returns a list of problems in plain words."""
    issues = []
    for path, lines in sorted(added.items()):
        for l in lines:
            if SECRET_TEXT_RE.search(l):  # first, so that no other message quotes the line
                issues.append("{}: a credential is written in the file".format(path))
            elif SKIP_RE.search(l):
                issues.append("{}: a test is skipped or disabled: {}".format(path, l.strip()[:100]))
            elif STUB_RE.search(l):
                issues.append("{}: a stub is left in place: {}".format(path, l.strip()[:100]))
    for path in deleted:
        if TEST_PATH_RE.search(path):
            issues.append("{}: a test file was deleted".format(path))
    return issues


if __name__ == "__main__":
    # python3 core.py [dir]: check the .harness.json that applies to dir
    import sys
    root, _, errs = find_config(sys.argv[1] if len(sys.argv) > 1 else ".")
    if root is None:
        print("no .harness.json found")
    for e in errs:
        print(e)
    if root and not errs:
        print(os.path.join(root, CONFIG_NAME) + ": ok")
    sys.exit(1 if errs else 0)
