#!/usr/bin/env python3
"""Verify an upstream batch with upstream's own workflows, run by GitHub Actions on the fork.

The fork keeps Actions disabled (config.env). This tool disables every workflow except the ones it
dispatches (so no scheduled or push-triggered workflow runs on the fork), enables Actions,
dispatches them on a branch holding the merge preview, waits, and disables Actions again.

    actions_verify.py run FORK UPSTREAM REF SHA UPSTREAM_SHA TIMEOUT_MIN OUT_JSON OUT_MD WORKFLOW...
    actions_verify.py disable FORK

`run` prints the verdict ("pass" or "fail"). A job that fails on the fork but also failed in
upstream's latest completed run of the same workflow on master is "known", not blocking.
"""

import json
import os
import subprocess
import sys
import time

POLL_S = int(os.environ.get("ACTIONS_VERIFY_POLL_S", "60"))


def gh(*args, check=True):
    result = subprocess.run(["gh", *args], text=True, capture_output=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def gh_json(*args):
    out = gh(*args)
    return json.loads(out) if out.strip() else None


def set_actions(fork, enabled):
    gh("api", "-X", "PUT", f"repos/{fork}/actions/permissions", "-F", f"enabled={str(enabled).lower()}")


def isolate(fork, keep):
    """Disable every active workflow of the fork except those whose file name is in keep."""
    workflows = gh_json("api", "--paginate", f"repos/{fork}/actions/workflows",
                        "--jq", "[.workflows[] | {id, path, state}]")
    for wf in workflows or []:
        # GitHub's own workflows (dynamic/..., such as the Pages deployment) cannot be disabled.
        if not wf["path"].startswith(".github/workflows/"):
            continue
        name = wf["path"].rsplit("/", 1)[-1]
        if name in keep:
            if wf["state"] != "active":
                gh("api", "-X", "PUT", f"repos/{fork}/actions/workflows/{wf['id']}/enable")
        elif wf["state"] == "active":
            gh("api", "-X", "PUT", f"repos/{fork}/actions/workflows/{wf['id']}/disable")


def find_run(fork, workflow, ref, sha, deadline):
    while time.time() < deadline:
        runs = gh_json("run", "list", "-R", fork, "--workflow", workflow, "--branch", ref,
                       "--event", "workflow_dispatch", "--json", "databaseId,headSha,url", "-L", "20")
        for run in runs or []:
            if run["headSha"] == sha:
                return run
        time.sleep(10)
    raise RuntimeError(f"no {workflow} run appeared for {sha[:9]} on {ref}")


def run_view(repo, run_id):
    return gh_json("run", "view", str(run_id), "-R", repo, "--json", "status,conclusion,url,jobs")


def upstream_baseline(upstream, workflow):
    """Job conclusions of upstream's latest completed run of the workflow on master, by job name."""
    runs = gh_json("run", "list", "-R", upstream, "--workflow", workflow, "--branch", "master",
                   "--status", "completed", "--json", "databaseId,url", "-L", "1")
    if not runs:
        return {}, None
    view = run_view(upstream, runs[0]["databaseId"])
    return {job["name"]: job["conclusion"] for job in view["jobs"]}, runs[0]["url"]


def classify(workflow, jobs, baseline):
    """One step per job: pass, skipped, known (failed upstream too), or fail."""
    steps = []
    for job in jobs:
        conclusion = job.get("conclusion") or job.get("status")
        if conclusion == "success":
            status = "pass"
        elif conclusion in ("skipped", "neutral"):
            status = "skipped"
        elif baseline.get(job["name"]) == "failure":
            status = "known"
        else:
            status = "fail"
        steps.append({"name": f"{workflow}: {job['name']}", "status": status,
                      "conclusion": conclusion, "url": job.get("url", "")})
    return steps


def verdict(steps):
    return "fail" if not steps or any(s["status"] == "fail" for s in steps) else "pass"


def markdown(fork, sha, runs, steps, baselines):
    lines = ["| Check | Result |", "| --- | --- |"]
    label = {"pass": "Pass", "skipped": "Skipped", "known": "Fails on upstream `master` too",
             "fail": "**FAIL**"}
    for step in steps:
        lines.append(f"| [{step['name']}]({step['url']}) | {label[step['status']]} |")
    lines.append("")
    lines.append(f"Run by GitHub Actions on `{fork}` (GitHub-hosted runners) for the merge preview "
                 f"`{sha[:9]}`: " + ", ".join(f"[{wf}]({url})" for wf, url in runs.items()) + ".")
    known = [s for s in steps if s["status"] == "known"]
    if known:
        refs = ", ".join(f"[{wf}]({url})" for wf, url in baselines.items() if url)
        lines.append(f"{len(known)} job(s) also failed in upstream's latest completed run on `master` "
                     f"({refs}) and do not block this PR.")
    return "\n".join(lines) + "\n"


def run(fork, upstream, ref, sha, upstream_sha, timeout_min, out_json, out_md, workflows):
    deadline = time.time() + 60 * int(timeout_min)
    # Workflows can be disabled while Actions are off, so no other workflow is ever active.
    isolate(fork, set(workflows))
    set_actions(fork, True)
    try:
        for wf in workflows:
            gh("workflow", "run", wf, "-R", fork, "--ref", ref)
        ids = {wf: find_run(fork, wf, ref, sha, deadline) for wf in workflows}
        print(" ".join(f"{wf}={r['url']}" for wf, r in ids.items()), file=sys.stderr)
        views = {}
        while time.time() < deadline:
            views = {wf: run_view(fork, r["databaseId"]) for wf, r in ids.items()}
            if all(v["status"] == "completed" for v in views.values()):
                break
            time.sleep(POLL_S)
        else:
            for r in ids.values():
                gh("run", "cancel", str(r["databaseId"]), "-R", fork, check=False)
            raise RuntimeError(f"the workflows did not finish within {timeout_min} minutes")
    finally:
        set_actions(fork, False)
    steps, baselines = [], {}
    for wf in workflows:
        failed = any(j.get("conclusion") not in ("success", "skipped", "neutral") for j in views[wf]["jobs"])
        baseline, url = upstream_baseline(upstream, wf) if failed else ({}, None)
        baselines[wf] = url
        steps += classify(wf, views[wf]["jobs"], baseline)
    result = verdict(steps)
    runs = {wf: views[wf]["url"] for wf in workflows}
    with open(out_json, "w") as f:
        json.dump({"verdict": result, "rerun": [], "head": sha, "upstream": upstream_sha,
                   "platform": f"GitHub Actions on {fork} (GitHub-hosted Ubuntu runners)",
                   "how": "upstream's own workflows (" + ", ".join(workflows) + "), dispatched on the merge preview",
                   "runs": runs, "steps": steps, "skipped_steps": []}, f, indent=1)
    with open(out_md, "w") as f:
        f.write(markdown(fork, sha, runs, steps, baselines))
    return result


def main(argv):
    if len(argv) >= 2 and argv[0] == "disable":
        set_actions(argv[1], False)
        return 0
    if len(argv) < 10 or argv[0] != "run":
        sys.exit(__doc__)
    try:
        print(run(*argv[1:9], argv[9:]))
    except RuntimeError as error:
        sys.exit(f"Actions verification failed: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
