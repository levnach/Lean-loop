# shellcheck shell=bash
# Helper functions for loop.sh. Requires LOOP_DIR and config.env to be loaded.

log() {
    local line
    line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    printf '%s\n' "$line" >> "$LOOP_DIR/logs/loop.log"
    [[ -n "${ITER_LOG:-}" ]] && printf '%s\n' "$line" >> "$ITER_LOG"
    printf '%s\n' "$line" >&2
}

die() { log "FATAL: $*"; exit 1; }

# publish_dashboard [PID...]: refresh the status page (tools/publish_dashboard.sh) in the
# background; it never fails or delays the caller. The PIDs are processes about to exit (an EXIT
# trap), which the page must not show as running.
publish_dashboard() {
    ( DASHBOARD_IGNORE_PIDS="$*" "$LOOP_DIR/tools/publish_dashboard.sh" >/dev/null 2>&1 & ) || true
}

# gh against the fork, run outside the clone so that gh never touches local branches.
ghf() { (cd "$LOOP_DIR" && gh -R "$FORK" "$@"); }
ghp() { (cd "$LOOP_DIR" && gh -R "${PR_REPO:-$FORK}" "$@"); }

repo_git() { git -C "$REPO_DIR" "$@"; }

# Count completed fork PRs, including ready C++ stops, across upstream batches.
next_pr_focus() {
    awk -F'|' -v prefix="https://github.com/$FORK/pull/" '
        $2 ~ /^ *[0-9]+ *$/ && index($4, prefix) {
            number = substr($4, index($4, prefix) + length(prefix))
            sub(/[^0-9].*/, "", number)
            if (number != "" && !seen[number]++) count++
        }
        END { split("coverage suite scale", focus, " "); print focus[count % 3 + 1] }
    ' "$STATE_DIR/HISTORY.md"
}

# The loop squash-merges fork PRs with a trailing "(#NUMBER)" in their subject.
fork_batch_prs() {
    repo_git log --first-parent --reverse --format=%s "$1" |
        sed -nE 's/.*\(#([0-9]+)\)$/\1/p' | awk '!seen[$0]++'
}

# True when every change on REF is already upstream, for example after its batch was merged as one
# squash commit: merging REF into that squash commit yields the squash commit's own tree. Every
# first-parent upstream commit since the merge base is tried, not only the tip, because later
# upstream commits may edit the batch's files and make the merge with the tip conflict.
fork_merged_upstream() {  # ref
    local base commit merged
    base=$(repo_git merge-base "upstream/$BASE_BRANCH" "$1") || return 1
    for commit in "upstream/$BASE_BRANCH" $(repo_git rev-list --first-parent "$base..upstream/$BASE_BRANCH"); do
        merged=$(repo_git merge-tree --write-tree "$commit" "$1" 2>/dev/null) || continue
        [[ "$merged" == "$(repo_git rev-parse "$commit^{tree}")" ]] && return 0
    done
    return 1
}

cpp_changed_files() {
    repo_git diff --name-only --no-renames "$1" -- \
        ':(glob,icase)**/*.c' ':(glob,icase)**/*.cc' ':(glob,icase)**/*.cpp' \
        ':(glob,icase)**/*.cxx' ':(glob,icase)**/*.h' ':(glob,icase)**/*.hh' \
        ':(glob,icase)**/*.hpp' ':(glob,icase)**/*.hxx'
}

# tools_dir: where the Python certificate tools, their tests, and their data live in the clone,
# relative to it: lean/python since 2026-12-07 (moved out of examples/python), examples/python on
# older trees. Prompts see it as {{TOOLS_DIR}}.
tools_dir() {
    if [[ -f "$REPO_DIR/lean/python/proof_to_lean.py" ]]; then echo lean/python; else echo examples/python; fi
}

render_prompt() {  # role, destination
    TOOLS_DIR=$(tools_dir) python3 "$LOOP_DIR/tools/render_prompt.py" "$LOOP_DIR/prompts/$1.md" "$2"
}

