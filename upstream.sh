#!/usr/bin/env bash
# Submit the fork's accumulated loop PRs to upstream as one pull request.
#
#   1. Batch branch: the fork's master (upstream + merged loop PRs), plus the commits of a C++ fork
#      PR that the loop stopped at (--cpp-pr N), pushed to the fork as lean-certificates-YYYYMMDD.
#   2. Merge preview: the branch must merge with upstream master without conflicts.
#   3. Verification (tools/verify_batch.sh), on this machine or on ripper (VERIFY_ON in config.env),
#      of upstream master merged with the branch:
#      build, C++ unit tests, Python and z3test proof tests, Lean matrices, the Lean reconstruction
#      suite and its slow tier, the SMT2 regressions. Failed tests are rerun alone once; failures
#      known from upstream (tools/verify_summary.py KNOWN_FAILURES) are accepted.
#   4. The upstream_writer agent writes the title and description; the driver inserts the
#      verification table.
#   5. The pull request is opened on upstream from the fork's branch. state/UPSTREAM_PR records it;
#      run_until_upstream.sh refuses to start while it is open.
# Any failure stops before the pull request is opened (exit 1). Never checks out anything in repo/.
#
# usage: upstream.sh [--cpp-pr N] [--reason TEXT] [--dry-run]
#   --dry-run: verify and write the description, but neither push the branch nor open the PR
#              (the merge preview is then built from a temporary branch, deleted after).
set -euo pipefail

LOOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=config.env
source "$LOOP_DIR/config.env"
# shellcheck source=lib.sh
source "$LOOP_DIR/lib.sh"
REPO_DIR="$LOOP_DIR/repo"
Z3TEST_DIR="$LOOP_DIR/z3test"
STATE_DIR="$LOOP_DIR/state"
BUILD_DIR="$REPO_DIR/build"

CPP_PR="" REASON="" DRY_RUN=0
while (( $# )); do
    case "$1" in
        --cpp-pr) CPP_PR="$2"; shift 2 ;;
        --reason) REASON="$2"; shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) die "unknown argument: $1" ;;
    esac
done

rssh() { ssh -o ConnectTimeout=40 -o BatchMode=yes -o ServerAliveInterval=30 "$RIPPER_HOST" "$@"; }

# ripper_up: reachable over ssh, waking it (RIPPER_WAKE) at most twice.
ripper_up() {
    local attempt
    for attempt in 1 2 3; do
        rssh true 2>/dev/null && return 0
        (( attempt < 3 )) || break
        log "ripper is not reachable; waking it (attempt $attempt): $RIPPER_WAKE"
        bash -c "$RIPPER_WAKE" >> "$ITER_LOG" 2>&1 || true
        sleep 60
    done
    return 1
}

# Remote jobs start as "cd DIR || exit 1; setsid nohup JOB > F 2>&1 < /dev/null &": with "cd DIR && ... &"
# the whole list runs in a background subshell that keeps ssh's output open, and ssh waits for the job.
# remote_wait LOG MARKER PATTERN MAX_MIN: waits until the remote LOG contains MARKER; fails if the
# process matching PATTERN (pgrep -f; write it as "[v]erify.sh" so that it cannot match the
# checking shell's own command line) is gone without it, or after MAX_MIN minutes. Tolerates ssh outages
# (the Mac's network changes; ripper's Tailscale path falls back to a relay) of up to an hour.
remote_wait() {
    local file="$1" marker="$2" pattern="$3" max="$4" start=$SECONDS down=0 out
    while :; do
        sleep 120
        if out=$(rssh "if grep -q '$marker' $file 2>/dev/null; then echo done; elif pgrep -f '$pattern' >/dev/null; then echo running; else echo gone; fi" 2>/dev/null); then
            down=0
            case "$out" in
                done) return 0 ;;
                gone) log "the ripper job ($pattern) ended without '$marker' in $file"; return 1 ;;
            esac
        else
            down=$((down + 1))
            (( down % 5 == 1 )) && log "ssh to ripper failed ($down in a row); retrying"
            (( down < 30 )) || { log "ripper unreachable for an hour"; return 1; }
        fi
        (( SECONDS - start < max * 60 )) || { log "ripper job did not finish within $max minutes"; return 1; }
    done
}

fail() {
    log "UPSTREAM BATCH FAILED: $*"
    printf '%s\n' "$*" > "$BDIR/FAILED.md"
    (( DRY_RUN )) || printf '| upstream | %s | batch %s not opened | %s | %s | |\n' \
        "$(date '+%Y-%m-%d %H:%M')" "$BRANCH" "${HEAD_SHA:0:9}" "$*" >> "$STATE_DIR/HISTORY.md"
    exit 1
}

