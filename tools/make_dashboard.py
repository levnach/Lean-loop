"""Write the loop's status dashboard (one static HTML page) from its own records and GitHub.

usage: make_dashboard.py LOOP_DIR OUTPUT.html

Sources: state/HISTORY.md (iterations and upstream batches), state/UPSTREAM_PR and
state/upstream/*/UPSTREAM_PR (the last upstream batch), the newest state/iter-*/LOCAL_GATE.md,
state/BACKLOG.md (entries tagged [priority]), state/FOCUS.md (a hand-written note on what comes
next), logs/loop.log (activity and agent costs), the process table (is a runner alive), and `gh`
(the upstream PR, upstream master's CI, the fork against upstream). Every GitHub query may
fail; its section then says so instead of failing the page. Absolute paths are cut to the
loop directory, since the page is public.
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
BATCH_MAX = config("UPSTREAM_BATCH_MAX", "15")
NOW = dt.datetime.now()
_local = NOW.astimezone()
STAMP = "%s %s (%s UTC)" % (_local.strftime("%Y-%m-%d %H:%M"), _local.tzname() or "",
                            _local.astimezone(dt.timezone.utc).strftime("%H:%M"))


def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def gh(*args):
    """JSON from gh, or None when gh fails (offline, rate limit, no permission)."""
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60, cwd=LOOP)
        return json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def scrub(text):
    return text.replace(LOOP + "/", "").replace(LOOP, ".").replace(os.path.expanduser("~"), "~")


LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)|(https?://[^\s|)]+)|`([^`]+)`")


def inline(text):
    """Escape text, turning [t](url), bare URLs, and `code` into HTML."""
    text, out, pos = scrub(text), [], 0
    for m in LINK.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        if m.group(1):
            out.append('<a href="%s">%s</a>' % (html.escape(m.group(2), True), html.escape(m.group(1))))
        elif m.group(3):
            out.append('<a href="%s">%s</a>' % (html.escape(m.group(3), True), html.escape(m.group(3))))
        else:
            out.append("<code>%s</code>" % html.escape(m.group(4)))
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def badge(word, kind):
    return '<span class="b %s">%s</span>' % (kind, html.escape(word))


def outcome(word):
    w = (word or "").lower()
    kind = {"success": "ok", "pass": "ok", "merged": "ok", "running": "ok", "open": "warn",
            "in_progress": "warn", "queued": "warn", "pending": "warn", "stopped": "muted",
            "skipped": "muted", "neutral": "muted", "cancelled": "muted", "closed": "bad"}.get(w, "bad")
    return badge(word or "?", kind)


def ago(when):
    if not when:
        return ""
    minutes = int((NOW - when).total_seconds() // 60)
    if minutes < 60:
        return "%d min ago" % minutes
    if minutes < 48 * 60:
        return "%d h ago" % (minutes // 60)
    return "%d days ago" % (minutes // 1440)


def parse_stamp(line):
    m = re.match(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", line)
    return dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") if m else None


def table(header, rows, cls=""):
    head = "".join("<th>%s</th>" % h for h in header)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in row) for row in rows)
    return '<table class="%s"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (cls, head, body)


# --- the loop: alive or not, what it is doing -----------------------------------------------
def processes():
    try:
        ps = subprocess.run(["ps", "-eo", "pid=,etime=,args="], capture_output=True, text=True).stdout
    except OSError:
        return []
    # DASHBOARD_IGNORE_PIDS: processes that publish the page on their way out (an EXIT trap).
    ignore = set(os.environ.get("DASHBOARD_IGNORE_PIDS", "").split())
    found = []
    for line in ps.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[0] in ignore:
            continue
        m = re.search(r"(?:^|[\s/])(run_until_upstream|run_until_cpp|loop|upstream)\.sh\b", parts[2])
        if m and "caffeinate" not in parts[2] and re.match(r"(\S*/)?(ba)?sh$", parts[2].split()[0]):
            found.append((m.group(1), parts[1]))
    return found


loop_log = read(os.path.join(LOOP, "logs", "loop.log"))
loop_lines = loop_log.splitlines()
last_line = next((l for l in reversed(loop_lines) if parse_stamp(l)), "")
procs = processes()
iters = sorted(glob.glob(os.path.join(STATE, "iter-[0-9][0-9][0-9]")))
newest_iter = iters[-1] if iters else None

if procs:
    names = ", ".join("%s (up %s)" % (n + ".sh", e) for n, e in procs)
    loop_state = outcome("running") + " " + html.escape(names)
    current = ""
    if newest_iter:
        log_lines = [l for l in read(os.path.join(newest_iter, "iteration.log")).splitlines() if parse_stamp(l)]
        if log_lines:
            current = "<p>%s, latest step: %s</p>" % (html.escape(os.path.basename(newest_iter)), inline(log_lines[-1]))
else:
    loop_state = outcome("stopped") + " no runner, loop.sh, or upstream.sh process"
    current = ""
runner_stop = next((l for l in reversed(read(os.path.join(LOOP, "logs", "run_until_upstream.log")).splitlines())
                    if "STOP" in l or "not starting" in l), "")

# --- history ----------------------------------------------------------------------------------
history = []
for line in read(os.path.join(STATE, "HISTORY.md")).splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) >= 5 and cells[0] not in ("iteration", "---"):
        history.append(cells + [""] * (6 - len(cells)))

last_upstream_open = max((i for i, r in enumerate(history)
                          if r[0] == "upstream" and re.search(r"github\.com/%s/pull/\d+" % re.escape(UPSTREAM), r[2])
                          and "merged as" not in r[2]), default=-1)
pending = [r for r in history[last_upstream_open + 1:] if r[0].isdigit() and r[2] != "failed"]

# --- upstream batch PR ------------------------------------------------------------------------
def upstream_pr_file():
    live = os.path.join(STATE, "UPSTREAM_PR")
    if os.path.exists(live):
        return live, True
    old = sorted(glob.glob(os.path.join(STATE, "upstream", "*", "UPSTREAM_PR")), key=os.path.getmtime)
    return (old[-1], False) if old else (None, False)


upr_path, upr_live = upstream_pr_file()
upr = dict(l.split("=", 1) for l in read(upr_path).splitlines() if "=" in l) if upr_path else {}
upr_html = "<p>No upstream batch recorded.</p>"
if upr.get("number"):
    view = gh("pr", "view", upr["number"], "-R", UPSTREAM, "--json",
              "state,title,mergedAt,mergeCommit,reviewDecision,statusCheckRollup,url")
    if view:
        checks = {}
        for c in view.get("statusCheckRollup") or []:
            word = (c.get("conclusion") or c.get("state") or c.get("status") or "pending").lower()
            checks[word] = checks.get(word, 0) + 1
        merged = ""
        if view.get("mergedAt"):
            merged = " as <code>%s</code> on %s" % ((view.get("mergeCommit") or {}).get("oid", "")[:9],
                                                  html.escape(view["mergedAt"][:16].replace("T", " ")) + " UTC")
        upr_html = ('<p><a href="%s">%s#%s</a> %s%s<br>%s</p><p>Fork PRs in the batch: %s. CI checks: %s.</p>'
                    % (html.escape(view["url"], True), UPSTREAM, upr["number"], outcome(view["state"].lower()), merged,
                       html.escape(view["title"]), html.escape(upr.get("fork_prs", "")),
                       ", ".join("%d %s" % (n, w) for w, n in sorted(checks.items())) or "none"))
        if view["state"] == "MERGED" and upr_live:
            upr_html += ("<p>The runner records this merge and continues when it is started next "
                         "(state/UPSTREAM_PR is still in place).</p>")
        elif view["state"] == "OPEN":
            upr_html += "<p>run_until_upstream.sh does not start while this PR is open.</p>"
    else:
        upr_html = '<p><a href="%s">%s#%s</a> (GitHub unavailable)</p>' % (html.escape(upr.get("url", ""), True), UPSTREAM, upr["number"])

# --- upstream master CI -----------------------------------------------------------------------
ci_html = "<p>GitHub unavailable.</p>"
head = gh("api", "repos/%s/commits/master" % UPSTREAM)
runs = gh("run", "list", "-R", UPSTREAM, "--branch", "master", "--event", "push", "--limit", "80",
          "--json", "workflowName,headSha,conclusion,status,createdAt,url")
if head and runs is not None:
    sha = head["sha"]
    latest = {}
    for r in runs:  # newest first: keep the newest run per workflow, and whether it is on the head
        latest.setdefault(r["workflowName"], r)
    rows = []
    for name, r in sorted(latest.items()):
        word = r["conclusion"] or r["status"]
        on = "head" if r["headSha"] == sha else "<code>%s</code>" % r["headSha"][:9]
        rows.append(['<a href="%s">%s</a>' % (html.escape(r["url"], True), html.escape(name)), outcome(word), on,
                     html.escape(r["createdAt"][:16].replace("T", " "))])
    msg = head["commit"]["message"].splitlines()[0]
    ci_html = ("<p>Head <code>%s</code>: %s</p>" % (sha[:9], inline(msg))
               + table(["workflow (newest push run)", "result", "commit", "started (UTC)"], rows))

compare = gh("api", "repos/%s/compare/%s:master...%s:master" % (FORK, UPSTREAM.split("/")[0], FORK.split("/")[0]))
fork_html = "<p>GitHub unavailable.</p>"
if compare:
    fork_html = ("<p>Fork master is %d commit(s) ahead of and %d behind upstream master. After an upstream "
                 "squash merge the ahead count includes the merged commits until the next iteration's rebase "
                 "drops them.</p>" % (compare["ahead_by"], compare["behind_by"]))
fork_html += ("<p>Loop PRs merged on the fork since the last upstream batch: <b>%d</b> (a batch opens at %s)%s</p>"
              % (len(pending), BATCH_MAX, (": " + ", ".join(inline(r[2].split(")")[0] + ")") for r in pending))
                 if pending else "."))

# --- the last gate --------------------------------------------------------------------------
gate_html = "<p>No gate recorded.</p>"
for d in reversed(iters):
    text = read(os.path.join(d, "LOCAL_GATE.md"))
    if not text:
        continue
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in text.splitlines()
            if l.startswith("| ") and not l.startswith("| step") and not l.startswith("| ---")]
    result = re.search(r"Result: \*\*(\w+)\*\*", text)
    gate_html = ("<p>%s: %s</p>" % (html.escape(os.path.basename(d)), outcome(result.group(1) if result else "?"))
                 + table(["step", "result", "time"], [[inline(a), outcome(b.strip("*")), html.escape(c)] for a, b, c, *_ in rows]))
    break

# --- recent activity and cost -----------------------------------------------------------------
recent = []
for r in history[-12:][::-1]:
    kind = r[0] if not r[0].isdigit() else "iteration " + r[0]
    report = '<a href="%s">report</a>' % html.escape(r[5], True) if r[5].startswith("http") else ""
    recent.append([html.escape(kind), html.escape(r[1]), inline(r[2]), inline(r[4]), report])

days = {}
for line in loop_lines:
    m = re.search(r"cost=\$([0-9.]+)", line)
    when = parse_stamp(line)
    if m and when and (NOW - when).days < 14:
        days.setdefault(when.date(), [0.0, 0])
        days[when.date()][0] += float(m.group(1))
for r in history:
    if r[0].isdigit() and r[2] != "failed":
        try:
            d = dt.datetime.strptime(r[1], "%Y-%m-%d %H:%M").date()
        except ValueError:
            continue
        if (NOW.date() - d).days < 14:
            days.setdefault(d, [0.0, 0])
            days[d][1] += 1
cost_rows = [[str(d), str(n), "$%.2f" % c] for d, (c, n) in sorted(days.items(), reverse=True)]
cost_total = sum(c for c, _ in days.values())

# --- backlog priorities and the hand-written focus note --------------------------------------
priorities, entry = [], None
for line in read(os.path.join(STATE, "BACKLOG.md")).splitlines():
    if line.startswith("- [priority"):
        entry = [line[2:]]
        priorities.append(entry)
    elif entry is not None and line.startswith("  "):
        entry.append(line.strip())
    else:
        entry = None
prio_html = "".join("<li>%s</li>" % inline(" ".join(e)) for e in priorities) or "<li>none</li>"

focus = read(os.path.join(STATE, "FOCUS.md")).strip()
focus_html = "".join("<p>%s</p>" % inline(p.replace("\n", " ")) for p in re.split(r"\n\s*\n", focus)
                     if p.strip() and not p.startswith("#")) or "<p>No note.</p>"

# --- the page ---------------------------------------------------------------------------------
reports = (PAGES_URL.rstrip("/") + "/") if PAGES_URL else "index.html"
doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300">
<title>Z3 to Lean loop: dashboard</title>
<style>
:root {{ color-scheme: light dark; --fg:#1b1f23; --bg:#fff; --muted:#57606a; --line:#d0d7de; --link:#0a5bd6; --card:#f6f8fa;
  --ok:#1a7f37; --warn:#9a6700; --bad:#cf222e; }}
@media (prefers-color-scheme: dark) {{ :root {{ --fg:#e6edf3; --bg:#0d1117; --muted:#9da7b3; --line:#30363d; --link:#74b0ff;
  --card:#161b22; --ok:#3fb950; --warn:#d29922; --bad:#f85149; }} }}
body {{ font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; color: var(--fg);
  background: var(--bg); margin: 0; padding: 1.5rem 1rem; }}
main {{ max-width: 72rem; margin: 0 auto; }}
h1 {{ font-size: 1.5rem; margin: 0 0 .2rem; }} h2 {{ font-size: 1.1rem; margin: 0 0 .5rem; }}
p.lead {{ color: var(--muted); margin-top: 0; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(22rem, 1fr)); gap: 1rem; }}
section {{ background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: .9rem 1rem; margin-bottom: 1rem; }}
table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
th, td {{ text-align: left; padding: .3rem .45rem; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{ color: var(--muted); font-weight: 600; }}
a {{ color: var(--link); text-decoration: none; }} a:hover {{ text-decoration: underline; }}
code {{ font-size: .85em; }}
.b {{ display: inline-block; padding: 0 .45rem; border-radius: 1rem; font-size: .8rem; font-weight: 600; color: #fff; }}
.ok {{ background: var(--ok); }} .warn {{ background: var(--warn); }} .bad {{ background: var(--bad); }} .muted {{ background: var(--muted); }}
</style></head><body><main>
<h1>Z3 &rarr; Lean certificate loop: dashboard</h1>
<p class="lead">Generated {STAMP} by <code>tools/make_dashboard.py</code>; the page refreshes
every 5 minutes, and GitHub Pages can lag a published update by 10 to 25 minutes.
<a href="{html.escape(reports, True)}">PR reports</a></p>

<section><h2>Loop</h2>
<p>{loop_state}</p>{current}
<p>Last log line ({ago(parse_stamp(last_line))}): {inline(last_line) if last_line else "none"}</p>
<p>Last runner stop: {inline(runner_stop) if runner_stop else "none"}</p></section>

<section><h2>What comes next</h2>{focus_html}</section>

<div class="grid">
<section><h2>Upstream batch PR</h2>{upr_html}</section>
<section><h2>Fork and the next batch</h2>{fork_html}</section>
</div>

<section><h2>Upstream master CI ({html.escape(UPSTREAM)})</h2>{ci_html}</section>

<div class="grid">
<section><h2>Last local gate</h2>{gate_html}</section>
<section><h2>Last 14 days</h2>
{table(["day", "merged iterations", "agent cost"], cost_rows) if cost_rows else "<p>No activity.</p>"}
<p>Total agent cost: ${cost_total:.2f}.</p></section>
</div>

<section><h2>Recent history (state/HISTORY.md)</h2>
{table(["entry", "finished", "what", "result", ""], recent)}</section>

<section><h2>Priority backlog (state/BACKLOG.md)</h2><ul>{prio_html}</ul></section>
</main></body></html>
"""
with open(OUT, "w", encoding="utf-8") as fh:
    fh.write(doc)
