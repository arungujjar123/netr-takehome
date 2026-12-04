"""Builds the COORD-02 fixture once per test process in a temp dir (a few seconds) and shares it.
Expectations come from the manifest and independent SQL; nothing scenario-specific is hardcoded (D-25)."""
from __future__ import annotations

import atexit
import tempfile
from pathlib import Path

_STATE = {}


def fixture():
    """-> (db_path, manifest)"""
    if "path" not in _STATE:
        from tests.fixtures import build_fixture_db as fx
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)
        path = Path(tmp.name) / "fixture.db"
        manifest = fx.build(path, seed=7, verbose=False)
        _STATE.update(path=path, manifest=manifest, tmp=tmp)
    return _STATE["path"], _STATE["manifest"]
