#!/usr/bin/env bash
# Lean certificate improvement loop.
#
# Each iteration: rebase the fork's master onto upstream master -> rank Arena gaps -> build -> test generator agent
# (commits failing tests that pin one gap; the driver checks they fail on the base build)
# -> implementer agent -> reviewer agent -> integrator agent (the driver checks the pinned tests pass)
# -> draft PR -> HTML report alongside the local gate (tests on this machine) -> ready PR
# -> squash-merge -> refresh the report in the background while the next iteration starts.
set -euo pipefail

LOOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=config.env
source "$LOOP_DIR/config.env"
# shellcheck source=lib.sh
source "$LOOP_DIR/lib.sh"

REPO_DIR="$LOOP_DIR/repo"
Z3TEST_DIR="$LOOP_DIR/z3test"
PAGES_DIR="$LOOP_DIR/pages"
STATE_DIR="$LOOP_DIR/state"
BUILD_DIR="$REPO_DIR/build"
AGENT_ALLOWED_TOOLS+=",Bash($BUILD_DIR/z3:*),Bash($BUILD_DIR/test-z3:*),Bash($REPO_DIR/scripts/check_lean.sh:*)"
export LOOP_DIR REPO_DIR Z3TEST_DIR PAGES_DIR STATE_DIR BUILD_DIR BUILD_JOBS FORK UPSTREAM BASE_BRANCH \
       LEAN_MEM_LIMIT_MB LEAN_TIME_LIMIT_MIN Z3_MEM_LIMIT_MB Z3_TIME_LIMIT_MIN PINNED_TESTS_MAX PINNED_TEST_TIMEOUT_MIN MAX_TEST_MIN \
       RULE_SUITE_MIN RULE_SUITE_RULES
mkdir -p "$STATE_DIR" "$LOOP_DIR/logs"

ITERATIONS=1
START=""
SKIP_BUILD=0
RESUME=0
STOP_ON_CPP=0
STOP_REACHED=0
while (( $# )); do
    case "$1" in
        -n|--iterations) ITERATIONS="$2"; shift 2 ;;
        --start) START="$2"; shift 2 ;;
        --skip-build) SKIP_BUILD=1; shift ;;
        --resume) RESUME=1; shift ;;   # first iteration: branch and PR text already exist; start at the push
        --stop-on-cpp) STOP_ON_CPP=1; shift ;;
        -h|--help)
            sed -n '2,9p' "$0"; echo
            echo "usage: $0 [-n ITERATIONS] [--start K] [--skip-build] [--resume] [--stop-on-cpp]"; exit 0 ;;
        *) die "unknown argument: $1" ;;
    esac
done

preflight() {
    local tool
    for tool in gh jq cmake ninja python3 curl timeout "$CLAUDE_BIN"; do
        command -v "$tool" >/dev/null || die "missing tool: $tool"
    done
    command -v elan >/dev/null || [[ -x "$HOME/.elan/bin/elan" ]] || die "elan (Lean toolchain manager) not found"
    [[ -d "$REPO_DIR/.git" ]] || die "clone the fork into $REPO_DIR first"
    [[ "$(repo_git remote get-url --push upstream)" == "DISABLED" ]] || die "upstream remote must have pushing disabled"
    [[ -d "$Z3TEST_DIR/.git" ]] || die "clone z3test into $Z3TEST_DIR first"
    local login; login=$(gh api user -q .login)
    [[ "$FORK" == "$login/"* ]] || die "gh is logged in as $login, but the fork is $FORK"
}

fail_iteration() {
    log "ITERATION $ITER FAILED: $*"
    printf '%s\n' "$*" > "$ITER_DIR/FAILED.md"
    printf '| %s | %s | failed | %s | | |\n' "$ITER" "$(date '+%Y-%m-%d %H:%M')" "$*" >> "$STATE_DIR/HISTORY.md"
    return 1
}

