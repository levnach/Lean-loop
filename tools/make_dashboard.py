"""Write the loop's dashboard: one short static HTML page of what Z3's Lean certificates cover.

usage: make_dashboard.py LOOP_DIR OUTPUT.html

The page lists the supported logics, describes each pipeline, and gives per logic how many
SMT-LIB sample benchmarks the pipeline certifies and how fast. Sources:
- state/SCALE.md, table "Files": the tactic pipeline (export, then `lean` on the text);
- state/CHECKER.md: the verified checker (clause log and normalizer, then `z3check`);
- state/HISTORY.md and the process table: one status line for the loop.
Nothing here queries GitHub. Absolute paths are cut to the loop directory: the page is public.
"""
import datetime as dt
import glob
import html
import os
import re
import statistics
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
        status=('integers merged on the fork (<a href="https://github.com/%s/pull/164">#164</a>); '
                "reals on branch <code>lean-checker-reals</code>" % FORK),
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


NUM = re.compile(r"\d+(?:\.\d+)?")


def tactic_results():
    """{logic: [(verified, check_s, total_s, 0)]} from SCALE.md's file table, one per file."""
    out = {}
    for c in rows_of(read(os.path.join(STATE, "SCALE.md")), "file"):
        if len(c) < 6:
            continue
        logic, exports, lean = c[1], c[3], c[5]
        if "z3test" in c[0]:  # a regression input recorded next to the sample, not one of it
            continue
        # A file not checked again since an upstream move keeps its last measurement.
        m = re.match(r"(?:not checked since [^(]*\(before, measured [\d-]+: )?"
                     r"verifies(?: as \d+ modules)?, (\d+(?:\.\d+)?) s", lean)
        ok = bool(m) and exports.startswith("yes")
        check = total = None
        if ok:
            check = float(m.group(1))
            stage = re.match(r"yes \(([^;)]*)", exports)  # the stage times, before any note
            total = check + (sum(float(x) for x in NUM.findall(stage.group(1))) if stage else 0.0)
        out.setdefault(logic, []).append((ok, check, total, 0))
    return out


def checker_results():
    """{logic: [(certified, check_s, total_s, obligations)]} from CHECKER.md, one per file."""
    out = {}
    for c in rows_of(read(os.path.join(STATE, "CHECKER.md")), "file"):
        if len(c) < 7:
            continue
        many = re.search(r"\((\d+)\b[^)]*files?\)", c[0])  # a row standing for several files
        try:
            row = (c[6].startswith("certified"), float(c[4]), float(c[3]) + float(c[4]), int(c[5]))
        except ValueError:
            row = (False, None, None, 0)
        out.setdefault(c[1], []).extend([row] * (int(many.group(1)) if many else 1))
    return out


def secs(s):
    if s is None:
        return "-"
    if s < 1:
        return "%d ms" % round(s * 1000)
    if s < 100:
        return "%.1f s" % s
    if s < 3600:
        return "%.1f min" % (s / 60)
    return "%.1f h" % (s / 3600)


def summary_rows(results):
    rows, every = [], []
    for logic in sorted(results):
        files = results[logic]
        every += files
        done = [f for f in files if f[0]]
        partial = sum(1 for f in done if f[3])
        count = "%d / %d" % (len(done), len(files))
        if partial:
            count += ' <span class="m">(%d with assumed steps)</span>' % partial
        checks, totals = [f[1] for f in done], [f[2] for f in done]
        rows.append([html.escape(logic), count,
                     "%s &middot; %s" % (secs(statistics.median(checks)), secs(max(checks))) if checks else "-",
                     secs(max(totals)) if totals else "-"])
    rows.append(["<b>all</b>", "<b>%d / %d</b>" % (sum(1 for f in every if f[0]), len(every)), "", ""])
    return rows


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
results = {"tactic": tactic_results(), "checker": checker_results()}
sections = []
for p in PIPELINES:
    res = results[p["key"]]
    body = (table(["logic", "certified / files", "%s: median &middot; max" % p["check"],
                   "end to end (%s + check): max" % p["produce"]], summary_rows(res))
            if res else "<p>No measurements recorded.</p>")
    sections.append('<section><h2>%s</h2><p class="m">%s</p><p>%s</p>%s</section>'
                    % (p["name"], p["status"], p["how"], body))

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

{"".join(sections)}

<p class="m">Benchmarks: the SMT-LIB sample in Z3test (<code>regressions/smtlib-sample</code>, 25 unsat
files per logic), measured one file at a time. A file counts when Lean checks its proof; "assumed
steps" are input clauses the checker's theorem takes as hypotheses.</p>
</main></body></html>
"""
with open(OUT, "w", encoding="utf-8") as fh:
    fh.write(scrub(doc))
