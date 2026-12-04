# RISK REGISTER

| ID | Risk | Likelihood | Impact | Mitigation | Owner | Status |
|---|---|---|---|---|---|---|
| R-01 | Part 1 blocked: OTP login, geo/IP restrictions, bot checks, request signing | High | High | Start day 1. You capture the HAR on your own laptop in India. If something is blocked, document it honestly (the brief asks "what you couldn't get"). Never fabricate data | A / you | Open |
| R-02 | Kill/restart loses or duplicates data | Medium | **Critical** (tested directly) | One transaction per page; PK on rows; kill -9 test in CI | B | Open |
| R-03 | Silent failures (soft_empty, store_mismatch) stored as real data | Medium | High | Validation contract §4.1; quality re-checks; D diffs against `serp()` | B / D | Open |
| R-04 | Unmeasured data shown as 0 anywhere (page or ask-box) | Medium | High | Null-with-reason envelope; fixture contains failed/suspicious cells; tests | C | Open |
| R-05 | Ask-box invents or misstates numbers under the evaluator's own questions | High | High | Allowlisted ops; numeric verifier; honesty evals; fallback | C | Open |
| R-06 | B and C diverge on schema or semantics | Medium | High | Contract-v1 + fixture; schema changes only through the coordinator; B's test matches the fixture statuses | Coord | Open |
| R-07 | Double-counting S07/S03 | High if ignored | Medium | Alias detection plus canonical-store joins | B / C | Open |
| R-08 | Evaluator's provider/key differs from ours | Medium | Medium | Env-var config; deterministic fallback; optional second adapter (D-08) | C | Open |
| R-09 | README commands don't work on a clean machine | Medium | High | Fresh-clone run by D and the coordinator; no non-stdlib deps except the LLM | Coord | Open |
| R-10 | Scope creep / an over-built dashboard | Medium | Medium | MASTER_PLAN §6; coordinator rejects untraced tasks | Coord | Open |
| R-11 | Secrets leak (Zepto cookies/tokens in HAR or raw files; API key) | Medium | High | `.gitignore` har/ and .env; redaction step; grep in the checklist | A / Coord | Open |
| R-12 | Missing chat logs at submission | Low | Medium | Export logs from every session on Day 4 (checklist) | Coord | Open |
| R-13 | Merge conflicts across worktrees | Low | Medium | Strict path ownership | Coord | Open |
