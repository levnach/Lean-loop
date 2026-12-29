#!/usr/bin/env python3
"""Write the page that lists every unit test of every inference rule, with its formula.

usage: make_rule_tests.py LOOP_DIR OUTPUT.html

Reads lean/arena/results.json and the test inputs from the fork's checkout at ARENA_REF (default
origin/master); each test links to its directory on GitHub. The page separates what a test says
about its rule (is the step accepted by a Lean checker?) from whether the test met its
expectations, because a test without expectations passes on an unsupported rule.
"""

import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def git_show(repo, ref, path):
    return subprocess.run(["git", "-C", str(repo), "show", "%s:%s" % (ref, path)],
                          check=True, capture_output=True, text=True).stdout


def config(loop, name, default):
    path = Path(loop, "config.env")
    match = re.search(r'^%s="?([^"\s#]+)' % name, path.read_text(encoding="utf-8"), re.M) if path.is_file() else None
    return match.group(1) if match else default


def supported(test):
    """Does some Lean checker accept every step of the rule that it saw in this test?"""
    return any(by_kind and set(by_kind.values()) == {"ACCEPT"} for by_kind in test.get("observed", {}).values())


def outcome(test):
    if test.get("problems"):
        return "misses its expectations"
    if supported(test):
        return "accepted"
    return "not fully accepted" if any(test.get("expect", {}).values()) else "gap recorded, nothing asserted"


def test_item(test, slug, url, source):
    observed = "; ".join("%s: %s" % (route, ", ".join("%s %s" % item for item in by_kind.items()))
                         for route, by_kind in test.get("observed", {}).items()) or "no step observed"
    shared = test.get("shared_with") or []
    note = "<br>Not aimed at this rule: same formula as %s." % html.escape(", ".join(shared)) if shared else ""
    return ('<li id="%s"><a href="%s">%s</a> <b>%s</b><br>%s<br><small>%s%s</small><pre>%s</pre></li>'
            % (html.escape("%s/%s" % (slug, test["name"]), True), html.escape(url, True), html.escape(test["name"]),
               outcome(test), html.escape(test.get("description", "")), html.escape(observed), note,
               html.escape(source.strip())))


def page(report, fork, branch, minimum, read):
    rows, body, group = report["rows"], [], None
    directory = report.get("test_dir", "lean/python/data/arena/rules")
    base = "https://github.com/%s/tree/%s/%s" % (fork, branch, directory)
    for row in rows:
        if row["group"] != group:
            group = row["group"]
            body.append("<h2>%s</h2>" % html.escape(group))
        tests = row.get("tests") or []
        aimed = sum(not test.get("shared_with") for test in tests)
        items = "".join(test_item(test, row["slug"], "%s/%s/%s" % (base, row["slug"], test["name"]),
                                  read("%s/%s/%s/input.smt2" % (directory, row["slug"], test["name"])))
                        for test in tests)
        body.append('<details id="%s"><summary><code>%s</code>: %d tests, %d aimed at it%s; '
                    'Lean scripts %s, verified checker %s</summary><p>%s</p>%s</details>'
                    % (html.escape(row["slug"], True), html.escape(row["key"]), len(tests), aimed,
                       "" if aimed >= minimum else " (goal %d)" % minimum, html.escape(row["status"]),
                       html.escape(row.get("verified", "N/A")), html.escape(row.get("description", "")),
                       '<p><a href="%s/%s">Directory of this rule</a></p><ol>%s</ol>'
                       % (html.escape(base, True), html.escape(row["slug"], True), items)
                       if tests else "<p>No test yet.</p>"))
    tests = [test for row in rows for test in row.get("tests") or []]
    accepted = sum("ACCEPT" in (row["status"], row.get("verified")) for row in rows)
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lean Arena: unit tests by inference rule</title>
<style>
:root { color-scheme: light dark; }
body { font: 15px/1.5 system-ui, sans-serif; max-width: 60rem; margin: auto; padding: 1rem; }
summary { cursor: pointer; padding: .25rem 0; } li { margin: .75rem 0; }
pre { overflow-x: auto; padding: .5rem; border: 1px solid GrayText; border-radius: .25rem; }
</style></head><body><main>
<h1>Unit tests by inference rule</h1>
<p>The catalog has %d rules: %d have a test, %d are accepted in every test by at least one Lean checker,
%d have no test. There are %d tests; %d show a step that no Lean checker fully accepts.
The goal is %d tests aimed at each rule, or all its code paths if there are fewer.</p>
<p>Each rule has a <a href="%s">directory</a> with one subdirectory per test: a small formula whose proof
uses the rule. Open a rule to read its formulas; a test's name links to its directory on GitHub.</p>
%s
</main>
<script>
const show = () => {
  const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (target) { (target.closest("details") || target).open = true; target.scrollIntoView(); }
};
addEventListener("hashchange", show); show();
</script>
</body></html>
""" % (len(rows), sum(bool(row.get("tests")) for row in rows), accepted,
       sum(not row.get("tests") for row in rows), len(tests), sum(not supported(test) for test in tests),
       minimum, html.escape(base, True), "\n".join(body))


def main():
    loop, out = os.path.realpath(sys.argv[1]), sys.argv[2]
    repo, ref = Path(loop, "repo"), os.environ.get("ARENA_REF", "origin/master")
    try:
        report = json.loads(git_show(repo, ref, "lean/arena/results.json"))
        text = page(report, config(loop, "FORK", "levnach/z3"), config(loop, "BASE_BRANCH", "master"),
                    int(config(loop, "RULE_SUITE_MIN", "10")), lambda path: git_show(repo, ref, path))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit("cannot list the unit tests at %s: %s" % (ref, error))
    Path(out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
