---
name: cross-review
description: >
  Have a reviewer that did not write the change check the uncommitted changes before calling the work
  done. Use after finishing a code change that is more than a typo, when the user says "cross review",
  "리뷰 받아", "다른 세션으로 리뷰", or /cross-review.
---

The agent that wrote a change does not grade it. Ask a reviewer with fresh context, then judge its findings yourself.

1. Make sure the build and tests the project uses pass first. A review of broken code wastes the reviewer.
2. Get the review of the uncommitted diff (`git diff HEAD` plus new files), from the repository root:
   - You are Claude Code: run the built-in `code-review` skill on the current diff. If it is not available,
     start a new subagent (not a fork) that gets only the diff and this brief: "Review for correctness bugs.
     Report findings with file:line. Change nothing."
   - You are another agent (Codex, ...): `claude -p "Review the uncommitted changes (git diff HEAD) for correctness bugs. Report findings with file:line. Change nothing."`
   - If none of these is available, say so and stop. Do not review your own change in its place.
3. For each finding, check it against the code. Fix the ones that are real, and say which ones you
   rejected and why. Do not drop a finding without a reason.
4. If you fixed anything beyond a one-line change, run step 2 once more. At most twice in all: after
   that, report what is still disputed to the user.
5. Report to the user: findings fixed, findings rejected with the reason, and what was not checked.
