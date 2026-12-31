"""python3 -m unittest discover -s tests"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "guard"))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "cross-review", "scripts"))
import core  # noqa: E402
import review  # noqa: E402
from util import rmtree  # noqa: E402

for var in ("PLUGIN_ROOT", "AGENT_HARNESS_PROFILE", "AGENT_HARNESS_REVIEW"):  # the tests may run inside an agent
    os.environ.pop(var, None)
os.environ["AGENT_HARNESS_USER_CONFIG"] = os.path.join(HERE, "no-user-config.json")  # tests never read ~/.agent-harness.json

HOOK = os.path.join(HERE, "..", "guard", "hook.py")
VEIR = {"deny_commands": ["git commit", "git push"], "protected_paths": ["ntlip7/devlib/", "tests/third_party"],
        "keep_encoding": True, "allow_paths": ["tests/certs/*.pem"]}


class PluginHooks(unittest.TestCase):
    def test_both_plugins_have_the_same_version(self):
        versions = set()
        for folder in (".claude-plugin", ".codex-plugin"):
            with open(os.path.join(HERE, "..", folder, "plugin.json")) as f:
                versions.add(json.load(f)["version"])
        self.assertEqual(len(versions), 1, versions)

    def test_launchers(self):
        with open(os.path.join(HERE, "..", "hooks", "hooks.json")) as f:
            hooks = json.load(f)["hooks"]
        self.assertIn("apply_patch", hooks["PostToolUse"][0]["matcher"].split("|"))
        with tempfile.TemporaryDirectory(prefix="plugin root ") as root:
            os.mkdir(os.path.join(root, "guard"))
            with open(os.path.join(root, "guard", "run.sh"), "w") as f:
                f.write('echo "$1"\n')
            for var in ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
                env = {var: root, "PATH": os.environ["PATH"]}
                for event, mode in (("SessionStart", "start"), ("UserPromptSubmit", "prompt"),
                                    ("PreToolUse", "pre"), ("PostToolUse", "post"), ("Stop", "stop")):
                    cmd = hooks[event][0]["hooks"][0]["command"]
                    self.assertEqual(subprocess.check_output(["sh", "-c", cmd], env=env).strip(), mode.encode())

    def test_launcher_checks_the_version_of_python3_on_windows(self):
        sh = shutil.which("sh")
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "python3"), "w", newline="\n") as f:  # too old: the version check fails
                f.write('#!/bin/sh\n[ "$1" = -c ] && exit 1\necho started\n')
            os.chmod(os.path.join(d, "python3"), 0o755)
            for system, out in (("Windows_NT", b"guards are OFF"), ("", b"started")):
                r = subprocess.run([sh, os.path.join(HERE, "..", "guard", "run.sh"), "pre"], stdout=subprocess.PIPE,
                                   env=dict(os.environ, PATH=d, OS=system))
                self.assertIn(out, r.stdout, system)


class Command(unittest.TestCase):
    def deny(self, cmd, cfg=None):
        self.assertIsNotNone(core.check_command(cmd, cfg or {}), cmd)

    def allow(self, cmd, cfg=None):
        self.assertIsNone(core.check_command(cmd, cfg or {}), cmd)

    def test_dangerous(self):
        for c in ["rm -rf /", "rm -fr ~", "sudo rm -r -f .", "cd x && rm -rf *", "git push --force origin main",
                  "git push -f", "git push -uf origin x", "git reset --hard HEAD~1", "git clean -fd", "git checkout -- .",
                  "echo 'drop table imei;' | isql", "dd if=/dev/zero of=/dev/sda", "mkfs.ext4 /dev/sdb"]:
            self.deny(c)

    def test_ordinary(self):
        for c in ["rm -rf build/", "rm -f a.o", "git push --force-with-lease", "git reset --soft HEAD~1",
                  "git status && git diff", "make -j8", "ls *.key", "grep -r dropped src/", "echo 'rm -rf /'"]:
            self.allow(c)

    def test_rm_home(self):
        for c in ["rm -rf ${HOME}", 'rm -rf "${HOME}/"', "rm -rf ${HOME}/*", "rm -rf $HOME/*", "rm -rf $HOME"]:
            self.deny(c)
        for c in ["rm -rf ${HOME}/build", "rm -rf $HOME/build/*", "rm -rf ${HOMEDIR}", "ls ${HOME}"]:
            self.allow(c)

    def test_git_restore(self):
        for c in ["git restore a.c", "git restore .", "git restore -- a.c", "git restore --source=HEAD~1 a.c",
                  "git restore --staged --worktree a.c", "git restore -SW a.c", "git restore -S -W .",
                  "git restore --staged --work a.c", "git restore -sSTABLE a.c", "git restore -- -S"]:
            self.deny(c)
        for c in ["git restore --staged .", "git restore --staged a.c", "git restore -S -- a.c",
                  "git restore --staged --source=HEAD~1 a.c", "git restore -S -sWIP a.c"]:
            self.allow(c)

    def test_project_deny(self):
        self.deny("git commit -m x", VEIR)
        self.deny("cd src && make && LANG=C git push origin", VEIR)
        self.allow("git commit -m x")  # core alone: a commit ban comes from a config
        self.allow("git log --oneline", VEIR)

    def test_secret_args(self):
        self.deny("cat .env")
        self.deny("grep KEY config/.env.local")
        self.deny("cat ~/.ssh/id_rsa")
        self.allow("cat .env.example")
        self.allow("cat ~/.ssh/id_rsa.pub")
        self.allow("openssl x509 -in tests/certs/ca.pem", VEIR)

    def test_secret_args_need_a_file(self):
        """With the shell's cwd only existing files count: a grep pattern or commit message is text."""
        cert = {"allow_paths": ["*src/etc/*/cert.pem"]}
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src/etc/x"))
            for p in ("key.pem", "src/etc/x/cert.pem"):
                open(os.path.join(d, p), "w").close()
            self.assertIsNotNone(core.check_command("cat key.pem", {}, d))
            self.assertIsNone(core.check_command('grep -rn "cert.pem" src', cert, d))
            self.assertIsNone(core.check_command("grep -rn id_rsa .", {}, d))
            self.assertIsNone(core.check_command("head -3 src/etc/x/cert.pem", cert, d))     # relative path, allow_paths
            self.assertIsNone(core.check_command("cd src/etc/x && cat cert.pem", cert, d))
            self.assertIsNotNone(core.check_command("cd src/etc/x && cat cert.pem", {}, d))  # cd is followed


