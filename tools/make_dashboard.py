"""Write the loop's dashboard: one short static HTML page of what Z3's Lean certificates cover.

usage: make_dashboard.py LOOP_DIR OUTPUT.html

The page lists the supported logics, describes each pipeline, and reports coverage by
inference rule, not by benchmark: per group of the Lean Arena's catalog of Z3's inference rules,
how many rules have a unit test of their own (a directory of the fork's
lean/python/data/arena/rules/SLUG/TEST: an input and what it expects), how many unit tests there are,
and how many rules each pipeline accepts. Sources:
- lean/arena/results.json of the fork's master in the loop's checkout (ARENA_REF, default
  origin/master): the Lean Arena (LeanArena.md, lean/python/lean_arena.py);
- state/HISTORY.md and the process table: one status line for the loop.
Nothing here queries GitHub. Absolute paths are cut to the loop directory: the page is public.
"""
import datetime as dt
import glob
import html
import json
import os
import re
import subprocess
import sys

LOOP, OUT = os.path.realpath(sys.argv[1]), sys.argv[2]
STATE = os.path.join(LOOP, "state")


def config(name, default=""):
    try:
        text = open(os.path.join(LOOP, "config.env"), encoding="utf-8").read()
    except OSError:
        return default
    m = re.search(r'^%s="?([^"\n]*)"?' % name, text, re.M)
    return m.group(1) if m else default


FORK, UPSTREAM, PAGES_URL = config("FORK", "levnach/z3"), config("UPSTREAM", "Z3Prover/z3"), config("PAGES_URL")
ARENA_REF = os.environ.get("ARENA_REF", "origin/master")
_local = dt.datetime.now().astimezone()
STAMP = "%s %s" % (_local.strftime("%Y-%m-%d %H:%M"), _local.tzname() or "")

# Edit these when a pipeline gains a logic or changes status.
LOGICS = [  # (logic, tactic pipeline, verified checker)
    ("Propositional (incl. pseudo-Boolean)", True, True),
    ("QF_UF", True, False),
    ("QF_IDL", True, True),
    ("QF_LIA", True, False),
    ("QF_LRA", True, True),
    ("QF_LIRA", True, False),
    ("QF_UFLIA", True, False),
    ("QF_UFLRA", True, False),
    ("QF_UFLIRA", True, False),
    ("QF_AX, QF_ALIA, QF_AUFLIA", True, False),
    ("Enumeration datatypes (with any of the above)", True, False),
]
NOT_YET = "quantifiers, bit-vectors, nonlinear real arithmetic, strings and sequences, general datatypes"

PIPELINES = [
    dict(
        key="tactic", name="1. Tactic pipeline",
        status="in upstream Z3 (<code>lean/python</code>)",
        how=("Z3 proof (clause log or legacy proof object) &rarr; <code>proof_certificate.py</code> "
             "&rarr; <code>proof_to_lean.py</code> writes a Lean theorem whose steps are tactics "
             "(<code>grind</code>, <code>omega</code>) &rarr; <code>lean</code> checks it. "
             "Trusted: Lean's kernel and the SMT-LIB-to-Lean statement translation."),
        check="Lean check", produce="Z3 + export"),
    dict(
        key="checker", name="2. Verified checker",
        status=('on the fork: integers in <a href="https://github.com/%s/pull/164">#164</a>, '
                'reals in <a href="https://github.com/%s/pull/166">#166</a>; upstream with the next batch'
                % (FORK, FORK)),
        how=("Z3 clause log &rarr; untrusted normalizer <code>z3cert.py</code> writes a certificate "
             "&rarr; <code>z3check</code>, a checker written in Lean with a proof of soundness, "
             "compiled (or run by <code>native_decide</code>). Trusted: about 770 lines of Lean "
             "checker; the input bridge (certificate = SMT-LIB input) is not proved yet."),
        check="Checker", produce="Z3 + normalize"),
]


def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def scrub(text):
    return text.replace(LOOP + "/", "").replace(LOOP, ".").replace(os.path.expanduser("~"), "~")


def rows_of(text, header_first):
    """Cells of every markdown table row below a header row whose first cell is header_first."""
    rows, inside = [], False
    for line in text.splitlines():
        if not line.startswith("|"):
            inside = False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == header_first:
            inside = True
        elif inside and not set(cells[0]) <= set("- "):
            rows.append(cells)
    return rows


