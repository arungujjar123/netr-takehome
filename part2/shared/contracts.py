"""Shared vocabularies and thresholds, contract v1 (docs/INTERFACES.md sections 4-5).

Owner: coordinator. These values mirror the CHECK constraints in schema.sql;
tests/integration/test_contract.py fails if the two drift apart.

Plain strings and frozensets (not Enum) so values go straight into SQLite.
Nothing here describes a scenario in the mock's data (hard rule 2).
"""

# --- API facts documented in assignment/QUICKSHELF_API.md -------------------
PAGE_SIZE = 8                 # "One page (up to 8 results)"
MAX_PAGES = 3                 # "Pages run 1 to 3 at most"
MAX_TOTAL = PAGE_SIZE * MAX_PAGES
FIRST_SCREEN_MAX_POSITION = 8  # BACKGROUND.md: first screen = positions 1-8

# --- 4.1 per-attempt fetch_log.outcome --------------------------------------
OK = "ok"
VALID_EMPTY = "valid_empty"
RATE_LIMITED = "rate_limited"
SERVER_ERROR = "server_error"
UPSTREAM_ERROR = "upstream_error"
TIMEOUT = "timeout"
NETWORK_ERROR = "network_error"
SOFT_EMPTY = "soft_empty"
STORE_MISMATCH = "store_mismatch"
MALFORMED = "malformed"
BAD_REQUEST = "bad_request"

FETCH_OUTCOMES = frozenset({
    OK, VALID_EMPTY, RATE_LIMITED, SERVER_ERROR, UPSTREAM_ERROR, TIMEOUT,
    NETWORK_ERROR, SOFT_EMPTY, STORE_MISMATCH, MALFORMED, BAD_REQUEST,
})
ACCEPTED_OUTCOMES = frozenset({OK, VALID_EMPTY})          # only these write serp_* rows
TRANSIENT_OUTCOMES = frozenset({SERVER_ERROR, TIMEOUT, NETWORK_ERROR, SOFT_EMPTY})
PERSISTENT_LOOKING_OUTCOMES = frozenset({UPSTREAM_ERROR, STORE_MISMATCH, MALFORMED})
SUSPICIOUS_OUTCOMES = frozenset({STORE_MISMATCH, MALFORMED})  # page-1 give-up -> 'suspicious'
NO_RETRY_OUTCOMES = frozenset({BAD_REQUEST})

# Attempt caps (ARCHITECTURE section 3). 429s don't count toward these.
MAX_ATTEMPTS_TRANSIENT = 6
MAX_ATTEMPTS_PERSISTENT = 3
MAX_CONSECUTIVE_429 = 50

# --- 4.2 crawl_tasks.state ---------------------------------------------------
PENDING = "pending"
IN_FLIGHT = "in_flight"
DONE = "done"
GAVE_UP = "gave_up"
TASK_STATES = frozenset({PENDING, IN_FLIGHT, DONE, GAVE_UP})

# crawl_runs.status
RUN_STATUSES = frozenset({"running", "finished", "interrupted"})

# --- 4.3 query_coverage.status ----------------------------------------------
COMPLETE = "complete"
PARTIAL = "partial"
# VALID_EMPTY ("valid_empty") is shared with the fetch outcome above
FAILED = "failed"
SUSPICIOUS = "suspicious"
NOT_COLLECTED = "not_collected"
COVERAGE_STATUSES = frozenset({COMPLETE, PARTIAL, VALID_EMPTY, FAILED, SUSPICIOUS, NOT_COLLECTED})

# --- 4.4 day_trust.verdict ---------------------------------------------------
TRUSTED = "trusted"
DEGRADED = "degraded"
UNTRUSTED = "untrusted"
DAY_VERDICTS = frozenset({TRUSTED, DEGRADED, UNTRUSTED})
DAY_UNTRUSTED_BELOW_FIRST_SCREEN = 0.80
DAY_TRUSTED_MIN_COVERAGE = 0.98      # first-screen AND deep, and no suspicious queries

# --- 4.5 alias detection -----------------------------------------------------
ALIAS_MIN_IDENTICAL_SHARE = 0.95
ALIAS_MIN_SHARED_NONEMPTY_QUERIES = 20

# check_results.severity
SEVERITIES = frozenset({"pass", "warn", "fail"})

# --- 5. metric display thresholds and stock rule ----------------------------
COVERAGE_OK = 0.8                    # >= shown normally
COVERAGE_LOW = 0.5                   # [0.5, 0.8) "low coverage"; < 0.5 "insufficient coverage"
STOCKOUT_ALERT_DAYS = 3              # >= 3 consecutive observed days ending on the latest day
STOCKOUT_WATCH_DAYS = 2              # exactly 2 -> watch


class ScopeError(ValueError):
    """An analytics argument is outside the data (unknown store/keyword/city/brand,
    or a day outside the range). The ask-box turns it into an honest "no data"."""