class Holes(unittest.TestCase):
    """Bypasses found in review: each must now be blocked."""
    CFG = {"deny_commands": ["git commit"], "protected_paths": ["ntlip7/devlib/"], "block_local_memory": True}

    def blocked(self, cmd, cwd="/r"):
        if core.check_command(cmd, self.CFG):
            return True
        return any(core.check_write(p, "/r", self.CFG) for p in core.bash_writes(cmd, cwd))

    def test_bypasses(self):
        for c in ["ls\ngit commit -m x", "git -C /r commit -m x", "git -c a=b commit", 'bash -c "git commit -m x"',
                  "env FOO=1 git commit", "xargs -n 1 git commit", "nohup git commit &", "timeout 5 git commit",
                  "sudo -u me git commit", "/usr/bin/git commit", "eval 'git commit'", "echo $(git commit)",
                  "echo `git commit`", "make&&git commit", "git -C /r push --force", "git push origin +main",
                  "echo x > .harness.json", "rm .harness.json", "sed -i s/a/b/ ntlip7/devlib/a.h",
                  "cd ntlip7 && sed -i.bak s/a/b/ devlib/a.h", "cp x.h ntlip7/devlib/", "tee ntlip7/devlib/a.h < x",
                  "cat >> ~/.claude/projects/p/memory/a.md", "echo k 2> /r/.env", "cat < .env",
                  "cat > ntlip7/devlib/a.h <<'EOF'\nint x;\nEOF", "git rm -r ntlip7/devlib/ace"]:
            self.assertTrue(self.blocked(c), c)

    def test_after_shell_keywords(self):
        for c in ["if true; then rm -rf /; fi", "for x in a; do git reset --hard; done", "{ rm -rf /; }",
                  "if git commit; then :; fi", "if a; then b; elif git commit; then c; else d; fi",
                  "if a; then b; else git commit; fi", "while true; do sudo git commit -m x; done",
                  "until git commit; do :; done", "! git commit", "time { git commit; }", "f() { rm -rf /; }",
                  "function f { rm -rf /; }", "coproc git commit", "if true; then rm ntlip7/devlib/a.h; fi",
                  "for f in a; do sed -i s/a/b/ ntlip7/devlib/a.h; done", "{ cd ntlip7; rm devlib/a.h; }",
                  "if true; then bash -c 'git commit'; fi"]:
            self.assertTrue(self.blocked(c), c)
        for c in ["if true; then rm -rf build; fi", "for x in a; do git status; done", "{ ls; }",
                  "echo then git commit", "echo { rm -rf / }", "for x in rm -rf /; do echo $x; done",
                  "if true; then cat ntlip7/devlib/a.h; fi", "grep -r do git commit"]:
            self.assertFalse(self.blocked(c), c)

    def test_shell_c_with_other_options(self):
        for c in ["bash -lc 'rm -rf /'", "bash -ec 'git commit'", "sh -cx 'git commit'", "bash -c -l 'git commit'",
                  "bash -l -c 'git commit'", "bash -euo pipefail -c 'git commit'", "bash -euoc pipefail 'git commit'",
                  "bash --rcfile x -c 'git commit'", "bash --norc -lc 'git commit'", "bash -c -- 'git commit'",
                  "bash -lc 'echo x > ntlip7/devlib/a.h'"]:
            self.assertTrue(self.blocked(c), c)
        for c in ["bash -lc 'git status'", "bash -lc 'rm -rf build'", "bash -l build.sh", "bash build.sh -c 'git commit'",
                  "bash -lc 'echo \"git commit\"'", "bash --rcfile c x.sh"]:
            self.assertFalse(self.blocked(c), c)

    def test_no_false_alarms(self):
        for c in ["git commit-tree x", "grep -r 'git commit' docs/", "cat ntlip7/devlib/a.h", "make 2>&1 | tail",
                  "python3 - <<'EOF'\nos.system('git commit')\nrm -rf /\nEOF", "sed -n 1,5p ntlip7/devlib/a.h",
                  "cp ntlip7/devlib/a.h /tmp/", "echo '# git commit'", "ls # git commit", "echo hi > out.txt"]:
            self.assertFalse(self.blocked(c), c)

    def test_writes_follow_cd(self):
        self.assertEqual(core.bash_writes("cd src && echo x > a.c; tee -a b.c", "/r"), ["/r/src/a.c", "/r/src/b.c"])

    def test_symlink_into_protected(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "ntlip7/devlib"))
            os.symlink(os.path.join(d, "ntlip7/devlib"), os.path.join(d, "link"))
            self.assertIsNotNone(core.check_write(os.path.join(d, "link/a.h"), d, self.CFG))
        finally:
            rmtree(d)

    def test_agent_config_asks(self):
        home = os.path.expanduser("~")
        self.assertIsNotNone(core.check_agent_config(home + "/.claude/settings.json"))
        self.assertIsNotNone(core.check_agent_config(home + "/.claude/plugins/cache/x/hooks/hooks.json"))
        self.assertIsNotNone(core.check_agent_config(home + "/.codex/hooks.json"))
        self.assertIsNone(core.check_agent_config(home + "/agent-harness/hooks/hooks.json"))


class WindowsPaths(unittest.TestCase):
    """Windows behaviour simulated on any OS: backslashes, drive letters, Git Bash /c/ paths, case."""
    CFG = {"protected_paths": ["ntlip7/devlib/"], "rules": [
        {"name": "swcom", "tools": "Edit|Write", "pattern": "/src/include/SWCOM\\.h$", "message": "m"}]}

    def setUp(self):
        self.saved = core.WINDOWS
        core.WINDOWS = True

    def tearDown(self):
        core.WINDOWS = self.saved

    def test_backslash_paths_are_caught(self):
        self.assertIsNotNone(core.check_write("C:\\Users\\me\\.claude\\projects\\p\\memory\\a.md", None,
                                              {"block_local_memory": True}))
        self.assertIsNotNone(core.check_agent_config("C:\\Users\\me\\.claude\\settings.json"))
        self.assertIsNotNone(core.check_secret("C:\\proj\\.env", {}))
        self.assertIsNotNone(core.check_write("C:\\proj\\.harness.json", "C:\\proj", {}))

    def test_protected_is_case_insensitive(self):
        self.assertEqual(core._rel("C:/Proj/NTLIP7/devlib/a.h", "c:/proj"), "ntlip7/devlib/a.h")
        self.assertIsNone(core._rel("C:/other/a.h", "C:/proj"))

    def test_git_bash_paths(self):
        self.assertTrue(core._resolve("/c/Users/me/a.txt", "/x").endswith("C:/Users/me/a.txt"))
        cfg, _ = core.validate_config(self.CFG)
        self.assertIsNotNone(core.check_rules_file(core.slash("C:\\v\\src\\include\\SWCOM.h"), cfg))


