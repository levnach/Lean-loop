import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FocusCadence(unittest.TestCase):
    def test_distinct_completed_fork_prs_rotate_the_focus(self):
        with tempfile.TemporaryDirectory() as state:
            history = Path(state) / "HISTORY.md"
            rows = ""
            for iteration, pr, focus in [
                ("1", "failed", "coverage"), ("2", "1", "suite"),
                ("upstream", "20", "suite"), ("2", "1", "suite"),
                ("3", "4", "scale"), ("4", "failed", "scale"),
                ("5", "6", "coverage"), ("6", "7", "suite"), ("7", "8", "scale"),
            ]:
                link = "failed" if pr == "failed" else f"[#{pr}](https://github.com/levnach/z3/pull/{pr})"
                rows += f"| {iteration} | date | {link} | not merged | stopped at C++ PR | |\n"
                history.write_text(rows)
                result = subprocess.run(
                    ["bash", "-c", 'source lib.sh; FORK=levnach/z3; STATE_DIR=$1; next_pr_focus', "bash", state],
                    cwd=ROOT, text=True, capture_output=True, check=True,
                )
                self.assertEqual(result.stdout.strip(), focus)


class ArenaPriorities(unittest.TestCase):
    def test_z3check_gaps_ranked_with_legacy_proof_rules_in_stages(self):
        rows = [
            {"key": "rewrite", "status": "UNSUPPORTED", "verified": "N/A", "classes": []},
            {"key": "log rup", "status": "ACCEPT", "verified": "PARTIAL", "classes": [
                {"kind": "unit", "status": "ACCEPT", "verified": "ACCEPT"},
                {"kind": "wide", "status": "PARTIAL", "verified": "PARTIAL"},
            ]},
            {"key": "log cut", "status": "NO CASE", "verified": "NO CASE", "classes": []},
            {"key": "log array", "status": "ACCEPT", "verified": "UNSUPPORTED", "classes": []},
            {"key": "symmetry", "status": "UNSOUND", "verified": "N/A", "classes": []},
            {"key": "mp", "status": "PARTIAL", "verified": "N/A", "classes": [
                {"kind": "via rewrite", "status": "ACCEPT", "verified": "N/A"},
            ]},
            {"key": "nnf-pos", "group": "Quantifiers", "status": "UNSUPPORTED", "verified": "N/A", "classes": []},
            {"key": "goal", "status": "NO CASE", "verified": "N/A", "classes": []},
        ]
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/arena_priorities.py")],
            input=json.dumps({"rows": rows}), text=True, capture_output=True, check=True,
        ).stdout
        self.assertEqual(
            [line for line in result.splitlines() if line.startswith("- ")],
            [
                "- `symmetry`: scripts UNSOUND",
                "- `log array`: z3check UNSUPPORTED",
                "- `mp` / `via rewrite`: z3check NOT READ (legacy proof object)",
                "- `log rup` / `wide`: z3check PARTIAL",
                "- `rewrite`: z3check NOT READ (legacy proof object)",
                "- `nnf-pos`: z3check NOT READ (legacy proof object)",
                "- `goal`: z3check NOT READ (legacy proof object)",
                "- `log cut`: z3check NO CASE",
            ],
        )

