import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "make_dashboard.py"


class Dashboard(unittest.TestCase):
    """The page builds from the loop's files alone when GitHub is unreachable."""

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

    def test_sections_from_local_records(self):
        with tempfile.TemporaryDirectory() as loop:
            loop = os.path.realpath(loop)
            state, logs = Path(loop, "state"), Path(loop, "logs")
            (state / "iter-007").mkdir(parents=True)
            logs.mkdir()
            Path(loop, "config.env").write_text('FORK="me/z3"\nUPSTREAM="Up/z3"\nUPSTREAM_BATCH_MAX=15\n')
            (state / "HISTORY.md").write_text(textwrap.dedent("""\
                | iteration | finished | PR | merge | CI | report |
                | --- | --- | --- | --- | --- | --- |
                | 5 | 2026-12-01 10:00 | [#5](https://github.com/me/z3/pull/5) Old work | abc | local gate | https://x/pr-5.html |
                | upstream | 2026-12-01 11:00 | [#900](https://github.com/Up/z3/pull/900) Batch (fork PRs 5) | abc | 1 commit | |
                | 6 | 2026-12-02 10:00 | [#6](https://github.com/me/z3/pull/6) Certify a thing | def | local gate | https://x/pr-6.html |
                | 7 | 2026-12-02 12:00 | failed | implementer produced nothing twice | | |
                """))
            (state / "iter-007" / "LOCAL_GATE.md").write_text(
                "| step | result | time |\n| --- | --- | --- |\n| Lean tests | pass | 12s |\n| Matrix | **fail** | 3s |\n\nResult: **fail**.\n")
            (state / "BACKLOG.md").write_text("- [priority, 2026-12-07] Shrink plan-21\n  back under 21 MB.\n- other\n")
            (state / "FOCUS.md").write_text("# heading\n\nPrototype the `checker` first.\n")
            (logs / "loop.log").write_text(
                "[2026-12-02 09:00:00] agent[implementer]: done rc=0 in 4m, turns=3, cost=$1.50, subtype=success\n"
                "[2026-12-02 09:30:00] see %s/state/iter-007/iteration.log\n" % loop)
            page = self.build(loop)
        self.assertIn("Loop PRs merged on the fork since the last upstream batch: <b>1</b>", page)
        self.assertIn('<a href="https://github.com/me/z3/pull/6">#6</a>', page)
        self.assertIn("Matrix", page)
        self.assertIn("Shrink plan-21 back under 21 MB.", page)
        self.assertIn("<code>checker</code>", page)
        self.assertNotIn("heading", page)
        self.assertIn("GitHub unavailable", page)
        self.assertNotIn(loop, page)

    def test_empty_loop_directory(self):
        with tempfile.TemporaryDirectory() as loop:
            page = self.build(os.path.realpath(loop))
        self.assertIn("No gate recorded.", page)
        self.assertIn("No upstream batch recorded.", page)


if __name__ == "__main__":
    unittest.main()
