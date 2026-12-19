"""Summarize an upstream-batch verification log written by tools/verify_batch.sh.

usage: verify_summary.py LOG MATRIX_JSONL OUT_JSON OUT_MD [--rerun RERUN_LOG]

Without --rerun: lists the failed tests that need a rerun (OUT_JSON "rerun"), and the verdict is
"rerun" if there are any, otherwise "pass" or "fail".
With --rerun (lines "RERUN | <dir> | <test id> | pass/FAIL"): a test that failed in the full run
and passed alone counts as passed, with a note in the table's footnotes.

A step passes if its RESULT line says pass, or if every failed test in it is a known failure
(KNOWN_FAILURES: failures already present on upstream master, which the batch does not touch) or
passed when rerun. A failed step without any parsed failed test (a crash, a build error, a
timeout) fails the verification.
"""
import json
import re
import sys
from pathlib import Path

# Failures present on upstream master itself, with the explanation that goes into the PR.
KNOWN_FAILURES = {
    "test_shell.TestShellArguments.test_log_extension_diagnostic":
        'it expects a ".log extension" hint that `src/shell/main.cpp` does not print (the same failure noted in '
        "#11424, #11519, #11539, #11588, #11592, and #11602)",
}

STEP_RE = re.compile(r"^===== \[[0-9:]+\] (.*)$")
RESULT_RE = re.compile(r"^RESULT \| (.*) \| (pass|FAIL) \| (\d+)s$")
FAILED_TEST_RE = re.compile(r"^(?:FAIL|ERROR): \S+ \(([\w.]+)\)")
RAN_RE = re.compile(r"^Ran (\d+) tests? in ([0-9.]+)s$")
OUTCOME_RE = re.compile(r"^(OK|FAILED)(?: \((.*)\))?$")


def step_directory(name):
    """Where a failed test of this step is rerun: lean/python (examples/python on trees from before
    2026-12-07; upstream.sh's rerun.sh falls back to it), scripts/tests, or z3test."""
    if "scripts/tests" in name:
        return "scripts/tests"
    if "z3test" in name:
        return "z3test/scripts/proofs"
    return "lean/python"


def parse_log(text):
    steps, current, head, platform, slow, skipped, workers = [], None, "", "", [], [], 1
    for line in text.splitlines():
        m = STEP_RE.match(line)
        if m:
            title = m.group(1)
            if title.startswith("HEAD "):
                head = title[5:].strip()
                current = None
            elif title == "DONE":
                current = None
            else:
                current = {"name": title, "lines": []}
                steps.append(current)
            continue
        if line.startswith("PLATFORM | "):
            platform = " ".join(part.strip() for part in line.split("|")[1:] if part.strip())
            continue
        if line.startswith("SLOW TESTS | "):
            slow = line.split("|", 2)[2].split()
            continue
        if line.startswith("SKIPPED | "):
            _, name, reason = (part.strip() for part in line.split("|", 2))
            skipped.append({"name": name, "reason": reason})
            continue
        if line.startswith("LEAN WORKERS | "):
            workers = int(line.split("|")[1])
            continue
        if current is not None:
            current["lines"].append(line)
    done = any(STEP_RE.match(l) and STEP_RE.match(l).group(1) == "DONE" for l in text.splitlines())
    result = []
    for step in steps:
        info = {"name": step["name"], "result": None, "seconds": None, "ran": None, "skipped": 0,
                "failures": 0, "errors": 0, "failed_tests": [], "testing_lines": 0,
                "watchdog_kills": 0}
        for line in step["lines"]:
            if (m := RESULT_RE.match(line)) and m.group(1) == step["name"]:
                info["result"], info["seconds"] = m.group(2), int(m.group(3))
            elif m := FAILED_TEST_RE.match(line):
                if m.group(1) not in info["failed_tests"]:
                    info["failed_tests"].append(m.group(1))
            elif m := RAN_RE.match(line):  # one per worker process: summed
                info["ran"] = (info["ran"] or 0) + int(m.group(1))
            elif m := OUTCOME_RE.match(line):
                for part in (m.group(2) or "").split(","):
                    key, _, value = part.strip().partition("=")
                    if key in ("skipped", "failures", "errors") and value.isdigit():
                        info[key] += int(value)
            elif line.startswith("Testing "):
                info["testing_lines"] += 1
            if "WATCHDOG kill" in line:
                info["watchdog_kills"] += 1
        result.append(info)
    return {"head": head, "platform": platform, "slow_tests": slow, "done": done, "steps": result,
            "skipped_steps": skipped, "lean_workers": workers}


def matrix_counts(path):
    counts = {}
    if not Path(path).exists():
        return counts
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        cell = row.get("cell")
        if cell in (None, "reference"):
            continue
        verified, total = counts.get(cell, (0, 0))
        counts[cell] = (verified + (row.get("status") == "lean-verified"), total + 1)
    return counts


