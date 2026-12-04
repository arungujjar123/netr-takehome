"""python -m part2.quality run [--db ...]"""
import argparse
import sys
from pathlib import Path

from part2.quality.checks import run_quality, summary
from part2.shared import db
from part2.shared.config import get_settings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m part2.quality")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="write query_coverage, store_aliases, day_trust, check_results; print a summary")
    r.add_argument("--db", default=str(get_settings().db_path))
    a = ap.parse_args(argv)
    if not Path(a.db).exists():
        print(f"no database at {a.db}", file=sys.stderr)
        return 1
    conn = db.connect(a.db)
    try:
        rep = run_quality(conn)
    finally:
        conn.close()
    print(summary(rep))
    return 1 if any(x[2] == "fail" for x in rep.checks) else 0


if __name__ == "__main__":
    sys.exit(main())