run_iteration() {
    ITER="$1"
    ITER_ID=$(printf 'iter-%03d' "$ITER")
    ITER_DIR="$STATE_DIR/$ITER_ID"
    ITER_LOG="$ITER_DIR/iteration.log"
    BRANCH="$BRANCH_PREFIX-$ITER"
    mkdir -p "$ITER_DIR"
    export ITER ITER_ID ITER_DIR BRANCH
    log "=== iteration $ITER: branch $BRANCH ==="
    publish_dashboard

    if (( RESUME )) && [[ "$ITER" == "$START" ]]; then
        # Resume an iteration whose agents finished but whose push or PR failed.
        [[ -s "$ITER_DIR/PR_TITLE.txt" && -s "$ITER_DIR/PR_BODY.md" ]] || die "cannot resume iteration $ITER: no PR title/body in $ITER_DIR"
        repo_git checkout -q "$BRANCH"
        [[ -z "$(repo_git status --porcelain)" ]] || die "cannot resume iteration $ITER: $REPO_DIR has uncommitted changes"
        log "resuming iteration $ITER at the push step: $(repo_git rev-list --count "$BASE_BRANCH..HEAD") commit(s) on $BRANCH"
    else
    PR_FOCUS=$(next_pr_focus) \
        || { fail_iteration "could not determine PR focus from HISTORY.md"; return 1; }
    export PR_FOCUS
    log "PR focus: $PR_FOCUS"
    sync_fork_master
    BASE_SHA=$(repo_git rev-parse "$BASE_BRANCH") \
        || { fail_iteration "could not resolve the synced fork base"; return 1; }
    if ! repo_git show "$BASE_SHA:lean/arena/results.json" | \
        python3 "$LOOP_DIR/tools/arena_priorities.py" > "$ITER_DIR/RULE_PRIORITIES.md" 2>> "$ITER_LOG"; then
        fail_iteration "could not analyze Lean Arena results at $BASE_SHA (see $ITER_LOG)"; return 1
    fi
    if ! repo_git show "$BASE_SHA:lean/arena/results.json" | \
        rule_suites rank "$STATE_DIR" > "$ITER_DIR/RULE_SUITES.md" 2>> "$ITER_LOG"; then
        fail_iteration "could not rank the rule suites at $BASE_SHA (see $ITER_DIR/RULE_SUITES.md)"; return 1
    fi
    git -C "$Z3TEST_DIR" pull -q --ff-only || log "warning: z3test update failed"
    (( SKIP_BUILD )) || build_z3

    repo_git checkout -q -B "$BRANCH" "$BASE_BRANCH"
    PREVIOUS_SUMMARIES=$(ls "$STATE_DIR"/iter-*/CHANGE_SUMMARY.md 2>/dev/null | grep -v "/$ITER_ID/" | tr '\n' ' ' || true)
    PREVIOUS_SUMMARIES=${PREVIOUS_SUMMARIES:-"(none; this is the first iteration)"}
    # An interrupted attempt (for example after a reboot) can leave a hand-written
    # ITER_DIR/RESUME_NOTE.md pointing the implementer at its saved patch and transcript.
    RETRY_NOTE=""
    [[ -s "$ITER_DIR/RESUME_NOTE.md" ]] && RETRY_NOTE=$(cat "$ITER_DIR/RESUME_NOTE.md") && log "implementer gets $ITER_DIR/RESUME_NOTE.md"
    export BASE_SHA PREVIOUS_SUMMARIES RETRY_NOTE

    # 1. Pin one gap with failing tests. The driver accepts the round only when the generator
    # changed nothing but tests and every test it lists fails on the base build.
    local attempt reason=""
    TEST_RETRY_NOTE=""
    rm -f "$ITER_DIR/TESTS.md" "$ITER_DIR/PINNED_TESTS.txt" "$ITER_DIR/PINNED_TESTS.accepted.txt" "$ITER_DIR/SUITE_EXHAUSTED.txt"
    for attempt in 1 2; do
        export TEST_RETRY_NOTE
        run_agent test_generator || log "test generator exited with an error; checking what it produced"
        commit_leftovers "test generator"
        reason=$(validate_test_generator) && break
        log "test generator attempt $attempt rejected: $reason"
        mv "$ITER_DIR/test_generator.stream.log" "$ITER_DIR/test_generator.attempt$attempt.stream.log" 2>/dev/null || true
        repo_git reset -q --hard "$BASE_SHA"
        rm -f "$ITER_DIR/TESTS.md" "$ITER_DIR/PINNED_TESTS.txt" "$ITER_DIR/PINNED_TESTS.accepted.txt" "$ITER_DIR/SUITE_EXHAUSTED.txt"
        (( attempt == 2 )) && { fail_iteration "test generator rejected twice: $reason"; return 1; }
        TEST_RETRY_NOTE="NOTE: the driver rejected a previous attempt of this iteration: $reason. Its transcript is $ITER_DIR/test_generator.attempt$attempt.stream.log and the branch was reset to $BASE_SHA."
    done
    TESTS_SHA=$(repo_git rev-parse HEAD)
    export TESTS_SHA
    log "pinned $(wc -l < "$ITER_DIR/PINNED_TESTS.accepted.txt" | tr -d ' ') test(s) at $(repo_git rev-parse --short HEAD): $(head -n 1 "$ITER_DIR/TESTS.md")"

    # 2. Implement.
    run_agent implementer || log "implementer exited with an error; checking what it produced"
    commit_leftovers implementer
    if [[ "$(repo_git rev-parse HEAD)" == "$TESTS_SHA" || ! -s "$ITER_DIR/CHANGE_SUMMARY.md" ]]; then
        log "implementer produced no commits or no summary; retrying once"
        RETRY_NOTE="NOTE: a previous attempt of this iteration ended without commits or without CHANGE_SUMMARY.md (its transcript is $ITER_DIR/implementer.attempt1.stream.log). Pick something you can finish, and make sure to commit and to write the summary."
        export RETRY_NOTE
        mv "$ITER_DIR/implementer.stream.log" "$ITER_DIR/implementer.attempt1.stream.log" 2>/dev/null || true
        run_agent implementer || true
        commit_leftovers implementer
        [[ "$(repo_git rev-parse HEAD)" != "$TESTS_SHA" && -s "$ITER_DIR/CHANGE_SUMMARY.md" ]] \
            || { fail_iteration "implementer produced nothing twice"; return 1; }
    fi
    log "change: $(repo_git rev-list --count "$BASE_SHA..HEAD") commit(s), $(repo_git diff --shortstat "$BASE_SHA" HEAD)"

    # 3. Review (read-only; anything it changes is reverted).
    local pre_review; pre_review=$(repo_git rev-parse HEAD)
    run_agent reviewer || log "reviewer exited with an error"
    if [[ "$(repo_git rev-parse HEAD)" != "$pre_review" || -n "$(repo_git status --porcelain)" ]]; then
        log "warning: reviewer modified the repository; reverting"
        repo_git reset -q --hard "$pre_review"
    fi
    if ! grep -q '^VERDICT:' "$ITER_DIR/REVIEW.md" 2>/dev/null; then
        log "warning: reviewer wrote no verdict; recording that for the integrator"
        printf 'VERDICT: REQUEST_CHANGES\n\n## Summary\nThe reviewer produced no usable review file; its final message follows.\n\n%s\n' \
            "$(cat "$ITER_DIR/reviewer.result.md" 2>/dev/null)" > "$ITER_DIR/REVIEW.md"
    fi
    log "review: $(head -n 1 "$ITER_DIR/REVIEW.md")"

    # 4. Integrate: resolve review findings, prepare PR text.
    run_agent integrator || log "integrator exited with an error"
    commit_leftovers integrator
    if [[ -f "$ITER_DIR/ABORT.md" ]]; then
        fail_iteration "integrator aborted: $(head -n 3 "$ITER_DIR/ABORT.md" | tr '\n' ' ')"; return 1
    fi
    [[ -s "$ITER_DIR/PR_TITLE.txt" && -s "$ITER_DIR/PR_BODY.md" ]] || { fail_iteration "integrator wrote no PR title/body"; return 1; }

    # 5. The fix must turn every pinned test green (rebuild first if the change touches the build).
    if repo_git diff --name-only "$BASE_SHA" HEAD | grep -Eq '^(src/|cmake/|scripts/[^/]*\.py$)|(^|/)CMakeLists\.txt$|\.cmake$'; then
        cmake --build "$BUILD_DIR" --parallel "$BUILD_JOBS" >> "$ITER_DIR/build.log" 2>&1 \
            || { fail_iteration "z3 build failed after the integrator (see $ITER_DIR/build.log)"; return 1; }
    fi
    check_pinned_tests pass head \
        || { fail_iteration "pinned tests do not all pass after the integrator (see $ITER_DIR/PINNED_head.md)"; return 1; }
    fi  # resume
    PR_TITLE=$(head -n 1 "$ITER_DIR/PR_TITLE.txt")

    # 6. Pull request on the fork (driver only). Note: `set -e` is off inside this function
    # (it is called with `||`), so every remote step checks its own result.
    local try
    for try in 1 2 3; do
        repo_git push -q -u origin "$BRANCH" --force-with-lease && break
        log "push of $BRANCH failed (attempt $try)"; (( try < 3 )) && sleep 30
    done
    [[ "$(repo_git rev-parse HEAD)" == "$(repo_git ls-remote origin "refs/heads/$BRANCH" | cut -f1)" ]] \
        || { fail_iteration "could not push $BRANCH to the fork"; return 1; }
    open_draft_pr || { fail_iteration "could not open a draft PR for $BRANCH"; return 1; }
    local cpp_files=""
    if (( STOP_ON_CPP )); then
        cpp_files=$(cpp_changed_files "origin/$BASE_BRANCH...HEAD") \
            || { fail_iteration "could not check fork PR for C++ changes"; return 1; }
    fi
    if [[ -n "$cpp_files" ]]; then
        finish_pr_with_report || { fail_iteration "could not publish PR and HTML report for $BRANCH; any draft is left for retry with --resume"; return 1; }
        repo_git rev-parse HEAD > "$STATE_DIR/CPP_STOP_SHA"
        printf '| %s | %s | [#%s](%s) %s | not merged | stopped at C++ PR | %s |\n' \
            "$ITER" "$(date '+%Y-%m-%d %H:%M')" "$PR_NUMBER" "$PR_URL" "$PR_TITLE" "$REPORT_URL" >> "$STATE_DIR/HISTORY.md"
        STOP_REACHED=1
        return 0
    fi

    # 7. Local gate, alongside the HTML report. The fork runs no GitHub workflows, so the tests on
    # this machine decide the merge; upstream.sh verifies the whole batch before it goes upstream
    # (upstream.sh). The gate and the reporter both only read the checkout and write under
    # ITER_DIR, so they run at the same time. The PR becomes ready once its report is published,
    # and the merge waits for the gate.
    local gate_pid gate_rc=0
    log "running the local gate alongside the HTML report"
    ( run_local_gate ) & gate_pid=$!
    if ! finish_pr_with_report; then
        wait "$gate_pid" || true
        fail_iteration "could not publish PR and HTML report for $BRANCH; any draft is left for retry with --resume"; return 1
    fi
    wait "$gate_pid" || gate_rc=$?
    if (( gate_rc != 0 )); then
        ghf pr comment "$PR_NUMBER" --body-file "$ITER_DIR/LOCAL_GATE.md" >/dev/null || true
        fail_iteration "local gate failed for PR #$PR_NUMBER (see $ITER_DIR/local-gate.log); PR left open"; return 1
    fi
    log "local gate passed for PR #$PR_NUMBER (log: $ITER_DIR/local-gate.log)"
    ghf pr comment "$PR_NUMBER" --body-file "$ITER_DIR/LOCAL_GATE.md" >/dev/null || true

    # 8. Merge (driver only).
    ghf pr merge "$PR_NUMBER" --squash --delete-branch --subject "$PR_TITLE (#$PR_NUMBER)" --body-file "$ITER_DIR/PR_BODY.md" \
        || { fail_iteration "merge of PR #$PR_NUMBER failed"; return 1; }
    sleep 5
    MERGE_SHA=$(ghf pr view "$PR_NUMBER" --json mergeCommit -q .mergeCommit.oid)
    MERGE_DATE=$(ghf pr view "$PR_NUMBER" --json mergedAt -q .mergedAt)
    export MERGE_SHA MERGE_DATE
    repo_git fetch -q origin "$BASE_BRANCH"
    repo_git checkout -q -f "$BASE_BRANCH"
    repo_git reset -q --hard "origin/$BASE_BRANCH"
    log "merged PR #$PR_NUMBER as $MERGE_SHA"

    # 9. Report page: refreshed in the background (worktree of the merge commit, cloned build)
    # while the next iteration starts. The background job logs the final "iteration done" line.
    REPORT_URL="$PAGES_URL/reports/pr-$PR_NUMBER.html"
    export REPORT_URL
    printf '| %s | %s | [#%s](%s) %s | %s | %s | %s |\n' \
        "$ITER" "$(date '+%Y-%m-%d %H:%M')" "$PR_NUMBER" "$PR_URL" "$PR_TITLE" "$MERGE_SHA" \
        "local gate" "$REPORT_URL" >> "$STATE_DIR/HISTORY.md"
    if [[ "${REPORTER_ENABLED:-1}" == 1 ]]; then
        refresh_merged_report_async
        log "=== iteration $ITER merged PR #$PR_NUMBER; the report at $REPORT_URL is being refreshed in the background ==="
    else  # the page is the PR description: cheap, so it is refreshed here
        { generate_report && publish_report "$PR_NUMBER"; } \
            || log "could not refresh the report page of merged PR #$PR_NUMBER; the pre-merge page stays at $REPORT_URL"
        log "=== iteration $ITER done: PR #$PR_NUMBER merged, report $REPORT_URL ==="
    fi
    publish_dashboard
}

