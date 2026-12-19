#!/usr/bin/env bash
# Run loop iterations one at a time and open an upstream pull request with the accumulated batch
# (upstream.sh) when
#   - an iteration stops at a ready C++ PR (loop.sh --stop-on-cpp leaves it unmerged on the fork;
#     the batch is the fork's master plus that PR's commits), or
#   - the fork's master carries UPSTREAM_BATCH_MAX (config.env) fork PRs not yet upstream.
# Then it stops until that pull request is merged. On the next start it checks the recorded
# pull request (state/UPSTREAM_PR): still open -> does not start; merged -> closes the fork's C++
# PR as superseded, records the merge in state/HISTORY.md, and continues; closed unmerged ->
# stops for a human. Also stops on a failed iteration, a failed batch, or after MAX iterations.
#
# usage: run_until_upstream.sh [MAX_ITERATIONS (default 30)]
set -euo pipefail
LOOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=config.env
source "$LOOP_DIR/config.env"
# shellcheck source=lib.sh
source "$LOOP_DIR/lib.sh"
MAX="${1:-30}"
REPO_DIR="$LOOP_DIR/repo"
STATE_DIR="$LOOP_DIR/state"
OUT="$LOOP_DIR/logs/run_until_upstream.log"
# The status page (tools/publish_dashboard.sh) is refreshed when the runner stops; loop.sh and
# upstream.sh refresh it at their own milestones.
dashboard() { ( DASHBOARD_IGNORE_PIDS="$$" "$LOOP_DIR/tools/publish_dashboard.sh" >/dev/null 2>&1 & ) || true; }
trap dashboard EXIT
say() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$OUT" >&2; }
submit() {  # reason, upstream.sh arguments...
    local reason="$1"; shift
    local attempt rc
    say "opening an upstream batch: $reason"
    for (( attempt = 1; attempt <= 6; attempt++ )); do
        if "$LOOP_DIR/upstream.sh" --reason "$reason" "$@" >> "$LOOP_DIR/logs/upstream.out" 2>&1; then
            say "STOP: upstream PR $(sed -n 's/^url=//p' "$STATE_DIR/UPSTREAM_PR") is open; restart after it is merged"
            exit 0
        else
            rc=$?
        fi
        (( rc == 75 && attempt < 6 )) || break
        say "ripper verification interrupted; retrying submission in 5 minutes ($attempt/5)"
        sleep 300
    done
    say "STOP: the upstream batch failed before a PR was opened (see logs/upstream.out and logs/loop.log)"
    exit 1
}

check_batch() {
    local range files prs n=0
    repo_git fetch -q origin "$BASE_BRANCH"
    repo_git fetch -q upstream "$BASE_BRANCH"
    if fork_merged_upstream "origin/$BASE_BRANCH"; then
        say "batch 0/$UPSTREAM_BATCH_MAX fork PRs (every fork change is upstream)"
        return 0
    fi
    range="upstream/$BASE_BRANCH...origin/$BASE_BRANCH"
    files=$(cpp_changed_files "$range")
    [[ -z "$files" ]] || submit "the unsubmitted fork changes include C++ ($(printf '%s' "$files" | tr '\n' ' '))"
    prs=$(fork_batch_prs "upstream/$BASE_BRANCH..origin/$BASE_BRANCH")
    [[ -z "$prs" ]] || n=$(grep -c . <<< "$prs")
    say "batch $n/$UPSTREAM_BATCH_MAX fork PRs"
    (( n < UPSTREAM_BATCH_MAX )) || submit "the fork's master carries $n pending fork PRs (the limit is $UPSTREAM_BATCH_MAX)"
}

# Only one runner at a time.
# (Not pgrep: this script's own command-substitution subshells carry the same command line.)
others=$(ps -eo pid=,ppid=,args= | awk -v me=$$ -v parent=$PPID \
    '/[r]un_until_(cpp|upstream)\.sh/ && $1 != me && $1 != parent && $2 != me { print $1 }')
[[ -z "$others" ]] || { say "another runner is active (pid $others); not starting"; exit 1; }

