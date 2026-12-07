"""Check unittest per-test durations (`--durations 0` output) against a limit.

Reads the "Slowest test durations" blocks of one or more logs and prints, slowest first, every test
that took longer than LIMIT_MIN minutes; exits 1 if there is one, 2 if no block was found (the run
did not print durations, so nothing was checked), 0 otherwise.
usage: python3 tools/test_durations.py LIMIT_MIN LOG..."""
import re
import sys

LINE = re.compile(r"^(\d+(?:\.\d+)?)s\s+(\S+) \(([^)]*)\)")


def durations(text):
    """(seconds, test id) for each test of each durations block in text."""
    found, blocks = [], 0
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != "Slowest test durations":
            continue
        blocks += 1
        for entry in lines[index + 2:]:
            match = LINE.match(entry)
            if not match:
                break
            found.append((float(match.group(1)), match.group(3)))
    return found, blocks


def main(argv):
    limit = float(argv[1]) * 60
    found, blocks = [], 0
    for path in argv[2:]:
        with open(path, encoding="utf-8", errors="replace") as handle:
            more, count = durations(handle.read())
        found += more
        blocks += count
    if not blocks:
        print("no unittest durations block found in %s" % " ".join(argv[2:]))
        return 2
    over = sorted((entry for entry in found if entry[0] > limit), reverse=True)
    for seconds, test in over:
        print("%.0f s (%.1f min) %s" % (seconds, seconds / 60, test))
    print("%d test(s) timed, %d over %s minutes" % (len(found), len(over), argv[1]))
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
