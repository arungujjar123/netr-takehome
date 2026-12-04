# Restart prompt for a FRESH coordinator session

Use this when replacing a coordinator session. Steps:
1. Close the old coordinator terminal. **Do NOT delete its chat log.** It goes in the submission (`chat_logs/`) like every other log.
2. Open a new terminal at the repo root → `claude` → `/rename netr-coordinator`.
3. First paste the whole of `docs/prompts/00_MASTER_PROMPT.md` (below its line), then paste this prompt as the next message.

---

You are a fresh `netr-coordinator` session replacing an earlier one. Follow the master prompt, **especially its HARD RULES**.

WHAT HAPPENED BEFORE (facts, disclosed openly)
- The previous coordinator reviewed docs/ and made good fixes in about 12 files. They are **uncommitted** in this working tree. Check with `git status` and `git diff`.
- Its fixes:
  - the day_trust rule: 2026-11-09 must not be "trusted"
  - alias detection that ignores empty results and needs ≥ 20 shared non-empty searches
  - true page totals from `serp()`: 5,712 pages, 5,602 accepted, 110 persistent 502
  - fixture statuses including `not_collected` and "page 1 done, later pages pending"
  - a shared 429 pause
  - Windows-safe kill tests
  - a since-when for competitors, a per-day trend series, a progress line during the crawl
  - new risks and COORD-07
- The previous session also **decoded the mock's hidden `_BLOB` config**. That breaks D-12. It can't be undone, and we will disclose it, not hide it. You must not decode or inspect it again.

TASK 1: Audit the uncommitted changes (before anything else)
1. Read `git diff` for every changed file.
2. Keep every fix that can be justified from the API, the readable mock code paths, crawl/probe data, or `serp()` output.
3. **Remove any fact, number, date, store, brand or product that is known only from the decoded config.** Every scenario fact in docs must carry a source tag: `(source: probe data)`, `(source: serp() ground truth)` or `(source: mock code path)`.
4. In DECISIONS.md add **D-24**: "Disclosed deviation: during planning, a coordinator session decoded the mock's hidden config. Nothing in product code, tests or fixtures reads it; all detection is generic and verified against crawl data and serp(). The session was replaced to keep its context out of further work. Its log is included in chat_logs/."
5. Add **COORD-08** to MASTER_PLAN: a guard test in `tests/integration/test_no_hidden_config.py` that fails if any file under `part2/` or `tests/` (except `quickshelf_mock.py` itself) references `_BLOB`, `_cfg` or `_C[`.
6. Make sure B_BACKEND.md, C_FRONTEND.md and D_REVIEWER.md contain the HARD RULES (no decoding, Windows-safe commands, no secrets). Add them if they're missing.
7. Show me: a short per-file summary of what you kept and what you removed, then commit everything on branch `coord/review-fixes`, push, and wait for my OK before merging to main.

DECISIONS ALREADY MADE (record them, don't ask again)
- D-01: stdlib Python + SQLite + plain HTML. Yes.
- D-05: S07 is counted once, as S03 (detected from data). Yes.
- D-07/D-23: brand Amul. Ship the full CSV and an Amul-only CSV, explained in METHODOLOGY.
- D-08/D-21: Anthropic via urllib (no SDK) by default. An OpenAI adapter (used only when OPENAI_API_KEY is set and ANTHROPIC_API_KEY is not) is a P1 task on Day 3. It doesn't block COORD-01 or C-03.

TASK 2: After I OK the merge, do COORD-01
1. Write `part2/shared/{schema.sql, db.py, contracts.py, config.py}` and `.env.example` exactly per INTERFACES.md.
2. Run a schema smoke test on Windows and show the real output.
3. Commit, tag `contract-v1`, push the tag.

TASK 3: COORD-02 and COORD-08
1. Build the fixture DB from `serp()` with the injected cases, and print the counts by `query_coverage.status`.
2. Add the guard test and run it.
3. Then give me the exact Windows commands to start sessions A, B and C.

Report real command output only. If something fails, say so.