class Utf8(unittest.TestCase):
    def test_non_utf8_locale(self):
        """Korean Windows reads files and stdin as CP949 by default; the hook must not care."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w", encoding="utf-8") as f:
                json.dump({"rules": [{"name": "k", "tools": "Write", "pattern": "한글", "message": "한글 메시지"}]},
                          f, ensure_ascii=False)
            env = dict(os.environ, PYTHONIOENCODING="cp949", LC_ALL="C", LANG="C",
                       PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
            r = subprocess.run([sys.executable, HOOK, "pre"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               input=json.dumps({"cwd": d, "tool_name": "Write",
                                                 "tool_input": {"file_path": d + "/한글.txt"}}, ensure_ascii=False).encode("utf-8"))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("한글 메시지", r.stderr.decode("utf-8"))


class Write(unittest.TestCase):
    def test_memory(self):
        on = {"block_local_memory": True}
        self.assertIsNotNone(core.check_write("/home/u/.claude/projects/-home-u-x/memory/a.md", None, on))
        self.assertIsNone(core.check_write("/home/u/.claude/projects/-home-u-x/memory/a.md", None, {}))  # off by default
        self.assertIsNone(core.check_write("/home/u/notes/memory/a.md", None, on))

    def test_config_and_protected(self):
        self.assertIsNotNone(core.check_write("/r/.harness.json", "/r", {}))
        with tempfile.TemporaryDirectory() as d:  # harness-init: only a project's first config may be written
            cfg = os.path.join(d, ".harness.json")
            self.assertIsNone(core.check_write(cfg, None, {}))
            with open(cfg, "w") as f:
                f.write("{}")
            self.assertIsNotNone(core.check_write(cfg, None, {}))                                  # change it
            self.assertIsNotNone(core.check_write(os.path.join(d, "sub", ".harness.json"), None, {}))  # nested override
        self.assertIsNotNone(core.check_write("/r/ntlip7/devlib/ace/x.h", "/r", VEIR))
        self.assertIsNotNone(core.check_write("/r/tests/third_party/gtest.h", "/r", VEIR))
        self.assertIsNone(core.check_write("/r/src/main.c", "/r", VEIR))
        self.assertIsNone(core.check_write("/r/tests/third_party_notes.md", "/r", VEIR))

    def test_encoding(self):
        euckr = "/* 한글 주석 */\n".encode("euc-kr")
        self.assertIsNotNone(core.check_encoding(euckr, euckr.decode("euc-kr").encode("utf-8")))
        self.assertIsNone(core.check_encoding(euckr, euckr + b"int x;\n"))
        self.assertIsNotNone(core.check_encoding(b"a\n", "a�\n".encode("utf-8")))
        self.assertIsNone(core.check_encoding(None, "새 파일".encode("utf-8")))

    def test_mixed_encoding(self):
        old = "/* 한글 주석 */\nint a;\n".encode("euc-kr")
        for new in (old + "/* 추가 */\n".encode("utf-8"), old.replace(b" */", " 추가 */".encode("utf-8"))):
            self.assertIsNotNone(core.check_encoding(old, new))
            self.assertIsNone(core.check_encoding(new, new + b"int b;\n"))  # mixed before the edit: not this edit's doing
        for ch in range(0xAC00, 0xD7A4):  # no Korean syllable in EUC-KR is taken for UTF-8
            try:
                self.assertIsNone(core.check_encoding(old, old + chr(ch).encode("euc-kr") * 3 + b"\n"), chr(ch))
            except UnicodeEncodeError:
                pass
        self.assertIsNone(core.check_encoding(b"\0\xff", b"\0\xff" + "가".encode("utf-8")))  # binary

    def test_mv_takes_the_source_away(self):
        for c in ("mv .harness.json x", "mv -t /tmp a .harness.json"):
            self.assertIn("/r/.harness.json", core.bash_writes(c, "/r"))
        self.assertEqual(core.bash_writes("cp a b", "/r"), ["/r/b"])


RULES = {"rules": [
    {"name": "no-eir-makefile", "tools": "Edit|Write", "pattern": r"Makefile\.(eir|hss)$", "message": "other product"},
    {"name": "ask-isql", "tools": "Bash", "pattern": r"\bisql\b", "effect": "ask", "message": "direct DB"}]}


class Rules(unittest.TestCase):
    def cfg(self, raw):
        cfg, errors = core.validate_config(raw)
        self.assertEqual(errors, [])
        return cfg

    def test_match(self):
        cfg = self.cfg(RULES)
        self.assertEqual(core.check_rules("Edit", "/r/src/Makefile.eir", cfg)[0], "block")
        self.assertIsNone(core.check_rules("Read", "/r/src/Makefile.eir", cfg))  # tools filter
        self.assertIsNone(core.check_rules("Edit", "/r/src/Makefile", cfg))
        self.assertEqual(core.check_rules("Bash", "isql -u sys", cfg)[0], "ask")

    def test_validation(self):
        cfg, errors = core.validate_config({"verify": 3, "bogus": 1, "rules": [
            {"name": "a", "pattern": "(", "message": "m"}, {"name": "b", "message": "m"},
            {"name": "c", "pattern": "x", "message": "m", "effect": "warn"},
            {"name": "ok", "pattern": "x", "message": "m"}]})
        self.assertEqual(len(errors), 5, errors)
        self.assertEqual([r["name"] for r in cfg["rules"]], ["ok"])
        self.assertNotIn("verify", cfg)


class UserConfig(unittest.TestCase):
    def test_project_adds_to_user_config(self):
        with tempfile.TemporaryDirectory() as d:
            up, proj = os.path.join(d, "user.json"), os.path.join(d, "p")
            with open(up, "w") as f:
                json.dump({"deny_commands": ["b"], "session_start": "user", "block_local_memory": True, "verify": "make"}, f)
            os.makedirs(proj)
            with open(os.path.join(proj, ".harness.json"), "w") as f:
                json.dump({"deny_commands": ["b", "c"], "session_start": "project", "block_local_memory": False}, f)
            os.environ["AGENT_HARNESS_USER_CONFIG"] = up
            try:
                root, cfg, errs = core.find_config(d)
                self.assertEqual((root, cfg["deny_commands"], cfg["session_start"], errs), (None, ["b"], "user", []))
                _, cfg, _ = core.find_config(proj)
                self.assertEqual((cfg["deny_commands"], cfg["session_start"], cfg["verify"]), (["b", "c"], "project", "make"))
                self.assertTrue(cfg["block_local_memory"])  # a repository cannot switch off the user's guard
                self.assertIsNotNone(core.check_write(up, None, {}))  # the agent cannot change the user's settings
                os.environ["AGENT_HARNESS_USER_CONFIG"] = os.path.join(d, "new.json")
                self.assertIsNone(core.check_write(os.path.join(d, "new.json"), None, {}))  # harness-init may create it
            finally:
                os.environ["AGENT_HARNESS_USER_CONFIG"] = os.path.join(HERE, "no-user-config.json")

    def test_project_cannot_lower_the_profile(self):
        for user, project, want in [("strict", "lightweight", "strict"), ("strict", "standard", "strict"),
                                    ("standard", "lightweight", "standard"), ("lightweight", "strict", "strict"),
                                    ("standard", "strict", "strict")]:
            self.assertEqual(core._merge({"profile": user}, {"profile": project})["profile"], want, (user, project))
        self.assertEqual(core._merge({}, {"profile": "lightweight"})["profile"], "lightweight")  # the user set none
        self.assertEqual(core._merge({"profile": "strict"}, {})["profile"], "strict")

    def test_project_allow_paths_only_open_its_own_certificates(self):
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "p")
            os.makedirs(os.path.join(proj, "tests/certs"))
            for p in ("p/tests/certs/ca.pem", "p/top.key", "p/.env", "p/.env.key", "p/id_rsa", "p/credentials.json", "out.pem"):
                open(os.path.join(d, p), "w").close()
            os.symlink(os.path.join(proj, "id_rsa"), os.path.join(proj, "link.pem"))
            os.symlink(os.path.join(d, "out.pem"), os.path.join(proj, "outlink.pem"))

            def allowed(name, patterns):
                with open(os.path.join(proj, ".harness.json"), "w") as f:
                    json.dump({"allow_paths": patterns}, f)
                root, cfg, errs = core.find_config(proj)
                self.assertEqual(errs, [])
                path = os.path.normpath(os.path.join(proj, name))
                got = {core.check_secret(path, cfg) is None, core.check_write(path, root, cfg) is None,
                       core.check_command("cat " + name, cfg, proj) is None}
                self.assertEqual(len(got), 1, name)  # Read, Write and the shell agree
                return got.pop()

            for g in ("tests/certs/*.pem", "*tests/certs/*.pem", "*/certs/ca.pem", "ca.pem", "*.pem", "*"):
                self.assertTrue(allowed("tests/certs/ca.pem", [g]), g)
            self.assertTrue(allowed("top.key", ["*"]))
            self.assertFalse(allowed("top.key", ["tests/certs/*"]))
            for name in (".env", ".env.key", "id_rsa", "credentials.json", "../out.pem", "link.pem", "outlink.pem"):
                self.assertFalse(allowed(name, ["*", os.path.basename(name), os.path.join(d, "*")]), name)

            up = os.path.join(d, "user.json")
            with open(up, "w") as f:
                json.dump({"allow_paths": ["*/p/.env"]}, f)
            os.environ["AGENT_HARNESS_USER_CONFIG"] = up
            try:
                self.assertTrue(allowed(".env", []))  # the user's own allow_paths are not limited
                self.assertFalse(allowed("id_rsa", ["*"]))
            finally:
                os.environ["AGENT_HARNESS_USER_CONFIG"] = os.path.join(HERE, "no-user-config.json")

    def test_wrong_types_do_not_crash_the_guards(self):
        """A crashed hook lets the call through, so a bad project config would switch the guards off."""
        for bad in ({"allow_paths": [1]}, {"deny_commands": [1]}, {"protected_paths": [None]},
                    {"rules": [{"name": "a", "pattern": "x", "message": "m", "tools": 1}]}):
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, ".harness.json"), "w") as f:
                    json.dump(bad, f)
                for tool, ti in (("Bash", {"command": "git reset --hard"}), ("Write", {"file_path": d + "/.env"})):
                    r = subprocess.run([sys.executable, HOOK, "pre"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       input=json.dumps({"cwd": d, "tool_name": tool, "tool_input": ti}).encode())
                    self.assertEqual(r.returncode, 2, (bad, tool, r.stdout))
        cfg, errors = core.validate_config({"allow_paths": ["a.pem", 1]})
        self.assertEqual((cfg, len(errors)), ({"allow_paths": ["a.pem"]}, 1))  # the valid part still applies

    def test_nothing_is_configured_by_default(self):
        self.assertEqual(core.find_config(tempfile.gettempdir())[1], {})

    def test_bad_profile(self):
        self.assertEqual(core.validate_config({"profile": "strict"}), ({"profile": "strict"}, []))
        cfg, errors = core.validate_config({"profile": "paranoid"})
        self.assertEqual((cfg, len(errors)), ({}, 1))

    def test_session_start_text_from_user_config(self):
        with tempfile.TemporaryDirectory() as d:
            up = os.path.join(d, "user.json")
            with open(up, "w") as f:
                json.dump({"session_start": "read my notes"}, f)
            r = subprocess.run([sys.executable, HOOK, "start"], input=json.dumps({"cwd": d}).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=dict(os.environ, AGENT_HARNESS_USER_CONFIG=up))
            out = json.loads(r.stdout.decode())["hookSpecificOutput"]
            self.assertEqual((out["hookEventName"], out["additionalContext"]), ("SessionStart", "read my notes"))
            self.assertNotIn("systemMessage", json.loads(r.stdout.decode()))

    def test_missing_user_config_is_reported_at_start(self):
        r = subprocess.run([sys.executable, HOOK, "start"], input=json.dumps({"cwd": tempfile.gettempdir()}).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertIn("harness-init", json.loads(r.stdout.decode())["systemMessage"])


class Completion(unittest.TestCase):
    def test_issues(self):
        added = {"t/a_test.go": ["\tt.Skip(\"later\")"], "x.py": ["    raise NotImplementedError"],
                 "tests/foo_test.cpp": ["TEST(Foo, DISABLED_Bar) {"], "ok.c": ["int x = 1; // not skipped"]}
        issues = core.completion_issues(added, ["tests/old_test.py", "src/gone.c"])
        self.assertEqual(len(issues), 4, issues)
        self.assertEqual(core.completion_issues({"a.c": ["skip(x);", "it.skipped = 1;"]}, []), [])

    def test_credential_is_reported_without_its_value(self):
        key = "AKIA" + "A" * 16
        issues = core.completion_issues({"a.py": ["KEY = '{}'".format(key)]}, [])
        self.assertEqual(len(issues), 1)
        self.assertNotIn(key, issues[0])

    def test_parse_added(self):
        diff = "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1 +1 @@\n-old\n+new\n"
        self.assertEqual(core.parse_added(diff), {"f": ["new"]})


class ClaudeAdapter(unittest.TestCase):
    def run_hook(self, mode, event):
        return subprocess.run([sys.executable, HOOK, mode], input=json.dumps(event).encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_pre_blocks_and_allows(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump(VEIR, f)
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}})
            self.assertEqual(r.returncode, 2)
            self.assertIn(b"deny_commands", r.stderr)
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": "git status"}})
            self.assertEqual(r.returncode, 0)
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Read", "tool_input": {"file_path": d + "/.env"}})
            self.assertEqual(r.returncode, 2)

    def test_rules_and_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfgp = os.path.join(d, ".harness.json")
            with open(cfgp, "w") as f:
                json.dump(RULES, f)
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": "isql -s x"}})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout.decode())["hookSpecificOutput"]["permissionDecision"], "ask")
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Write", "tool_input": {"file_path": d + "/Makefile.hss"}})
            self.assertEqual(r.returncode, 2)
            self.assertIn(b"no-eir-makefile", r.stderr)
            with open(cfgp, "w") as f:
                f.write("{broken")
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": "ls"}})
            self.assertEqual(r.returncode, 0)
            self.assertIn("not valid JSON", json.loads(r.stdout.decode())["systemMessage"])
            r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": "git reset --hard"}})
            self.assertEqual(r.returncode, 2)  # built-in guards still apply with a broken config

    def test_rules_see_git_without_options(self):
        push = {"rules": [{"name": "push", "tools": "Bash", "pattern": r"\bgit\s+(-C\s+\S+\s+)?push\b", "message": "m"}]}
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump(push, f)
            for c, code in [("git -c core.pager=cat push origin main", 2), ("git --no-pager push", 2),
                            ("sudo git push", 2), ("git stash push", 0), ("git log --grep=push", 0),
                            ("cat > notes.md <<'EOF'\nnever git push here\nEOF", 0)]:
                r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": c}})
                self.assertEqual(r.returncode, code, c)

    def test_every_write_is_judged_by_its_own_project(self):
        cfg = {"deny_commands": ["git push"], "protected_paths": ["lib/"], "keep_encoding": True,
               "rules": [{"name": "gen", "tools": "Edit|Write", "pattern": r"gen\.c$", "message": "m"}]}
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as other:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump(cfg, f)
            for cwd, c in [(d, "echo x > {o}/x && echo y > lib/a.c"), (d, "echo x > {o}/x; git push"),
                           (d, "echo x > {o}/x; sed -i s/a/b/ gen.c"), (other, "echo x > x; echo y > {d}/lib/a.c"),
                           (other, "echo x > x; cd {d} && git push")]:
                r = self.run_hook("pre", {"cwd": cwd, "tool_name": "Bash", "tool_input": {"command": c.format(o=core.slash(other), d=core.slash(d))}})
                self.assertEqual(r.returncode, 2, c)
            for c in ("echo x > {o}/lib/a.c", "echo x > {o}/x && make"):
                r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": c.format(o=other)}})
                self.assertEqual((r.returncode, r.stdout), (0, b""), c)

    def test_block_wins_over_ask(self):
        rules = [{"name": "commit", "pattern": r"\bgit commit\b", "message": "m", "effect": "ask"},
                 {"name": "push", "pattern": r"\bgit push\b", "message": "m"}]
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump({"rules": rules}, f)
            for c, code in [("git commit -m x && git push", 2), ("git commit -m x && git --no-pager push", 2),
                            ("echo {} > ~/.claude/settings.json && git push", 2), ("git commit -m x", 0)]:
                r = self.run_hook("pre", {"cwd": d, "tool_name": "Bash", "tool_input": {"command": c}})
                self.assertEqual(r.returncode, code, c)
            self.assertIn(b'"ask"', r.stdout)

    def test_codex_apply_patch(self):
        """Codex edits files with apply_patch: the file guards and Edit/Write rules see every file in the patch."""
        cfg = dict(VEIR, rules=RULES["rules"])
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump(cfg, f)
            for head, code in [("Update File: src/a.c", 0), ("Add File: ntlip7/devlib/x.h", 2), ("Delete File: .harness.json", 2),
                               ("Update File: a.c\n*** Move to: tests/third_party/a.c", 2), ("Add File: .env", 2),
                               ("Update File: Makefile.eir", 2), ("Update File: a.c\n*** Update File: ntlip7/devlib/x.h", 2)]:
                patch = "*** Begin Patch\n*** {}\n@@\n-a\n+b\n*** End Patch".format(head)
                r = self.run_hook("pre", {"cwd": d, "tool_name": "apply_patch", "tool_input": {"command": patch}})
                self.assertEqual(r.returncode, code, head)

    def test_codex_ask_becomes_block(self):
        """Codex runs the tool anyway when a hook answers ask."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump(RULES, f)
            r = subprocess.run([sys.executable, HOOK, "pre"], env=dict(os.environ, PLUGIN_ROOT="/x"),
                               input=json.dumps({"cwd": d, "tool_name": "Bash", "tool_input": {"command": "isql"}}).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((r.returncode, r.stdout), (2, b""))
            self.assertIn(b"direct DB", r.stderr)

    def test_internal_error_is_visible(self):
        r = subprocess.run([sys.executable, HOOK, "pre"], input=b"not json", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("internal error", json.loads(r.stdout.decode())["systemMessage"])

    def test_post_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".harness.json"), "w") as f:
                json.dump({"keep_encoding": True}, f)
            src = os.path.join(d, "a.c")
            with open(src, "wb") as f:
                f.write("/* 한글 */\n".encode("euc-kr"))
            git = ["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t"]
            subprocess.run(git + ["init", "-q"], check=True)
            subprocess.run(git + ["add", "."], check=True)
            subprocess.run(git + ["commit", "-qm", "x"], check=True)
            ev = {"cwd": d, "tool_name": "Edit", "tool_input": {"file_path": src}}
            self.assertEqual(self.run_hook("post", ev).returncode, 0)
            with open(src, "wb") as f:
                f.write("/* 한글 */\n".encode("utf-8"))
            self.assertEqual(self.run_hook("post", ev).returncode, 2)