def parse_reruns(path):
    reruns = {}
    if path and Path(path).exists():
        for line in Path(path).read_text().splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 4 and parts[0] == "RERUN":
                reruns[parts[2]] = parts[3] == "pass"
    return reruns


def judge(parsed, reruns, have_reruns):
    """Sets each step's status (pass/known/rerun-pass/needs-rerun/fail); returns the verdict."""
    needed = []
    for step in parsed["steps"]:
        if step["result"] == "pass":
            step["status"] = "pass"
            continue
        failed = step["failed_tests"]
        if step["result"] is None or not failed:
            step["status"] = "fail"
            continue
        unknown = [t for t in failed if t not in KNOWN_FAILURES]
        if not unknown:
            step["status"] = "known"
        elif not have_reruns:
            step["status"] = "needs-rerun"
            needed += [{"dir": step_directory(step["name"]), "test": t} for t in unknown]
        elif all(reruns.get(t) for t in unknown):
            step["status"] = "rerun-pass"
        else:
            step["status"] = "fail"
    if not parsed["done"] or not parsed["steps"]:
        return "fail", needed
    statuses = {s["status"] for s in parsed["steps"]}
    if "fail" in statuses:
        return "fail", needed
    if "needs-rerun" in statuses:
        return "rerun", needed
    return "pass", needed


def describe(step, matrix):
    name = step["name"]
    seconds = f" ({step['seconds']} s)" if (step["seconds"] or 0) >= 120 else ""
    if "matrix" in name:
        cell = "legacy-proof-object" if "legacy" in name else "smt-clause-log-nopp"
        verified, total = matrix.get(cell, (0, 0))
        text = f"{verified}/{total} verified"
        return text if step["status"] == "pass" else f"{text}; **FAIL**"
    if "SMT2" in name:
        return f"{step['testing_lines']} benchmarks, pass" if step["status"] == "pass" else \
            f"**FAIL** ({step['testing_lines']} benchmarks run)"
    if step["ran"] is not None:
        bad = step["failures"] + step["errors"]
        run = step["ran"] - step["skipped"]
        skipped = f", {step['skipped']} skipped" if step["skipped"] else ""
        if bad == 0:
            return f"{run} passed{skipped}{seconds}"
        note = {"known": "; see below", "rerun-pass": "; passed on rerun, see below"}.get(step["status"], "; **FAIL**")
        return f"{run - bad} of {run} passed{skipped}{seconds}{note}"
    return {"pass": "Pass", "fail": "**FAIL**"}.get(step["status"], step["status"])


def markdown(parsed, matrix, reruns):
    rows = ["| Check | Result |", "| --- | --- |"]
    for step in parsed["steps"]:
        rows.append(f"| {step['name']} | {describe(step, matrix)} |")
    for step in parsed["skipped_steps"]:
        rows.append(f"| {step['name']} | Skipped: {step['reason']} |")
    notes = []
    if parsed["lean_workers"] > 1:
        notes.append(f"The Lean reconstruction modules ran on {parsed['lean_workers']} parallel worker processes; "
                     "every other Lean-using check ran one at a time.")
    for step in parsed["steps"]:
        for test in step["failed_tests"]:
            if test in KNOWN_FAILURES:
                notes.append(f"The `{step['name'].strip('`')}` failure, `{test}`, is a known failure: {KNOWN_FAILURES[test]}. "
                             "This branch does not touch that test or the code it checks.")
            elif reruns.get(test):
                kills = step["watchdog_kills"]
                why = (f" The run's Lean watchdog killed {kills} Lean process{'es' if kills > 1 else ''} during that step."
                       if kills else "")
                notes.append(f"`{test}` failed in the full run and passed when rerun alone on the same build.{why}")
    return "\n".join(rows) + ("\n\n" + "\n\n".join(notes) if notes else "") + "\n"


def main(argv):
    log, matrix_path, out_json, out_md = argv[1:5]
    rerun_path = argv[argv.index("--rerun") + 1] if "--rerun" in argv else None
    parsed = parse_log(Path(log).read_text(errors="replace"))
    reruns = parse_reruns(rerun_path)
    verdict, needed = judge(parsed, reruns, rerun_path is not None)
    matrix = matrix_counts(matrix_path)
    Path(out_md).write_text(markdown(parsed, matrix, reruns))
    Path(out_json).write_text(json.dumps({"verdict": verdict, "rerun": needed, "head": parsed["head"],
                                          "platform": parsed["platform"], "slow_tests": parsed["slow_tests"],
                                          "steps": parsed["steps"], "skipped_steps": parsed["skipped_steps"],
                                          "lean_workers": parsed["lean_workers"],
                                          "matrix": {k: list(v) for k, v in matrix.items()}}, indent=1))
    print(verdict)


if __name__ == "__main__":
    main(sys.argv)
