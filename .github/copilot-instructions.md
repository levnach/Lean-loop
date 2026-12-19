# Copilot instructions for lean-loop

This repository is the driver of an unattended loop that improves Z3's native proof certificates
and their Lean verification in the fork `levnach/z3`, one pull request per iteration. It contains
no Z3 or Lean code itself: that lives in the fork, cloned into `repo/` (git-ignored, like
`z3test/`, `pages/`, `state/`, `logs/`, `work/`). `README.md` is the authoritative description
of the flow; keep it in sync when behaviour changes.

## Commands

    python3 -m unittest discover -s tests                     # all loop helper tests
    python3 -m unittest tests.test_make_dashboard              # one module
    python3 -m unittest tests.test_make_dashboard.Dashboard.test_empty_loop_directory  # one test

    ./loop.sh -n 1 [--start K] [--skip-build] [--resume] [--stop-on-cpp]
    nohup caffeinate -is ./run_until_upstream.sh >> logs/run_until_upstream.console.out 2>&1 &
    ./upstream.sh --dry-run          # verify and describe the current batch, open nothing
    tools/publish_dashboard.sh       # rebuild and push the dashboard (--local: only pages/dashboard.html)

There is no build step or linter for this repository. The tests need no network and no `gh`:
they run the shell and Python tools as subprocesses in temporary directories and put a fake `gh`
first on `PATH` (see `tests/test_make_dashboard.py`, `tests/test_reports.py`).

## Architecture

- **Driver vs agents.** `loop.sh` (sourcing `config.env` and `lib.sh`) runs one iteration as a
  sequence of headless `claude` agents: `test_generator` -> `implementer` -> `reviewer` ->
  `integrator` (plus `rebaser`, `reporter`, `upstream_writer`). Agents work only inside `repo/`
  with the tool allowlist `AGENT_ALLOWED_TOOLS` in `config.env` (no push, no PR creation or
  merge). Only the driver pushes, opens, edits, merges, or comments on GitHub. Keep it that way
  when adding features.
- **Prompts.** `prompts/<role>.md` are templates rendered by `tools/render_prompt.py`, which
  replaces `{{NAME}}` with environment variable `NAME` and fails on any missing one. A new
  placeholder therefore needs the variable exported by `loop.sh`/`lib.sh` before `run_agent`.
- **Driver checks, not agent promises.** The driver validates each stage itself: the test
  generator may only change test paths in the fork (`lib.sh validate_test_generator`), every
  pinned test in `PINNED_TESTS.txt` must fail on the base build and pass after the integrator
  (`check_pinned_tests`), a reviewer's changes are reverted, and the local gate
  (`run_local_gate`) decides the merge because the fork runs no GitHub Actions.
- **State.** Each iteration writes `state/iter-NNN/` (prompts, `*.stream.log` transcripts,
  `TESTS.md`, `CHANGE_SUMMARY.md`, `REVIEW.md`, `PR_TITLE.txt`, `PR_BODY.md`, `LOCAL_GATE.md`,
  `FAILED.md`); `state/HISTORY.md` is the table of all iterations. Upstream batches live in
  `state/upstream/<branch>/`.
- **Upstream batches.** `run_until_upstream.sh` iterates, then `upstream.sh` builds a batch
  branch, verifies it (`tools/verify_batch.sh`, on `ripper` or locally per `VERIFY_ON`,
  summarized by `tools/verify_summary.py`), and opens one PR on `Z3Prover/z3`. The `upstream`
  remote in `repo/` must have push URL `DISABLED` (`preflight` checks it).
- **Pages.** `pages/` is a worktree of the fork's `gh-pages`. PR reports are
  `reports/pr-N.html` (upstream: `reports/upstream/pr-N.html`); the dashboard is
  `dashboard.html`, built by `tools/make_dashboard.py` from the fork's
  `lean/arena/results.json` (`ARENA_REF`, default `origin/master`). Every gh-pages commit takes
  the `pages.lock` directory lock (`lib.sh pages_lock`), because background report refreshes
  share the worktree.

## Conventions

- **Lean coverage is measured per inference rule, not per benchmark.** The fork's Lean Arena
  (`LeanArena.md`) keeps its tests as data apart from the runner (`lean/python/lean_arena.py`,
  `lean/python/test_proof_to_lean_arena.py`): the rule catalog is
  `lean/python/data/arena/catalog.json`, and each unit test is a directory
  `lean/python/data/arena/rules/<slug>/<test>/` with `input.smt2` (standalone unsat input that
  makes Z3 use the rule) and `test.json` (`rule`, `description`, `expect: {route: {class:
  ACCEPT|PARTIAL}}`). A rule with no test directory is NO CASE (a gap). Gaps are pinned by data
  (an `ACCEPT` expectation); the unittest id is `TestLeanArena.test_<slug>__<test>`. The
  dashboard and the test generator's focus are both driven by this catalog.
- **Reports before ready.** A loop PR stays a draft until its numbered HTML report is live on
  gh-pages and linked in the PR description; a publication failure leaves the draft for
  `./loop.sh --start N --resume`. Open reports must not claim a merge or completed CI.
- **Error handling in `run_iteration`.** It is called with `||`, so `set -e` is off inside it:
  every remote or fallible step checks its own result and ends with `fail_iteration "..."; return 1`.
- **Resource limits are hard rules.** No test may run longer than `MAX_TEST_MIN` (10) minutes;
  at most one Lean-using command at a time on this machine (batch verification on `ripper` runs the
  reconstruction modules on `LEAN_VERIFY_WORKERS` processes since 2026-12-18); processes started under a deadline must run in their
  own session and be killed as a group. `tools/watchdog.py` enforces the memory and time limits
  in `config.env`. Do not raise limits to make something pass.
- **`config.env` comments record dated user decisions** (for example `REPORTER_ENABLED=0` since
  2026-12-14, `MAX_TEST_MIN` since 2026-12-07) and the incidents behind the watchdog limits.
  Preserve this rationale and add a dated note when changing a setting.
- **Docs style.** README and prompts use short factual sentences that name the exact file,
  variable, or function involved; follow that when updating them.
