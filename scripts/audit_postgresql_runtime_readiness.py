#!/usr/bin/env python3
"""Report SQLite-specific runtime dependencies that must be addressed before cutover.

This is a read-only source audit. It does not connect to or modify any database.
Default mode is informational; --strict exits non-zero while findings remain.
"""
from pathlib import Path
import argparse
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"

PATTERNS = (
    ("sqlite3 connection", re.compile(r"\bsqlite3\.connect\s*\(")),
    ("SQLite PRAGMA", re.compile(r"\bPRAGMA\s+(?:table_info|integrity_check|foreign_key_check)\b", re.I)),
    ("SQLite executescript", re.compile(r"\.executescript\s*\(")),
    ("SQLite system catalog", re.compile(r"\bsqlite_master\b", re.I)),
    ("SQLite generated-ID query", re.compile(r"\blast_insert_rowid\s*\(", re.I)),
    ("SQLite lastrowid property", re.compile(r"\.lastrowid\b", re.I)),
    ("SQLite INSERT OR IGNORE", re.compile(r"\bINSERT\s+OR\s+IGNORE\b", re.I)),
    ("SQLite INSERT OR REPLACE", re.compile(r"\bINSERT\s+OR\s+REPLACE\b", re.I)),
    ("SQLite NOCASE collation", re.compile(r"\bCOLLATE\s+NOCASE\b", re.I)),
    # Exclude Python's object.method call (datetime.strftime); match SQL's
    # bare strftime(...) function only.
    ("SQLite strftime SQL function", re.compile(r"(?<!\.)\bstrftime\s*\(", re.I)),
    ("SQLite exception type", re.compile(r"\bsqlite3\.IntegrityError\b")),
)


def audit_source(source):
    findings = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        for label, pattern in PATTERNS:
            if pattern.search(line):
                findings.append((line_number, label))
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true",
                        help="exit with status 1 when SQLite-specific dependencies are found")
    parser.add_argument("--source", type=Path, default=APP,
                        help="Python source file to audit (default: app.py)")
    args = parser.parse_args(argv)

    try:
        source = args.source.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"ERROR: cannot read source: {exc}", file=sys.stderr)
        return 2

    findings = audit_source(source)
    if findings:
        for line_number, label in findings:
            print(f"LINE {line_number}: {label}")
        print(f"\n{len(findings)} SQLite-specific source finding(s).")
        if args.strict:
            print("STRICT CHECK FAILED: runtime migration work remains.")
            return 1
        print("Informational mode: no files or databases were changed.")
        return 0

    print("No configured SQLite-specific patterns found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
