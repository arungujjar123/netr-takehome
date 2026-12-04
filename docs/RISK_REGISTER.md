# RISK REGISTER

| ID | Risk | Likelihood | Impact | Mitigation | Owner | Status |
|---|---|---|---|---|---|---|
| R-01 | Part 1 blocked: OTP login, geo/IP restrictions, bot checks, request signing | High | High | Start day 1. You capture the HAR on your own laptop in India. If something is blocked, document it honestly (the brief asks "what you couldn't get"). Never fabricate data | A / you | **Triggered** (2026-12-05): AWS WAF Bot Control challenge (HTTP 202, `x-amzn-waf-action: challenge`) on unauthenticated calls; every browser call carries a per-request `request-signature`. Mitigation: a session bootstrap from your own logged-in browser (D-43), with an honest write-up if it still fails. No challenge solving, no signature reverse-engineering |
| R-02 | Kill/restart loses or duplicates data | Medium | **Critical** (tested directly) | One transaction per page; PK on rows; `Popen.kill()` kill test (D-20, D-27) | B | Open |
| R-03 | Silent failures (soft_empty, store_mismatch) stored as real data | Medium | High | Validation contract §4.1; quality re-checks; D diffs against `serp()` | B / D | Open |
| R-04 | Unmeasured data shown as 0 anywhere (page or ask-box) | Medium | High | Null-with-reason envelope; fixture contains failed/suspicious cells; tests | C | Open |
| R-05 | Ask-box invents or misstates numbers under the evaluator's own questions | High | High | Allowlisted ops; numeric verifier; honesty evals; fallback | C | Open |
| R-06 | B and C diverge on schema or semantics | Medium | High | Contract-v1 + fixture; schema changes only through the coordinator; B's test matches the fixture statuses | Coord | Open |
| R-07 | Double-counting S07/S03 | High if ignored | Medium | Alias detection plus canonical-store joins | B / C | Open |
| R-08 | Evaluator's provider/key differs from ours | Medium | Medium | Env-var config; three adapters (Gemini, Anthropic, OpenAI) and the deterministic fallback (D-30) | C | Open |
| R-09 | README commands don't work on a clean machine | Medium | High | Fresh-clone run by D and the coordinator; no non-stdlib deps at all (the LLM goes over `urllib`, D-30) | Coord | Open |
| R-10 | Scope creep / an over-built dashboard | Medium | Medium | MASTER_PLAN §6; coordinator rejects untraced tasks | Coord | Open |
| R-11 | Secrets leak (Zepto cookies/tokens in HAR or raw files; API key) | Medium | High | `.gitignore` har/ and .env; redaction step; grep in the checklist | A / Coord | Open |
| R-12 | Missing chat logs at submission | Low | Medium | Export logs from every session on Day 4 (checklist) | Coord | Open |
| R-13 | Merge conflicts across worktrees | Low | Medium | Strict path ownership | Coord | Open |
| R-14 | **The evaluator runs a different mock config** (other seed, bad day, alias, "moved" switched on) | Medium | High | Nothing hardcoded (D-12); store_mismatch tested with a fake server; alias and stock detection generic; D runs the crawler against a locally modified copy of the mock (tests only) | B / C / D | Open |
| R-15 | Works on Windows but not macOS/Linux, or the reverse (signals, paths, `python` vs `python3`) | Medium | High | D-20; pathlib; D's fresh-clone run on a second OS or WSL if available | Coord / D | Open |
| R-16 | The evaluator thinks the crawl has hung (≈ 10–12 min, S10 sleeps 8 s) | Medium | Medium | Progress line every 5 s; README states the expected duration | B | Open |
| R-17 | Alias false positives merge real stores | Medium (verified trap) | High | D-18 | B | Open |
| R-18 | The day_trust rule mislabels the 502 day | Was certain (draft bug) | Medium | D-19; B-04 test recomputes every verdict from query_coverage with the §4.4 rule (D-25); the fixture test does the same | B | Open |
| R-19 | Config facts leak into code, tests or docs (a real risk, since the blob was decoded once, D-24) | Medium | High (invalidates generic detection; visible in the logs) | Hard rules 1–2; source tags in PROBE_FINDINGS; D-25; COORD-08 guard test; D greps `part2/` and `tests/` for scenario IDs | Coord / D | Open |
| R-20 | The full-size kill test (~10 min) is too slow to run routinely, so it quietly stops being run | Medium | Medium | D-27: scoped kill test in the default suite; full-size one with `NETR_SLOW_TESTS=1`, output recorded at B-02 and COORD-04 | B / Coord | Open |
| R-21 | Free-tier Gemini limits (requests per minute or day) break the live demo or an LLM-mode eval run | High | Medium | Evals default to fallback mode; LLM mode is opt-in (`NETR_LLM_EVALS=1`) with a delay between calls; a provider 429 degrades to the labelled fallback answer, never an error page | C | Open |
| R-22 | The Anthropic and OpenAI adapters were never tested live, and the evaluator may use one of them | Medium | High | Unit tests on mocked responses shaped like the official docs; request formats checked against the official docs; the README says plainly that only Gemini was tested live; any adapter failure falls back to the deterministic answer | C | Open |
| R-23 | The 12 s timeout is per socket operation (http.client), not a total deadline, so a server trickling bytes could hold a worker longer | Low | Low | Accepted; README limitation. A total deadline would need a watchdog thread | B | Accepted |
| R-24 | Two crawlers on the same DB at once (no cross-process lock) | Low | Medium | Accepted; README says to run one crawler per DB. Per-task claim transactions prevent double-accepting a page, but runs could interleave | B | Accepted |
| R-25 | The 429/Retry-After path was never exercised by the real crawl (0 `rate_limited` in fetch_log at 7.3 req/s); it's covered only by fake-server unit tests | Medium | Medium | D (review) runs a crawl with `--rps 20` against the mock to force 429s and checks Retry-After is obeyed | D | Open |
