"""Copy a few raw pages into raw_samples/ (committed), redacted, and check the redaction.

    python make_samples.py raw/koramangala/protein_bar/0.json raw/whitefield/paneer/2.json ...
    python make_samples.py --private-terms C:/somewhere/private_terms.txt [files...]

--private-terms: a LOCAL file (never committed) with one term per line: the operator's
saved addresses, name, phone, e-mail. Every file git would commit under part1_zepto/ is
scanned case-insensitively; hits are reported by term number only, never the term itself.

Redaction: any key whose name looks like a session / user / device / token / cookie /
auth / phone / email / address field has its value replaced by "<redacted>". The check
then fails if any .env value (never printed), any e-mail or 10-digit Indian mobile number,
or any un-redacted sensitive key remains in the samples.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import zepto_config as cfg

SAMPLES = cfg.ROOT / "raw_samples"
SENSITIVE_KEY = re.compile(r"(session|user_?id|userid|customer|device|token|cookie|auth|phone|mobile|"
                           r"email|address|signature|csrf|xsrf|^lat|^lng|latitude|longitude|^uclid$)", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
# standalone numbers only: digit runs inside UUIDs / hashes are not phone numbers
MOBILE = re.compile(r"(?<![0-9A-Za-z-])(?:\+?91[- ]?)?[6-9]\d{9}(?![0-9A-Za-z-])")


def redact(o, secrets=()):
    """Key-based redaction, plus a safety net: any .env value (or cookie value) found inside
    any string is replaced. Found in the live run: Zepto embeds the account's user_id inside
    each item's `uclId` tracking string."""
    if isinstance(o, str):
        for sec in secrets:
            if sec in o:
                o = o.replace(sec, "<redacted>")
        return o
    if isinstance(o, dict):
        return {k: ("<redacted>" if SENSITIVE_KEY.search(k) and v not in (None, "", [], {}, False) else redact(v, secrets))
                for k, v in o.items()}
    if isinstance(o, list):
        return [redact(v, secrets) for v in o]
    return o


def env_values() -> list[str]:
    if not cfg.ENV_PATH.exists():
        return []
    vals = []
    for line in cfg.ENV_PATH.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            v = line.split("=", 1)[1].strip().strip("'\"")
            if len(v) >= 6:
                vals.append(v)
                # individual cookie values inside the cookie header
                vals += [p.split("=", 1)[1] for p in v.split(";") if "=" in p and len(p.split("=", 1)[1]) >= 8]
    return vals


def check(files: list[Path]) -> bool:
    secrets = env_values()
    ok = True
    for f in files:
        text = f.read_text(encoding="utf-8")
        env_hits = sum(1 for s in secrets if s in text)
        emails = EMAIL.findall(text)
        mobiles = MOBILE.findall(text)
        leftover = []

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if SENSITIVE_KEY.search(k) and v not in (None, "", [], {}, False, "<redacted>"):
                        leftover.append(k)
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads(text))
        good = not (env_hits or emails or mobiles or leftover)
        ok &= good
        print(f"[{'ok' if good else 'FAIL'}] {f.relative_to(cfg.ROOT).as_posix()}: "
              f".env values found={env_hits} (of {len(secrets)} checked), emails={len(emails)}, "
              f"mobile-like numbers={len(mobiles)}, unredacted sensitive keys={sorted(set(leftover))}")
    return ok


def committable_files() -> list[Path]:
    import subprocess
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "."],
                         cwd=cfg.ROOT, capture_output=True, text=True, check=True).stdout
    return [cfg.ROOT / l for l in out.splitlines() if l.strip()]


def env_scan_all() -> bool:
    """No .env value (or cookie value) in any file git would commit under part1_zepto/."""
    secrets = env_values()
    hits = []
    for f in committable_files():
        if f.is_file() and f.name != ".env":
            text = f.read_text(encoding="utf-8", errors="ignore")
            hits += [f.relative_to(cfg.ROOT).as_posix() for s in secrets if s in text]
    files = [f for f in committable_files() if f.is_file()]
    print(f"[{'ok' if not hits else 'FAIL'}] .env values: {len(secrets)} values x {len(files)} committable "
          f"files under part1_zepto/ -> {len(hits)} hits" + (f": {sorted(set(hits))}" if hits else ""))
    return not hits


def private_scan(terms_path: Path) -> bool:
    terms = [t.strip().lower() for t in terms_path.read_text(encoding="utf-8").splitlines() if t.strip()]
    files = committable_files()
    hits = []
    for f in files:
        if not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore").lower()
        for i, t in enumerate(terms, 1):
            if t in text:
                hits.append((f.relative_to(cfg.ROOT).as_posix(), i))
    print(f"[{'ok' if not hits else 'FAIL'}] private terms: {len(terms)} terms x {len(files)} committable "
          f"files under part1_zepto/ -> {len(hits)} hits" + (f": {hits}" if hits else ""))
    return not hits


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    terms = None
    if "--private-terms" in argv:
        i = argv.index("--private-terms")
        terms = Path(argv[i + 1])
        del argv[i:i + 2]
    SAMPLES.mkdir(exist_ok=True)
    out = []
    for a in argv:
        src = Path(a)
        rec = json.loads(src.read_text(encoding="utf-8"))
        dst = SAMPLES / f"{rec['locality']}__{src.parent.name}__p{rec['page']}.json"
        dst.write_text(json.dumps(redact(rec, env_values()), ensure_ascii=False, indent=1), encoding="utf-8")
        out.append(dst)
    files = out or sorted(SAMPLES.glob("*.json"))
    ok = check(files) if files else True
    ok &= env_scan_all()
    if terms:
        ok &= private_scan(terms)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
