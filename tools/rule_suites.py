#!/usr/bin/env python3
"""Rule suites: each inference rule's directory of small formulas in the fork's Lean Arena.

  rule_suites.py rank STATE_DIR < results.json
      List the rules whose suite is below RULE_SUITE_MIN tests, the next ones to fill first.
  rule_suites.py check REPO TOOLS_DIR BASE_SHA EXHAUSTED_FILE
      Check the commits BASE_SHA..HEAD of a suite round and print its new tests as lines
      `<directory> <unittest id>`; on a defect, print the reason and exit 1.

A test counts only when it is aimed at its rule: no other test has the same formula. A rule whose
code paths run out below the minimum is listed as `SLUG: reason` in the iteration's
SUITE_EXHAUSTED.txt; `rank` honours the lists of iterations that reached a pull request.
Settings (config.env): RULE_SUITE_MIN, RULE_SUITE_RULES (rules per round), RULE_SUITE_FIRST.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

MINIMUM = int(os.environ.get("RULE_SUITE_MIN", "10"))
MAX_RULES = int(os.environ.get("RULE_SUITE_RULES", "3"))
FIRST = os.environ.get("RULE_SUITE_FIRST", "").split()


def aimed(row):
    return sum(not test.get("shared_with") for test in row.get("tests") or [])


def exhausted(path):
    """The {slug: reason} of a SUITE_EXHAUSTED.txt; a missing file lists nothing."""
    out = {}
    if Path(path).is_file():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            slug, _, reason = line.partition(":")
            if not re.fullmatch(r"[A-Za-z0-9-]+", slug.strip()) or not reason.strip():
                raise ValueError("malformed line in SUITE_EXHAUSTED.txt (want `SLUG: reason`): " + line)
            out[slug.strip()] = reason.strip()
    return out


def rank(report, done):
    """The rows below the minimum: RULE_SUITE_FIRST, then rules some test already reaches before
    rules none does, the smallest suite first."""
    rows = [row for row in report["rows"] if aimed(row) < MINIMUM and row["slug"] not in done]
    return sorted(rows, key=lambda row: (FIRST.index(row["slug"]) if row["slug"] in FIRST else len(FIRST),
                                         not row["instances"], aimed(row), row["slug"]))


def print_ranking(state):
    report = json.load(sys.stdin)
    if not report["rows"]:
        raise ValueError("the Arena report has no rules")
    done = {}
    for path in sorted(Path(state).glob("iter-*/SUITE_EXHAUSTED.txt")):
        if (path.parent / "PR_TITLE.txt").is_file():
            done.update(exhausted(path))
    rows = rank(report, done)
    print("# Rule suites to fill\n\n%d of %d rules have fewer than %d tests aimed at them.\n"
          % (len(rows), len(report["rows"]), MINIMUM))
    print("| rule | directory | aimed tests | all tests | scripts | z3check |\n| --- | --- | --- | --- | --- | --- |")
    for row in rows:
        print("| %s | `%s` | %d | %d | %s | %s |" % (row["key"], row["slug"], aimed(row), len(row.get("tests") or []),
                                                     row["status"], row.get("verified", "N/A")))
    print("\n## Exhausted below the minimum\n")
    print("\n".join("- `%s`: %s" % item for item in sorted(done.items())) or "None recorded.")


def formula(path):
    """An input without comments and layout, so that a reformatted copy is still a copy."""
    return " ".join(re.sub(r";[^\n]*", "", path.read_text(encoding="utf-8")).split())


def check(repo, tools, base, exhausted_file):
    root = Path(repo) / tools / "data" / "arena" / "rules"
    prefix = "%s/data/arena/rules/" % tools
    diff = subprocess.run(["git", "-C", repo, "diff", "--no-renames", "--name-status", base, "HEAD"],
                          check=True, capture_output=True, text=True).stdout
    added = set()
    for line in diff.splitlines():
        status, name = line.split("\t", 1)
        parts = name[len(prefix):].split("/") if name.startswith(prefix) else []
        if status != "A" or len(parts) != 3 or parts[2] not in ("input.smt2", "test.json"):
            raise ValueError("a suite round only adds %sSLUG/TEST/{input.smt2,test.json}, not %s %s"
                             % (prefix, status, name))
        added.add((parts[0], parts[1]))
    if not added:
        raise ValueError("no new test")
    slugs = sorted({slug for slug, _ in added})
    if len(slugs) > MAX_RULES:
        raise ValueError("tests for %d rules (at most %d per round)" % (len(slugs), MAX_RULES))
    owners = {}
    for path in sorted(root.glob("*/*/input.smt2")):
        owners.setdefault(formula(path), []).append((path.parent.parent.name, path.parent.name))
    for names in owners.values():
        if len(names) > 1 and added & set(names):
            raise ValueError("the same formula in " + ", ".join("/".join(name) for name in names))
    done = exhausted(exhausted_file)
    for slug in slugs:
        descriptions = {}
        for path in sorted((root / slug).glob("*/test.json")):
            text = " ".join(str(json.loads(path.read_text(encoding="utf-8")).get("description", "")).lower().split())
            test = path.parent.name
            if (slug, test) in added and not text:
                raise ValueError("%s/%s has no description" % (slug, test))
            if text in descriptions and added & {(slug, test), (slug, descriptions[text])}:
                raise ValueError("%s/%s and %s/%s have the same description" % (slug, descriptions[text], slug, test))
            descriptions[text] = test
        count = sum(len(names) == 1 and names[0][0] == slug for names in owners.values())
        if count < MINIMUM and slug not in done:
            raise ValueError("%s has %d tests aimed at it (need %d, or a reason in SUITE_EXHAUSTED.txt)"
                             % (slug, count, MINIMUM))
    for name in sorted(added):
        # The naming of lean_arena_tests.py.
        test_id = "test_%s__%s" % tuple(re.sub(r"[^0-9a-zA-Z]+", "_", part).strip("_") for part in name)
        print("%s test_proof_to_lean_arena.TestLeanArena.%s" % (tools, test_id))


def main():
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "rank":
            print_ranking(sys.argv[2])
        elif len(sys.argv) == 6 and sys.argv[1] == "check":
            check(*sys.argv[2:])
        else:
            sys.exit(__doc__)
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as error:
        print("rule suites: %s" % error)
        sys.exit(1)


if __name__ == "__main__":
    main()