# run_agent ROLE: renders prompts/ROLE.md and runs a headless claude session in the clone.
# The agent gets only the tools listed in AGENT_ALLOWED_TOOLS (no push, no PR, no merge);
# the driver performs every remote operation itself.
# Writes ITER_DIR/ROLE.stream.log (events), ROLE.json (final result), ROLE.result.md.
run_agent() {
    local role="$1"
    [[ "$role" != reporter ]] || report_context
    local prompt="$ITER_DIR/$role.prompt.md"
    local stream="$ITER_DIR/$role.stream.log"
    local result="$ITER_DIR/$role.json"
    render_prompt "$role" "$prompt" || die "cannot render prompt for $role"
    local args=(-p --permission-mode acceptEdits --allowedTools "$AGENT_ALLOWED_TOOLS"
                --output-format stream-json --verbose --max-turns "$AGENT_MAX_TURNS"
                --add-dir "$STATE_DIR" --add-dir "$Z3TEST_DIR")
    [[ -n "$CLAUDE_MODEL" ]] && args+=(--model "$CLAUDE_MODEL")
    log "agent[$role]: start (events: $stream)"
    local start=$SECONDS rc=0
    (cd "$REPO_DIR" && env -u CLAUDECODE \
        PYTHONPATH="$BUILD_DIR/python" Z3_LIBRARY_PATH="$BUILD_DIR" Z3_EXE="$BUILD_DIR/z3" Z3_SOURCE="$REPO_DIR" GIT_EDITOR=true \
        timeout -k 60 "$((AGENT_TIMEOUT_MIN * 60))" \
        "$CLAUDE_BIN" "${args[@]}" < "$prompt" > "$stream" 2> "$ITER_DIR/$role.stderr.log") || rc=$?
    jq -c 'select(.type == "result")' "$stream" 2>/dev/null | tail -n 1 > "$result" || true
    if [[ -s "$result" ]]; then
        jq -r '.result // ""' "$result" > "$ITER_DIR/$role.result.md"
        log "agent[$role]: done rc=$rc in $(( (SECONDS - start) / 60 ))m, turns=$(jq -r '.num_turns // "?"' "$result"), cost=\$$(jq -r '.total_cost_usd // 0 | . * 100 | round / 100' "$result"), subtype=$(jq -r '.subtype // "?"' "$result")"
    else
        log "agent[$role]: done rc=$rc in $(( (SECONDS - start) / 60 ))m, no result event (see $ITER_DIR/$role.stderr.log)"
    fi
    return $rc
}

report_context() {
    PR_REPO="${PR_REPO:-$FORK}"
    PR_STATE="OPEN"
    [[ -z "${MERGE_SHA:-}" ]] || PR_STATE="MERGED"
    [[ "${PR_NUMBER:-0}" != 0 ]] || PR_STATE="PREPARING"
    CHANGE_SHA="${MERGE_SHA:-$(repo_git rev-parse HEAD)}"
    if [[ "$PR_STATE" == MERGED ]]; then
        CHANGE_BASE_SHA=$(repo_git rev-parse "$CHANGE_SHA^") || return 1
    else
        local remote=origin
        [[ "$PR_REPO" == "$FORK" ]] || remote=upstream
        CHANGE_BASE_SHA=$(repo_git merge-base "$remote/$BASE_BRANCH" "$CHANGE_SHA") || return 1
    fi
    PR_DATE="${MERGE_DATE:-}"
    if [[ -z "$PR_DATE" && -s "$ITER_DIR/pr.json" ]]; then
        PR_DATE=$(jq -r '.createdAt // ""' "$ITER_DIR/pr.json") || return 1
    fi
    export PR_REPO PR_STATE CHANGE_SHA CHANGE_BASE_SHA PR_DATE
}

valid_report() {
    [[ -s "$ITER_DIR/report.html" && -s "$ITER_DIR/report-meta.json" ]] &&
        jq -e --argjson number "$PR_NUMBER" --arg state "$PR_STATE" --arg sha "$CHANGE_SHA" \
            --arg base "$CHANGE_BASE_SHA" --arg repo "$PR_REPO" --arg page "$REPORT_URL" \
            '.number == $number and .state == $state and .head_sha == $sha and
             .base_sha == $base and .repository == $repo and .page == $page' \
            "$ITER_DIR/report-meta.json" >/dev/null 2>&1
}

generate_report() {
    report_context || return 1
    if [[ "${REPORTER_ENABLED:-1}" != 1 ]]; then  # config.env: no reporter agent since 2026-12-14
        python3 "$LOOP_DIR/tools/fallback_report.py" "$ITER_DIR" || return 1
        valid_report
        return
    fi
    local before; before=$(repo_git rev-parse HEAD) || return 1
    run_agent reporter || log "reporter exited with an error; checking its output"
    if [[ "$(repo_git rev-parse HEAD)" != "$before" || -n "$(repo_git status --porcelain)" ]]; then
        log "reporter modified the repository; stopping without discarding its changes"
        return 1
    fi
    if ! valid_report; then
        log "reporter produced no current report; rendering the HTML PR description"
        python3 "$LOOP_DIR/tools/fallback_report.py" "$ITER_DIR" || return 1
    fi
    valid_report
}

