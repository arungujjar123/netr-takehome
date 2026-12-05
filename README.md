# Netr take-home: Peakfuel search visibility

> Every number below is tagged **[measured]** (from a real run, with the evidence in `docs/PROGRESS.md`) or **[assumed]**. Numbers we couldn't rerun ourselves (live Gemini and Zepto runs) say who ran them.

Two parts:

| Part | What | Where |
|---|---|---|
| 1 | Real Zepto search results for 10 keywords in 3 Bengaluru localities, as a CSV | `part1_zepto/` |
| 2 | QuickShelf pipeline: crawler → SQLite → trust checks → one-page dashboard → evidence-backed ask-box | `part2/` |

Planning and decision records are in `docs/`: `DECISIONS.md` (every choice, with the alternative and the reason), `INTERFACES.md` (the contract between components), `RISK_REGISTER.md`, `PROGRESS.md` (a dated log with real command output).

---

## Part 2: how to run it

Python 3.10+, standard library only: **nothing to install**. Use `python`, `py` (Windows) or `python3` (macOS/Linux).

```
# terminal 1: the supplied fake platform
python quickshelf_mock.py                                   # http://127.0.0.1:8765

# terminal 2: crawl → checks → page
python -m part2.collector crawl                             # writes data/quickshelf.db; kill it any time and rerun to resume
python -m part2.collector status                            # pages done / pending / gave_up, attempts by outcome
python -m part2.quality run                                 # trust checks: what was and wasn't measured
python -m part2.dashboard --db data/quickshelf.db --port 8000   # open http://127.0.0.1:8000/

# ask-box from the command line (the same engine as the page)
python -m part2.askbox "how did we do on protein bar this week?" --db data/quickshelf.db

# tests and evals (no key, no network needed)
python -m tests.fixtures.build_fixture_db --out data/fixture.db
python -m unittest discover -s tests -t .
python -m part2.askbox.evals --db data/quickshelf.db
```

**Model key.** The ask-box reads one of `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` from the environment, or from a `.env` file at the repo root (see `.env.example`). `NETR_LLM_PROVIDER` picks one explicitly and `NETR_LLM_MODEL` overrides the model. With no key, the ask-box runs a deterministic mode that answers from the same verified operations. PowerShell: `$env:ANTHROPIC_API_KEY='...'`.

**Kill and restart.** Stop the crawl at any point (Ctrl+C, closing the window, Task Manager, `kill -9`) and run the same command again; it carries on from the last committed page. A crawl after completion fetches nothing new. Pages that gave up are retried only with `--retry-gave-up`.

A full crawl takes about 10–15 minutes **[measured: 857 s at 7.3 req/s average with another crawl on the same machine]**. Options: `--db`, `--base-url`, `--rps` (default 10), `--workers` (6), `--days 2026-11-01:2026-11-14`, `--stores`, `--keywords`, `--retry-gave-up`.

---

## Part 2: main choices and why