# The previous upstream batch.
JUST_MERGED=0
if [[ -s "$STATE_DIR/UPSTREAM_PR" ]]; then
    number=$(sed -n 's/^number=//p' "$STATE_DIR/UPSTREAM_PR")
    branch=$(sed -n 's/^branch=//p' "$STATE_DIR/UPSTREAM_PR")
    cpp=$(sed -n 's/^cpp_fork_pr=//p' "$STATE_DIR/UPSTREAM_PR")
    read -r state sha < <(cd "$LOOP_DIR" && gh pr view "$number" -R "$UPSTREAM" --json state,mergeCommit -q '"\(.state) \(.mergeCommit.oid // "-")"')
    case "$state" in
        OPEN) say "upstream PR #$number is still open; not starting until it is merged"; exit 0 ;;
        MERGED)
            if [[ -n "$cpp" && "$(cd "$LOOP_DIR" && gh pr view "$cpp" -R "$FORK" --json state -q .state)" == OPEN ]]; then
                (cd "$LOOP_DIR" && gh pr close "$cpp" -R "$FORK" \
                    --comment "Superseded by $UPSTREAM#$number (merged as ${sha:0:9}), which carries this PR's commits.") >/dev/null
                say "closed fork PR #$cpp as superseded by $UPSTREAM#$number"
            fi
            printf '| upstream | %s | [#%s](https://github.com/%s/pull/%s) merged as %s | %s | squash of batch %s%s | |\n' \
                "$(date '+%Y-%m-%d %H:%M')" "$number" "$UPSTREAM" "$number" "${sha:0:9}" "${sha:0:9}" "$branch" \
                "${cpp:+; fork #$cpp closed as superseded}" >> "$STATE_DIR/HISTORY.md"
            mkdir -p "$STATE_DIR/upstream/$branch"
            mv "$STATE_DIR/UPSTREAM_PR" "$STATE_DIR/upstream/$branch/UPSTREAM_PR"
            say "upstream PR #$number was merged as ${sha:0:9}; continuing"
            JUST_MERGED=1 ;;
        *) say "upstream PR #$number is $state without a merge; resolve it by hand (and move state/UPSTREAM_PR away)"; exit 1 ;;
    esac
fi

# A loop.sh still finishing an iteration (for example when switching runners) goes first.
if pgrep -f "$LOOP_DIR/loop.sh" >/dev/null; then
    say "waiting for the running loop.sh to finish its iteration"
    while pgrep -f "$LOOP_DIR/loop.sh" >/dev/null; do sleep 30; done
fi

# A batch that is already full. Right after an upstream merge the count is stale (the fork's
# master still has the squashed commits until the next iteration's rebase), so skip it then.
if (( ! JUST_MERGED )); then
    if [[ -s "$STATE_DIR/CPP_STOP_SHA" ]]; then
        cpp=$(cd "$LOOP_DIR" && gh pr list -R "$FORK" --state open --limit 100 --json number,headRefOid \
            -q ".[] | select(.headRefOid == \"$(cat "$STATE_DIR/CPP_STOP_SHA")\") | .number")
        [[ -z "$cpp" ]] || submit "the loop stopped at C++ fork PR #$cpp before this runner started" --cpp-pr "$cpp"
    fi
    check_batch
fi

for (( i = 1; i <= MAX; i++ )); do
    before=$(repo_git rev-parse "origin/$BASE_BRANCH")
    say "run $i/$MAX: fork master $before"
    if ! "$LOOP_DIR/loop.sh" -n 1 --stop-on-cpp >> "$LOOP_DIR/logs/run_until_upstream.loop.out" 2>&1; then
        say "STOP: iteration failed (see logs/loop.log)"; exit 1
    fi
    head=$(repo_git rev-parse HEAD)
    if [[ -s "$STATE_DIR/CPP_STOP_SHA" && "$(cat "$STATE_DIR/CPP_STOP_SHA")" == "$head" ]]; then
        cpp=$(cd "$LOOP_DIR" && gh pr list -R "$FORK" --state open --limit 100 --json number,headRefOid -q ".[] | select(.headRefOid == \"$head\") | .number")
        [[ -n "$cpp" ]] || { say "STOP: the loop stopped at a C++ PR, but no open fork PR has head $head"; exit 1; }
        submit "fork PR #$cpp changes C++" --cpp-pr "$cpp"
    fi
    check_batch
done
say "STOP: reached the cap of $MAX iterations"
exit 2