# open_draft_pr [PR_REPO] [HEAD]: create the draft PR (or find the existing one) and set
# PR_NUMBER, PR_URL, and REPORT_URL. finish_pr_with_report then writes and publishes the HTML
# report and marks the PR ready; between the two, the driver may run the local gate.
open_draft_pr() {
    PR_REPO="${1:-$FORK}"
    local head="${2:-$BRANCH}" existing
    PR_NUMBER=0 PR_URL="" REPORT_URL="" MERGE_SHA="" MERGE_DATE=""
    export PR_REPO PR_NUMBER PR_URL REPORT_URL MERGE_SHA MERGE_DATE PR_TITLE
    report_context || return 1
    existing=$(ghp pr list --head "${head#*:}" --author "${FORK%%/*}" --state open \
        --json number --jq '.[0].number // empty') || return 1
    if [[ -n "$existing" ]]; then
        PR_NUMBER="$existing"
    else
        python3 "$LOOP_DIR/tools/fallback_report.py" "$ITER_DIR" || return 1
        PR_URL=$(ghp pr create --draft --base "$BASE_BRANCH" --head "$head" \
            --title "$PR_TITLE" --body-file "$ITER_DIR/PR_BODY.md") || return 1
        PR_NUMBER=${PR_URL##*/}
    fi
    [[ "$PR_NUMBER" =~ ^[0-9]+$ ]] || return 1
    ghp pr view "$PR_NUMBER" --json number,url,title,headRefOid,createdAt,state,isDraft > "$ITER_DIR/pr.json" || return 1
    PR_URL=$(jq -r .url "$ITER_DIR/pr.json") || return 1
    local path="reports/pr-$PR_NUMBER.html"
    [[ "$PR_REPO" == "$FORK" ]] || path="reports/upstream/pr-$PR_NUMBER.html"
    REPORT_URL="$PAGES_URL/$path"
    export PR_URL PR_NUMBER REPORT_URL
}

finish_pr_with_report() {
    log "preparing HTML report for draft PR $PR_REPO#$PR_NUMBER"
    generate_report || return 1
    publish_report "$PR_NUMBER" || return 1
    if jq -e '.isDraft' "$ITER_DIR/pr.json" >/dev/null; then
        ghp pr ready "$PR_NUMBER" >/dev/null || return 1
    fi
    ghp pr view "$PR_NUMBER" --json number,url,title,headRefOid,createdAt,state,isDraft > "$ITER_DIR/pr.json" || return 1
    log "opened PR with HTML report: $PR_URL ($REPORT_URL)"
}

open_pr_with_report() { open_draft_pr "$@" && finish_pr_with_report; }

# refresh_merged_report_async: regenerate and republish the merged PR's report in the background
# so that the next iteration starts right after the merge instead of after the reporter and the
# GitHub Pages build (8 to 17 minutes on recent iterations). The reporter must see the merge
# commit and a z3 build the next iteration cannot rebuild under it: it gets a detached worktree
# under work/ and a copy-on-write clone of the build directory (instant on APFS). Progress goes to
# the iteration log. A failure leaves the pre-merge report page in place and is recorded in
# ITER_DIR/REPORT_REFRESH_FAILED.md; it does not fail the iteration, which has already merged.
refresh_merged_report_async() {
    local main_repo="$REPO_DIR" wt="$LOOP_DIR/work/report-pr-$PR_NUMBER"
    local note="$ITER_DIR/REPORT_REFRESH_FAILED.md" out="$ITER_DIR/report-refresh.log"
    rm -f "$note"
    (
        trap - EXIT
        set +e
        git -C "$main_repo" worktree remove --force "$wt" >/dev/null 2>&1; rm -rf "$wt"
        if ! git -C "$main_repo" worktree add -q --detach "$wt" "$MERGE_SHA" >> "$out" 2>&1; then
            log "report refresh for PR #$PR_NUMBER FAILED: could not create worktree $wt (see $out)"
            printf 'Could not create the worktree %s for the post-merge report; see report-refresh.log.\n' "$wt" > "$note"
            exit 1
        fi
        if ! { cp -Rc "$BUILD_DIR" "$wt/build" 2>/dev/null || cp -R "$BUILD_DIR" "$wt/build"; }; then
            log "report refresh for PR #$PR_NUMBER FAILED: could not copy the build into $wt"
            printf 'Could not copy the z3 build into %s for the post-merge report.\n' "$wt" > "$note"
            git -C "$main_repo" worktree remove --force "$wt" >/dev/null 2>&1 || rm -rf "$wt"
            exit 1
        fi
        REPO_DIR="$wt" BUILD_DIR="$wt/build"
        AGENT_ALLOWED_TOOLS+=",Bash($BUILD_DIR/z3:*),Bash($BUILD_DIR/test-z3:*),Bash($REPO_DIR/scripts/check_lean.sh:*)"
        export REPO_DIR BUILD_DIR
        (cd "$wt" && ./scripts/check_lean.sh >> "$out" 2>&1) \
            || log "report refresh for PR #$PR_NUMBER: Lean project build failed in $wt (see $out); continuing"
        if generate_report && publish_report "$PR_NUMBER"; then
            log "=== iteration $ITER done: PR #$PR_NUMBER merged, report $REPORT_URL ==="
        else
            log "report refresh for PR #$PR_NUMBER FAILED; the pre-merge report page stays at $REPORT_URL (see $out and reporter.stderr.log)"
            printf 'The post-merge report refresh failed; the published page still describes the open PR. See report-refresh.log and reporter.*.log.\n' > "$note"
        fi
        git -C "$main_repo" worktree remove --force "$wt" >/dev/null 2>&1 || rm -rf "$wt"
        rm -f "$ITER_DIR/report-refresh.pid"
    ) >> "$out" 2>&1 &
    REPORT_REFRESH_PID=$!
    printf '%s\n' "$REPORT_REFRESH_PID" > "$ITER_DIR/report-refresh.pid"
    log "report refresh for merged PR #$PR_NUMBER runs in the background (pid $REPORT_REFRESH_PID, worktree $wt)"
}

# Commit anything an agent left uncommitted so that the branch carries the complete change.
commit_leftovers() {  # who
    if [[ -n "$(repo_git status --porcelain)" ]]; then
        log "warning: $1 left uncommitted changes; committing them"
        repo_git status --porcelain >> "$ITER_LOG"
        repo_git add -A
        repo_git commit -q -m "Loop driver: include changes left uncommitted by the $1" || true
    fi
}

# Pinned tests: the test generator lists the tests it committed in ITER_DIR/PINNED_TESTS.txt,
# one per line as `<directory> <unittest id>` (directory relative to the clone, for example
# `lean/python test_proof_to_lean_wide.WideTests.test_chain_depth_16`). The driver keeps the
# list it accepted as PINNED_TESTS.accepted.txt, so later agents cannot drop entries.
# The directories are those of the current tree (tools_dir).
pinned_test_dirs() { echo "^($(tools_dir)|scripts/tests)\$"; }
# Files the test generator may add or change: tests, their data, and the shared test helper.
test_generator_paths() {
    local t; t=$(tools_dir)
    echo "^($t/test_[^/]+\\.py|$t/lean_test_support\\.py|$t/data/.+|scripts/tests/.+)\$"
}

# read_pinned_tests FILE: prints the valid lines of FILE; returns 1 (with a reason on stdout)
# when a line is malformed, the list is empty, or it exceeds PINNED_TESTS_MAX entries.
read_pinned_tests() {
    local file="$1" dir id rest n=0 out="" dirs; dirs=$(pinned_test_dirs)
    [[ -s "$file" ]] || { echo "no $(basename "$file")"; return 1; }
    while read -r dir id rest || [[ -n "$dir" ]]; do
        [[ -z "$dir" || "$dir" == \#* ]] && continue
        if [[ -n "$rest" || ! "$dir" =~ $dirs || ! "$id" =~ ^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$ ]]; then
            echo "malformed line in $(basename "$file"): $dir $id $rest"; return 1
        fi
        out+="$dir $id"$'\n'; n=$(( n + 1 ))
    done < "$file"
    (( n > 0 )) || { echo "$(basename "$file") lists no tests"; return 1; }
    (( n <= PINNED_TESTS_MAX )) || { echo "$(basename "$file") lists $n tests (at most $PINNED_TESTS_MAX)"; return 1; }
    printf '%s' "$out"
}

# run_pinned_test DIR ID LOG: runs one unittest id with slow tests enabled (a skipped test pins
# nothing) and prints its status: pass, fail, timeout, skipped (all of it skipped), or broken
# (the module does not import or no test ran; that is a defect of the test, not a pinned gap).
run_pinned_test() {
    local dir="$1" id="$2" log="$3" rc=0
    (cd "$REPO_DIR/$dir" && PYTHONPATH="$BUILD_DIR/python" Z3_LIBRARY_PATH="$BUILD_DIR" Z3_EXE="$BUILD_DIR/z3" \
        Z3_SOURCE="$REPO_DIR" Z3_LEAN_SLOW_TESTS=1 \
        timeout -k 30 "$((PINNED_TEST_TIMEOUT_MIN * 60))" python3 -m unittest -v "$id" < /dev/null) > "$log" 2>&1 || rc=$?
    if (( rc == 124 || rc == 137 )); then echo timeout
    elif grep -Eq '_FailedTest|ModuleImportFailure|Failed to import test module|^Ran 0 tests' "$log"; then echo broken
    elif (( rc == 0 )) && grep -Eq '^OK \(skipped=' "$log" && ! grep -Eq ' \.\.\. ok$' "$log"; then echo skipped
    elif (( rc == 0 )); then echo pass
    else echo fail
    fi
}

# check_pinned_tests WANT TAG: runs every accepted pinned test and writes ITER_DIR/PINNED_TAG.md
# (a table) and the logs under ITER_DIR/pinned-TAG/. WANT is `fail` (each test must fail or
# time out: the base build, before any fix) or `pass` (each must pass: after the fix).
# Returns 0 when every test is as wanted.
check_pinned_tests() {
    local want="$1" tag="$2" dir id status ok=0 n=0
    local logs="$ITER_DIR/pinned-$tag" table="$ITER_DIR/PINNED_$tag.md"
    rm -rf "$logs"; mkdir -p "$logs"
    printf '# Pinned tests at %s (%s): each must %s\n\n| directory | test | status | log |\n| --- | --- | --- | --- |\n' \
        "$(repo_git rev-parse --short HEAD)" "$tag" "$want" > "$table"
    while read -r dir id || [[ -n "$dir" ]]; do
        [[ -n "$id" ]] || continue
        n=$(( n + 1 ))
        status=$(run_pinned_test "$dir" "$id" "$logs/$n.log")
        printf '| %s | %s | %s | %s |\n' "$dir" "$id" "$status" "$logs/$n.log" >> "$table"
        log "pinned test ($tag) $id: $status"
        case "$want:$status" in
            fail:fail|fail:timeout|pass:pass) ;;
            *) ok=1 ;;
        esac
    done < "$ITER_DIR/PINNED_TESTS.accepted.txt"
    return $ok
}

rule_suites() {
    RULE_SUITE_MIN="$RULE_SUITE_MIN" RULE_SUITE_RULES="$RULE_SUITE_RULES" RULE_SUITE_FIRST="$RULE_SUITE_FIRST" \
        python3 "$LOOP_DIR/tools/rule_suites.py" "$@"
}

# validate_test_generator: the test generator's round is usable when it committed something,
# touched only test paths, wrote TESTS.md and a valid PINNED_TESTS.txt, and every pinned test
# fails on the current (base) build. Prints the reason and returns 1 otherwise.
validate_test_generator() {
    local bad list
    [[ "$(repo_git rev-parse HEAD)" != "$BASE_SHA" ]] || { echo "no commits"; return 1; }
    [[ -s "$ITER_DIR/TESTS.md" ]] || { echo "no TESTS.md"; return 1; }
    bad=$(repo_git diff --name-only "$BASE_SHA" HEAD | grep -Ev "$(test_generator_paths)" || true)
    [[ -z "$bad" ]] || { echo "changed files outside the test paths: $(echo "$bad" | tr '\n' ' ')"; return 1; }
    if [[ "${PR_FOCUS:-}" == suite ]]; then
        # A suite round documents a rule rather than a gap: its new tests must reach their rule and
        # pass on the base build, and the driver lists them itself.
        list=$(rule_suites check "$REPO_DIR" "$(tools_dir)" "$BASE_SHA" "$ITER_DIR/SUITE_EXHAUSTED.txt") \
            || { echo "$list"; return 1; }
        printf '%s\n' "$list" > "$ITER_DIR/PINNED_TESTS.accepted.txt"
        check_pinned_tests pass base \
            || { echo "not every new suite test passes on the base build (see $ITER_DIR/PINNED_base.md)"; return 1; }
        return 0
    fi
    list=$(read_pinned_tests "$ITER_DIR/PINNED_TESTS.txt") || { echo "$list"; return 1; }
    printf '%s\n' "$list" > "$ITER_DIR/PINNED_TESTS.accepted.txt"
    check_pinned_tests fail base \
        || { echo "not every pinned test fails on the base build (see $ITER_DIR/PINNED_base.md)"; return 1; }
}

# Rebase the fork's master onto upstream master and force-push it.
sync_fork_master() {
    repo_git rebase --abort >/dev/null 2>&1 || true
    repo_git checkout -q -f "$BASE_BRANCH" 2>/dev/null || repo_git checkout -q -b "$BASE_BRANCH" "origin/$BASE_BRANCH"
    repo_git fetch -q origin "$BASE_BRANCH"
    repo_git reset -q --hard "origin/$BASE_BRANCH"
    repo_git fetch -q upstream "$BASE_BRANCH"
    local before; before=$(repo_git rev-parse HEAD)
    # After a squash-merged batch the fork is reset to upstream instead of rebased.
    if fork_merged_upstream HEAD; then
        [[ "$before" == "$(repo_git rev-parse "upstream/$BASE_BRANCH")" ]] \
            || log "fork $BASE_BRANCH has no change upstream lacks; resetting it to upstream/$BASE_BRANCH"
        repo_git reset -q --hard "upstream/$BASE_BRANCH"
    elif ! repo_git rebase "upstream/$BASE_BRANCH" > "$ITER_DIR/rebase.log" 2>&1; then
        log "rebase onto upstream/$BASE_BRANCH has conflicts; running the rebaser agent"
        run_agent rebaser || true
        if [[ -d "$REPO_DIR/.git/rebase-merge" || -d "$REPO_DIR/.git/rebase-apply" ]]; then
            repo_git rebase --abort || true
            die "rebase could not be resolved; see $ITER_DIR/rebase.log and rebaser.stream.log"
        fi
    fi
    local after; after=$(repo_git rev-parse HEAD)
    if [[ "$after" != "$before" ]]; then
        repo_git push -q --force-with-lease origin "$BASE_BRANCH" || die "pushing rebased $BASE_BRANCH to the fork failed"
    fi
    log "fork $BASE_BRANCH = $(repo_git rev-parse --short HEAD): upstream $(repo_git rev-parse --short "upstream/$BASE_BRANCH") + $(repo_git rev-list --count "upstream/$BASE_BRANCH..HEAD") loop commit(s)"
}

build_z3() {
    if [[ ! -f "$BUILD_DIR/CMakeCache.txt" ]]; then
        log "configuring z3 build in $BUILD_DIR"
        cmake -G Ninja -S "$REPO_DIR" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release \
            -DZ3_BUILD_PYTHON_BINDINGS=ON > "$ITER_DIR/configure.log" 2>&1 || die "cmake configure failed; see $ITER_DIR/configure.log"
    fi
    log "building z3 (log: $ITER_DIR/build.log)"
    local start=$SECONDS
    cmake --build "$BUILD_DIR" --parallel "$BUILD_JOBS" > "$ITER_DIR/build.log" 2>&1 || die "z3 build failed; see $ITER_DIR/build.log"
    log "z3 built in $(( (SECONDS - start) / 60 ))m"
    log "building the Lean project (log: $ITER_DIR/lean-build.log)"
    (cd "$REPO_DIR" && ./scripts/check_lean.sh > "$ITER_DIR/lean-build.log" 2>&1) || die "Lean project build failed; see $ITER_DIR/lean-build.log"
}

# _gate_step NAME COMMAND...: runs one local gate step in the clone with the loop environment,
# appends its output to $GATE_LOG and a table row to GATE_ROWS; sets GATE_RC=1 on failure.
# GATE_STEP_TIMEOUT_MIN, when set for the call, replaces LOCAL_GATE_TIMEOUT_MIN.
_gate_step() {
    local name="$1" start=$SECONDS limit="${GATE_STEP_TIMEOUT_MIN:-$LOCAL_GATE_TIMEOUT_MIN}"; shift
    printf '\n===== %s\n$ %s\n' "$name" "$*" >> "$GATE_LOG"
    if (cd "$REPO_DIR" && PYTHONPATH="$BUILD_DIR/python" Z3_LIBRARY_PATH="$BUILD_DIR" Z3_EXE="$BUILD_DIR/z3" Z3_SOURCE="$REPO_DIR" \
            timeout "$((limit * 60))" "$@" >> "$GATE_LOG" 2>&1); then
        GATE_ROWS+="| $name | pass | $(( SECONDS - start ))s |"$'\n'
    else
        GATE_ROWS+="| $name | **fail** | $(( SECONDS - start ))s |"$'\n'; GATE_RC=1
    fi
}

# run_local_gate: the gate every loop PR passes before its merge, on this machine: the z3 build
# (when the change touches build inputs), the Lean script tests, and the steps of the CI job that exercise the loop's work
# (Python example tests including the slow tier, z3test proof script tests, the Lean-certified
# Boolean and QF_LRA matrices). The fork runs no GitHub workflows; upstream.sh verifies the batch before it goes upstream.
# Writes ITER_DIR/local-gate.log and ITER_DIR/LOCAL_GATE.md. Returns 0 on pass.
run_local_gate() {
    GATE_LOG="$ITER_DIR/local-gate.log" GATE_ROWS="" GATE_RC=0
    local art="$ITER_DIR/local-gate-artifacts" matrix="$ITER_DIR/local-gate-matrix.jsonl" lean="$Z3TEST_DIR/regressions/proofs/lean"
    local tools; tools=$(tools_dir)
    : > "$GATE_LOG"; rm -rf "$art" "$matrix"
    # Rebuild only when the change can affect the build: every build re-links z3 (CMake tracks
    # .git/logs/HEAD), and the reporter may be running that binary at the same time.
    if repo_git diff --name-only "$(repo_git merge-base "origin/$BASE_BRANCH" HEAD)" HEAD \
        | grep -Eq '^(src/|cmake/|scripts/[^/]*\.py$)|(^|/)CMakeLists\.txt$|\.cmake$'; then
        _gate_step "z3 build" cmake --build "$BUILD_DIR" --parallel "$BUILD_JOBS"
    fi
    # Only the Lean script tests: the whole of scripts/tests has a failure that upstream master
    # has too (test_shell, see tools/verify_summary.py KNOWN_FAILURES); the batch verification runs it.
    _gate_step "Lean script tests" python3 -m unittest discover -s scripts/tests -p 'test_*lean*.py'
    _gate_step "Python example tests: certificate exporter" python3 -m unittest discover --durations 0 -s "$tools" -p 'test_proof_certificate.py'
    _gate_step "Python example tests: Lean reconstruction" python3 -m unittest discover --durations 0 -s "$tools" -p 'test_proof_to_lean*.py'
    # The slow tier: every test decorated with lean_test_support.slow (tools/slow_tests.py). Until
    # 2026-12-07 only the batch verification ran it, and five slow tests broke unnoticed in one batch.
    local slow; slow=$(python3 "$LOOP_DIR/tools/slow_tests.py" "$REPO_DIR/$tools" | tr '\n' ' ')
    if [[ -n "${slow// }" ]]; then
        # shellcheck disable=SC2086
        GATE_STEP_TIMEOUT_MIN=$LOCAL_GATE_SLOW_TIMEOUT_MIN _gate_step "Python example tests: Lean reconstruction, slow tier" \
            env -C "$tools" Z3_LEAN_SLOW_TESTS=1 python3 -m unittest --durations 0 $slow
    else  # the suite always has slow tests; finding none means the discovery broke
        _gate_step "Python example tests: Lean reconstruction, slow tier" sh -c 'echo "no test decorated with lean_test_support.slow was found" >&2; exit 1'
    fi
    # No single test may take longer than MAX_TEST_MIN (user rule, 2026-12-07): the durations the
    # steps above printed, read from the gate log so far.
    cp "$GATE_LOG" "$ITER_DIR/local-gate-durations.log"
    _gate_step "No test over $MAX_TEST_MIN minutes" python3 "$LOOP_DIR/tools/test_durations.py" "$MAX_TEST_MIN" "$ITER_DIR/local-gate-durations.log"
    _gate_step "z3test proof script tests" python3 -m unittest discover -s "$Z3TEST_DIR/scripts/proofs" -p 'test_proof*.py'
    _gate_step "Lean-certified Boolean matrix (legacy proof object)" python3 "$Z3TEST_DIR/scripts/proofs/proof_matrix.py" \
        --z3 "$BUILD_DIR/z3" --z3-source "$REPO_DIR" --lean --cells legacy-proof-object --timeout 30 \
        --lean-artifacts "$art" --out "$matrix" "$lean"/boolean_*.smt2 "$lean/unit_resolution.smt2"
    _gate_step "Lean-certified QF_LRA matrix (clause log)" python3 "$Z3TEST_DIR/scripts/proofs/proof_matrix.py" \
        --z3 "$BUILD_DIR/z3" --z3-source "$REPO_DIR" --lean --cells smt-clause-log-nopp --timeout 30 \
        --lean-artifacts "$art" --out "$matrix" "$lean"/lra_*.smt2
    {
        printf '## Local gate\n\n'
        printf 'The fork runs no GitHub workflows, so the loop merges on its local gate: the Lean script tests of `scripts/tests`, the slow tier of the Lean reconstruction tests, and the steps of the `CI / Ubuntu build - cmake - releaseClang` job that exercise this work, run on the loop machine (%s) against the Release build. The batch that carries this change is verified again, merged with upstream master, before it goes upstream, and upstream CI runs on that pull request.\n\n' \
            "$(uname -s) $(uname -m)"
        printf '| step | result | time |\n| --- | --- | --- |\n%s\n' "$GATE_ROWS"
        printf 'Result: **%s**. Changed files:\n\n' "$([[ $GATE_RC == 0 ]] && echo pass || echo FAIL)"
        repo_git diff --name-only "$(repo_git merge-base "origin/$BASE_BRANCH" HEAD)" HEAD | sed 's/^/- `/; s/$/`/'
    } > "$ITER_DIR/LOCAL_GATE.md"
    return $GATE_RC
}

ensure_pages() {
    if ! repo_git ls-remote --exit-code --heads origin "$PAGES_BRANCH" >/dev/null 2>&1; then
        log "creating orphan $PAGES_BRANCH branch for reports"
        repo_git worktree prune
        repo_git worktree add -q --detach "$PAGES_DIR" "$BASE_BRANCH"
        git -C "$PAGES_DIR" checkout -q --orphan "$PAGES_BRANCH"
        git -C "$PAGES_DIR" rm -r -q -f . >/dev/null
        mkdir -p "$PAGES_DIR/reports"
        : > "$PAGES_DIR/.nojekyll"
        python3 "$LOOP_DIR/tools/make_index.py" "$PAGES_DIR"
        git -C "$PAGES_DIR" add -A
        git -C "$PAGES_DIR" commit -q -m "Initialize the loop report site"
        git -C "$PAGES_DIR" push -q -u origin "$PAGES_BRANCH"
    elif [[ ! -e "$PAGES_DIR/.git" ]]; then
        repo_git worktree prune
        repo_git fetch -q origin "$PAGES_BRANCH:$PAGES_BRANCH" 2>/dev/null || true
        repo_git worktree add -q "$PAGES_DIR" "$PAGES_BRANCH"
    fi
    if pages_lock; then
        git -C "$PAGES_DIR" pull -q --ff-only origin "$PAGES_BRANCH" 2>/dev/null || true
        pages_unlock
    fi
    if ! gh api "repos/$FORK/pages" >/dev/null 2>&1; then
        log "enabling GitHub Pages on $FORK from $PAGES_BRANCH"
        gh api -X POST "repos/$FORK/pages" -f build_type=legacy -f "source[branch]=$PAGES_BRANCH" -f "source[path]=/" >/dev/null \
            || log "warning: could not enable GitHub Pages via API"
    fi
}

# The pages worktree is shared by this process and by background report refreshes, possibly
# started by an earlier loop.sh process; every commit and push on it runs under this lock.
# A directory lock works without flock(1), which macOS lacks; the owner's pid detects stale locks.
pages_lock() {
    local lock="${PAGES_DIR}.lock" start=$SECONDS owner
    while ! mkdir "$lock" 2>/dev/null; do
        owner=$(cat "$lock/pid" 2>/dev/null || true)
        if [[ -n "$owner" ]] && ! kill -0 "$owner" 2>/dev/null; then
            log "pages lock held by finished process $owner; removing it"
            rm -rf "$lock"; continue
        fi
        if (( SECONDS - start >= ${PAGES_LOCK_TIMEOUT_MIN:-30} * 60 )); then
            log "pages lock still held by process ${owner:-?} after ${PAGES_LOCK_TIMEOUT_MIN:-30} minutes; giving up"
            return 1
        fi
        sleep 5
    done
    printf '%s\n' "$BASHPID" > "$lock/pid"
}
pages_unlock() { rm -rf "${PAGES_DIR}.lock"; }

# _pages_commit_report PR PATH [TRAILER...]: copy the report into the pages worktree, commit, push.
_pages_commit_report() {
    local pr="$1" path="$2"; shift 2
    mkdir -p "$PAGES_DIR/$(dirname "$path")" || return 1
    cp "$ITER_DIR/report.html" "$PAGES_DIR/$path.html" || return 1
    cp "$ITER_DIR/report-meta.json" "$PAGES_DIR/$path.json" || return 1
    python3 "$LOOP_DIR/tools/make_index.py" "$PAGES_DIR" || return 1
    git -C "$PAGES_DIR" add index.html "$path.html" "$path.json" || return 1
    if ! git -C "$PAGES_DIR" diff --cached --quiet; then
        git -C "$PAGES_DIR" commit -q -m "Report for ${PR_REPO:-$FORK}#$pr" "$@" || return 1
    fi
    git -C "$PAGES_DIR" push -q origin "$PAGES_BRANCH" || return 1
}

# A PR must keep its numbered report and description link before becoming ready.
publish_report() {
    local pr="$1" path="reports/pr-$1" source rc=0
    local trailers=()
    [[ -z "${LOOP_COMMIT_TRAILERS:-}" ]] || trailers=(-m "$LOOP_COMMIT_TRAILERS")
    [[ "${PR_REPO:-$FORK}" == "$FORK" ]] || path="reports/upstream/pr-$pr"
    source="https://github.com/$FORK/blob/$PAGES_BRANCH/$path.html"
    pages_lock || return 1
    _pages_commit_report "$pr" "$path" "${trailers[@]}" || rc=1
    pages_unlock
    (( rc == 0 )) || return 1
    local code="" i
    # Legacy Pages builds of this fork queue for up to 10 minutes and build for 5 to 15 more.
    # Request a new build only when the latest one actually failed: requesting one while a
    # build is in progress cancels it, and doing that every few minutes keeps the page down.
    local status
    for i in $(seq 1 100); do
        code=$(curl -sS -o "$ITER_DIR/published-report.html" -w '%{http_code}' "$REPORT_URL") || code="000"
        [[ "$code" == "200" ]] && cmp -s "$ITER_DIR/report.html" "$ITER_DIR/published-report.html" && break
        if (( i % 20 == 0 )); then
            status=$(gh api "repos/$FORK/pages/builds/latest" --jq .status 2>/dev/null || true)
            [[ "$status" == "errored" ]] && gh api -X POST "repos/$FORK/pages/builds" >/dev/null 2>&1
        fi
        sleep 15
    done
    log "report page $REPORT_URL (HTTP $code)"
    if [[ "$code" != "200" ]] || ! cmp -s "$ITER_DIR/report.html" "$ITER_DIR/published-report.html"; then
        log "report publication timed out; the PR will not be marked ready"
        return 1
    fi
    python3 "$LOOP_DIR/tools/report_body.py" "$ITER_DIR/PR_BODY.md" "$REPORT_URL" "$source" || return 1
    ghp pr edit "$pr" --body-file "$ITER_DIR/PR_BODY.md" >/dev/null || return 1
    ghp pr comment "$pr" --body "$(printf '## High-level report\n\n%s\n\nSource: %s (index: %s/)\n' \
        "$REPORT_URL" "$source" "$PAGES_URL")" >/dev/null
}

# Process watchdog (tools/watchdog.py): kills orphaned, oversized, or overdue `lean` processes and
# loop-built binaries (z3, test-z3). It runs detached, one instance per LOOP_DIR, and exits by itself
# once no loop script and no watched process remain, so it also covers what outlives loop.sh
# (2026-10-30: orphaned z3 processes from an agent's sweep panicked the machine after the loop stopped).
start_watchdog() {
    nohup python3 "$LOOP_DIR/tools/watchdog.py" --loop-dir "$LOOP_DIR" --state-dir "$STATE_DIR" \
        --lean-mem-mb "$LEAN_MEM_LIMIT_MB" --lean-time-min "$LEAN_TIME_LIMIT_MIN" \
        --bin-mem-mb "$Z3_MEM_LIMIT_MB" --bin-time-min "$Z3_TIME_LIMIT_MIN" \
        --total-mem-mb "$WATCHDOG_TOTAL_MEM_LIMIT_MB" --poll-sec "$WATCHDOG_POLL_SEC" \
        > /dev/null 2>> "$STATE_DIR/watchdog.err" &
}
