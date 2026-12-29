import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = "lean/python"
RULES = TOOLS + "/data/arena/rules"


def row(slug, tests=(), instances=True, verified="N/A"):
    return dict(key=slug, slug=slug, group="Quantifiers", description="about " + slug, status="UNSUPPORTED",
                verified=verified, tests=list(tests), instances=[{}] if instances and tests else [])


def case(name, shared=(), **more):
    return dict(dict(name=name, description="path " + name, expect={}, problems=[], shared_with=list(shared),
                     observed={"scripts": {"forall": "UNSUPPORTED"}}), **more)


class Ranking(unittest.TestCase):
    def test_smallest_suites_first_without_finished_or_exhausted_rules(self):
        rows = [row("full", [case("a"), case("b")]), row("unreached"), row("one", [case("a")]),
                row("shared", [case("a", ["one/a"]), case("b", ["one/b"])]), row("done", [case("a")]),
                row("claimed", [case("a")]), row("nnf-pos", [case("a")])]
        with tempfile.TemporaryDirectory() as state:
            for iteration, slug, finished in (("iter-001", "done", True), ("iter-002", "claimed", False)):
                Path(state, iteration).mkdir()
                Path(state, iteration, "SUITE_EXHAUSTED.txt").write_text(slug + ": mk_x has one path\n")
                if finished:
                    Path(state, iteration, "PR_TITLE.txt").write_text("title\n")
            out = subprocess.run([sys.executable, str(ROOT / "tools/rule_suites.py"), "rank", state],
                                 input=json.dumps({"rows": rows}), text=True, capture_output=True, check=True,
                                 env=dict(os.environ, RULE_SUITE_MIN="2", RULE_SUITE_FIRST="nnf-pos")).stdout
        ranked = [line.split("|")[2].strip(" `") for line in out.splitlines() if line.startswith("| ")][2:]
        self.assertEqual(ranked, ["nnf-pos", "shared", "claimed", "one", "unreached"])
        self.assertIn("- `done`: mk_x has one path", out)


