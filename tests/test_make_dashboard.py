import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "make_dashboard.py"


class Dashboard(unittest.TestCase):
    """The page summarizes the Lean Arena's rule coverage and the loop's history, without GitHub."""

    def build(self, loop, arena_ref="HEAD"):
        fake_bin = Path(loop, "fake-bin")
        fake_bin.mkdir()
        gh = fake_bin / "gh"
        gh.write_text("#!/bin/sh\nexit 1\n")
        gh.chmod(0o755)
        ps = fake_bin / "ps"
        ps.write_text("#!/bin/sh\nexit 0\n")
        ps.chmod(0o755)
        env = dict(os.environ, PATH="%s%s%s" % (fake_bin, os.pathsep, os.environ["PATH"]), ARENA_REF=arena_ref)
        out = Path(loop, "dashboard.html")
        subprocess.run([sys.executable, str(TOOL), loop, str(out)], check=True, env=env, timeout=60)
        return out.read_text()

    def test_rule_coverage_and_status_from_local_records(self):
        with tempfile.TemporaryDirectory() as loop:
            loop = os.path.realpath(loop)
            state = Path(loop, "state")
            state.mkdir()
            Path(loop, "config.env").write_text('FORK="me/z3"\nUPSTREAM="Up/z3"\n')
            (state / "HISTORY.md").write_text(textwrap.dedent("""\
                | iteration | finished | PR | merge | CI | report |
                | --- | --- | --- | --- | --- | --- |
                | 5 | 2026-12-01 10:00 | [#5](https://github.com/me/z3/pull/5) Old work | abc | local gate | |
                | upstream | 2026-12-01 11:00 | [#900](https://github.com/Up/z3/pull/900) Batch (fork PRs 5) | abc | 1 commit | |
                | 6 | 2026-12-02 12:00 | failed | implementer produced nothing twice | | |
                """))
            # The fork's checkout with the Lean Arena's results, at ARENA_REF.
            repo = Path(loop, "repo")
            (repo / "lean" / "arena").mkdir(parents=True)

            def rule(key, group, status, verified="N/A", tested=True, problems=()):
                slug = key.replace(" ", "-")
                tests = [dict(name="t1", problems=[]),
                         dict(name="t2", problems=list(problems), shared_with=["x/t2"])] if tested else []
                return dict(key=key, slug=slug, group=group, status=status, verified=verified,
                            instances=[dict(test="t1")] if tested else [], tests=tests)
            rows = [rule("asserted", "Assertions", "ACCEPT"), rule("goal", "Assertions", "NO CASE", tested=False),
                    rule("log farkas", "Clause log", "ACCEPT", "ACCEPT"),
                    rule("log cut", "Clause log", "ACCEPT", "FAIL", problems=["t2: expected ACCEPT, got FAIL"]),
                    rule("log nla", "Clause log", "FAIL", "UNSOUND")]
            (repo / "lean" / "arena" / "results.json").write_text(json.dumps(dict(
                timestamp="2026-12-16T00:00:00", revision="0123456789abc", round="r1", rows=rows)))
            git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
            subprocess.run(git[:3] + ["init", "-q"], check=True)
            subprocess.run(git + ["add", "-A"], check=True)
            subprocess.run(git + ["commit", "-q", "-m", "results"], check=True)
            page = self.build(loop)
        self.assertIn("<td>Assertions</td><td>2</td><td>1 / 2</td><td>2 (1)</td><td>1 / 2</td><td>-</td>", page)
        self.assertIn("<td>Clause log</td><td>3</td><td>3 / 3</td><td>6 (3)</td><td>2 / 3</td><td>1 / 3</td>", page)
        self.assertIn("<b>5</b></td><td><b>4 / 5</b></td><td><b>8 (4)</b></td><td><b>3 / 5</b></td><td><b>1 / 3</b>", page)
        self.assertIn("No unit test yet: <code>goal</code>.", page)
        self.assertIn("do not meet their test.json: <code>log-cut/t2</code>.", page)
        self.assertIn("<b>Unsound: log nla.</b>", page)
        self.assertIn("<code>012345678</code>", page)
        self.assertIn("1 loop PRs merged on the fork", page)
        self.assertIn('<a href="https://github.com/Up/z3/pull/900">#900</a> (open)', page)
        self.assertIn("QF_AUFLIA", page)
        self.assertNotIn(loop, page)

    def test_empty_loop_directory(self):
        with tempfile.TemporaryDirectory() as loop:
            page = self.build(os.path.realpath(loop))
        self.assertIn("No Lean Arena results found at HEAD.", page)
        self.assertIn("stopped", page)


if __name__ == "__main__":
    unittest.main()
