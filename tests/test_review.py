"""Cross-review with fake `codex` and `claude` commands: no model is called. Live runs are manual."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "guard"), os.path.join(HERE, "..", "skills", "cross-review", "scripts")]
import core  # noqa: E402
import review  # noqa: E402
from util import rmtree  # noqa: E402

SCRIPT = review.__file__
FINDING = {"severity": "high", "file": "a.py", "line": 1, "problem": "p", "evidence": "e", "suggestion": "s",
           "verification": "confirmed"}
APPROVED = {"status": "approved", "findings": [], "not_checked": []}

# Records its arguments and stdin, then answers the way the real CLI does (codex: -o file, claude: JSON envelope).
FAKE = """#!{python}
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
name = os.path.basename(__file__)
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "nested": os.environ.get("AGENT_HARNESS_REVIEW")}}, open(here + "/seen.json", "w"))
plan = json.load(open(here + "/plan.json"))
time.sleep(plan.get("sleep", 0))
sys.stderr.write(plan.get("stderr", ""))
answer = plan.get("answer")
if answer is not None:
    if name == "codex":
        open(sys.argv[sys.argv.index("-o") + 1], "w").write(answer if isinstance(answer, str) else json.dumps(answer))
    else:
        print(json.dumps({{"is_error": plan.get("is_error", False), "result": str(answer), "structured_output": answer}}))
if plan.get("sleep"):
    open(here + "/survived", "w")
