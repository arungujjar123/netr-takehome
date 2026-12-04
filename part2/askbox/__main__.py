"""python -m part2.askbox "question" [--db data/quickshelf.db] [--json]"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from part2.shared.config import get_settings
    settings = get_settings()
    p = argparse.ArgumentParser(prog="python -m part2.askbox", description="Ask the Peakfuel ask-box a question")
    p.add_argument("question")
    p.add_argument("--db", default=str(settings.db_path))
    p.add_argument("--json", action="store_true", help="print the full result including tool envelopes")
    a = p.parse_args(argv)
    from pathlib import Path
    if not Path(a.db).is_file():
        print(f"database not found: {a.db}", file=sys.stderr)
        return 2
    from part2.analytics.ops import Ops
    from part2.askbox.agent import Asker
    r = Asker(Ops(a.db), settings.llm).ask(a.question)
    if a.json:
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return 0
    print(r["answer"])
    print()
    print(f"mode: {r['mode']}  provider: {r['provider']}  model: {r['model']}  verified: {r['verified']}"
          + (f"  unverified: {r['unverified_numbers']}" if r["unverified_numbers"] else ""))
    if r.get("note"):
        print(f"note: {r['note']}")
    for c in r["tool_calls"]:
        cov = c.get("coverage") or {}
        print(f"  tool: {c.get('op')}({json.dumps(c.get('args'), ensure_ascii=False)})"
              + (f" -> error: {c['error']}" if c.get("error") else
                 f" coverage {cov.get('measured_obs')}/{cov.get('expected_obs')}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
