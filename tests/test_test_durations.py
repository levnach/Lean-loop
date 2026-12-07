import tempfile
import unittest
from pathlib import Path

from tools import test_durations

LOG = """test_a (m.T.test_a) ... ok

Slowest test durations
----------------------------------------------------------------------
700.500s   test_slow (test_proof_to_lean_lia.T.test_slow)
12.000s    test_a (m.T.test_a)

----------------------------------------------------------------------
Ran 2 tests in 712.5s
"""


class DurationLimit(unittest.TestCase):
    def run_tool(self, limit, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "log")
            path.write_text(text)
            return test_durations.main(["x", str(limit), str(path)])

    def test_a_test_over_the_limit_fails(self):
        self.assertEqual(self.run_tool(10, LOG), 1)

    def test_all_under_the_limit_pass(self):
        self.assertEqual(self.run_tool(12, LOG), 0)

    def test_a_log_without_durations_is_not_a_pass(self):
        self.assertEqual(self.run_tool(10, "Ran 2 tests\nOK\n"), 2)

    def test_parses_ids(self):
        found, blocks = test_durations.durations(LOG)
        self.assertEqual(blocks, 1)
        self.assertEqual(found[0], (700.5, "test_proof_to_lean_lia.T.test_slow"))


if __name__ == "__main__":
    unittest.main()