main() {
    preflight
    start_watchdog
    ITER_DIR="$STATE_DIR/setup"; mkdir -p "$ITER_DIR"; ITER_LOG="$ITER_DIR/setup.log"
    ensure_pages
    [[ -f "$STATE_DIR/HISTORY.md" ]] || printf '# Loop history\n\n| iteration | finished | PR | merge | CI | report |\n| --- | --- | --- | --- | --- | --- |\n' > "$STATE_DIR/HISTORY.md"
    if [[ -z "$START" ]]; then
        local last
        last=$(ls -d "$STATE_DIR"/iter-* 2>/dev/null | sed 's/.*iter-0*//' | sort -n | tail -n 1 || true)
        START=$(( ${last:-0} + 1 ))
        # An iteration whose implementer never finished (interrupted, or failed) keeps its number.
        if [[ -n "$last" && ! -s "$(printf '%s/iter-%03d' "$STATE_DIR" "$last")/CHANGE_SUMMARY.md" ]]; then
            START=$last
        fi
    fi
    local i
    for (( i = START; i < START + ITERATIONS; i++ )); do
        run_iteration "$i" || die "stopping after a failed iteration $i"
        if (( STOP_REACHED )); then
            log "stopped at C++ PR $PR_URL with HTML report $REPORT_URL"
            return 0
        fi
    done
    log "all $ITERATIONS iteration(s) completed; history in $STATE_DIR/HISTORY.md"
}

main "$@"
