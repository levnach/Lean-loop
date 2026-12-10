import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "make_dashboard.py"


class Dashboard(unittest.TestCase):
    """The page summarizes the loop's benchmark tables, without GitHub."""

    def build(self, loop):
        fake_bin = Path(loop, "fake-bin")
        fake_bin.mkdir()
        gh = fake_bin / "gh"
        gh.write_text("#!/bin/sh\nexit 1\n")
        gh.chmod(0o755)
        env = dict(os.environ, PATH="%s%s%s" % (fake_bin, os.pathsep, os.environ["PATH"]))
        out = Path(loop, "dashboard.html")
        subprocess.run([sys.executable, str(TOOL), loop, str(out)], check=True, env=env, timeout=60)
        return out.read_text()

    def test_pipelines_from_local_records(self):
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
            (state / "SCALE.md").write_text(textwrap.dedent("""\
                ## Summary

                | logic | files | export |
                | --- | --- | --- |
                | QF_IDL | 3 | 2 |

                ## Files

                | file | logic | date | exports | Lean text | Lean |
                | --- | --- | --- | --- | --- | --- |
                | a.smt2 | QF_IDL | 2026-12-01 | yes (solve 1.0, trim 1.0, replay 1.0, text 1.0 s) | 1 MB | verifies, 2.0 s, 0.4 GB |
                | b.smt2 | QF_IDL | 2026-12-01 | yes (export 10.0, reconstruct 2.0 s; 9 steps) | 9 MB | verifies as 3 modules, 120.0 s, 1 GB (before: 200 s) |
                | c.smt2 | QF_IDL | 2026-12-01 | yes (solve 1.0, trim 1.0, replay 1.0, text 1.0 s) | 2 MB | not checked since the upstream move of iter-146 (before, measured 2026-11-17: verifies as 2 modules, 6.0 s, 1 GB) |
                | d.smt2 | QF_IDL | 2026-12-01 | NO: z3 exceeds 120 s | - | - |
                | e.smt2 | QF_UF | 2026-12-01 | yes (solve 1.0, trim 1.0, replay 1.0, text 1.0 s) | 2 MB | FAILS: heartbeat timeout, 60.0 s |
                | (z3test, not smtlib-sample) x.smt2 | QF_UF | 2026-12-01 | NO | - | - |
                """))
            (state / "CHECKER.md").write_text(textwrap.dedent("""\
                | file | logic | date | produce | check | obligations | result |
                | --- | --- | --- | --- | --- | --- | --- |
                | a.smt2 | QF_LRA | 2026-12-09 | 1.0 | 0.004 | 0 | certified |
                | b.smt2 | QF_LRA | 2026-12-09 | 100.0 | 0.5 | 2 | certified |
                | (3 more files) | QF_LRA | 2026-12-09 | - | - | - | no clause log |
                """))
            page = self.build(loop)
        self.assertIn("<td>QF_IDL</td><td>3 / 4</td><td>6.0 s &middot; 2.0 min</td><td>2.2 min</td>", page)
        self.assertIn("<td>QF_UF</td><td>0 / 1</td><td>-</td><td>-</td>", page)
        self.assertIn('<td>QF_LRA</td><td>2 / 5 <span class="m">(1 with assumed steps)</span></td>'
                      "<td>252 ms &middot; 500 ms</td><td>1.7 min</td>", page)
        self.assertIn("1 loop PRs merged on the fork", page)
        self.assertIn('<a href="https://github.com/Up/z3/pull/900">#900</a> (open)', page)
        self.assertIn("QF_AUFLIA", page)
        self.assertNotIn(loop, page)

    def test_empty_loop_directory(self):
        with tempfile.TemporaryDirectory() as loop:
            page = self.build(os.path.realpath(loop))
        self.assertIn("No measurements recorded.", page)
        self.assertIn("stopped", page)


if __name__ == "__main__":
    unittest.main()
