import tempfile
import textwrap
import unittest
from pathlib import Path

from tools.slow_tests import slow_tests


class SlowTestDiscovery(unittest.TestCase):
    def test_finds_decorated_methods_only(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "test_proof_to_lean_x.py").write_text(textwrap.dedent("""
                import unittest, lean_test_support
                from lean_test_support import slow
                class A(unittest.TestCase):
                    @lean_test_support.slow("big")
                    def test_big(self): pass
                    @slow("bare")
                    def test_bare(self): pass
                    def test_fast(self): pass
            """))
            Path(directory, "test_other.py").write_text("class B:\n    @slow('x')\n    def test_y(self): pass\n")
            self.assertEqual(list(slow_tests(directory)),
                             ["test_proof_to_lean_x.A.test_big", "test_proof_to_lean_x.A.test_bare"])


if __name__ == "__main__":
    unittest.main()