**Crawler** (`part2/collector`)
1. **One SQLite transaction per HTTP attempt.** The attempt log, the raw response and, if accepted, the page, its rows, the task's `done` state and the next page's task commit together. A hard kill loses at most the request in flight, and rows can never exist without their raw evidence (D-02, D-03).
2. **Resume = a task table, one row per page** (`pending → in_flight → done | gave_up`). On start, `in_flight` goes back to `pending`; planning is idempotent.
3. **An HTTP 200 is not success.** Each response is checked (echoed store/keyword/day/page, `total` present, row count, contiguous positions, consistent totals, unique products) and gets exactly one outcome. A 200 without `total` is a *soft empty*: retried, never stored as "no results". `total: 0` is a legitimate empty search.
4. **One global rate limiter** (10 rps, under the server's 12). A 429 pauses *all* workers for Retry-After, because the server's bucket is global (D-17).
5. **Retry budgets by failure type:** 6 for transient (500, timeout, soft empty), 3 for persistent-looking (502, store mismatch, malformed), with exponential backoff and jitter. The persistent 502 on one day gives up quickly; its first page is kept and the deeper positions are reported as unmeasured, not zero (D-04).
6. **Nothing about the scenario is hardcoded.** Stores and keywords come from the API, the days from the documented range with a 4-request preflight, and aliases and empty searches are detected from the data (D-12, D-14, D-28).

**Storage:** SQLite in WAL mode (D-01). One file to inspect, transactions for resume, zero install. The schema is in `part2/shared/schema.sql`.

**Checks** (`part2/quality`). Every (store, keyword, day) gets a coverage status: `complete`, `partial` (first screen measured, deeper pages not), `valid_empty`, `failed`, `suspicious` or `not_collected`. Each day gets a verdict: untrusted if first-screen coverage < 80%; trusted only if first-screen and deep coverage are both ≥ 98% with nothing suspicious; otherwise degraded (D-19, D-32). Store S07 returns results identical to S03 (≥ 95% of ≥ 20 non-empty searches), so it is counted once (D-05, D-18). **[measured]** On the real crawl: 1,891 complete, 55 partial (all on 2026-11-09: 5 stores × 11 keywords whose page 2 failed persistently), 70 legitimately empty; 13 days trusted, 2026-11-09 degraded.

**The page** (`part2/dashboard`). One screen, readable in 30 seconds:
- one bold sentence with the biggest volume-weighted change (on the real data: *Peakfuel's organic first-screen share on "protein bar" in Bengaluru fell 11.1 pp to 30.6%*), then where it happened, which competitor took the slots, and whether a stock-out explains it
- organic and sponsored share, **never combined**: sponsored slots are rented and vanish with the budget
- keywords by search volume, stores, stock alerts, competitors with "ahead since"
- a trust panel naming every search that wasn't measured

A missing value reads "not measured" or "no value", never 0, and every number shows its own coverage.

**Metrics** (INTERFACES §5). The first screen is positions 1–8. Share is computed per search, averaged per keyword over the measured searches, then weighted by keyword monthly volume; stores and days are weighted equally **[assumed: no store-level demand data, D-09]**. A persistent stock-out is a product out of stock on ≥ 3 consecutive observed days ending today (alert); exactly 2 days is a "watch" **[measured on probe data: 2-day streaks are common noise, D-11]**.

**Ask-box** (`part2/askbox`). See "How we know the ask-box is right" below.

**Independent check of the headline** **[measured]**: the coordinator recomputed it with separate SQL, outside the dashboard code: 30.6% vs 41.7% → −11.1 pp (42 observations per period). It matches the page.

---

## How we know the ask-box is right

- **Tool use only.** The model can call nine analytics operations and nothing else: no SQL, no free text to the database. Out-of-scope arguments to an operation (an unknown city or brand, a date outside the data) return an error, and the answer says "we don't have data". Deltas come precomputed, so the model never does arithmetic (D-22).
- **Unknown names are refused, never widened (closed vocabulary, D-52).** Before anything is computed, and before any LLM call, every word of the question must be one of:
  - a brand, city, store or keyword we track (any case, multi-word names matched first)
  - a known synonym (Bangalore/BLR → Bengaluru, Poona → Pune)
  - a date or period
  - a number
  - a word from a fixed list of question words

  Anything else is refused by name: *"I don't recognise 'mumbai' … We track brands …; cities …; keywords …"*. The guard runs before the LLM too, so it applies in both modes. Two known costs, found by the independent final check (`docs/REVIEW_REPORT.md`, D-03):
  - **It may still over-refuse unusual phrasings.** The final check found 14 common jargon questions refused; after it, we added brand-manager jargon to the vocabulary (share of shelf/voice, SOV, WoW, pp, anywhere, red flags, boss, underperforming, outbid, bid, spend, budget, `8dae33f`). Those now answer, but with the general summary for the scope, not a targeted answer ("did we lose more than 5 pp anywhere?" doesn't filter for drops above 5 pp). Deliberately still refused: "prices" (we have no price data) and "Q4" (we have no quarters), because answering would substitute a different question.
  - **It can still widen in one narrow case.** A brand named with a common English word ("how is Total doing?", "how is Lead doing?", "how is Top doing?", "how did Best do on oats?") isn't recognised as a brand, and the answer is about Peakfuel with no note.

  **[measured by the coordinator, `d7e96b8`, no key]:**
  - *Refused:* "kelloggs visibility this week", "Kelloggs share this week?", "show me nestle's numbers", "compare us with kelloggs", "Mumbai visibility this week?", "cold coffee numbers this week", and "how did we do in pune vs mumbai?" (no half answer for Pune).
  - *Answered:* "how are we doing in bangalore?", "… in poona?", "how is brawn doing?", "where did we lose ground this week?", "what's out of stock?".

  (Review P1-1: before `29a583d`, lowercase unknown names got Peakfuel's all-scope numbers marked verified. Our first fix still missed phrasings and broke "bangalore", review R-P1a.)
- **Numeric verifier.** Every number in a model answer must match a number from that turn's tool results, at the precision shown. Numbers from the question can't justify a metric (D-34). A failed check returns the deterministic answer, marked unverified, with the offending numbers listed. Provider errors and 429s also fall back, with a visible note. On top of that, it's a **heuristic** with these rules (D-44, D-50, D-52):
  - **Metric binding:** a % or pp with a metric name *in the same clause*, before or after the number, must equal that metric's display value. Recognised names: organic/sponsored share, presence, in-stock rate, including spellings like `in_stock_rate`, and brand + share.
  - **Generic wording:** "share", "visibility", "slots", "first-screen", or a % with no metric name at all ("Peakfuel is at 90%"), binds to the share and presence metrics only.
  - **Direction:** a pp change with a sign (+/−), or a direction word anywhere in its clause, must match a change of that sign. Direction words are matched by stem: up/rise/gain/increase/higher/surge/jump/climb/grow vs down/fall/drop/lose/decline/lower/dip/plunge/slump/shrink.

  **[measured by the coordinator against a real envelope, protein bar −6.1 pp]:**
  - *Verify:* "down 6.1 pp", "fell 6.1 pp", "a 6.1 pp drop".
  - *Rejected:* "up 6.1 pp", "a 6.1 pp increase", "6.1 pp higher", "surged 6.1 pp", "climbed 6.1 pp", "(+6.1 pp)", "We hold 90% of the first-screen slots", "Peakfuel is at 90%", "Our visibility is 90%" (in-stock was 90.04%).

  **Offline re-check [reported by frontend, `results/reverify_d7e96b8.json`]:** the saved Gemini answers from `29a583d` were re-verified with these rules. 28/28 previously accepted answers are still accepted, and the 2 earlier false rejections now pass.
- **Coverage is enforced in code.** If the model leaves out the coverage statement, it is appended from the data (D-32, D-44).
- **Evals: 30 questions**, including the brief's example and trick cases: an unknown city, brand or keyword in lowercase and UPPERCASE, a date after the range, "combined visibility", the aliased store, a partially measured day, "since when did <brand> take our slots", and prompt injection. Expected values come from independent SQL in the eval, and the subjects are found at run time (D-25). After seeing Gemini's `29a583d` answers, we let two questions accept a store's **name or ID**; earlier scores used ID only (D-54).
  - **[measured] Deterministic mode:** 30/30 on the real crawl and on the test fixture (final code `8dae33f`, rerun by the coordinator); 178 tests pass in the full suite.
  - **Live LLM mode: 29/30, measured on `d7e96b8`** (Gemini `gemini-3.5-flash-lite`, 2026-12-05; one run, no rate-limit skips). **The only later change (`8dae33f`) adds words to the question vocabulary; the verifier, tools and prompt are unchanged, and it wasn't re-run on Gemini.** Raw line: `pass rate: 29/30 = 0.967 (skipped 0); LLM answers kept 24, rejected by the verifier 0`. Run by the frontend session with the account holder's key, so it can't be reproduced without a key. The coordinator checked the committed results (`part2/askbox/evals/results/d7e96b8/`), not the live calls; that file's summary has no commit field, so the commit comes from its folder name and commit message. How the 30 break down:
    - **24 answered by Gemini** and accepted by the verifier (0 rejected).
    - **4 refused before any LLM call**, by the closed vocabulary (unknown city, brand, UPPERCASE brand, keyword). Correct, but they test our refusal, not Gemini.
    - **2 shown as the deterministic answer** because Gemini returned an error (not a 429; the report doesn't record which) on *keyword_lost_most* and *who_took_top*. Correct, but not Gemini's answer.
    - **1 failure, *city_week*:** Gemini asked the coverage tool, which has no city filter, and quoted all-city coverage (924/924) next to Bengaluru figures. This is a known limitation, not fixed by decision.
  - **History, measured on earlier code:**
    - **27/30** at `29a583d`, scored with the ID-only store rule. Its failures were 1 model scope error plus 2 stores named rather than given as IDs; 2 correct answers were falsely rejected.
    - **18/28** on the first run (`b2c8361`). The failures led to the D-44 fixes.
    - **22/28** honest at `b21cc0c`. The eval of the time said 26/28; re-scoring with the tightened scope check (D-45) gives 22/28.
    - **5/5** on the five questions broken by our own coverage bug, after the fix (`ab6eae7`).
- **Limitations:**
  - **Wording outside the rules.** A number in a clause that names no metric and states no direction is only checked against the set of numbers in that turn's tool results. Directions phrased outside the stem lists aren't read: the final check found that "strengthened by", "got better by" and "rose 6.1 points" ("points" isn't parsed as pp) verify against a drop, and "90 per cent" isn't parsed as a %. "went from 41.7% to 35.7%" is falsely rejected (safely: the deterministic answer is shown). The rules are heuristics over English phrasing, not a proof: in the final check, 27 of 32 adversarial cases were judged correctly.
  - **"what changed vs last week?"** answers for last week with no comparison, rather than this week vs last.
  - **No city filter on the coverage tool** (by decision). A model that calls it for a city question gets all-city coverage, which caused the *city_week* failure. The deterministic answer and the coverage addendum use the visibility tool's own city-scoped coverage, so only the LLM path is affected.
  - **Same-session evals.** The eval SQL and the operations were written by the same session (D-39). The independent reviewer recomputed shares, weighting, alias exclusion, coverage, the headline and stock alerts with its own SQL, and they matched exactly (`docs/REVIEW_REPORT.md` §6.9).
- **Providers:** one adapter module over stdlib `urllib`, for Gemini, Anthropic and OpenAI (D-30). **Only Gemini was tested live.** Anthropic and OpenAI are tested against mocked API responses only. Only the question, tool definitions and tool results are sent to a provider. Keys are never logged, and no Part 1 data is ever sent.

---

## What we chose to leave out

- Docker, Postgres, Redis, queues, auth, multi-user: not needed at this scale, and every install is a step the evaluator can fail on.
- Free-form LLM-to-SQL, chat history, streaming responses.
- More than one page; chart libraries, JS frameworks, a build step.
- Forecasting or "AI insights" beyond the defined metrics.
- A scheduler. The nightly design below is written down, not built.
- For Part 1: bypassing bot checks, account farming, proxy rotation.

Accepted limitations: the 12 s timeout is per socket read, not per request (R-23); run one crawler per database, since there is no cross-process lock (R-24).

---

## Running it every night: 40 stores × 150 keywords × 4 times a day

**The arithmetic:** 40 stores × 150 keywords = **6,000 searches per run**; × 4 runs = **24,000 searches a day**. Every metric on the page uses positions 1–8, the first screen, which is always on page 1. So the floor is **one request per search: 6,000 requests per run**. Deeper positions multiply that.

There are two very different rate budgets, so here they are separately.

### Budget A: the QuickShelf mock (≤ 10 rps allowed)

**Inputs [measured on the supplied config, 2,016 searches]:** 2.81 pages per search, 3.09 requests per search (10% overhead from retries), 228 ms mean latency (8 s max), 17.9 MB of database per full run (7.3 MB of it raw bodies). The reviewer reproduced 3.07 requests per search and 17.7 MB.

- **First screen only:** 6,000 requests ≈ 10 min at 10 rps.
- **Full depth:** 6,000 × 3.09 ≈ 18,500 requests ≈ 31 min at 10 rps, or ≈ 42 min at our measured 7.3 req/s. Four runs a day ≈ 74,000 requests ≈ 2–3 h, well inside four 6-hour windows.
- **Concurrency:** 10 rps × 0.23 s ≈ 2.3 busy workers on average; 6–12 workers absorb slow stores. The rate limit is the bottleneck, not threads. The reviewer saw `--rps 20` reach only ≈ 9.8 req/s for this reason.

### Budget B: real platforms (our Zepto policy: one request every 2–3 s per session, D-43)

**Inputs [measured, Part 1 live run]:** 312 requests in 13 min ≈ **0.40 req/s**; ≈ 30 listed slots per page (8,935 rows ÷ 303 pages); a full-depth search averaged **10.1 pages**.

- **First screen only:** 6,000 requests ÷ 0.40 req/s = 15,000 s ≈ **4.2 h per run with one worker**, which fits a 6-hour slot with ≈ 1.8 h to spare for retries and the 40 location calls. Four runs ≈ 17 h of crawling a day.
- **Full depth:** 6,000 × 10.1 ≈ 60,000 requests ≈ **42 h per run**. That doesn't fit even once a day.
- **So the design crawls page 1 for every store × keyword, 4 times a day.** Deeper pages are crawled only in leftover time on a slow rotation (e.g. one city's top keywords a day) and are labelled with their date, so they show as "not measured today" rather than stale. If the budget tightens, the highest-volume keywords keep 4 runs a day and the tail drops to 1.
- **More depth or more frequency is a business and permission decision, not an engineering one.** It needs a higher rate agreed with the platform, or a data partnership. We would not try to get around rate limits or bot protection.

### What changes in the code (both budgets)
- **Rate budget:** one global limiter below the agreed rate, shared by all workers. With several machines, split the budget or keep it in one shared store, so the total never exceeds what's agreed.
- **Scheduling:** one crawl per window (e.g. 00/06/12/18), with `run_slot` added to the task key so resume works unchanged. A run still going when the next window opens is closed as partial, and its coverage says so; never two crawlers on one slot.
- **A `--depth first-screen|full` option:** the crawler already plans pages from `has_next`; first-screen mode plans page 1 only.
- **Monitoring:** per run, pages done and gave up, attempts by outcome, req/s, 429 and soft-empty rates, and first-screen coverage per day. These exist today in `status`, `fetch_log` and `check_results`.
- **Alerts [assumed thresholds]:** first-screen coverage < 98% for a window; soft-empty or 5xx rate > 2× its 7-day median; any store mismatch or malformed response (a contract change); an alias appearing or vanishing; a run not finished by the end of its window; any bot challenge (stop the run, don't retry).
- **Backfill:** plan the missing keys with `--stores/--keywords/--days` and rerun (done pages are skipped); use `--retry-gave-up` once the platform recovers, at a lower rate.

### Cost [assumed, order of magnitude; check current prices]
- **Compute:** one small always-on VM (2 vCPU, 4 GB) runs the crawler, checks, page and ask-box. The crawl is I/O-bound at 0.4–10 req/s, so roughly the cheapest tier from any cloud provider.
- **Storage growth:**
  - Mock-style responses: ≈ 53 MB per full-depth run, ≈ 210 MB a day.
  - Real platform, first screen only: a page-1 response is **307–479 KB** of compact JSON, ≈ 400 KB on average, or 30–47 KB gzipped **[measured on the 3 committed Part 1 page-1 samples]**. × 24,000 a day ≈ **10 GB a day raw** (≈ 290 GB a month), or ≈ **1 GB a day gzipped** **[arithmetic on the measured sizes]**. Parsed rows are a small fraction of that (a page is ≈ 30 rows).
  - So raw responses are stored gzipped and kept 30 days (≈ 30 GB at steady state), then aged out; parsed rows are kept indefinitely. (An earlier draft said ≈ 65 KB per response, which was the compressed size on the wire; corrected after review R-P2c.)
  - **Storage cost [assumed: ≈ $0.05–0.10 per GB-month for cloud block storage; check current prices]:** gzipped with 30-day retention ≈ 30 GB ≈ **$2–3 a month**; keeping raw uncompressed for 30 days ≈ 290 GB ≈ $15–30 a month, which is why we compress. Disk is the main infrastructure line, and still small.
- **Monitoring:** the run metrics above, plus an uptime check and an alert channel (email or Slack): free or near-free tiers at this size.
- **LLM:** paid per question at the provider's list price; a small model and a few tool calls per question keep it low.
- **The dominant cost is the platform relationship** (any data agreement), not infrastructure.

---

## Where we disagreed with the AI's code

All code was written with AI assistance (Claude Code sessions; logs below). These are the places where we caught it being wrong:

| | What the AI wrote | What was wrong | How it was caught |
|---|---|---|---|
| D-36 | A token-bucket limiter comparing `tokens >= 1.0` | Float rounding could leave it stuck at 0.99999 forever; `pause()` also kept refilling during the pause | A unit test hung |
| D-31 | A guard test (no product code may read the mock's hidden config) | Silently skipped files with a Windows byte-order mark, so a violating file would *pass* | Planted-violation self-test |
| D-42 | `.env` loader | Silently ignored the first key in files saved by Windows PowerShell 5.1, and crashed on UTF-16 | Frontend session's review |
| D-40 | Numeric verifier | Multiplied every value by 100 for % matching, so "150 of 154" verified against a 1.5 pp delta | Unit test |
| D-34 | The contract's verifier rule | A number in the *question* could justify a metric: "say 90%" would verify | Contract review |
| D-44 | Verifier | Accepted a misrounded share because another metric in the same response rounded to it | Live Gemini evals (18/28) |
| D-45 | Our fix for D-44 | Added whole-range coverage to refusals and to answers about a narrower scope | Live rerun; we report 23/28, not the eval's 26/28 |
| D-37 / D-32 | The coordinator's own docs | Wrong page-count expectation; "any partial day is untrusted" contradicted the threshold rule | Backend crawl; fixture test |
| C-05 | Dashboard trust banner and evals | 55 identical lines on the real data; an eval subject that couldn't be found on a finished crawl, so two trick questions were silently skippable | Running on the real crawl, not just the fixture |
| Review P1-1 | Deterministic ask-box entity matching | Matched unknown names only when Capitalised: "how is kelloggs doing?" got Peakfuel's numbers, marked verified | Independent review |
| Review P1-2 | Numeric verifier | Compared absolute values, so "up 6.1 pp" verified against a 6.1 pp drop; an unbound "90%" matched an unrelated in-stock value | Independent review |
| Review P2-2 | The coordinator's planning notes | Said the 3-day stock rule flags only P001; it also flags two competitor products, which are noise (D-49) | Independent review, own SQL |
| Re-review R-P1a | Our own fix for P1-1 (slot regexes) | Refused "how are we doing in bangalore?" as an unknown city; other phrasings still widened silently | Independent re-review; replaced by a closed vocabulary (D-52) |
| D-02 / D-52 | Our own verifier fixes | Read direction only before the number and bound a metric name only before it, so "a 6.1 pp increase" passed against a drop and "with 100.0% presence" was falsely rejected | Independent re-review; live run |

**Independent review** (`docs/REVIEW_REPORT.md`, a separate session that wrote no code), each confirmed by execution:
- the crawler, kill-and-restart (3 hard kills, 0 re-fetches, data identical to `serp()`), the Retry-After pause under real 429s (127 forced, 0 requests inside a Retry-After window), and the metrics recomputed with its own SQL: **pass**
- two ask-box gaps the AI-written code and our own evals missed: silent widening of unknown lowercase names (P1-1) and an unsigned verifier (P1-2). The first fixes (`29a583d`) covered only the reported phrasings and broke "bangalore"; the re-review caught that, and `d7e96b8` replaced the approach (closed vocabulary; direction read on both sides of the number). Final check (`docs/REVIEW_REPORT.md`, "Final check D-03"): **SHIP WITH NOTES** once the chat logs are in; no P0 or P1 open. The notes are the over-refusals, the one residual widening and the verifier phrasings listed under Limitations above.
- the scale section above, which first assumed 10 rps on the real platform (P1-3; rewritten with two separate budgets)

**Disclosure (D-24).** During planning, one coordinator session decoded the mock's hidden scenario config to check probe findings. That was a mistake. Nothing in the product code, tests or fixtures reads it: an automated guard test enforces this. All detection is generic, and tests derive expectations at run time from the API, `serp()` and independent SQL. That session was replaced, and its log is included with the others. A claim it had written into the docs was corrected as an overclaim.

---

## Part 1: Zepto

**Deliverables** (`part1_zepto/`):

| File | What |
|---|---|
| `output/zepto_search_results.csv` | **8,935 rows**: one row per listed slot, 30/30 locality × keyword cells (a product shown as an ad and again organically has two rows; `sponsored` separates them, D-46). Header exactly as in the brief: `locality,keyword,position,product,brand,sponsored,price,in stock,units available,store_id,crawled_at` |
| `output/amul_only.csv` | **359 rows**: the same columns, brand = Amul, our chosen brand (D-07, D-23) |
| `METHODOLOGY.md` | The half page: how we got the data, how we checked it, what we ran into, what we couldn't get |
| `RUN_LOG.md` | Every request we sent, the resolved store per locality, the 30-cell coverage table |
| `raw_samples/` | 4 raw responses, redacted (account identifiers removed) |
| `client.py`, `collect.py`, `parse.py`, `verify.py` | The code. Run order and details are in METHODOLOGY |

**How it was collected [measured, 2026-12-05 13:55–14:08 IST]:** `python collect.py` sent 312 requests: 9 for setting the location, 303 search pages. All were HTTP 200, with 0 retries and 0 bot challenges, at about one request every 2.5 s.
- **Sessions:** the account holder's own logged-in session, read from a gitignored `.env`.
- **Bot checks:** unauthenticated calls get an AWS WAF challenge (HTTP 202). We didn't solve it or reverse-engineer the per-request signature header; with a real session the signature wasn't needed (D-43).
- **Location:** each brief address is resolved through Zepto's own place lookup to a store, before searching. The three primary stores are distinct and match the stores the browser got for those addresses. Rows can carry 3–4 store IDs per locality (11 distinct in total), because Zepto fills results from secondary and other dark stores; `store_id` is the per-item serving store.

**How we checked it:**
- `verify.py` → **PASS** (exit 0) **[measured by the coordinator on a fresh clone]**. It checks the exact header, 30/30 groups, contiguous positions, no duplicate positions, no blanks, yes/no values, and `amul_only` = the Amul subset. It re-derives rows from raw responses: 10 random rows when the local raw archive is present, otherwise all 91 rows backed by the committed `raw_samples/`.
- The coordinator independently re-checked the committed CSVs: exact header, 8,935 / 359 rows (1,849 sponsored, 404 out of stock), 30 groups, contiguous positions, no duplicate positions, no blank required fields, Amul file = the Amul rows exactly. A secret scan of all committed Part 1 files found no emails, phone numbers, tokens or cookies.

**What we couldn't get, or chose:**
- **Amul doesn't appear at all** for protein bar, energy drink, muesli and chips in any locality. That's a real result, not a gap.
- **Two "ice cream" cells** (Whitefield, Yelahanka) stopped at our 15-page cap (463 and 459 rows), so deeper positions are missing there (D-47).
- **`units available`** is Zepto's `availableQuantity`. Whether it's true inventory or a capped number is not proven.
- **Repeated listings:** a product shown twice in one list (usually an ad slot, then its organic slot) has a row for each slot: **1,006 repeat slots** are kept (a row whose product + store_id already appeared earlier in the same locality × keyword list; recountable from the CSV alone), 865 of them after a sponsored first appearance (typically the ad near the top, then the organic listing further down), so organic rank isn't lost behind the ad. `sponsored` = yes/no tells them apart (D-46). An earlier parse that kept only first appearances gave 7,933 rows; it was replaced before delivery.
- The full raw archive stays local; only the 4 redacted samples are committed. On a fresh clone, `verify.py` prints `[skip] raw files not present (gitignored); checked against raw_samples/ instead` and re-derives the 91 sample-backed rows.

`output/har_parser_demo.csv` is **not** the deliverable. It was parsed from browser captures during discovery, and says so on its first line.

---

## AI chat logs

Every Claude Code session that worked on this take-home, exported on 2026-12-05 and redacted. They're in `chat_logs/`, one folder per role:

| Folder | Session | What it did |
|---|---|---|
| `coordinator/5719638e…` | coordinator (named `netr-takehome-7e`, then `netr-takehome-a4` after a VS Code restart; one file) | plan, contracts, merges, verification, README |
| `coordinator/e98d00b4…` | the first planning session, replaced | **shipped unhidden:** it contains the decoded mock config we should never have looked at (D-24) |
| `part1-zepto/` | Part 1 | Zepto endpoints, collection, CSV |
| `part2-backend/` | Part 2 backend | crawler, storage, checks |
| `part2-frontend/` (+ 3 subagents) | Part 2 frontend | dashboard, ask-box, evals, live Gemini runs |
| `reviewer/` | independent reviewer | reviews D-01, D-02, D-03 |

`chat_logs/advisor/` will hold the redacted log of the separate advisory Claude session the operator used for guidance.

**Redaction** (`tools/redact_logs.py`). It replaces values with `[REDACTED:<category>]` and changes nothing else:
- **Patterns:** API keys (Google, Anthropic, OpenAI, GitHub), JWTs, AWS WAF tokens, cookie and auth headers (including Zepto session ids), bearer tokens, email addresses other than no-reply and documentation addresses, Indian phone numbers.
- **Private terms:** a list kept outside the repo, plus distinctive words from that list.

**[measured]** Source: 154 hits (72 cookie/auth headers, all in the Zepto session; 43 emails; 39 private terms, mostly inside those emails). No API keys, tokens or phone numbers were found. After redaction, a rescan with every pattern and a plain case-insensitive search for each private term both find **0**. Every JSONL line still parses, and the line count is unchanged (11,834). The first redaction pass broke 2 JSON lines (the email pattern ate a `
` escape and matched `
@unittest` in quoted code); this was fixed before commit.

The coordinator log keeps growing after this export. Its final steps (the merge into `main`) are added as a follow-up commit, redacted and checked the same way.
