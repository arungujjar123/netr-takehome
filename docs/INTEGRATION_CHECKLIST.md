# INTEGRATION and RELEASE CHECKLIST

Tick only with evidence (a command plus its output in PROGRESS.md).

## Integration (COORD-04), from a fresh clone
- [ ] `git clone … && cd …`. No install needed apart from the optional LLM SDK
- [ ] `python quickshelf_mock.py` (terminal 1)
- [ ] `python -m part2.collector crawl`: kill -9 it twice mid-run, restart, and it finishes
- [ ] `python -m part2.collector status`: every page is done or gave_up with a reason; gave_up matches the known 502 set
- [ ] No completed page was re-fetched after a restart (check fetch_log)
- [ ] `serp_rows` equals the ground truth from `quickshelf_mock.serp()` for every accepted page (tests/integration)
- [ ] `python -m part2.quality run`: query_coverage has 2,016 rows; S07→S03 alias found; 2026-11-09 flagged
- [ ] `python -m part2.dashboard` opens; headline, tables, stock, competitors, coverage banner render; "—, not measured" appears where it should
- [ ] `python -m part2.askbox "how did we do on protein bar this week?"` works **with no key** (fallback) and **with a key** (llm)
- [ ] `python -m part2.askbox.evals`: pass rate reported for both modes
- [ ] `python -m unittest discover -s tests -t .` is green with no key set

## Safety
- [ ] `git grep -nE "sk-|api_key\s*=\s*['\"]"` finds nothing; `.env` is gitignored; `.env.example` is present
- [ ] `part1_zepto/har/` is gitignored; the committed raw samples are redacted (no cookies, tokens or phone numbers)

## Submission (COORD-06)
- [ ] Part 1: CSV with the exact columns, code, raw samples, METHODOLOGY.md (≤ ½ page)
- [ ] README: run commands · main choices and why · left out · 40×150×4/day design · where we disagreed with the AI
- [ ] REVIEW_REPORT.md: no open P0; every P1 fixed or accepted in DECISIONS
- [ ] AI chat logs from **every** session exported into `chat_logs/`
- [ ] Final merge to `main`; link emailed
