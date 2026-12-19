#!/usr/bin/env python3
"""Rank the gaps measured by the fork's Lean Arena before an iteration."""

import json
import sys


def priorities(report):
    rows = report["rows"]
    if not rows:
        raise ValueError("the Arena report has no rules")
    candidates = []
    for row in rows:
        for case in row["classes"] or [row]:
            for route, status in (("z3check", case["verified"]), ("scripts", case["status"])):
                if status in ("ACCEPT", "N/A"):
                    continue
                if status == "UNSOUND":
                    rank = 0
                elif route == "z3check":
                    rank = 2 if status in ("NO CASE", "NO FIXTURE") else 1
                else:
                    rank = 3
                candidates.append((rank, row["key"], case.get("kind", ""), route, status))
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
        "Observed z3check gaps",
        "z3check rules without a case",
        "Scripts-route gaps",
    )
    for rank, title in enumerate(tiers):
        print(f"\n## {title}\n")
        entries = [f"- `{rule}`{f' / `{kind}`' if kind else ''}: {route} {status}"
                   for priority, rule, kind, route, status in candidates if priority == rank]
        print("\n".join(entries) if entries else "None recorded.")


if __name__ == "__main__":
    main()
