# DECISIONS (append-only)

Format: ID · date · decision · alternatives · why · who · blocks?
"AI disagreement" entries feed the README section "where we disagreed with the AI's code".

| ID | Decision | Alternatives | Rationale | Status |
|---|---|---|---|---|
| D-01 | Python 3.10+ stdlib + SQLite (WAL) + stdlib http.server + vanilla JS | FastAPI/React/Postgres | Zero install for the evaluator; SQLite transactions give us resume; the scale is small | Proposed, **needs your OK** |
| D-02 | Raw responses stored in SQLite in the same transaction as the parsed rows; redacted samples exported to files for the submission | Files on disk | Atomic: no orphan rows and no orphan files after a kill -9 | Proposed |
| D-03 | Resume unit = page; state machine pending/in_flight/done/gave_up | Unit = query; checkpoint file | Finest granularity the API offers; the brief says "carry on from where it stopped" | Proposed |
| D-04 | Persistent 502 → `partial` (first screen trusted, deep positions not measured) instead of failing the whole query | Treat as failed | Positions 1–8 are what the brand manager cares about; throwing away good page-1 data loses information | Proposed |
| D-05 | S07 merged into S03 (detected from data, counted once) | Keep both; drop S07 | Same lat/lng and identical SERPs; keeping both double-weights Indiranagar | Proposed, **needs your OK** |
| D-06 | Relative dates are anchored on the latest day in the data (2026-11-14), not the wall clock; answers always show absolute dates | Wall clock | The data is historical; "yesterday" by the wall clock would always be "no data" | Proposed |
| D-07 | Part 1 brand: **TBD (you)**. Suggest one present across most keywords (e.g. Amul). The CSV contains all products in the results (brand column), so share of shelf is computable | Only the chosen brand's rows | Competitive context is the point of the data | **Needs your input** |
| D-08 | LLM: Anthropic via `ANTHROPIC_API_KEY`, model from `NETR_LLM_MODEL`. Deterministic fallback with no key | Add an OpenAI adapter too | The brief says "with ours": unknown provider. An extra adapter costs ~1 h | **Needs your input** |
| D-09 | Store weighting is equal across canonical stores; days equal | Weight by city size | No store-level demand data exists; stated as an assumption on the page | Proposed |
| D-10 | Coverage display thresholds 0.8 / 0.5 | – | Simple and stated; reversible | Proposed |
| D-11 | Persistent stock-out = a product × canonical store that is OOS in **all** its listings on ≥ 3 consecutive measured days **ending on the latest day** → alert. Exactly 2 days → "watch" | 1 day; 2 days | **Validated on probe data**: 2-day noise streaks occur 28× and 3-day 1× (not ending on the latest day); the rule flags only the real case (P001 in S04/S05) | Decided |
| D-12 | The `_BLOB` config in the mock is not decoded; all scenario detection is generic. `serp()` is used only in tests and the fixture as ground truth | Decode it | Hardcoding would be visible and invalid; generic detection is the point | Decided |
| D-13 | Tests use stdlib `unittest` | pytest | Zero install | Proposed |
| D-14 | Detection of business events (competitor push, stock-out) is generic: period comparison at keyword × city/store level, plus the stock rule. Expected findings in PROBE_FINDINGS are used **only** in tests and evals | Hardcode | Generic detection is the point of the exercise | Decided |
| D-15 | Coordinator review (2026-12-04): the drafts were written by this same planning session, so this review is self-review. The independent check is D-01 | – | Honesty about review independence | Noted |
