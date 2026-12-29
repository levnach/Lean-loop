#!/usr/bin/env python3
"""Rank the gaps measured by the fork's Lean Arena before an iteration.

Since 2026-12-21 (user decision) the loop targets the verified checker z3check only: the Python
scripts route is frozen, so its gaps are no longer listed, except soundness defects.
Since 2026-12-29 (user decision, after Nikolaj's comments) z3check is to read Z3's legacy proof
objects too. A legacy rule it does not read yet is N/A in the report: a gap, not an exemption.
"""

import json
import sys


QUANTIFIERS = "Quantifiers"  # the catalog's group; its rules need quantified formulas in z3check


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
            if status == "ACCEPT":
                continue
            if status == "N/A":
                if case["status"] == "UNSOUND":
                    continue  # listed above; fix it first
                if case["status"] == "ACCEPT":
                    rank = 2
                elif case["status"] in ("NO CASE", "NO FIXTURE"):
                    rank = 5
                else:
                    rank = 4 if row.get("group") == QUANTIFIERS else 3
                candidates.append((rank, row["key"], kind, "z3check", "NOT READ (legacy proof object)"))
                continue
            if status == "UNSOUND":
                rank = 0
            elif status in ("NO CASE", "NO FIXTURE"):
                rank = 5
            elif case["status"] == "ACCEPT":
                rank = 1
            else:
                rank = 3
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
        "Clause-log parity gaps: the scripts route accepts, z3check does not",
        "Legacy proof objects, stage 1: rules the scripts route accepts",
        "Other observed z3check gaps, clause log and legacy",
        "Legacy proof objects, stage 2: quantifier rules",
        "z3check rules without a case",
    )
    for rank, title in enumerate(tiers):
        print(f"\n## {title}\n")
        entries = [f"- `{rule}`{f' / `{kind}`' if kind else ''}: {route} {status}"
                   for priority, rule, kind, route, status in candidates if priority == rank]
        print("\n".join(entries) if entries else "None recorded.")


if __name__ == "__main__":
    main()
