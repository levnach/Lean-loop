import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]

# A fake gh: answers from SCENARIO (JSON) and appends every call to CALLS.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
scenario = json.load(open(os.environ["SCENARIO"]))
args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join(args) + "\n")
if args[:2] == ["api", "-X"]:
    sys.exit(0)
if args[0] == "api" and args[-1].endswith("[.workflows[] | {id, path, state}]"):
    print(json.dumps(scenario["workflows"]))
elif args[:2] == ["workflow", "run"]:
    pass
elif args[:2] == ["run", "list"]:
    repo, wf = args[args.index("-R") + 1], args[args.index("--workflow") + 1]
    if repo == "up/z3":
        print(json.dumps([{"databaseId": 900, "url": "https://up/900"}]))
    else:
        print(json.dumps([{"databaseId": scenario["ids"][wf], "headSha": scenario["sha"], "url": f"https://fork/{wf}"}]))
elif args[:2] == ["run", "view"]:
    print(json.dumps(scenario["views"][args[2]]))
'''


def view(*jobs):
    return {"status": "completed", "conclusion": "success", "url": "https://run",
            "jobs": [{"name": n, "conclusion": c, "url": f"https://job/{n}"} for n, c in jobs]}


class ActionsVerify(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        gh = self.dir / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.calls = self.dir / "calls.txt"

    def run_tool(self, views):
        scenario = {"sha": "a" * 40, "ids": {"ci.yml": 1, "lean-proofs.yml": 2}, "views": views,
                    "workflows": [{"id": 11, "path": ".github/workflows/ci.yml", "state": "disabled_manually"},
                                  {"id": 12, "path": ".github/workflows/lean-proofs.yml", "state": "active"},
                                  {"id": 13, "path": ".github/workflows/nightly.yml", "state": "active"},
                                  {"id": 14, "path": "dynamic/pages/pages-build-deployment", "state": "active"}]}
        (self.dir / "scenario.json").write_text(json.dumps(scenario))
        env = dict(os.environ, PATH=f"{self.dir / 'bin'}:{os.environ['PATH']}", ACTIONS_VERIFY_POLL_S="0",
                   SCENARIO=str(self.dir / "scenario.json"), CALLS=str(self.calls))
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/actions_verify.py"), "run", "me/z3", "up/z3", "verify/b",
             "a" * 40, "b" * 40, "5", str(self.dir / "V.json"), str(self.dir / "V.md"), "ci.yml", "lean-proofs.yml"],
            env=env, text=True, capture_output=True)
        return result, self.calls.read_text().splitlines()

    def test_only_dispatched_workflows_run_and_actions_end_disabled(self):
        result, calls = self.run_tool({"1": view(("build", "success")), "2": view(("lean", "success"), ("probe", "skipped"))})
        self.assertEqual(result.stdout.strip(), "pass", result.stderr)
        enable = calls.index("api -X PUT repos/me/z3/actions/permissions -F enabled=true")
        self.assertLess(calls.index("api -X PUT repos/me/z3/actions/workflows/13/disable"), enable)
        self.assertIn("api -X PUT repos/me/z3/actions/workflows/11/enable", calls)
        self.assertNotIn("api -X PUT repos/me/z3/actions/workflows/12/disable", calls)
        self.assertNotIn("api -X PUT repos/me/z3/actions/workflows/14/disable", calls)
        self.assertEqual(calls[-1], "api -X PUT repos/me/z3/actions/permissions -F enabled=false")
        data = json.loads((self.dir / "V.json").read_text())
        self.assertEqual([s["status"] for s in data["steps"]], ["pass", "pass", "skipped"])

    def test_failure_known_upstream_passes_and_a_new_one_blocks(self):
        views = {"1": view(("build", "failure"), ("docs", "failure")), "2": view(("lean", "success")),
                 "900": view(("build", "failure"), ("docs", "success"))}
        result, calls = self.run_tool(views)
        self.assertEqual(result.stdout.strip(), "fail", result.stderr)
        self.assertEqual([c for c in calls if "me/z3" in c][-1],
                         "api -X PUT repos/me/z3/actions/permissions -F enabled=false")
        steps = {s["name"]: s["status"] for s in json.loads((self.dir / "V.json").read_text())["steps"]}
        self.assertEqual(steps, {"ci.yml: build": "known", "ci.yml: docs": "fail", "lean-proofs.yml: lean": "pass"})
        self.assertIn("**FAIL**", (self.dir / "V.md").read_text())
