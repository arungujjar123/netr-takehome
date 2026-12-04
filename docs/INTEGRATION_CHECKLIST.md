# INTEGRATION and RELEASE CHECKLIST

Tick only with evidence (a command plus its output in PROGRESS.md).

## Integration (COORD-04), from a fresh clone
- [ ] `git clone … && cd …`. No install needed (stdlib only; the LLM is called through `urllib`, D-30)
- [ ] `python quickshelf_mock.py` (terminal 1)
- [ ] `python -m part2.collector crawl`: hard-kill it twice mid-run (Ctrl+C **and** a force kill: `Stop-Process -Id <pid> -Force` in PowerShell; the automated equivalent is the `Popen.kill()` kill test), restart, and it finishes
- [ ] `python -m part2.collector status`: every page is done or gave_up with a reason; gave_up matches the known 502 set
- [ ] No completed page was re-fetched after a restart (check fetch_log)
- [ ] `serp_rows` equals the ground truth from `quickshelf_mock.serp()` for every accepted page (tests/integration)
- [ ] `status` shows 5,657 planned, 5,602 done / 55 gave_up, 0 pending (supplied config; the 55 page-3s after a gave_up page are never planned; source: serp() ground truth + probe data)
- [ ] `python -m part2.quality run`: query_coverage has one row per store × keyword × day (2,016 for the supplied config); aliases equal those computed from `serp()`; every day_trust verdict matches the §4.4 rule (supplied config: one alias S07→S03, 2026-11-09 `degraded`)
- [ ] `python -m part2.dashboard` opens; headline, tables, stock, competitors, coverage banner render; "—, not measured" appears where it should
- [ ] `python -m part2.askbox "how did we do on protein bar this week?"` works **with no key** (fallback) and **with `GEMINI_API_KEY`** (llm, live). Anthropic/OpenAI: mocked-response tests green
- [ ] `python -m part2.askbox.evals`: fallback pass rate reported; one opt-in LLM run (`NETR_LLM_EVALS=1`, Gemini) recorded in PROGRESS
- [ ] `python -m unittest discover -s tests -t .` is green with no key set
- [ ] The full-size kill test (`$env:NETR_SLOW_TESTS='1'` in PowerShell) has been run once, with its output in PROGRESS (D-27)
- [ ] `tests/integration/test_no_hidden_config.py` passes (COORD-08)

## Safety
- [ ] `git grep -nE "sk-|api_key\s*=\s*['\"]"` finds nothing; `.env` is gitignored; `.env.example` is present
- [ ] `part1_zepto/har/` is gitignored; the committed raw samples are redacted (no cookies, tokens or phone numbers)

## Submission (COORD-06)
- [ ] Part 1: CSV with the exact columns, code, raw samples, METHODOLOGY.md (≤ ½ page)
- [ ] README: run commands · main choices and why · left out · 40×150×4/day design · where we disagreed with the AI
- [ ] REVIEW_REPORT.md: no open P0; every P1 fixed or accepted in DECISIONS
- [ ] AI chat logs from **every** session exported into `chat_logs/` (Claude Code keeps them as `.jsonl` under `~/.claude/projects/<worktree-path>/`; one dir per worktree). Redact secrets first
- [ ] Final merge to `main`; link emailed