def arena_results():
    """The Lean Arena's results.json at ARENA_REF in the loop's checkout of the fork, or None."""
    try:
        text = subprocess.run(["git", "-C", os.path.join(LOOP, "repo"), "show",
                               ARENA_REF + ":lean/arena/results.json"],
                              capture_output=True, text=True, check=True).stdout
        return json.loads(text)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None


def rule_rows(rows):
    """Per group of rules: rules, with a unit test, unit tests (those whose input no other rule's test
    shares, in parentheses), accepted by the tactic pipeline (the
    scripts route), accepted by the verified checker (of the clause-log rules it applies to)."""
    groups, out = {}, []
    for row in rows:
        groups.setdefault(row["group"], []).append(row)

    def counts(members):
        applicable = [r for r in members if r.get("verified", "N/A") != "N/A"]
        tests = [t for r in members for t in r.get("tests") or []]
        return [len(members), sum(bool(r["instances"]) for r in members),
                "%d (%d)" % (len(tests), sum(not t.get("shared_with") for t in tests)),
                sum(r["status"] == "ACCEPT" for r in members),
                sum(r.get("verified") == "ACCEPT" for r in applicable), len(applicable)]

    for group, members in groups.items():
        n, cased, tests, scripts, verified, applicable = counts(members)
        out.append([html.escape(group), str(n), "%d / %d" % (cased, n), tests, "%d / %d" % (scripts, n),
                    "%d / %d" % (verified, applicable) if applicable else "-"])
    n, cased, tests, scripts, verified, applicable = counts(rows)
    out.append(["<b>all</b>", "<b>%d</b>" % n, "<b>%d / %d</b>" % (cased, n), "<b>%s</b>" % tests,
                "<b>%d / %d</b>" % (scripts, n),
                "<b>%d / %d</b>" % (verified, applicable)])
    return out


def table(header, rows):
    head = "".join("<th>%s</th>" % h for h in header)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in row) for row in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body)


# --- one status line --------------------------------------------------------------------------
def running():
    try:
        ps = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
    except OSError:
        return []
    # DASHBOARD_IGNORE_PIDS: processes that publish the page on their way out (an EXIT trap).
    ignore = set(os.environ.get("DASHBOARD_IGNORE_PIDS", "").split())
    names = set()
    for line in ps.splitlines():
        parts = line.split(None, 1)
        if len(parts) < 2 or parts[0] in ignore:
            continue
        m = re.search(r"(?:^|[\s/])(run_until_upstream|run_until_cpp|loop|upstream)\.sh\b", parts[1])
        if m and "caffeinate" not in parts[1] and re.match(r"(\S*/)?(ba)?sh$", parts[1].split()[0]):
            names.add(m.group(1) + ".sh")
    return sorted(names)


history = []
for line in read(os.path.join(STATE, "HISTORY.md")).splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) >= 5 and cells[0] not in ("iteration", "---"):
        history.append(cells)
merged = [r for r in history if r[0].isdigit() and r[2] != "failed"]
batches = [r for r in history if r[0] == "upstream" and "/%s/pull/" % UPSTREAM in r[2]]

procs = running()
iters = sorted(glob.glob(os.path.join(STATE, "iter-[0-9][0-9][0-9]")))
if procs:
    status = '<span class="b ok">running</span> %s' % html.escape(", ".join(procs))
    if iters:
        status += " on %s" % os.path.basename(iters[-1])
else:
    status = '<span class="b muted">stopped</span>'
status += " &middot; %d loop PRs merged on the fork" % len(merged)
if batches:
    m = re.search(r"\[#(\d+)\]\((https?://[^)]+)\)", batches[-1][2])
    if m:
        status += ' &middot; last upstream batch <a href="%s">#%s</a> (%s)' % (
            html.escape(m.group(2), True), m.group(1), "merged" if "merged as" in batches[-1][2] else "open")

# --- the page ---------------------------------------------------------------------------------
logic_rows = [[html.escape(name), "&#10003;" if t else "", "&#10003;" if c else ""] for name, t, c in LOGICS]
sections = ['<section><h2>%s</h2><p class="m">%s</p><p>%s</p></section>' % (p["name"], p["status"], p["how"])
            for p in PIPELINES]
