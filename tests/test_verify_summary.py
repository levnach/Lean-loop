"""Regressions for tools/verify_summary.py (the upstream batch verdict)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "verify_summary.py"

KNOWN = "test_shell.TestShellArguments.test_log_extension_diagnostic"
FLAKY = "test_proof_to_lean_array.TestArrayLeanIntegration.test_reads_down_to_constant_arrays_are_needed"


def log(*steps, done=True):
    lines = ["", "===== [09:56:28] HEAD a5ac79255", "PLATFORM | Ubuntu 26.04.1 LTS x86_64 | gcc (Ubuntu) 15.2.0"]
    for name, result, body, *seconds in steps:
        lines += ["", f"===== [10:00:00] {name}", "$ cmd", *body, f"RESULT | {name} | {result} | {seconds[0] if seconds else 30}s"]
    if done:
        lines += ["", "===== [10:29:27] DONE"]
    return "\n".join(lines) + "\n"


def suite(ran, outcome, *failed):
    body = [f"FAIL: {t.rsplit('.', 1)[1]} ({t}) (name='x')" for t in failed]
    return body + ["-" * 70, f"Ran {ran} tests in 953.568s", "", outcome]


class VerifySummaryTest(unittest.TestCase):
    def run_tool(self, text, matrix_rows=(), reruns=None):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "verify.log").write_text(text)
            (d / "matrix.jsonl").write_text("".join(json.dumps(r) + "\n" for r in matrix_rows))
            args = [sys.executable, str(TOOL), d / "verify.log", d / "matrix.jsonl", d / "v.json", d / "v.md"]
            if reruns is not None:
                (d / "rerun.log").write_text("".join(f"RERUN | lean/python | {t} | {r}\n" for t, r in reruns.items()))
                args += ["--rerun", d / "rerun.log"]
            verdict = subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()
            return verdict, json.loads((d / "v.json").read_text()), (d / "v.md").read_text()

    def test_all_pass(self):
        rows = [{"cell": "reference", "status": "reference"},
                {"cell": "legacy-proof-object", "status": "lean-verified"},
                {"cell": "legacy-proof-object", "status": "lean-verified"}]
        verdict, data, md = self.run_tool(log(
            ("`test-z3 -a`", "pass", []),
            ("`test_proof_certificate.py`", "pass", suite(113, "OK")),
            ("`test_proof_to_lean*.py`", "pass", suite(466, "OK (skipped=6)"), 954),
            ("Lean-certified Boolean matrix, legacy proof object", "pass", []),
            ("SMT2 regression corpus", "pass", ["Testing a.smt2", "Testing b.smt2"])), rows)
        self.assertEqual(verdict, "pass")
        self.assertEqual(data["platform"], "Ubuntu 26.04.1 LTS x86_64 gcc (Ubuntu) 15.2.0")
        self.assertIn("| `test_proof_certificate.py` | 113 passed |", md)
        self.assertIn("| `test_proof_to_lean*.py` | 460 passed, 6 skipped (954 s) |", md)
        self.assertIn("| Lean-certified Boolean matrix, legacy proof object | 2/2 verified |", md)
        self.assertIn("| SMT2 regression corpus | 2 benchmarks, pass |", md)

    def test_known_failure_is_accepted_with_a_note(self):
        verdict, _, md = self.run_tool(log(("`scripts/tests`", "FAIL", suite(119, "FAILED (failures=1)", KNOWN))))
        self.assertEqual(verdict, "pass")
        self.assertIn("| `scripts/tests` | 118 of 119 passed; see below |", md)
        self.assertIn("is a known failure", md)

    def test_unknown_failure_needs_a_rerun_and_passes_only_if_the_rerun_does(self):
        text = log(("`test_proof_to_lean*.py`", "FAIL", ["[10:03:45] WATCHDOG kill lean pid=1 rss_kb=1 elapsed=441077234-00:18:40",
                                                        *suite(466, "FAILED (failures=1, skipped=6)", FLAKY)], 954))
        verdict, data, _ = self.run_tool(text)
        self.assertEqual(verdict, "rerun")
        self.assertEqual(data["rerun"], [{"dir": "lean/python", "test": FLAKY}])
        verdict, _, md = self.run_tool(text, reruns={FLAKY: "pass"})
        self.assertEqual(verdict, "pass")
        self.assertIn("459 of 460 passed, 6 skipped (954 s); passed on rerun, see below", md)
        self.assertIn("killed 1 Lean process during that step", md)
        verdict, _, _ = self.run_tool(text, reruns={FLAKY: "FAIL"})
        self.assertEqual(verdict, "fail")

    def test_failed_step_without_test_names_fails(self):
        verdict, _, md = self.run_tool(log(("Release build with Python bindings", "FAIL", ["ninja: build stopped"])))
        self.assertEqual(verdict, "fail")
        self.assertIn("| Release build with Python bindings | **FAIL** |", md)

    def test_unfinished_log_fails(self):
        verdict, _, _ = self.run_tool(log(("`test-z3 -a`", "pass", []), done=False))
        self.assertEqual(verdict, "fail")

    def test_completed_log_without_results_fails(self):
        verdict, _, _ = self.run_tool(log())
        self.assertEqual(verdict, "fail")

    def test_parallel_workers_are_summed_and_a_skipped_tier_is_reported(self):
        body = ["LEAN WORKERS | 3", *suite(100, "OK (skipped=2)"),
                *suite(50, "FAILED (failures=1)", FLAKY), *suite(30, "OK")]
        text = log(("`test_proof_to_lean*.py`", "FAIL", body, 900)).replace(
            "===== [10:29:27] DONE", "SKIPPED | Slow tier | nothing changed\n\n===== [10:29:27] DONE")
        verdict, data, md = self.run_tool(text, reruns={FLAKY: "pass"})
        self.assertEqual(verdict, "pass")
        self.assertEqual((data["steps"][0]["ran"], data["steps"][0]["skipped"]), (180, 2))
        self.assertIn("177 of 178 passed, 2 skipped (900 s); passed on rerun", md)
        self.assertIn("| Slow tier | Skipped: nothing changed |", md)
        self.assertIn("3 parallel worker processes", md)


if __name__ == "__main__":
    unittest.main()
