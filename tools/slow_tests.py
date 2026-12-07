"""Print the unittest ids of the slow Lean tests: every test method in DIR/test_proof_to_lean*.py
decorated with lean_test_support.slow(...). Parses the files (no import, no hand-kept list).
The same discovery is inlined in tools/verify_batch.sh, which also runs standalone on ripper.
usage: python3 tools/slow_tests.py DIR"""
import ast
import pathlib
import sys


def slow_tests(directory):
    for path in sorted(pathlib.Path(directory).glob("test_proof_to_lean*.py")):
        for cls in ast.parse(path.read_text()).body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for fn in cls.body:
                if not isinstance(fn, ast.FunctionDef):
                    continue
                # The decorator is written @lean_test_support.slow("reason"): a Call around the name.
                names = [d.func if isinstance(d, ast.Call) else d for d in fn.decorator_list]
                if any((isinstance(d, ast.Attribute) and d.attr == "slow") or (isinstance(d, ast.Name) and d.id == "slow")
                       for d in names):
                    yield f"{path.stem}.{cls.name}.{fn.name}"


if __name__ == "__main__":
    for test in slow_tests(sys.argv[1]):
        print(test)
