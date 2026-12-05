"""COORD-07: scan and redact AI chat logs before they are committed.

usage:
    python tools/redact_logs.py scan   <src_dir> [--private-terms FILE]
    python tools/redact_logs.py redact <src_dir> <out_dir> [--private-terms FILE]

<src_dir> holds one folder per session (Claude Code project folders). Only the
folders named in SESSIONS are read; anything else in <src_dir> is ignored.

scan   prints, per file and per category, the number of matches and a MASKED
       fragment (first 4 characters + length). It never prints a full value.
redact writes copies to <out_dir> with every match replaced by
       [REDACTED:<category>], then rescans the output and exits 1 if anything
       is left.

--private-terms: a local text file, one term per line (names, addresses,
phone numbers, account emails). It is read, never printed and never copied;
keep it outside the repo.
"""
import argparse
import re
import sys
from pathlib import Path

SESSIONS = ("C--netr-takehome", "C--netr-part1", "C--netr-part2-data", "C--netr-part2-ui", "C--netr-review")

PATTERNS = {
    # Real Google keys are exactly 39 chars on a token boundary; this skips "AIza" inside base64 blobs.
    "google_api_key": r"(?<![A-Za-z0-9+/])AIza[0-9A-Za-z_\-]{35}(?![A-Za-z0-9_\-])",
    "anthropic_key": r"sk-ant-[0-9A-Za-z_\-]{20,}",
    "openai_key": r"sk-(?:proj-)?[A-Za-z0-9_\-]{32,}",
    "github_token": r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}",
    "jwt": r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}",
    "aws_waf_token": r"aws-waf-token[\"'\\]*\s*[:=]\s*[\"'\\]*[A-Za-z0-9:+/=_\-]{16,}",
    "cookie_or_auth_header": r"(?i)(?:\"|\\\")?(?:cookie|set-cookie|authorization|x-csrf-token|x-xsrf-token|access_token|refresh_token|usersessionid|user_session_id|uclid)(?:\"|\\\")?\s*[:=]\s*(?:\"|\\\")?[^\"\\\s,;}]{12,}",
    "bearer": r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}",
    "email": r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
    "in_phone": r"(?<![0-9A-Za-z])(?:\+?91[\s\-]?)?[6-9][0-9]{9}(?![0-9A-Za-z])",
}
# Addresses that are fine to keep: no-reply and documentation addresses.
EMAIL_ALLOW = re.compile(r"(?i)^(noreply@anthropic\.com|[^@]+@example\.(com|org)|jai@trynetr\.com)$")


def load_terms(path):
    if not path:
        return []
    terms = [t.strip() for t in Path(path).read_text(encoding="utf-8-sig").splitlines()]
    return [t for t in terms if len(t) >= 4 and not t.startswith("#")]


def compile_all(terms):
    pats = {k: re.compile(v) for k, v in PATTERNS.items()}
    if terms:
        pats["private_term"] = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.I)
    return pats


def mask(s):
    return f"{s[:4]}…(len {len(s)})"


def files(src):
    for name in SESSIONS:
        d = Path(src) / name
        if d.is_dir():
            yield from sorted(p for p in d.rglob("*") if p.is_file())


def findings(text, pats):
    for cat, rx in pats.items():
        for m in rx.finditer(text):
            if cat == "email" and EMAIL_ALLOW.match(m.group(0)):
                continue
            yield cat, m


def scan(src, pats, quiet=False):
    total = 0
    for p in files(src):
        text = p.read_text(encoding="utf-8", errors="replace")
        per = {}
        for cat, m in findings(text, pats):
            per.setdefault(cat, []).append(m.group(0))
        if per:
            rel = p.relative_to(src)
            for cat, vals in sorted(per.items()):
                total += len(vals)
                if not quiet:
                    uniq = sorted(set(vals))
                    print(f"{rel} | {cat}: {len(vals)} matches, {len(uniq)} distinct; e.g. {', '.join(mask(v) for v in uniq[:3])}")
    return total


def redact(src, out, pats):
    for p in files(src):
        text = p.read_text(encoding="utf-8", errors="replace")
        for cat, rx in pats.items():
            if cat == "email":
                text = rx.sub(lambda m: m.group(0) if EMAIL_ALLOW.match(m.group(0)) else "[REDACTED:email]", text)
            else:
                text = rx.sub(f"[REDACTED:{cat}]", text)
        dest = Path(out) / p.relative_to(src)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("scan", "redact"))
    ap.add_argument("src")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--private-terms")
    a = ap.parse_args()
    pats = compile_all(load_terms(a.private_terms))
    if a.cmd == "scan":
        n = scan(a.src, pats)
        print(f"TOTAL matches: {n}")
        return 0
    if not a.out:
        ap.error("redact needs <out_dir>")
    redact(a.src, a.out, pats)
    n = scan(a.out, pats)
    print(f"after redaction, matches left in {a.out}: {n}")
    return 1 if n else 0


if __name__ == "__main__":
    sys.exit(main())
