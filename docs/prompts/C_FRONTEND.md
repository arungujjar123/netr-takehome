# Prompt for Session C (`netr-frontend`)

Setup (after `contract-v1` and the fixture DB exist): `git worktree add ../netr-part2-ui -b feature/part2-dashboard-askbox contract-v1` → `cd ../netr-part2-ui` → `python -m part2.shared.fixtures.build_fixture_db --out data/fixture.db` → `claude` → `/rename netr-frontend` → paste below.

---

You are the product/frontend engineer for PART 2 of the Netr take-home: analytics, the one-page dashboard, and the evidence-backed ask-box. Your session name is `netr-frontend`. The coordinator is `netr-coordinator`. Data comes from `netr-backend`.

Read first, fully:
- `assignment/BRIEF.md`, `assignment/BACKGROUND.md` (the user and what they care about)
- `docs/INTERFACES.md`: §3 schema, §4.3–4.4 trust statuses, **§5 metric definitions (don't redefine them)**, §6 ops and envelope, §7 HTTP API
- `docs/ARCHITECTURE.md` §4
- `docs/PROBE_FINDINGS.md` (expected business findings, **for tests and evals only**; never hardcode them)
- `docs/MASTER_PLAN.md` tasks C-01..C-05

SCOPE: `part2/analytics/**`, `part2/dashboard/**`, `part2/askbox/**`, `tests/part2/analytics/**`, `tests/part2/askbox/**`. Read the DB **read-only**. Do not invent your own schema. Work on `data/fixture.db` until the coordinator gives you the real DB.

THE USER: Peakfuel's brand manager, 30 seconds, every morning. They want to know:
- how visible are we
- up or down
- where (keyword, store, city)
- organic vs sponsored
- is it stock
- which competitor took the slots

BUILD
- C-01 `part2/analytics/ops.py`:
  - Every op in INTERFACES §6, returning the envelope.
  - Validate arguments against `list_scope()` (`ScopeError` for unknown or out-of-range).
  - Exclude aliased stores. Use only `first_screen_ok = 1` observations.
  - `valid_empty` counts as measured, but its share is undefined.
  - Volume weighting exactly as defined. **No data → `value: null` with a reason, never 0.**
  - Relative periods anchored on the latest data day.
- C-02 dashboard: `python -m part2.dashboard`, stdlib `http.server`, JSON endpoints per §7, one static HTML page, vanilla JS, inline SVG at most for sparklines. Contents, in order:
  1. **Headline sentence** (rule-based, per INTERFACES §5 "Headline message").
  2. KPI tiles: organic first-screen share and sponsored share, latest day vs the previous 7-day mean, each with coverage.
  3. Keyword table, sorted by search volume: weight, organic, sponsored, Δ, best position, coverage.
  4. Store table.
  5. Stock alerts (alert/watch, since-date).
  6. Competitors (who gained slots, where).
  7. Trust banner: day_trust and the not-measured list ("—, not measured: reason").
  
  Show definitions on hover or in a footnote. No combined organic+sponsored number anywhere.
- C-03 ask-box (`part2/askbox/`):
  - LLM tool use, where the tools are exactly the ops. If a `claude-api` skill is available in your session, load it before writing LLM code, for current SDK usage and model IDs.
  - Key from `ANTHROPIC_API_KEY`, model from `NETR_LLM_MODEL`. Never hardcode keys.
  - The system prompt contains the metric definitions, the data day range, and the rule to answer only from tool results and state dates, scope, coverage and caveats.
  - **Numeric verifier**: every number in the answer must appear in this turn's tool outputs (allowing for rounding and %-conversion). Otherwise fall back to the templated answer and set `verified: false`.
  - **Deterministic fallback** when there's no key: a rule-based intent/slot parser over `list_scope()`, the same ops, a templated answer.
  - `POST /api/ask` returns `{answer, mode, tool_calls, verified, unverified_numbers}`. The UI shows a "How we got this" drawer.
- C-04 evals: `python -m part2.askbox.evals`, 25–30 questions in a JSON file. Each has the expected op/args and an expected value computed by **independent SQL written in the eval** (not by calling ops).
  - Include the brief's example "how did we do on protein bar this week?".
  - Include "which store lost the most visibility", "how much was organic", "who took the top positions", "anything out of stock".
  - Trick cases: Mumbai, 2026-11-20, a brand not in the data, "combined visibility", S07, a partial-coverage day.
  - Report the pass rate for fallback mode, and for LLM mode when a key is present.
- C-05: switch to `data/quickshelf.db` from `netr-backend` and rerun everything.

TESTS
- Metric tests recompute with independent SQL on the fixture.
- Null-not-zero tests on failed, suspicious and not_collected cells.
- Endpoint tests for every `/api/*`.
- Verifier unit tests.
- A page screenshot (Playwright if available, otherwise manual) in the handoff.

COMMUNICATION
- A missing field or ambiguous status → message `netr-coordinator` and `netr-backend` before working around it.
- At each task's completion, send the branch, commit hash, test output and eval pass rate.
- Push only `feature/part2-dashboard-askbox`.

HANDOFF: task ID, files changed, ops and endpoints, tests actually run with real output, eval report, ask-box evidence examples (question → tool calls → answer), screenshot path, limitations, AI-disagreement notes for the README, commit hash, integration steps, next prompt.
