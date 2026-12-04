"""COORD-08 guard: product code and tests never touch the mock's hidden config.

Fails if any file under part2/ or tests/:
  1. mentions the blob, its decoder or the decoded dict (patterns are built by
     concatenation so this file doesn't match itself), or
  2. uses any quickshelf_mock attribute outside the allowlist. The allowlist is
     serp() (test-only ground truth) and the public lists the HTTP API also serves.
     Scenario attributes such as the alias map or the seed are derived from the
     hidden config, so they are not allowed (INTERFACES section 9).
"""
import ast
import re
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = ("part2", "tests")
TEXT_SUFFIXES = {".py", ".sql", ".json", ".md", ".html", ".js", ".css", ".txt", ".toml", ".cfg", ".ini"}

FORBIDDEN = [re.compile(p) for p in (
    "_" + "BLOB",
    r"\b_" + r"cfg\b",
    r"\b_" + r"C\b",
)]
MOCK_MODULE = "quickshelf_mock"
ALLOWED_MOCK_ATTRS = frozenset({"serp", "STORES", "KEYWORDS", "DAYS", "PAGE_SIZE", "PAGES"})
SELF = Path(__file__).resolve()


def _mock_attr_violations(source: str):
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        # Fail closed: a file we can't parse is a file we can't vouch for.
        return [f"cannot parse (line {e.lineno}): {e.msg}"]
    aliases, bad = set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                if n.name == MOCK_MODULE:
                    aliases.add(n.asname or n.name)
        elif isinstance(node, ast.ImportFrom) and node.module == MOCK_MODULE:
            for n in node.names:
                if n.name not in ALLOWED_MOCK_ATTRS:
                    bad.append(f"line {node.lineno}: from {MOCK_MODULE} import {n.name}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            if node.attr not in ALLOWED_MOCK_ATTRS:
                bad.append(f"line {node.lineno}: {node.value.id}.{node.attr}")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in aliases):
            bad.append(f"line {node.lineno}: getattr on {MOCK_MODULE}")
    return bad


def scan(root: Path, dirs=SCAN_DIRS):
    problems = []
    for d in dirs:
        base = root / d
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in TEXT_SUFFIXES or path.resolve() == SELF:
                continue
            if "__pycache__" in path.parts:
                continue
            # utf-8-sig: Windows PowerShell 5.1 writes a BOM, which ast.parse rejects
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            rel = path.relative_to(root)
            for pat in FORBIDDEN:
                for m in pat.finditer(text):
                    line = text.count("\n", 0, m.start()) + 1
                    problems.append(f"{rel}:{line}: forbidden reference {m.group(0)!r}")
            if path.suffix == ".py":
                problems += [f"{rel}: {v}" for v in _mock_attr_violations(text)]
    return problems


class NoHiddenConfigTest(unittest.TestCase):
    def test_repo_is_clean(self):
        problems = scan(REPO_ROOT)
        self.assertEqual(problems, [], "hidden-config references found:\n" + "\n".join(problems))

    def test_guard_detects_planted_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "part2").mkdir()
            (root / "part2" / "bad_text.py").write_text("x = qm." + "_" + "C['seed']\n", encoding="utf-8")
            (root / "part2" / "bad_attr.py").write_text(
                "import quickshelf_mock as qm\nprint(qm.ALIAS)\nprint(qm.serp)\n", encoding="utf-8")
            (root / "part2" / "bad_from.py").write_text(
                "from quickshelf_mock import SEED, serp\n", encoding="utf-8")
            # BOM-prefixed file, as Windows PowerShell 5.1 Set-Content -Encoding utf8 writes it
            (root / "part2" / "bad_bom.py").write_bytes(
                b"\xef\xbb\xbfimport quickshelf_mock as qm\nprint(qm.HERO)\n")
            (root / "part2" / "unparseable.py").write_text("def broken(:\n", encoding="utf-8")
            (root / "part2" / "ok.py").write_text(
                "import quickshelf_mock as qm\nrows = qm.serp('a', 'b', 'c')\nn = qm.PAGE_SIZE\n", encoding="utf-8")
            problems = scan(root)
            joined = "\n".join(problems)
            self.assertIn("bad_text.py", joined)
            self.assertIn("qm.ALIAS", joined)
            self.assertIn("import SEED", joined)
            self.assertIn("qm.HERO", joined)
            self.assertIn("unparseable.py: cannot parse", joined)
            self.assertNotIn("ok.py", joined)
            self.assertNotIn("qm.serp", joined)


if __name__ == "__main__":
    unittest.main()
