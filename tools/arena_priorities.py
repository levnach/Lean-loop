#!/usr/bin/env python3
"""Rank the gaps measured by the fork's Lean Arena before an iteration.

Since 2026-12-21 (user decision) the loop targets the verified checker z3check only: the Python
scripts route is frozen, so its gaps are no longer listed, except soundness defects.
"""

import json
import sys


def priorities(report):
    rows = report["rows"]
    if not rows:
        raise ValueError("the Arena report has no rules")
    candidates = []
    for row in rows:
        for case in row["classes"] or [row]:
            kind = case.get("kind", "")
            if case["status"] == "UNSOUND":
                candidates.append((0, row["key"], kind, "scripts", "UNSOUND"))
            status = case["verified"]
            if status in ("ACCEPT", "N/A"):
                continue
            if status == "UNSOUND":
                rank = 0
            elif status in ("NO CASE", "NO FIXTURE"):
                rank = 3
            elif case["status"] == "ACCEPT":
                rank = 1
            else:
                rank = 2
            candidates.append((rank, row["key"], kind, "z3check", status))
    return sorted(candidates)


def main():
    try:
        report = json.load(sys.stdin)
        candidates = priorities(report)
    except (ValueError, KeyError, TypeError) as error:
        sys.exit(f"Cannot analyze Lean Arena results: {error}")
    print("# Lean Arena priorities")
    print(f"\nRecorded measurement revision: {report.get('revision', 'unknown')}. "
          "Reproduce the selected gap on this iteration's base before pinning it.")
    tiers = (
        "Soundness defects (either route)",
        "Parity gaps: the scripts route accepts, z3check does not",
        "Other observed z3check gaps",
        "z3check rules without a case",
    )
    for rank, title in enumerate(tiers):
        print(f"\n## {title}\n")
        entries = [f"- `{rule}`{f' / `{kind}`' if kind else ''}: {route} {status}"
                   for priority, rule, kind, route, status in candidates if priority == rank]
        print("\n".join(entries) if entries else "None recorded.")


if __name__ == "__main__":
    main()
