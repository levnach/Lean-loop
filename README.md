# Lean certificate improvement loop

An unattended loop that improves Z3's native proof certificates and their Lean
verification in the fork `levnach/z3`, one pull request per iteration.

Completed loop PRs rotate through three focuses: `coverage` (close a gap),
`suite` (fill rule directories with tests) and `scale` (efficiency). `next_pr_focus`
counts distinct fork PRs in `state/HISTORY.md`, including ready C++ stops,
not failures, retries or upstream batches. On `scale` rounds the generator
finds a slow `z3test/regressions/smtlib-sample` benchmark, measures the
bottleneck and pins a deterministic cost bound on a reduced example.
The implementer repeats the measurement under the same limits, updates
`state/SCALE.md` and reports before/after results for the PR. `coverage`
rounds prioritize inference-rule coverage in `z3check`.

On `suite` rounds the generator takes up to `RULE_SUITE_RULES` rules from
`state/iter-NNN/RULE_SUITES.md` and brings each rule's directory,
`lean/python/data/arena/rules/SLUG/`, to at least `RULE_SUITE_MIN` small
formulas, one per code path that emits the rule. `tools/rule_suites.py`
ranks the rules and checks the round. The new tests must pass on the base
build; a test of an unsupported rule records the gap. A rule with fewer
paths is listed with a reason in `SUITE_EXHAUSTED.txt`. The published page
`lean-arena/tests.html` (`tools/make_rule_tests.py`) shows every test with
its formula and a link. The reasons are in `unit-test-approach.md`.

## One iteration