class UpstreamCadence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("config.env", "lib.sh", "run_until_upstream.sh"):
            shutil.copyfile(ROOT / name, self.root / name)
        for name in ("logs", "state", "tools", "repo", "bin"):
            (self.root / name).mkdir()
        self.script("bin/ps", "exit 0")
        self.script("bin/pgrep", "exit 1")
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.name", "Loop Test")
        self.git("config", "user.email", "loop@example.invalid")
        self.commit("upstream base")
        for remote in ("upstream", "origin"):
            url = str(self.root / f"{remote}.git")
            subprocess.run(["git", "init", "-q", "--bare", url], check=True)
            self.git("remote", "add", remote, url)
            self.git("push", "-q", remote, "master")
        self.script("tools/publish_dashboard.sh", "exit 0")
        self.script("upstream.sh", """printf '%s\\n' "$@" > "$PWD/submitted"
printf 'url=https://example.invalid/pull/1\\n' > "$PWD/state/UPSTREAM_PR"
""")
        self.script("loop.sh", "echo 'unexpected iteration' >&2; exit 1")
        self.env = dict(os.environ, PATH=f"{self.root / 'bin'}:{os.environ['PATH']}")

    def script(self, path, body):
        target = self.root / path
        target.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n")
        target.chmod(0o755)

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root / "repo"), *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit(self, title):
        with open(self.root / "repo" / "changes.txt", "a") as changes:
            changes.write(title + "\n")
        self.git("add", "changes.txt")
        self.git("commit", "-q", "-m", title)

    def run_runner(self, limit):
        return subprocess.run(
            ["bash", "run_until_upstream.sh", str(limit)], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=15,
        )

    def test_waits_for_fifth_distinct_fork_pr(self):
        for title in ("change (#1)", "manual fix", "change (#2)", "change (#3)",
                      "amendment (#3)", "change (#4)"):
            self.commit(title)
        self.git("push", "-q", "origin", "master")
        self.script("loop.sh", """git -C repo commit --allow-empty -qm 'change (#5)'
git -C repo push -q origin master
""")
        result = self.run_runner(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("batch 4/5 fork PRs", result.stderr)
        self.assertIn("5 pending fork PRs", (self.root / "submitted").read_text())

    def test_already_merged_cpp_submits_early(self):
        (self.root / "repo" / "new.cxx").write_text("int a;\n")
        self.git("add", "new.cxx")
        self.commit("C++ change (#1)")
        self.git("push", "-q", "origin", "master")
        result = self.run_runner(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("include C++ (new.cxx)", (self.root / "submitted").read_text())

    def test_ready_cpp_pr_is_forwarded_without_a_fork_merge(self):
        self.commit("one normal PR (#1)")
        self.git("push", "-q", "origin", "master")
        self.script("loop.sh", 'git -C repo rev-parse HEAD > state/CPP_STOP_SHA')
        self.script("bin/gh", "echo 42")
        result = self.run_runner(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--cpp-pr\n42\n", (self.root / "submitted").read_text())

    def test_runner_retries_only_transport_failures(self):
        for number in range(1, 6):
            self.commit(f"change (#{number})")
        self.git("push", "-q", "origin", "master")
        self.script("bin/sleep", "exit 0")
        self.script("upstream.sh", """if [[ ! -f interrupted ]]; then
    touch interrupted
    exit 75
fi
echo retry >> attempts
exit 1
""")
        result = self.run_runner(0)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("retrying submission", result.stderr)
        self.assertEqual((self.root / "attempts").read_text(), "retry\n")

    def test_remote_resume_reuses_log_and_keeps_test_failures_blocking(self):
        self.commit("change (#1)")
        head, base = self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^")
        self.git("push", "-q", "origin", "master")
        branch = "lean-certificates-20000101"
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        batch = self.root / "state/upstream" / branch
        batch.mkdir(parents=True)
        (batch / "ripper.pending").write_text(f"ripper-ts {head} {base}\n")
        (batch / "verify-setup.log").write_text(f"PREVIEW {head} {base} abc1234\n")
        (self.root / "remote-verify.log").write_text(
            f"===== [01:00:00] HEAD {head}\n"
            "===== [01:00:00] Release build with Python bindings\n"
            "RESULT | Release build with Python bindings | FAIL | 1s\n"
            "===== [01:00:01] DONE\n"
        )
        shutil.copyfile(ROOT / "upstream.sh", self.root / "upstream.sh")
        for name in ("verify_summary.py", "batch_preview.sh"):
            shutil.copyfile(ROOT / "tools" / name, self.root / "tools" / name)
        self.script("bin/ssh", """case "$*" in
    *" true") ;;
    *"grep -q"*) echo done ;;
    *) echo 'unexpected remote setup or job launch' >&2; exit 1 ;;
esac
""")
        self.script("bin/scp", """if [[ "$*" == *out/verify.log* ]]; then
    cp remote-verify.log state/upstream/lean-certificates-20000101/verify.log
else
    exit 1
fi
""")
        result = subprocess.run(["bash", "upstream.sh"], cwd=self.root, env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"resuming verification of {head}", result.stderr)
        self.assertIn("verification on ripper failed: Release build", result.stderr)
        self.assertFalse((batch / "ripper.pending").exists())
        self.assertFalse((self.root / "state/UPSTREAM_PR").exists())

    def test_no_verify_runs_nothing_and_says_the_pr_ci_verifies(self):
        self.commit("change (#1)")
        self.git("push", "-q", "origin", "master")
        shutil.copyfile(ROOT / "upstream.sh", self.root / "upstream.sh")
        shutil.copyfile(ROOT / "tools" / "render_prompt.py", self.root / "tools" / "render_prompt.py")
        (self.root / "prompts").mkdir()
        shutil.copyfile(ROOT / "prompts" / "upstream_writer.md", self.root / "prompts" / "upstream_writer.md")
        for name in ("ssh", "scp"):
            self.script(f"bin/{name}", f"echo 'unexpected {name}' >&2; exit 1")
        self.script("bin/gh", """[[ "$1 $2 $3 $4" == "-R levnach/z3 pr view" ]] || { echo "unexpected gh $*" >&2; exit 1; }
echo "## levnach/z3#1: change"
""")
        self.script("bin/claude", """dir=$(grep -o '/[^ ]*/UPSTREAM_TITLE.txt' | head -n 1 | xargs dirname)
echo 'Batch title' > "$dir/UPSTREAM_TITLE.txt"
printf '## Verification\\n\\n<!-- VERIFICATION -->\\n' > "$dir/UPSTREAM_BODY.md"
echo '{"type": "result", "result": "ok"}'
""")
        result = subprocess.run(["bash", "upstream.sh", "--no-verify", "ripper is down", "--dry-run"],
                                cwd=self.root, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        batch = next((self.root / "state/upstream").iterdir())
        self.assertEqual(json.loads((batch / "VERIFY.json").read_text())["verdict"], "unverified")
        body = (batch / "PR_BODY.md").read_text()
        self.assertIn("Not verified before submission: ripper is down", body)
        self.assertIn("this PR's CI is its verification",
                      (batch / "upstream_writer.prompt.md").read_text())

    def test_squash_merged_batch_is_not_submitted_again(self):
        for n in range(1, 6):
            self.commit(f"fork change (#{n})")
        self.git("push", "-q", "origin", "master")
        self.git("checkout", "-q", "-b", "squash", "upstream/master")
        self.git("checkout", "-q", "master", "--", "changes.txt")
        self.git("commit", "-q", "-m", "batch (#100)")
        self.git("push", "-q", "upstream", "squash:master")
        self.git("checkout", "-q", "master")
        result = self.run_runner(0)
        self.assertIn("batch 0/5 fork PRs (every fork change is upstream)", result.stderr + result.stdout)
        self.assertFalse((self.root / "submitted").exists())


class SyncForkMaster(unittest.TestCase):
    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.clone), *args], text=True,
                              capture_output=True, check=True).stdout.strip()

    def commit(self, repo, path, text, title):
        (Path(repo) / path).write_text(text)
        self.git("add", "-A", cwd=repo)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", title, cwd=repo)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for name in ("upstream", "origin"):
            subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(self.root / name)], check=True)
        self.clone = self.root / "repo"
        subprocess.run(["git", "init", "-q", "-b", "master", str(self.clone)], check=True)
        self.commit(self.clone, "a.txt", "a\n", "base")
        for name in ("upstream", "origin"):
            self.git("remote", "add", name, str(self.root / name))
            self.git("push", "-q", name, "master")
        self.commit(self.clone, "b.txt", "b\n", "fork PR (#1)")
        self.commit(self.clone, "c.txt", "c\n", "fork PR (#2)")
        self.git("push", "-q", "origin", "master")
        up = self.root / "up"
        subprocess.run(["git", "clone", "-q", str(self.root / "upstream"), str(up)], check=True)
        (up / "b.txt").write_text("b\n")
        self.commit(up, "c.txt", "c\n", "batch (#100)")
        self.commit(up, "d.txt", "d\n", "upstream fix")
        self.git("push", "-q", "origin", "master", cwd=up)
        (self.root / "logs").mkdir()
        (self.root / "iter").mkdir()

    def sync(self):
        return subprocess.run(
            ["bash", "-c", 'source lib.sh; LOOP_DIR=$1; REPO_DIR=$2; ITER_DIR=$3; BASE_BRANCH=master; '
             'run_agent() { echo "AGENT $1"; }; sync_fork_master',
             "bash", str(self.root), str(self.clone), str(self.root / "iter")],
            cwd=ROOT, text=True, capture_output=True)

    def test_squash_merged_batch_resets_to_upstream_without_an_agent(self):
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("AGENT", result.stdout)
        self.assertIn("resetting it to upstream/master", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "upstream/master"))
        self.assertEqual(self.git("rev-parse", "origin/master"), self.git("rev-parse", "upstream/master"))

    def test_squash_merged_batch_resets_after_a_later_upstream_edit_of_its_files(self):
        up = self.root / "up"
        self.commit(up, "c.txt", "c2\n", "upstream edits a batch file")
        self.git("push", "-q", "origin", "master", cwd=up)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("AGENT", result.stdout)
        self.assertIn("resetting it to upstream/master", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "upstream/master"))

    def test_fork_with_its_own_change_is_still_rebased(self):
        self.commit(self.clone, "e.txt", "e\n", "fork PR (#3)")
        self.git("push", "-q", "origin", "master")
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("resetting", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD~1"), self.git("rev-parse", "upstream/master"))
        self.assertEqual(self.git("log", "-1", "--format=%s"), "fork PR (#3)")