trap 'publish_dashboard $$' EXIT

# --- 1. The batch ------------------------------------------------------------------------------
[[ ! -s "$STATE_DIR/UPSTREAM_PR" ]] || { echo "state/UPSTREAM_PR exists: an upstream batch is already open" >&2; exit 1; }
repo_git fetch -q origin
repo_git fetch -q upstream "$BASE_BRANCH"
MASTER_SHA=$(repo_git rev-parse "origin/$BASE_BRANCH")
HEAD_SHA=$MASTER_SHA
if [[ -n "$CPP_PR" ]]; then
    HEAD_SHA=$(gh -R "$FORK" pr view "$CPP_PR" --json headRefOid -q .headRefOid)
    repo_git fetch -q origin "$HEAD_SHA" 2>/dev/null || true
    repo_git merge-base --is-ancestor "$MASTER_SHA" "$HEAD_SHA" \
        || { echo "fork PR #$CPP_PR is not based on the fork's current $BASE_BRANCH" >&2; exit 1; }
fi
mapfile -t FORK_PRS < <(repo_git log --reverse --format=%s "upstream/$BASE_BRANCH..$MASTER_SHA" | sed -nE 's/.*\(#([0-9]+)\)$/\1/p')
(( ${#FORK_PRS[@]} )) || [[ -n "$CPP_PR" ]] || { echo "nothing to submit: the fork's $BASE_BRANCH has no loop commits over upstream" >&2; exit 1; }
[[ -z "$CPP_PR" ]] || FORK_PRS+=("$CPP_PR")
BRANCH="lean-certificates-$(date +%Y%m%d)"
n=2; while repo_git ls-remote --exit-code -q origin "refs/heads/$BRANCH" >/dev/null 2>&1; do BRANCH="lean-certificates-$(date +%Y%m%d)-$n"; n=$((n + 1)); done
BDIR="$STATE_DIR/upstream/$BRANCH"; mkdir -p "$BDIR"
ITER_DIR="$BDIR" ITER_LOG="$BDIR/upstream.log"
log "=== upstream batch $BRANCH: fork PRs ${FORK_PRS[*]} (head ${HEAD_SHA:0:9}${CPP_PR:+, C++ fork PR #$CPP_PR})$( (( DRY_RUN )) && echo ', dry run') ==="

# --- 2. Merge preview --------------------------------------------------------------------------
UPSTREAM_SHA=$(repo_git rev-parse "upstream/$BASE_BRANCH")
BASE_SHA=$(repo_git merge-base "$UPSTREAM_SHA" "$HEAD_SHA")
repo_git merge-tree --write-tree "$UPSTREAM_SHA" "$HEAD_SHA" > "$BDIR/merge-tree.txt" 2>&1 \
    || fail "the batch does not merge cleanly with upstream $BASE_BRANCH ${UPSTREAM_SHA:0:9} (see $BDIR/merge-tree.txt)"
BATCH_FILES=$(repo_git diff --name-only "$BASE_SHA" "$HEAD_SHA")
OVERLAP=$(comm -12 <(sort <<< "$BATCH_FILES") <(repo_git diff --name-only "$BASE_SHA" "$UPSTREAM_SHA" | sort) || true)
log "merge preview with upstream ${UPSTREAM_SHA:0:9} is conflict-free; $(wc -l <<< "$BATCH_FILES" | tr -d ' ') files in the batch, $(grep -c . <<< "$OVERLAP" || true) also changed upstream since the base"

# --- 3. Verification --------------------------------------------------------------------------
PUSH_BRANCH=$BRANCH
(( DRY_RUN )) && PUSH_BRANCH="tmp-upstream-dry-run-$$"
repo_git push -q origin "$HEAD_SHA:refs/heads/$PUSH_BRANCH" 2>> "$ITER_LOG" || fail "could not push $PUSH_BRANCH to the fork"
cleanup_tmp() { (( DRY_RUN )) && repo_git push -q origin --delete "$PUSH_BRANCH" 2>/dev/null || true; }
trap 'cleanup_tmp; publish_dashboard $$' EXIT
publish_dashboard
summary() { python3 "$LOOP_DIR/tools/verify_summary.py" "$BDIR/verify.log" "$BDIR/matrix.jsonl" "$BDIR/VERIFY.json" "$BDIR/VERIFY.md" "$@"; }
rerun_script() {
    cat > "$BDIR/rerun.sh" <<'EOF2'
# Rerun each failed test alone (one at a time), on the verification build. usage: rerun.sh BATCH_DIR
D=$1; cd "$D" || exit 1
export PYTHONPATH=$D/z3/build/python Z3_EXE=$D/z3/build/z3 Z3_SOURCE=$D/z3 Z3_LEAN_SLOW_TESTS=1
: > out/rerun.log; : > out/rerun.out
while read -r dir test; do
    case $dir in z3test/*) wd=$D/$dir ;; *) wd=$D/z3/$dir ;; esac
    # lean/python on trees since 2026-12-07; older trees keep the tools in examples/python.
    [[ $dir == lean/python && ! -d $wd ]] && wd=$D/z3/examples/python
    if (cd "$wd" && python3 -m unittest -v "$test") >> out/rerun.out 2>&1; then r=pass; else r=FAIL; fi
    echo "RERUN | $dir | $test | $r" >> out/rerun.log
done < rerun.txt
echo "RERUNS DONE" >> out/rerun.log
EOF2
    jq -r '.rerun[] | "\(.dir) \(.test)"' "$BDIR/VERIFY.json" > "$BDIR/rerun.txt"
    log "rerunning $(jq '.rerun | length' "$BDIR/VERIFY.json") failed test(s) alone: $(jq -r '[.rerun[].test] | join(" ")' "$BDIR/VERIFY.json")"
}
BATCH_NAME="lean-batch-${BRANCH#lean-certificates-}"
case "$VERIFY_ON" in
local)
    # On this machine, in a fresh clone under work/ (never in repo/, whose build the loop uses).
    # The loop is stopped while a batch is verified; the watchdog (tools/watchdog.py) stays up
    # while upstream.sh runs and covers the verification's z3 and lean processes.
    WHERE="on this machine"
    LDIR="$LOOP_DIR/work/$BATCH_NAME"
    start_watchdog
    log "preparing the merge preview $WHERE in $LDIR"
    bash "$LOOP_DIR/tools/batch_preview.sh" "$LDIR" "$PUSH_BRANCH" "https://github.com/$FORK.git" "https://github.com/$UPSTREAM.git" \
        "$HEAD_SHA" "$BASE_BRANCH" "$REPO_DIR" > "$BDIR/verify-setup.log" 2>&1 \
        || fail "could not prepare the merge preview (see $BDIR/verify-setup.log)"
    read -r _ PREVIEW_SHA VERIFY_UPSTREAM_SHA Z3TEST_SHA < <(grep '^PREVIEW ' "$BDIR/verify-setup.log") \
        || fail "the setup did not report the merge preview (see $BDIR/verify-setup.log)"
    log "verifying merge ${PREVIEW_SHA:0:9} (upstream ${VERIFY_UPSTREAM_SHA:0:9} + batch) $WHERE; log $LDIR/out/verify.log"
    timeout -k 60 "$((VERIFY_TIMEOUT_MIN * 60))" bash "$LOOP_DIR/tools/verify_batch.sh" "$LDIR" > "$LDIR/console.out" 2>&1 < /dev/null || true
    grep -q '^===== .* DONE$' "$LDIR/out/verify.log" 2>/dev/null \
        || fail "the verification did not finish within $VERIFY_TIMEOUT_MIN minutes (see $LDIR/out/verify.log)"
    cp "$LDIR/out/verify.log" "$BDIR/"
    cp "$LDIR/out/matrix.jsonl" "$BDIR/" 2>/dev/null || : > "$BDIR/matrix.jsonl"
    VERDICT=$(summary) || fail "could not summarize the verification log"
    if [[ "$VERDICT" == rerun ]]; then
        rerun_script
        cp "$BDIR/rerun.txt" "$BDIR/rerun.sh" "$LDIR/"
        timeout -k 60 7200 bash "$LDIR/rerun.sh" "$LDIR" > /dev/null 2>&1 < /dev/null || true
        grep -qx 'RERUNS DONE' "$LDIR/out/rerun.log" 2>/dev/null || fail "the reruns did not finish (see $LDIR/out)"
        cp "$LDIR/out/rerun.log" "$LDIR/out/rerun.out" "$BDIR/"
        VERDICT=$(summary --rerun "$BDIR/rerun.log") || fail "could not summarize the reruns"
    fi
    ;;
ripper)
    WHERE="on ripper"
    ripper_up || fail "ripper is not reachable over ssh ($RIPPER_HOST), even after two wake attempts"
    RDIR="dev/$BATCH_NAME"
    log "preparing the merge preview $WHERE in ~/$RDIR"
    rssh bash -s -- "$RDIR" "$PUSH_BRANCH" "https://github.com/$FORK.git" "https://github.com/$UPSTREAM.git" "$HEAD_SHA" "$BASE_BRANCH" \
        < "$LOOP_DIR/tools/batch_preview.sh" > "$BDIR/verify-setup.log" 2>&1 \
        || fail "could not prepare the merge preview on ripper (see $BDIR/verify-setup.log)"
    read -r _ PREVIEW_SHA VERIFY_UPSTREAM_SHA Z3TEST_SHA < <(grep '^PREVIEW ' "$BDIR/verify-setup.log") \
        || fail "the ripper setup did not report the merge preview (see $BDIR/verify-setup.log)"
    scp -q -o ConnectTimeout=40 "$LOOP_DIR/tools/verify_batch.sh" "$RIPPER_HOST:$RDIR/verify.sh" || fail "could not copy the verify script to ripper"
    rssh "cd ~/$RDIR || exit 1; setsid nohup bash verify.sh \$HOME/$RDIR > console.out 2>&1 < /dev/null & echo started" > /dev/null \
        || fail "could not start the verification on ripper"
    log "verifying merge ${PREVIEW_SHA:0:9} (upstream ${VERIFY_UPSTREAM_SHA:0:9} + batch) $WHERE; log ~/$RDIR/out/verify.log"
    remote_wait "~/$RDIR/out/verify.log" '^===== .* DONE$' "[v]erify.sh .*$RDIR" "$VERIFY_TIMEOUT_MIN" \
        || fail "the verification on ripper did not finish (see ~/$RDIR on ripper)"
    scp -q -o ConnectTimeout=40 "$RIPPER_HOST:$RDIR/out/verify.log" "$BDIR/" || fail "could not copy the verification log from ripper"
    # The matrix results exist only if the run got as far as the matrix steps.
    scp -q -o ConnectTimeout=40 "$RIPPER_HOST:$RDIR/out/matrix.jsonl" "$BDIR/" 2>/dev/null || : > "$BDIR/matrix.jsonl"
    VERDICT=$(summary) || fail "could not summarize the verification log"
    if [[ "$VERDICT" == rerun ]]; then
        rerun_script
        scp -q -o ConnectTimeout=40 "$BDIR/rerun.txt" "$BDIR/rerun.sh" "$RIPPER_HOST:$RDIR/" || fail "could not copy the rerun list to ripper"
        rssh "cd ~/$RDIR || exit 1; setsid nohup bash rerun.sh \$HOME/$RDIR > /dev/null 2>&1 < /dev/null & echo started" > /dev/null \
            || fail "could not start the reruns on ripper"
        remote_wait "~/$RDIR/out/rerun.log" '^RERUNS DONE$' "[r]erun.sh .*$RDIR" 120 || fail "the reruns on ripper did not finish"
        scp -q -o ConnectTimeout=40 "$RIPPER_HOST:$RDIR/out/rerun.log" "$RIPPER_HOST:$RDIR/out/rerun.out" "$BDIR/" || fail "could not copy the rerun results"
        VERDICT=$(summary --rerun "$BDIR/rerun.log") || fail "could not summarize the reruns"
    fi
    ;;
*) fail "VERIFY_ON must be local or ripper, not '$VERIFY_ON'" ;;
esac
[[ "$VERDICT" == pass ]] || fail "verification $WHERE failed: $(jq -r '[.steps[] | select(.status == "fail") | .name] | join(", ")' "$BDIR/VERIFY.json") (see $BDIR/VERIFY.md and $BDIR/verify.log)"
log "verification $WHERE passed"

# --- 4. Title and description ------------------------------------------------------------------
for pr in "${FORK_PRS[@]}"; do
    gh -R "$FORK" pr view "$pr" --json number,title,body,files \
        -q '"## levnach/z3#\(.number): \(.title)\n\nFiles: \([.files[].path] | join(", "))\n\n\(.body)\n"'
done > "$BDIR/fork-prs.md" || fail "could not read the fork PR descriptions"
WORKTREE="$LOOP_DIR/work/upstream-$BRANCH"
repo_git worktree remove --force "$WORKTREE" 2>/dev/null || true
repo_git worktree add -q --detach "$WORKTREE" "$HEAD_SHA" || fail "could not create the worktree $WORKTREE"
if [[ -z "$OVERLAP" ]]; then
    overlap_note="none of the upstream commits since the base touch the files changed here"
else
    overlap_note="upstream commits since the base also changed $(tr '\n' ' ' <<< "$OVERLAP" | sed 's/ $//; s/[^ ]*/`&`/g; s/ /, /g')"
fi
STYLE_EXAMPLE=$(ls -t "$STATE_DIR"/upstream/*-body.md "$STATE_DIR"/upstream/*/UPSTREAM_BODY.md 2>/dev/null | head -n 1 || true)
BATCH_BRANCH=$BRANCH BATCH_HEAD=$HEAD_SHA
BATCH_FORK_PRS=$(printf '#%s ' "${FORK_PRS[@]}" | sed 's/ $//')
BATCH_CPP_PR=${CPP_PR:+#$CPP_PR}; BATCH_CPP_PR=${BATCH_CPP_PR:-none}
BATCH_REASON=${REASON:-"the loop was asked to submit the batch"}
MERGE_NOTE="the branch is upstream \`${BASE_SHA:0:9}\` plus the batch; it was verified merged with upstream \`$BASE_BRANCH\` \`${VERIFY_UPSTREAM_SHA:0:9}\` (merge \`${PREVIEW_SHA:0:9}\`), and the merge is conflict-free; $overlap_note."
export REPO_DIR="$WORKTREE" ITER_DIR BUILD_DIR STATE_DIR Z3TEST_DIR BASE_BRANCH FORK UPSTREAM PAGES_URL BUILD_JOBS \
    BATCH_BRANCH BATCH_HEAD BATCH_FORK_PRS BATCH_CPP_PR BATCH_REASON MERGE_NOTE STYLE_EXAMPLE
run_agent upstream_writer || log "upstream_writer exited with an error; checking what it wrote"
REPO_DIR="$LOOP_DIR/repo"
repo_git worktree remove --force "$WORKTREE" 2>/dev/null || true
[[ -s "$BDIR/UPSTREAM_TITLE.txt" && -s "$BDIR/UPSTREAM_BODY.md" ]] || fail "upstream_writer wrote no title or description"
grep -qx '<!-- VERIFICATION -->' "$BDIR/UPSTREAM_BODY.md" || fail "the description has no <!-- VERIFICATION --> line for the table"
python3 - "$BDIR/UPSTREAM_BODY.md" "$BDIR/VERIFY.md" "$BDIR/PR_BODY.md" <<'EOF'
import sys
body, table = (open(p, encoding="utf-8").read() for p in sys.argv[1:3])
out = sys.argv[3]
body = body.replace("<!-- VERIFICATION -->", table.strip(), 1).rstrip()
footer = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
if footer not in body:
    body += "\n\n" + footer
open(out, "w", encoding="utf-8").write(body + "\n")
EOF
TITLE=$(head -n 1 "$BDIR/UPSTREAM_TITLE.txt")
log "upstream title: $TITLE"

# --- 5. The pull request -----------------------------------------------------------------------
if (( DRY_RUN )); then
    log "dry run: not opening the upstream PR; description in $BDIR/PR_BODY.md"
    exit 0
fi
URL=$(cd "$LOOP_DIR" && gh pr create -R "$UPSTREAM" --base "$BASE_BRANCH" --head "${FORK%%/*}:$BRANCH" \
    --title "$TITLE" --body-file "$BDIR/PR_BODY.md") || fail "gh pr create failed"
NUMBER=${URL##*/}
printf 'number=%s\nurl=%s\nbranch=%s\nhead=%s\ncpp_fork_pr=%s\nfork_prs=%s\n' \
    "$NUMBER" "$URL" "$BRANCH" "$HEAD_SHA" "$CPP_PR" "${FORK_PRS[*]}" > "$STATE_DIR/UPSTREAM_PR"
printf '| upstream | %s | [#%s](%s) %s (fork PRs %s) | %s | %s commit(s); %s files; merge onto upstream %s conflict-free; verified %s (merge %s), see %s/VERIFY.md | |\n' \
    "$(date '+%Y-%m-%d %H:%M')" "$NUMBER" "$URL" "$TITLE" "${FORK_PRS[*]}" "${HEAD_SHA:0:9}" \
    "$(repo_git rev-list --count "$BASE_SHA..$HEAD_SHA")" "$(wc -l <<< "$BATCH_FILES" | tr -d ' ')" \
    "${VERIFY_UPSTREAM_SHA:0:9}" "$WHERE" "${PREVIEW_SHA:0:9}" "state/upstream/$BRANCH" >> "$STATE_DIR/HISTORY.md"
log "=== opened upstream PR $URL for fork PRs ${FORK_PRS[*]} ==="
