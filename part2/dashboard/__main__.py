"""python -m part2.dashboard [--db data/quickshelf.db] [--port 8000] [--host 127.0.0.1]"""
from __future__ import annotations

import argparse
import sys

from part2.shared.config import get_settings


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    settings = get_settings()
    p = argparse.ArgumentParser(prog="python -m part2.dashboard", description="Peakfuel morning dashboard")
    p.add_argument("--db", default=str(settings.db_path), help="SQLite DB (default: NETR_DB_PATH)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)
    from pathlib import Path
    if not Path(a.db).is_file():
        print(f"database not found: {a.db}. Run the crawler and `python -m part2.quality run` first, "
              f"or pass --db data/fixture.db", file=sys.stderr)
        return 2
    from part2.dashboard.server import make_server
    srv = make_server(a.db, a.host, a.port)
    llm = settings.llm
    print(f"Dashboard on http://{a.host}:{a.port}/  (db: {a.db}; ask-box: {llm.provider}, {llm.reason})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