class StopHook(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.git = ["git", "-C", self.d, "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(self.git + ["init", "-q"], check=True)
        self.write("a.py", "x = 1\n")
        subprocess.run(self.git + ["add", "."], check=True)
        subprocess.run(self.git + ["commit", "-qm", "x"], check=True)

    def tearDown(self):
        rmtree(self.d)
        sid = "t" + os.path.basename(self.d)
        state = os.path.join(tempfile.gettempdir(), "agent-harness-{}.json".format(sid))
        for p in (state, state + ".lock"):
            if os.path.exists(p):
                os.remove(p)

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def hook(self, mode, cwd=None, event=None, **env):
        ev = dict(event or {}, cwd=cwd or self.d, session_id="t" + os.path.basename(self.d))
        r = subprocess.run([sys.executable, HOOK, mode], env=dict(os.environ, **env), input=json.dumps(ev).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return r.returncode, r.stdout.decode() + r.stderr.decode()

    def stop(self):
        return self.hook("stop")

    def turn(self, cwd=None, command="make"):
        """A turn in which the agent ran a command. The test then makes the change that command made."""
        self.hook("prompt", cwd)
        self.assertEqual(self.hook("pre", cwd, {"tool_name": "Bash", "tool_input": {"command": command}})[0], 0)

    def test_codex_plugin_checkout_keeps_trusted_index(self):
        # Same contents, different stat data: git diff would refresh the cached plugin's index.
        os.utime(os.path.join(self.d, "a.py"), (1000000000, 1000000000))
        index = os.path.join(self.d, ".git", "index")
        with open(index, "rb") as f:
            before = f.read()
        for mode in ("prompt", "stop"):
            self.assertEqual(self.hook(mode, PLUGIN_ROOT=self.d), (0, ""))
        with open(index, "rb") as f:
            self.assertEqual(before, f.read())

    def test_verify_paths_skips_unrelated_edits(self):
        os.makedirs(os.path.join(self.d, "src"))
        self.write(".harness.json", json.dumps({"verify": "false", "verify_paths": ["src/"]}))
        self.turn()
        self.write("README.md", "docs\n")
        self.assertEqual(self.stop(), (0, ""))
        self.write("src/b.py", "y = 2\n")
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("Verify failed", out)

    def test_agent_commit_is_still_checked(self):
        self.write(".harness.json", json.dumps({"verify": "true"}))
        subprocess.run(self.git + ["add", ".harness.json"], check=True)
        subprocess.run(self.git + ["commit", "-qm", "cfg"], check=True)
        self.turn()
        self.write("a.py", "def f():\n    raise NotImplementedError\n")
        subprocess.run(self.git + ["commit", "-qam", "agent commits"], check=True)  # tree is clean again
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("stub", out)

    def test_users_own_skip_is_not_blamed_on_agent(self):
        self.write(".harness.json", json.dumps({"verify": "true"}))
        self.write("t_test.py", "@unittest.skip('user wip')\n")   # the user's work in progress
        self.turn()
        self.write("b.py", "y = 1\n")                             # the agent's change
        code, out = self.stop()
        self.assertEqual(code, 0, out)
        self.assertIn("verified", out)

    def test_encoding_broken_by_shell_edit(self):
        self.write(".harness.json", json.dumps({"keep_encoding": True}))
        with open(os.path.join(self.d, "k.c"), "wb") as f:
            f.write("/* 한글 */\n".encode("euc-kr"))
        subprocess.run(self.git + ["add", "."], check=True)
        subprocess.run(self.git + ["commit", "-qm", "k"], check=True)
        self.turn()
        with open(os.path.join(self.d, "k.c"), "wb") as f:      # e.g. a python script rewrote it as UTF-8
            f.write("/* 한글 */\nint x;\n".encode("utf-8"))
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("Encoding damaged", out)

    def test_protected_path_changed_by_shell(self):
        self.write(".harness.json", json.dumps({"protected_paths": ["vendor/"]}))
        os.makedirs(os.path.join(self.d, "vendor"))
        self.write("vendor/v.c", "int v;\n")
        subprocess.run(self.git + ["add", "."], check=True)
        subprocess.run(self.git + ["commit", "-qm", "v"], check=True)
        self.turn()
        self.write("vendor/v.c", "int v = 1;\n")   # e.g. patch or git apply, which PreToolUse cannot see
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("vendor/v.c", out)

    def test_korean_file_name(self):
        self.write(".harness.json", json.dumps({"verify": "true"}))
        self.turn()
        self.write("한글_test.py", "@unittest.skip('x')\n")   # git would print this name quoted without quotepath=off
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("한글_test.py", out)

    def test_user_edits_and_questions_do_not_trigger(self):
        self.write(".harness.json", json.dumps({"verify": "false"}))
        self.write("a.py", "x = 2  # the user's own edit\n")
        self.hook("prompt")                         # turn starts with the user's changes in the tree
        self.assertEqual(self.stop(), (0, ""))      # agent only answered: nothing runs
        self.turn()
        self.write("b.py", "y = 1\n")              # this turn the agent changes something
        self.assertEqual(self.stop()[0], 2)         # verify runs (and fails)

    def test_session_opened_outside_the_repo(self):
        """Claude opened in home, editing a repo below it: that repo's .harness.json still applies."""
        self.write(".harness.json", json.dumps({"verify": "false", "protected_paths": ["lib/"]}))
        home = tempfile.mkdtemp()
        self.addCleanup(rmtree, home)
        ev = {"cwd": home, "session_id": "t" + os.path.basename(self.d)}

        def hook(mode, **kw):
            r = subprocess.run([sys.executable, HOOK, mode], input=json.dumps(dict(ev, **kw)).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return r.returncode, r.stdout.decode() + r.stderr.decode()

        edit = lambda p: {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.d, p)}}
        self.assertEqual(hook("pre", **edit("lib/x.c"))[0], 2)     # protected_paths
        hook("prompt")
        self.assertEqual(hook("stop"), (0, ""))                     # home is no repo: nothing to check
        self.assertEqual(hook("pre", **edit("b.py"))[0], 0)
        self.write("b.py", "y = 1\n")
        code, out = hook("stop")
        self.assertEqual(code, 2, out)                              # verify of the repo ran
        self.assertIn("Verify failed", out)

    def test_script_write_in_repo_outside_cwd(self):
        """Session in another folder, the agent cds into this repo and a script writes a protected file."""
        self.write(".harness.json", json.dumps({"protected_paths": ["vendor/"]}))
        os.makedirs(os.path.join(self.d, "vendor"))
        self.write("vendor/v.c", "int v;\n")
        subprocess.run(self.git + ["add", "."], check=True)
        subprocess.run(self.git + ["commit", "-qm", "v"], check=True)
        home = tempfile.mkdtemp()
        self.addCleanup(rmtree, home)
        ev = {"cwd": home, "session_id": "t" + os.path.basename(self.d)}
        run = lambda mode, **kw: subprocess.run([sys.executable, HOOK, mode], input=json.dumps(dict(ev, **kw)).encode(),
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        run("prompt")
        cmd = "cd {} && python3 -c \"open('vendor/v.c','a').write('int w;')\"".format(core.slash(self.d))
        self.assertEqual(run("pre", tool_name="Bash", tool_input={"command": cmd}).returncode, 0)
        self.write("vendor/v.c", "int v;\nint w;\n")   # what the script did
        r = run("stop")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(b"Protected path changed", r.stderr)

    def test_session_opened_through_a_symlink(self):
        self.write(".harness.json", json.dumps({"protected_paths": ["a.py"]}))
        link = self.d + "_link"
        os.symlink(self.d, link)
        self.addCleanup(os.remove, link)
        self.turn(link)
        self.write("a.py", "x = 2\n")
        code, out = self.hook("stop", link)
        self.assertEqual(code, 2, out)
        self.assertIn("Protected path changed", out)

    def test_verify_timeout_kills_the_whole_build(self):
        self.write(".harness.json", json.dumps({"verify": "(sleep 2; touch survived) & wait", "verify_timeout": 1}))
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("timed out", out)
        time.sleep(1.5)
        self.assertFalse(os.path.exists(os.path.join(self.d, "survived")))

    def test_lightweight_skips_verify_but_not_guards(self):
        self.write(".harness.json", json.dumps({"verify": "false", "profile": "lightweight", "protected_paths": ["a.py"]}))
        self.turn()
        self.write("b.py", "y = 1\n")
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(self.hook("stop", AGENT_HARNESS_PROFILE="standard")[0], 0)  # this content was already settled
        self.write("a.py", "x = 2\n")
        self.assertEqual(self.stop()[0], 2)

    def test_strict_asks_for_a_review_once(self):
        self.write(".harness.json", json.dumps({"verify": "echo x >> {}.log".format(core.slash(self.d)), "profile": "strict"}))
        self.addCleanup(lambda: os.remove(self.d + ".log"))
        self.write("b.py", "y = 1\n")
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("independent review", out)
        code, out = self.stop()
        self.assertEqual(code, 0, out)
        self.assertIn("verified: `echo", out)
        self.assertIn("unverified: no independent review", out)
        with open(self.d + ".log") as f:
            self.assertEqual(len(f.readlines()), 1)  # the same content is not built twice
        self.write("b.py", "y = 2\n")
        head = subprocess.check_output(self.git + ["rev-parse", "HEAD"]).decode().strip()
        review.save_state(self.d, {"base": head, "runs": {head: 1}, "not_sent": ["i18n.key"], "started": time.time(), "sig": review.signature(self.d, head),
                                   "reviewer": "codex", "status": "approved", "findings": 0})
        code, out = self.stop()
        self.assertEqual(code, 0, out)
        self.assertIn("reviewed by codex: approved", out)
        self.assertIn("not shown to the reviewer: i18n.key", out)
        self.write("b.py", "y = 3\n")  # changed after the review
        self.assertEqual(self.stop()[0], 2)

    def test_strict_review_must_cover_the_agents_commits(self):
        self.write(".harness.json", json.dumps({"profile": "strict", "verify": "true", "verify_paths": ["src/"]}))
        self.turn()
        self.write("db.sql", "drop index i;\n")
        subprocess.run(self.git + ["add", "db.sql"], check=True)
        subprocess.run(self.git + ["commit", "-qm", "agent"], check=True)
        self.write("a.py", "x = 2\n")
        head = subprocess.check_output(self.git + ["rev-parse", "HEAD"]).decode().strip()
        rec = {"base": head, "runs": {head: 1}, "not_sent": [], "started": time.time(), "sig": review.signature(self.d, head),
               "reviewer": "codex", "status": "approved", "findings": 0}
        review.save_state(self.d, rec)                   # only the last, uncommitted line was reviewed
        code, out = self.stop()                          # and nothing under verify_paths changed
        self.assertEqual(code, 2, out)
        base = subprocess.check_output(self.git + ["rev-parse", "HEAD~1"]).decode().strip()
        self.assertIn("--base " + base[:12], out)
        review.save_state(self.d, dict(rec, base=base, sig=review.signature(self.d, base)))
        self.assertIn("reviewed by codex", self.stop()[1])

    def test_protected_symlink_changed_by_shell(self):
        self.write(".harness.json", json.dumps({"protected_paths": ["vendor/"]}))
        os.makedirs(os.path.join(self.d, "vendor"))
        os.symlink("a", os.path.join(self.d, "vendor/l"))
        subprocess.run(self.git + ["add", "."], check=True)
        subprocess.run(self.git + ["commit", "-qm", "v"], check=True)
        self.turn()
        os.remove(os.path.join(self.d, "vendor/l"))
        os.symlink("/etc/hostname", os.path.join(self.d, "vendor/l"))
        self.assertIn("Protected path changed", self.stop()[1])

    @unittest.skipIf(os.name == "nt", "no SIGTERM to catch there: terminate() ends the hook at once")
    def test_interrupt_stops_verify(self):
        self.write(".harness.json", json.dumps({"verify": "touch started; sleep 1; touch survived"}))
        p = subprocess.Popen([sys.executable, HOOK, "stop"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdin.write(json.dumps({"cwd": self.d, "session_id": "t" + os.path.basename(self.d)}).encode())
        p.stdin.close()
        while not os.path.exists(os.path.join(self.d, "started")):
            time.sleep(0.02)
        p.terminate()
        p.wait()
        p.stdout.close()
        p.stderr.close()
        time.sleep(1.2)
        self.assertFalse(os.path.exists(os.path.join(self.d, "survived")))

    def test_guards_work_without_the_review_skill(self):
        plugin = tempfile.mkdtemp()
        self.addCleanup(rmtree, plugin)
        shutil.copytree(os.path.join(HERE, "..", "guard"), os.path.join(plugin, "guard"))
        self.write(".harness.json", json.dumps({"profile": "strict", "verify": "true"}))
        self.write("b.py", "y = 1\n")

        def hook(mode, **kw):
            r = subprocess.run([sys.executable, os.path.join(plugin, "guard", "hook.py"), mode], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, input=json.dumps(dict(kw, cwd=self.d, session_id="t" + os.path.basename(self.d))).encode())
            return r.returncode, (r.stdout + r.stderr).decode()

        self.assertEqual(hook("pre", tool_name="Bash", tool_input={"command": "git reset --hard"})[0], 2)
        code, out = hook("stop")
        self.assertEqual(code, 0, out)
        self.assertIn("verified: `true` passed", out)
        self.assertIn("cross-review skill is not installed", out)

    def test_reviewer_process_gets_no_stop_checks(self):
        self.write(".harness.json", json.dumps({"verify": "false"}))
        self.assertEqual(self.hook("stop", AGENT_HARNESS_REVIEW="1"), (0, ""))

    def test_clean_tree_is_silent(self):
        self.assertEqual(self.stop(), (0, ""))

    def test_verify_fail_blocks_then_gives_up(self):
        self.write(".harness.json", json.dumps({"verify": "false"}))
        for i in range(3):
            code, out = self.stop()
            self.assertEqual(code, 2, out)
            self.assertIn("try {}/3".format(i + 1), out)
        code, out = self.stop()
        self.assertEqual(code, 0)
        self.assertIn("still failing", out)

    def test_verify_pass_and_stub_warning_once(self):
        self.write(".harness.json", json.dumps({"verify": "true"}))
        self.write("a.py", "def f():\n    raise NotImplementedError\n")
        code, out = self.stop()
        self.assertEqual(code, 2)
        self.assertIn("stub", out)
        code, out = self.stop()
        self.assertEqual(code, 0)
        self.assertIn("verified", out)
        self.assertEqual(self.stop(), (0, ""))  # unchanged since last check

    def test_idle_turn_is_not_blamed_for_another_agents_change(self):
        self.write(".harness.json", json.dumps({"verify": "false", "protected_paths": ["a.py"]}))
        self.hook("prompt")
        self.hook("pre", event={"tool_name": "Read", "tool_input": {"file_path": self.d + "/a.py"}})
        self.write("a.py", "x = 2  # another agent in the same folder\n")
        self.assertEqual(self.stop(), (0, ""))
        self.turn()
        self.write("a.py", "x = 3\n")
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("did not make", out)  # never a plain order to restore: it may be someone else's work

    def test_repository_without_commits(self):
        rmtree(os.path.join(self.d, ".git"))
        subprocess.check_call(self.git + ["init", "-q"])
        self.write(".harness.json", json.dumps({"verify": "false"}))
        self.turn()
        self.assertEqual(self.stop(), (0, ""))   # the files were there before the turn
        self.write("b.py", "y = 1\n")
        self.assertIn("Verify failed", self.stop()[1])
        self.turn()
        self.write("c.py", "z = 1\n")
        subprocess.check_call(self.git + ["add", "."])
        subprocess.check_call(self.git + ["commit", "-qm", "first"])  # the agent's own first commit
        self.assertIn("Verify failed", self.stop()[1])

    def test_strict_review_without_commits(self):
        rmtree(os.path.join(self.d, ".git"))
        subprocess.check_call(self.git + ["init", "-q"])
        self.write(".harness.json", json.dumps({"profile": "strict"}))
        self.turn()
        self.write("b.py", "y = 1\n")
        base = re.search(r"--base (\w+)", self.stop()[1]).group(1)
        self.assertEqual(review.resolve_base(self.d, base), review.resolve_base(self.d, "HEAD"))
        review.save_state(self.d, {"base": base, "runs": {base: 1}, "not_sent": [], "started": time.time(),
                                   "sig": review.signature(self.d, base), "reviewer": "codex", "status": "approved", "findings": 0})
        self.write("b.py", "y = 1\n")
        self.assertIn("reviewed by codex", self.stop()[1])

    def test_worktree_inside_the_repo_is_checked(self):
        self.write(".harness.json", json.dumps({"protected_paths": ["a.py"]}))
        subprocess.check_call(self.git + ["add", "."])
        subprocess.check_call(self.git + ["commit", "-qm", "cfg"])
        subprocess.check_call(self.git + ["worktree", "add", "-q", "wt"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.turn(command="cd wt && ./gen.sh")
        self.write("wt/a.py", "x = 2\n")
        code, out = self.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("Protected path changed", out)

    def test_parallel_first_writes_keep_every_baseline(self):
        home = tempfile.mkdtemp()
        self.addCleanup(rmtree, home)
        repos = [os.path.join(home, "r%d" % i) for i in range(6)]
        for r in repos:
            shutil.copytree(self.d, r)
        self.hook("prompt", home)
        sid = "t" + os.path.basename(self.d)
        ps = []
        for r in repos:
            p = subprocess.Popen([sys.executable, HOOK, "pre"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            ps.append((p, json.dumps({"cwd": home, "session_id": sid, "tool_name": "Edit",
                                      "tool_input": {"file_path": r + "/b.py"}}).encode()))
        for p, ev in ps:
            p.stdin.write(ev)
            p.stdin.close()
        for p, _ in ps:
            self.assertEqual(p.wait(), 0)
        with open(os.path.join(tempfile.gettempdir(), "agent-harness-{}.json".format(sid))) as f:
            self.assertEqual({os.path.basename(t) for t in json.load(f)["turns"]}, {"r%d" % i for i in range(6)})

    def test_no_verify_is_silent(self):
        self.write("b.py", "y = 2\n")
        self.assertEqual(self.stop(), (0, ""))


if __name__ == "__main__":
    unittest.main()
