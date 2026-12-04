"""Runtime configuration from environment variables (docs/INTERFACES.md section 2, D-30).

Owner: coordinator. Keys are read from the environment only and are never
logged: Settings.__repr__ masks them. An optional `.env` file at the repo root
is loaded for convenience; it never overrides variables already set.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = "data/quickshelf.db"
DEFAULT_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_EVAL_DELAY_S = 4.0

# D-30: selection order when NETR_LLM_PROVIDER is unset.
PROVIDER_KEY_VARS = (
    ("gemini", "GEMINI_API_KEY"),
    ("anthropic", "ANTHROPIC_API_KEY"),
    ("openai", "OPENAI_API_KEY"),
)
PROVIDERS = tuple(p for p, _ in PROVIDER_KEY_VARS)
FALLBACK = "fallback"


def load_dotenv(path: Path | None = None) -> None:
    """Minimal KEY=VALUE loader. Existing environment variables win.

    Accepts the encodings Windows editors produce: UTF-8 with or without a BOM
    (PowerShell 5.1 Set-Content -Encoding utf8 adds one) and UTF-16 with a BOM
    (PowerShell 5.1 `>`). An undecodable file is skipped with a warning on
    stderr: the app keeps running in deterministic mode and never crashes.
    Values are never printed.
    """
    path = path or REPO_ROOT / ".env"
    if not path.is_file():
        return
    raw = path.read_bytes()
    try:
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        print(f"warning: {path} is not UTF-8 or UTF-16 text; ignoring it. "
              "Save it as UTF-8 (e.g. Notepad > Save as > Encoding: UTF-8).", file=sys.stderr)
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class LLMSettings:
    provider: str                 # one of PROVIDERS, or FALLBACK
    api_key: str | None = field(repr=False)
    model: str | None             # None -> the adapter's per-provider default (from official docs)
    reason: str                   # why this provider was chosen, safe to show

    def __repr__(self) -> str:
        masked = "set" if self.api_key else "none"
        return f"LLMSettings(provider={self.provider!r}, api_key={masked}, model={self.model!r}, reason={self.reason!r})"


def select_llm(env: dict | None = None) -> LLMSettings:
    """D-30: NETR_LLM_PROVIDER if set; else the first key found (Gemini, Anthropic, OpenAI); else fallback."""
    env = os.environ if env is None else env
    model = (env.get("NETR_LLM_MODEL") or "").strip() or None
    keys = {p: (env.get(var) or "").strip() or None for p, var in PROVIDER_KEY_VARS}
    forced = (env.get("NETR_LLM_PROVIDER") or "").strip().lower()

    if forced:
        if forced == FALLBACK:
            return LLMSettings(FALLBACK, None, None, "NETR_LLM_PROVIDER=fallback")
        if forced not in PROVIDERS:
            return LLMSettings(FALLBACK, None, None, f"unknown NETR_LLM_PROVIDER={forced!r}; using fallback")
        if not keys[forced]:
            var = dict(PROVIDER_KEY_VARS)[forced]
            return LLMSettings(FALLBACK, None, None, f"NETR_LLM_PROVIDER={forced} but {var} is not set; using fallback")
        return LLMSettings(forced, keys[forced], model, f"NETR_LLM_PROVIDER={forced}")

    for provider, var in PROVIDER_KEY_VARS:
        if keys[provider]:
            return LLMSettings(provider, keys[provider], model, f"first key found: {var}")
    return LLMSettings(FALLBACK, None, None, "no LLM key set")


def _flag(env: dict, name: str) -> bool:
    return (env.get(name) or "").strip().lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    base_url: str
    llm: LLMSettings
    llm_evals: bool
    llm_eval_delay_s: float
    slow_tests: bool


def get_settings(env: dict | None = None, *, use_dotenv: bool = True) -> Settings:
    if env is None:
        if use_dotenv:
            load_dotenv()
        env = os.environ
    db = Path(env.get("NETR_DB_PATH") or DEFAULT_DB_PATH)
    if not db.is_absolute():
        db = REPO_ROOT / db
    try:
        delay = float(env.get("NETR_LLM_EVAL_DELAY_S") or DEFAULT_EVAL_DELAY_S)
    except ValueError:
        delay = DEFAULT_EVAL_DELAY_S
    return Settings(
        db_path=db,
        base_url=(env.get("QUICKSHELF_BASE_URL") or DEFAULT_BASE_URL).rstrip("/"),
        llm=select_llm(env),
        llm_evals=_flag(env, "NETR_LLM_EVALS"),
        llm_eval_delay_s=delay,
        slow_tests=_flag(env, "NETR_SLOW_TESTS"),
    )