1. **Rebase.** The fork's `master` is reset to the fork, rebased onto
   `Z3Prover/z3` `master`, and force-pushed (so the fork is always upstream
   plus the loop's merged PRs). Conflicts go to the `rebaser` agent.
2. **Prioritize and build.** Rank the synced fork's recorded
   `lean/arena/results.json` into `state/iter-NNN/RULE_PRIORITIES.md`.
   Since 2026-12-21 only the compiled Lean checker `z3check` is targeted; the
   Python scripts route is frozen on the way to its removal. Soundness defects
   come first, then parity gaps (classes the scripts accept and `z3check`
   does not), other `z3check` gaps, and `z3check` rules without a case.
   Since 2026-12-29 the legacy proof rules, which `z3check` does not read yet,
   are ranked as gaps too, in stages.
   The test generator reproduces the selected gap on the base build before
   pinning it. Incremental Release build of z3 with Python bindings in
   `repo/build`, plus the Lean project (`scripts/check_lean.sh`); z3test is
   updated.
3. **Test generator agent** picks one gap (guided by `doc/lean-proof-plan.md`,
   `state/BACKLOG.md`, `state/SCALE.md`, and the current focus in its prompt),
   commits only tests that pin it (`lean/python/test_*.py`,
   `lean/python/data/`, `lean_test_support.py`, `scripts/tests/`), and
   writes `TESTS.md` and `PINNED_TESTS.txt` (at most `PINNED_TESTS_MAX` unittest
   ids). The driver accepts the round only if nothing else changed and every
   listed test fails or times out on the base build (`PINNED_base.md`, logs in
   `pinned-base/`); otherwise it resets the branch and retries once.
4. **Implementer agent** makes the pinned tests pass with the smallest sound
   change (it may fix a wrong pinned test in place, never rename, drop, or
   loosen one), commits on `loop/iter-N`, and writes `CHANGE_SUMMARY.md`.
5. **Reviewer agent** reviews the diff read-only (soundness of the trust
   boundary first) and writes `REVIEW.md` with a verdict. Any repository
   change it makes is reverted.
6. **Integrator agent** judges both the change and the review, fixes what the
   review found, re-verifies, and writes `PR_TITLE.txt` and `PR_BODY.md`
   (or `ABORT.md`). The driver then reruns every pinned test (slow tests
   enabled; `PINNED_head.md`) and fails the iteration unless each passes.
7. **Driver and report.** Prepare an HTML copy of the PR description before
   creating a draft. Once GitHub assigns its number, the reporter writes the
   high-level report while the gate (step 8) already runs. Publish
   `reports/pr-N.html` on `gh-pages`, wait until the exact HTML is live, and
   add its links to the PR description before marking the draft ready.
   Publication failure leaves the draft for `--resume`. Open reports must not
   claim a merge or completed CI. Only the driver pushes, opens, edits,
   merges, or comments. Commits to `gh-pages` take the `pages.lock` directory
   lock, since a background report refresh (step 10) may share the worktree.
8. **Local gate.** The fork runs no GitHub workflows (Actions are disabled
   there), so every loop PR is gated on this machine: the Lean script tests
   (`scripts/tests/test_*lean*.py`), the
   Python example tests and their slow tier (every test decorated with
   `lean_test_support.slow`, found by `tools/slow_tests.py`; its own timeout,
   `LOCAL_GATE_SLOW_TIMEOUT_MIN`), a check that no single test took longer
   than `MAX_TEST_MIN` (10) minutes (`tools/test_durations.py` over the
   `--durations 0` output), the z3test proof script tests, and the Lean-certified
   Boolean and QF_LRA matrices, after a z3 rebuild when the change touches
   build inputs (`state/iter-NNN/LOCAL_GATE.md`, also posted as a PR comment).
   The gate runs in the background while the reporter works; the merge waits
   for both. A failed gate leaves the PR open and stops the loop. Each batch
   is verified before it goes upstream (below), and upstream CI runs
   on that pull request. With `--stop-on-cpp` (the runners pass it) a PR that
   changes C++ is not merged here: it is left ready on the fork and goes
   upstream with the batch. Without the flag it merges on the local gate,
   which runs no C++ unit tests.
9. **Merge.** Squash merge into the fork's `master`.
10. **Refresh report.** Update the same HTML page after merge with the actual
   merge and verification results. This runs in the background so that the
   next iteration starts right after the merge: the reporter works in a
   detached worktree of the merge commit under `work/report-pr-N` with a
   copy-on-write clone of the build directory, and logs to the iteration log.
   A failed refresh leaves the pre-merge page in place and writes
   `state/iter-NNN/REPORT_REFRESH_FAILED.md`; `report-refresh.pid` names the
   job while it runs. Reports live at
   `https://levnach.github.io/z3/reports/pr-N.html`, with an index at `/`.
   Corresponding upstream reports use `reports/upstream/pr-N.html`.

## Dashboard

`https://levnach.github.io/z3/dashboard.html` is one short page:
- one status line: is the loop running, loop PRs merged, the last upstream batch;
- the supported logics, per pipeline;
- coverage by inference rule, not by benchmark: per group of the Lean Arena's catalog of Z3's
  inference rules (`LeanArena.md` on the fork), how many rules have a unit test of their own,
  how many unit tests there are, and how many rules the tactic pipeline and the verified checker
  accept, with the rules that have no unit test yet and the unit tests that fail their
  expectations. On the fork the tests are data, apart from the code that runs them: the
  catalog is `lean/python/data/arena/catalog.json`, and each unit test is a directory
  `lean/python/data/arena/rules/SLUG/TEST/` holding `input.smt2` (a standalone unsat input
  that makes Z3 use the rule) and `test.json` (the rule, and the status each class of its
  steps must reach per route). The test generator pins a gap by adding such a directory or an
  `ACCEPT` expectation; the pinned id is
  `test_proof_to_lean_arena.TestLeanArena.test_SLUG__TEST`;
- each pipeline (the tactic pipeline, the verified checker): what it does.

`tools/make_dashboard.py` builds the page without `gh`, from `lean/arena/results.json` of the
fork's `master` in `repo/` (`ARENA_REF`, default `origin/master`). The logic list and the
pipeline descriptions are constants at the top of the script; edit them when a pipeline gains a
logic. `tools/publish_dashboard.sh` fetches the fork, copies the Lean Arena page
(`doc/lean-arena/progress.html`) to `lean-arena/progress.html`, and
pushes it to gh-pages under the pages lock. `loop.sh` (iteration start and merge), `upstream.sh`
(verification start and exit) and the runner (exit) call it in the background, so the page
follows the loop without delaying it. Run it by hand after pushing new arena results to the fork.
`tools/publish_dashboard.sh --local` only rewrites `pages/dashboard.html`, for viewing without
the 10 to 25 minutes GitHub Pages takes to publish.

## Upstream batches

`run_until_upstream.sh` runs iterations one at a time and submits the fork's
work to `Z3Prover/z3` as one pull request (`upstream.sh`) when an iteration
stops at a ready C++ PR (left unmerged on the fork; the batch is the fork's
`master` plus that PR's commits), or when the fork's `master` carries
`UPSTREAM_BATCH_MAX` (5) distinct fork PRs not yet upstream. The count uses
the PR numbers on first-parent squash commits, not the total number of
commits. A ready C++ PR or a C++ change already in the pending fork batch
triggers submission immediately, even below five.

1. **Batch branch** `lean-certificates-YYYYMMDD` on the fork, checked to
   merge with upstream `master` without conflicts.
2. **Verification** (`tools/verify_batch.sh`, in a fresh clone
   `lean-batch-YYYYMMDD` holding upstream `master` merged with the branch,
   prepared by `tools/batch_preview.sh`, and a fresh z3test). Where it runs is
   `VERIFY_ON` in `config.env`: `ripper` (default; `~/dev/`, over ssh) or
   `local` (this machine, under `work/`, while the loop is stopped, with the
   watchdog up; for when ripper is unreachable). It runs a Release build, `test-z3`, the certificate and
   z3test proof tests, `scripts/tests`, the Lean matrices, the Lean
   reconstruction suite and its slow tier (found by parsing the tests), and
   the SMT2 regressions. On ripper the reconstruction modules run on
   `LEAN_VERIFY_WORKERS` (3) processes, balanced by the previous run's test
   times; every other Lean-using command runs one at a time. The slow tier
   is skipped (`VERIFY_SLOW_TIER=auto`) when the batch has no C++, upstream
   changed no code under `src/`, `lean/`, `scripts/` or CMake since the
   batch's base, and no file changed on both sides; each merged fork PR
   already passed it on the local gate. With `ripper`,
   ripper is woken if it does not answer. `tools/verify_summary.py` turns the log into the
   PR's table: a test that fails is rerun alone once; failures known from
   upstream are accepted with a note; anything else stops the batch.
   After a ripper connection interruption, the upstream runner retries up
   to five times. It reuses the remote job and logs only when the fork
   batch and upstream revisions still match. A real verification failure
   still blocks submission.
   If ripper does not answer even after waking, `VERIFY_FALLBACK` decides
   (2026-12-21): `actions` (default) runs upstream's own `VERIFY_WORKFLOWS`
   (`ci.yml`, `lean-proofs.yml`) by GitHub Actions on the fork, on the merge
   preview pushed as `verify/BRANCH`. `tools/actions_verify.py` enables
   Actions only for that run, disables every other workflow first, and
   disables Actions again. A job that also failed in upstream's latest
   `master` run of the workflow is accepted with a note. Actions do not run
   the slow tier. `VERIFY_ON=actions` uses this route without trying ripper.
3. **Description** by the `upstream_writer` agent, in the style of the
   previous one; the driver inserts the verification table.
4. **Pull request** from the fork's branch to `Z3Prover/z3`, recorded in
   `state/UPSTREAM_PR` and `state/HISTORY.md`; the runner then stops.

On the next start, the runner checks that pull request: while it is open it
does not start; once merged it closes the fork's C++ PR as superseded,
records the merge, and continues (the next rebase drops the squashed
commits). Batch artifacts: `state/upstream/<branch>/` (verification log and
table, fork PR texts, description, `upstream.log`); runner log
`logs/run_until_upstream.log`, batch output `logs/upstream.out`.
`./upstream.sh --dry-run` runs a batch without pushing it or opening the PR.
`./upstream.sh --no-verify TEXT` (only on the user's request, 2026-12-22) skips
step 2's verification: `VERIFY.json` has verdict `unverified`, `VERIFY.md`
gives TEXT as the reason, and the description says that the PR's own CI is
its verification.

## Running

    ./loop.sh -n 2            # two iterations (two PRs)
    ./loop.sh --start 5 -n 1  # explicit iteration number
    ./loop.sh --skip-build    # reuse the existing build
    nohup caffeinate -is ./run_until_upstream.sh >> logs/run_until_upstream.console.out 2>&1 &
                              # iterate; open the upstream PR at C++ or 5 fork PRs
    ./upstream.sh --dry-run   # verify and describe the current batch, no PR
    ./run_until_cpp.sh        # (older) stop at a ready C++ PR, open nothing upstream
    tools/publish_dashboard.sh  # refresh the dashboard (--local: only pages/dashboard.html)
    ./loop.sh --start 5 --resume --stop-on-cpp  # retry publication, reusing a draft

Loop helper tests: `python3 -m unittest discover -s tests`.

An interrupted iteration (reboot, kill) can be continued: save the clone's
diff as a patch under `state/iter-NNN/`, write `state/iter-NNN/RESUME_NOTE.md`
describing it, and start the loop at that iteration; the note is rendered
into the implementer prompt (the test generator still runs first).

Logs: `logs/loop.log` (everything), `state/iter-NNN/iteration.log`
(per iteration), `state/iter-NNN/<role>.stream.log` (agent transcripts).
Results: `state/HISTORY.md`, `state/BACKLOG.md`, `state/iter-NNN/*`.

## Safety

- Sub-agents run headless with an explicit tool allowlist
  (`AGENT_ALLOWED_TOOLS` in `config.env`): git without push, python3, cmake,
  ninja, Lean tools, read-only `gh` queries, text utilities.
- The clone's `upstream` remote has pushing disabled; nothing in the loop
  pushes to `Z3Prover/z3`. The only write there is `upstream.sh` opening one
  pull request per batch from the fork's branch, after its verification
  passed; the agents cannot open pull requests.
- The agents never see `--dangerously-skip-permissions`.
- `tools/watchdog.py` kills orphaned, oversized, or overdue `lean` and loop-built
  `z3` processes (limits in `config.env`, kills in `state/watchdog.log`); it
  outlives `loop.sh` until no loop script or watched process remains.

## Layout

    config.env   settings (fork, timeouts, watchdog limits, allowlist)
    loop.sh      driver
    run_until_upstream.sh  runner: iterations, then an upstream batch
    upstream.sh  one upstream batch: branch, verification, PR
    lib.sh       helpers (agents, rebase, build, local gate, pages)
    prompts/     one prompt per role: test_generator, implementer, reviewer, integrator,
                 reporter, rebaser, upstream_writer
    tools/       prompt rendering, CI status, report rendering/linking, site index,
                 process watchdog
    tests/       report rendering and draft-publication flow regressions
    repo/        clone of the fork (origin) with upstream push-disabled
    z3test/      shallow clone of Z3Prover/z3test
    pages/       worktree of the gh-pages branch
    state/       per-iteration artifacts and the loop history