class SuiteRound(unittest.TestCase):
    """validate_test_generator on a suite round, with the unit tests themselves stubbed."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo, self.iteration = Path(temp.name, "repo"), Path(temp.name, "iter")
        self.repo.mkdir()
        self.iteration.mkdir()
        (self.iteration / "TESTS.md").write_text("# suite\n")
        self.git("init", "-q")
        self.add("nnf-pos", "old", "(assert old)")
        (self.repo / TOOLS / "test_proof_to_lean.py").write_text("")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "tests")
        return self.git("rev-parse", "HEAD")

    def add(self, slug, name, text, description=None):
        directory = self.repo / RULES / slug / name
        directory.mkdir(parents=True)
        (directory / "input.smt2").write_text(text)
        (directory / "test.json").write_text(json.dumps(
            dict(rule=slug, description=description or "path of " + name, expect={})))

    def validate(self, status="pass"):
        self.commit()
        script = """source config.env; source lib.sh
            log() { :; }; tools_dir() { echo %s; }; run_pinned_test() { echo %s; }
            RULE_SUITE_MIN=3; RULE_SUITE_RULES=1; PR_FOCUS=suite
            REPO_DIR=$1; ITER_DIR=$2; BASE_SHA=$3; validate_test_generator""" % (TOOLS, status)
        return subprocess.run(["bash", "-c", script, "bash", str(self.repo), str(self.iteration), self.base],
                              cwd=ROOT, env=dict(os.environ, LOOP_DIR=str(ROOT)), text=True, capture_output=True)

    def rejected(self, reason, **more):
        result = self.validate(**more)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stdout, result.stderr)

    def test_full_directory_is_accepted_and_its_new_tests_listed(self):
        self.add("nnf-pos", "forall-and", "(assert a)")
        self.add("nnf-pos", "iff", "(assert b)")
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.iteration / "PINNED_TESTS.accepted.txt").read_text().split("\n")[:2], [
            TOOLS + " test_proof_to_lean_arena.TestLeanArena.test_nnf_pos__forall_and",
            TOOLS + " test_proof_to_lean_arena.TestLeanArena.test_nnf_pos__iff"])

    def test_new_test_that_fails_on_the_base_is_rejected(self):
        self.add("nnf-pos", "forall-and", "(assert a)")
        self.add("nnf-pos", "iff", "(assert b)")
        self.rejected("not every new suite test passes", status="fail")

    def test_small_directory_needs_a_reason(self):
        self.add("nnf-pos", "forall-and", "(assert a)")
        self.rejected("nnf-pos has 2 tests aimed at it (need 3")
        (self.iteration / "SUITE_EXHAUSTED.txt").write_text("nnf-pos: mk_nnf_pos has two paths\n")
        self.repo.joinpath("lean/python/data/arena/rules/nnf-pos/iff").mkdir()
        self.add("nnf-pos", "xor", "(assert c)")
        self.assertEqual(self.validate().returncode, 0)

    def test_reformatted_copy_is_rejected(self):
        self.add("nnf-pos", "forall-and", "(assert a)")
        self.add("nnf-pos", "copy", "; a comment\n(assert\n  old)\n")
        self.rejected("the same formula in")

    def test_repeated_description_is_rejected(self):
        self.add("nnf-pos", "forall-and", "(assert a)")
        self.add("nnf-pos", "iff", "(assert b)", description="Path of  forall-and")
        self.rejected("have the same description")

    def test_too_many_rules_or_a_changed_test_is_rejected(self):
        self.add("nnf-neg", "exists", "(assert a)")
        self.add("nnf-pos", "iff", "(assert b)")
        self.rejected("tests for 2 rules")
        self.git("reset", "-q", "--hard", self.base)
        (self.repo / RULES / "nnf-pos/old/input.smt2").write_text("(assert other)")
        self.rejected("a suite round only adds")


class RuleTestsPage(unittest.TestCase):
    def test_each_test_shows_its_formula_link_and_what_it_says_about_the_rule(self):
        with tempfile.TemporaryDirectory() as loop:
            Path(loop, "config.env").write_text('FORK="me/z3"\nRULE_SUITE_MIN=4  # goal\n')
            repo = Path(loop, "repo")
            rows = [row("nnf-pos", [case("forall"), case("iff", ["mp/iff"])]), row("pull-quant"),
                    row("log-cut", [case("three", expect={"verified": {"all": "ACCEPT"}},
                                         observed={"scripts": {"all": "FAIL"}, "verified": {"all": "ACCEPT"}})],
                        verified="ACCEPT")]
            for item in rows:
                for test in item["tests"]:
                    directory = repo / RULES / item["slug"] / test["name"]
                    directory.mkdir(parents=True)
                    (directory / "input.smt2").write_text("(assert (< %s 1))" % test["name"])
            (repo / "lean/arena").mkdir(parents=True)
            (repo / "lean/arena/results.json").write_text(json.dumps(dict(test_dir=RULES, rows=rows)))
            for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                                       "commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-C", str(repo), *args], check=True)
            out = Path(loop, "tests.html")
            subprocess.run([sys.executable, str(ROOT / "tools/make_rule_tests.py"), loop, str(out)], check=True,
                           env=dict(os.environ, ARENA_REF="HEAD"))
            page = out.read_text()
        self.assertIn("The catalog has 3 rules: 2 have a test, 1 are accepted", page)
        self.assertIn("There are 3 tests; 2 show a step that no Lean checker fully accepts", page)
        self.assertIn("nnf-pos</code>: 2 tests, 1 aimed at it (goal 4)", page)
        self.assertIn('<a href="https://github.com/me/z3/tree/master/%s/nnf-pos/forall">forall</a> '
                      '<b>gap recorded, nothing asserted</b>' % RULES, page)
        self.assertIn("<b>accepted</b>", page)
        self.assertIn("<pre>(assert (&lt; forall 1))</pre>", page)
        self.assertNotIn(loop, page)


if __name__ == "__main__":
    unittest.main()
