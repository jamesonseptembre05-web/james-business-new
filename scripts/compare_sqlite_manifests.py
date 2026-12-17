#!/usr/bin/env python3
"""Compare two privacy-preserving JAMES BUSINESS table manifests."""
import argparse
import json
import sys
from pathlib import Path

EXPECTED_FORMAT = "james-business-sqlite-manifest-v1"


def load_manifest(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read manifest {path}: {exc}") from exc
    if data.get("format") != EXPECTED_FORMAT or not isinstance(data.get("tables"), dict):
        raise ValueError(f"Unsupported or malformed manifest: {path}")
    return data


def compare_manifests(before, after):
    differences = []
    names = sorted(set(before["tables"]) | set(after["tables"]))
    for name in names:
        left = before["tables"].get(name)
        right = after["tables"].get(name)
        if left is None or right is None:
            differences.append(f"{name}: table missing from {'before' if left is None else 'after'} manifest")
            continue
        if left.get("columns") != right.get("columns"):
            differences.append(f"{name}: column list differs")
        if left.get("row_count") != right.get("row_count"):
            differences.append(
                f"{name}: row count differs ({left.get('row_count')} vs {right.get('row_count')})"
            )
        if left.get("sha256") != right.get("sha256"):
            differences.append(f"{name}: content digest differs")
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        before = load_manifest(args.before)
        after = load_manifest(args.after)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    differences = compare_manifests(before, after)
    if differences:
        print("MANIFEST COMPARISON FAILED")
        for item in differences:
            print(f"DIFFERENCE: {item}")
        return 1
    print("MANIFEST COMPARISON PASSED: all table columns, row counts, and digests match.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