sys.exit(plan.get("code", 0))
"""


class Review(unittest.TestCase):
    def setUp(self):
        self.d, self.bin = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(rmtree, self.d)
        self.addCleanup(rmtree, self.bin)
        git = ["git", "-C", self.d, "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.check_call(git + ["init", "-q"])
        self.write("a.py", "x = 1\n")
        subprocess.check_call(git + ["add", "."])
        subprocess.check_call(git + ["commit", "-qm", "x"])
        self.write("a.py", "x = 2\n")
        for name in ("codex", "claude"):
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write(FAKE.format(python=sys.executable))
            os.chmod(path, 0o755)
            if os.name == "nt":  # no #! lines there; npm installs the real CLIs as .cmd files too
                with open(path + ".cmd", "w") as f:
                    f.write('@"{}" "%~dp0{}" %*\n'.format(sys.executable, name))
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"],
                        AGENT_HARNESS_USER_CONFIG=os.path.join(self.bin, "user.json"))
        self.env.pop("AGENT_HARNESS_REVIEW", None)

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def plan(self, **kw):
        with open(os.path.join(self.bin, "plan.json"), "w") as f:
            json.dump(kw, f)

    def seen(self):
        with open(os.path.join(self.bin, "seen.json")) as f:
            return json.load(f)

    def review(self, *args, reviewer="codex", approved=True):
        r = subprocess.run([sys.executable, SCRIPT, "--reviewer", reviewer] + (["--user-approved"] if approved else []) + list(args),
                           cwd=self.d, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.stderr, b"")
        return r.returncode, json.loads(r.stdout.decode())

    def test_both_directions(self):
        self.write("new.py", "y = 1\n")
        for reviewer in ("codex", "claude"):
            self.plan(answer=APPROVED)
            code, out = self.review("--requirements", "x is 2", reviewer=reviewer)
            self.assertEqual((code, out["status"], out["reviewer"]), (0, "approved", reviewer))
            seen = self.seen()
            self.assertEqual(seen["nested"], "1")
            for text in ("+x = 2", "+y = 1", "x is 2"):  # tracked and untracked changes, and the requirements
                self.assertIn(text, seen["stdin"])
            self.assertTrue({"read-only", "--restricted"} & set(seen["argv"]))

    def test_findings_win_over_status(self):
        self.plan(answer=dict(APPROVED, findings=[dict(FINDING, severity="low"), FINDING]))
        code, out = self.review()
        self.assertEqual((code, out["status"]), (1, "changes_requested"))
        self.assertEqual([f["severity"] for f in out["findings"]], ["high", "low"])
        self.plan(answer=dict(APPROVED, findings=[dict(FINDING, severity="low")]))
        self.assertEqual(self.review()[0], 0)

    def test_failures_are_never_an_approval(self):
        for reviewer, plan, reason in [
                ("codex", {"code": 1, "stderr": "Not logged in"}, "auth"),
                ("codex", {"code": 1, "stderr": "You've hit your usage limit."}, "rate_limit"),
                ("claude", {"answer": "You've hit your session limit", "is_error": True, "code": 1}, "rate_limit"),
                ("claude", {"answer": "Invalid API key", "is_error": True}, "auth"),  # exit 0 but is_error
                ("codex", {"code": 1, "stderr": "stream disconnected before completion"}, "network"),
                ("codex", {"code": 9, "stderr": "boom", "answer": APPROVED}, "error"),
                ("codex", {"answer": "Looks good to me!"}, "bad_response"),
                ("codex", {}, "bad_response"),
                ("claude", {}, "bad_response"),
                ("codex", {"answer": {"status": "approved", "findings": [{"severity": "high"}], "not_checked": []}}, "bad_response"),
                ("codex", {"answer": dict(APPROVED, status="incomplete", not_checked=["x"])}, "incomplete")]:
            self.plan(**plan)
            code, out = self.review("--reset", reviewer=reviewer)
            self.assertEqual((code, out["status"], out["reason"]), (2, "failed", reason), plan)
            self.assertTrue(out["next"])
        self.assertNotIn("sig", review.load_state(self.d))

    def test_not_installed(self):
        self.env["PATH"] = os.path.dirname(shutil.which("git"))
        if shutil.which("codex", path=self.env["PATH"]):
            self.skipTest("codex is next to git")
        code, out = self.review()
        self.assertEqual((code, out["reason"]), (2, "not_installed"))
        self.assertEqual(review.load_state(self.d), {})  # did not use up a run

    def test_timeout_and_interrupt_kill_the_reviewer(self):
        self.plan(sleep=2, answer=APPROVED)
        code, out = self.review("--timeout", "1")
        self.assertEqual((code, out["reason"]), (2, "timeout"))
        if os.name == "nt":
            return  # no SIGTERM to catch there: send_signal ends the process at once
        os.remove(os.path.join(self.bin, "seen.json"))
        p = subprocess.Popen([sys.executable, SCRIPT, "--reviewer", "codex", "--user-approved"], cwd=self.d, env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        while not os.path.exists(os.path.join(self.bin, "seen.json")):
            time.sleep(0.02)
        p.send_signal(signal.SIGTERM)
        p.communicate()
        self.assertEqual(p.returncode, 143)
        time.sleep(2.2)
        self.assertFalse(os.path.exists(os.path.join(self.bin, "survived")))

    def test_round_limit(self):
        self.plan(answer=APPROVED)
        for _ in range(review.MAX_RUNS):
            self.assertEqual(self.review()[0], 0)
        code, out = self.review()
        self.assertEqual((code, out["reason"]), (2, "round_limit"))
        self.assertEqual(self.review("--reset")[0], 0)

    def test_reviewer_cannot_start_a_review(self):
        self.env["AGENT_HARNESS_REVIEW"] = "1"
        code, out = self.review()
        self.assertEqual((code, out["reason"]), (2, "nested"))

    def test_consent(self):
        self.plan(answer=APPROVED)
        self.assertEqual(self.review(approved=False)[1]["reason"], "consent")
        self.write(".harness.json", '{"reviewers": ["codex"]}')
        self.assertEqual(self.review(approved=False)[1]["reason"], "consent")  # a repository cannot consent for the user
        with open(self.env["AGENT_HARNESS_USER_CONFIG"], "w") as f:
            json.dump({"reviewers": ["codex"]}, f)
        self.assertEqual(self.review(approved=False)[0], 0)
        self.write(".harness.json", '{"reviewers": []}')
        self.assertEqual(self.review()[1]["reason"], "consent")                # but it can forbid
        os.remove(os.path.join(self.d, ".harness.json"))
        os.makedirs(os.path.join(self.d, "sub"))
        self.write("sub/.harness.json", '{"reviewers": []}')
        self.assertEqual(self.review()[1]["reason"], "consent")                # also for a part of the repository
        os.remove(os.path.join(self.d, "sub/.harness.json"))
        self.assertEqual(review.project_configs("/w/repo", ["a/b.c"]), ["/.harness.json"])  # looks above the repository
        self.write(".harness.json", "{broken")
        self.assertEqual(self.review()[1]["reason"], "config")

    def test_secrets_are_held_back(self):
        token = "ghp_" + "a" * 36
        self.write("server.pem", "PRIVATE\n")
        self.write("b.py", "T = '{}'\n".format(token))
        self.plan(answer=APPROVED)
        _, out = self.review()
        self.assertEqual((out["not_sent"], out["redacted"]), (["server.pem"], 1))
        sent = self.seen()["stdin"]
        self.assertNotIn("PRIVATE", sent)
        self.assertNotIn(token, sent)
        for name in ("SECRET_GLOBS", "SECRET_OK"):
            self.assertEqual(getattr(review, name), getattr(core, name))
        self.assertEqual(review.SECRET_TEXT_RE.pattern, core.SECRET_TEXT_RE.pattern)

    def test_private_key_body_is_redacted(self):
        begin, end = "-----BEGIN PRIVATE " + "KEY-----", "-----END PRIVATE " + "KEY-----"
        for key in (begin + "\\nMIIE\\n" + end, "+  " + begin + "\n+    MIIE\n+  " + end, begin + "\nMIIE"):
            text = review.SECRET_TEXT_RE.sub("[REDACTED]", key + "\ndiff --git a/x b/x\n+kept")
            self.assertNotIn("MIIE", text)
            self.assertIn("+kept", text)

    def test_nested_repository_is_reported(self):
        subprocess.check_call(["git", "init", "-q", os.path.join(self.d, "nested")])
        self.write("nested/n.py", "z = 1\n")
        self.plan(answer=APPROVED)
        self.assertEqual(self.review()[1]["not_sent"], ["nested/"])

    def test_crash_is_not_a_verdict(self):
        git = shutil.which("git")
        self.env["PATH"] = self.bin
        self.assertFalse(git.startswith(self.bin))
        code, out = self.review()
        self.assertEqual((code, out["reason"]), (2, "internal"))

    def test_diff_scope(self):
        self.write("b.py", "y = 1\n")
        self.plan(answer=APPROVED)
        self.assertEqual(self.review("b.py")[0], 0)
        self.assertNotIn("+x = 2", self.seen()["stdin"])
        self.assertNotIn("sig", review.load_state(self.d))  # a partial review does not satisfy the strict profile
        self.review("--reset", "a.py", "b.py")  # every changed file, named one by one
        self.assertEqual(review.load_state(self.d)["sig"], review.signature(self.d, "HEAD"))
        self.assertEqual(self.review("--base", "HEAD")[1]["run"], "2/3")
        self.write("b.py", "y" * (review.MAX_DIFF + 1))
        self.assertEqual(self.review()[1]["reason"], "too_large")
        os.remove(os.path.join(self.d, "b.py"))
        self.write("a.py", "x = 1\n")
        self.assertEqual(self.review()[1]["reason"], "nothing")

    def test_change_while_the_diff_is_built(self):
        """The recorded signature must be the content the reviewer was shown."""
        real, calls = review.collect, []

        def collect(top, base, paths):
            out = real(top, base, paths)
            calls.append(out)
            if len(calls) <= changes:
                self.write("a.py", "x = {}{}\n".format(changes, len(calls)))
            return out
        review.collect = collect
        self.addCleanup(setattr, review, "collect", real)
        base = review.resolve_base(self.d, "HEAD")
        changes = 1
        sig, (diff, _, _) = review.snapshot(self.d, base, [])
        self.assertIn("+x = 11", diff)
        self.assertEqual(sig, review.signature(self.d, base))
        calls, changes = [], 99
        with self.assertRaises(review.ReviewError):
            review.snapshot(self.d, base, [])

    def test_repository_without_commits(self):
        rmtree(os.path.join(self.d, ".git"))
        subprocess.check_call(["git", "-C", self.d, "init", "-q"])
        self.plan(answer=APPROVED)
        self.assertEqual(self.review()[0], 0)
        self.assertIn("+x = 2", self.seen()["stdin"])


if __name__ == "__main__":
    unittest.main()