arena = arena_results()
if arena:
    gaps = [row["key"] for row in arena["rows"] if not row["instances"]]
    unsound = [row["key"] for row in arena["rows"] if "UNSOUND" in (row["status"], row.get("verified"))]
    failing = ["%s/%s" % (row["slug"], test["name"]) for row in arena["rows"]
               for test in row.get("tests") or [] if test.get("problems")]
    rules = ("<p>Measured %s on <code>%s</code> (round %s). A rule counts for a pipeline when every unit "
             "test of the rule checks and every wrong variant of it is rejected.%s</p>%s"
             % (html.escape(arena["timestamp"][:10]), html.escape((arena.get("revision") or "?")[:9]),
                html.escape(str(arena.get("round", ""))),
                ' <b>Unsound: %s.</b>' % html.escape(", ".join(unsound)) if unsound else "",
                table(["group", "rules", "with a unit test", "unit tests (aimed at their rule)", "tactic pipeline",
                       "verified checker"],
                      rule_rows(arena["rows"]))))
    if gaps:
        rules += '<p class="m">No unit test yet: %s.</p>' % ", ".join("<code>%s</code>" % html.escape(k) for k in gaps)
    if failing:
        rules += '<p><b>Unit tests that do not meet their test.json: %s.</b></p>' % ", ".join(
            "<code>%s</code>" % html.escape(name) for name in failing)
else:
    rules = "<p>No Lean Arena results found at %s.</p>" % html.escape(ARENA_REF)
arena_page = (PAGES_URL.rstrip("/") + "/lean-arena/progress.html") if PAGES_URL else "lean-arena/progress.html"
tests_page = arena_page.replace("progress.html", "tests.html")

reports = (PAGES_URL.rstrip("/") + "/") if PAGES_URL else "index.html"
doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Z3 to Lean: dashboard</title>
<style>
:root {{ color-scheme: light dark; --fg:#1b1f23; --bg:#fff; --muted:#57606a; --line:#d0d7de; --link:#0a5bd6;
  --ok:#1a7f37; }}
@media (prefers-color-scheme: dark) {{ :root {{ --fg:#e6edf3; --bg:#0d1117; --muted:#9da7b3; --line:#30363d;
  --link:#74b0ff; --ok:#3fb950; }} }}
body {{ font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; color: var(--fg);
  background: var(--bg); margin: 0; padding: 1.5rem 1rem; }}
main {{ max-width: 48rem; margin: 0 auto; }}
h1 {{ font-size: 1.4rem; margin: 0 0 .3rem; }} h2 {{ font-size: 1.1rem; margin: 1.6rem 0 .2rem; }}
p {{ margin: .4rem 0; }} .m {{ color: var(--muted); }}
table {{ border-collapse: collapse; width: 100%; font-size: .9rem; margin-top: .5rem; }}
th, td {{ text-align: left; padding: .25rem .5rem; border-bottom: 1px solid var(--line); }}
th {{ color: var(--muted); font-weight: 600; }}
a {{ color: var(--link); text-decoration: none; }} a:hover {{ text-decoration: underline; }}
code {{ font-size: .85em; }}
.b {{ display: inline-block; padding: 0 .45rem; border-radius: 1rem; font-size: .8rem; font-weight: 600; color: #fff; }}
.ok {{ background: var(--ok); }} .muted {{ background: var(--muted); }}
</style></head><body><main>
<h1>Z3 &rarr; Lean certificates</h1>
<p class="m">Loop: {status}. Updated {STAMP}. <a href="{html.escape(reports, True)}">PR reports</a></p>

<h2>Logics</h2>
{table(["logic", "tactic pipeline", "verified checker"], logic_rows)}
<p class="m">Not yet: {NOT_YET}.</p>

<h2>Inference rules</h2>
<p class="m">Coverage by inference rule, not by benchmark: a benchmark certifies only the rules its proof
happens to use. The <a href="{html.escape(arena_page, True)}">Lean Arena</a> lists Z3's inference rules
(the legacy proof object's rules and the clause log's, down to sub-rules such as a Tseitin gate or an
arithmetic hint); each rule has its own unit tests, one directory each holding a small SMT-LIB input that
makes Z3 use the rule and what the test expects, and each test checks the rule's steps in that input on
their own. <a href="{html.escape(tests_page, True)}">All tests by rule</a>, with their formulas and links.</p>
{rules}

{"".join(sections)}
</main></body></html>
"""
with open(OUT, "w", encoding="utf-8") as fh:
    fh.write(scrub(doc))
