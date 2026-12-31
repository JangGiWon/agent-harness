---
name: cross-review
description: >
  Have a reviewer that did not write the change check the uncommitted changes: Codex reviews Claude Code's work,
  Claude Code reviews Codex's, or a fresh context of the same agent. Use for risky or complex changes (security,
  concurrency, data, public interfaces, large diffs), when the strict profile asks for it, or when the user says
  "cross review", "리뷰 받아", "다른 세션으로 리뷰". Not for simple edits.
---

If `AGENT_HARNESS_REVIEW` is set you are the reviewer: review the change yourself and call no other agent.

1. Run the project's build and tests first. A review of broken code wastes the reviewer.
2. Get the review, from inside the repository. `scripts/review.py` is next to this file; it needs Python 3.6+ (3.8+ on Windows), git
   and the other agent's CLI, signed in.

   ```
   python3 <this folder>/scripts/review.py --reviewer codex --requirements "<what the user asked for>" --checks "<command: result>"
   ```

   - Name the other agent: `codex` if you are Claude Code, `claude` if you are Codex.
   - Give the requirements in the user's terms, not your own account of the solution. Do not paste the conversation.
   - It can take 9 minutes: allow 10 for the command, or run it in the background.
   - The code goes to the reviewer's provider. On `"reason": "consent"`, ask the user; add `--user-approved` only
     after they agree.
   - In Codex's sandbox the command needs network access: request approval to run it outside the sandbox.
   - To review commits or a part of the change: `--base <commit>`, or paths at the end.
3. Exit code 0 is approved, 1 changes requested, 2 no review. Exit 2 is never an approval: follow `next`. If the other
   agent cannot be used, take your own agent's fresh-context review (Claude Code: the `code-review` skill; Codex:
   `codex exec review --uncommitted`) and tell the user it was the same model.
4. Check each finding against the code. Fix the real ones. Reject the others with a reason; another model's opinion is
   not a reason to change code.
5. After fixes beyond a line or two, review once more. Then stop: report what is still disputed to the user.
   If agent-harness `learning` is on and a confirmed finding shows a mistake that could recur, record it with the
   `harness-memory` skill.
6. Report: who reviewed, findings fixed, findings rejected and why, and `not_checked`, `not_sent` and `redacted`.
