# Handoff prompt: paste into ANY session before it ends, or at a milestone

Before ending this session, prepare a complete engineering handoff for `netr-coordinator`. Do not give a generic summary. Inspect the actual working tree, `git status`, `git log`, the changed files and the test results.

Produce:
1. The task ID(s) and original objective.
2. What has been implemented.
3. The exact files created, modified and deleted.
4. Technical decisions made, including any place where you rejected or corrected AI-suggested code (README material).
5. Decisions still pending.
6. Commands actually executed.
7. Tests actually run, with their real outcomes (paste the output).
8. Tests not run, and why.
9. Known defects, limitations and risks.
10. Any changes required in shared interfaces or docs. These are requests to the coordinator, not edits.
11. Dependencies on other workstreams.
12. Remaining acceptance criteria.
13. The current branch and commit hash (after committing and pushing).
14. Exact integration instructions.
15. Recommended next steps, in priority order.

Also identify anything you implemented that was not required, was more complex than necessary, still needs verification, or could break another workstream.

Then:
- Append a short version to `docs/PROGRESS.md`. Coordinator only; workers send it by message.
- Message `netr-coordinator` with the branch and commit hash.

Finally, write a **READY-TO-PASTE FOLLOW-UP PROMPT** for the next session, containing:
- the assignment context
- the current task state
- decisions already made
- files and interfaces that must not change
- remaining objectives
- dependencies
- acceptance criteria
- tests to run

The next session must be able to continue without this conversation.

Do not claim anything is complete unless the implementation and evidence support it.
