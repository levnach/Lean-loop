#!/usr/bin/env bash
# Prepare an upstream batch's merge preview for tools/verify_batch.sh (run by upstream.sh, locally
# or on ripper over ssh): BATCH_DIR/z3 is upstream BASE merged with the fork's BRANCH, which must be
# at HEAD; BATCH_DIR/z3test is a fresh shallow clone of z3test. BATCH_DIR is replaced.
# A relative BATCH_DIR is taken under $HOME. REFERENCE is an optional local clone of z3 whose
# objects speed up the clone (the clone does not keep depending on it); without one, the newest
# sibling lean-batch-*/z3 is used.
# Prints "PREVIEW <merge sha> <upstream sha> <z3test short sha>" last.
# usage: batch_preview.sh BATCH_DIR BRANCH FORK_URL UPSTREAM_URL HEAD BASE [REFERENCE]
set -euo pipefail
D=$1 BR=$2 FORK_URL=$3 UP_URL=$4 HEAD=$5 BASE=$6 REF=${7:-}
[[ "$D" == /* ]] || D=$HOME/$D
rm -rf "$D"; mkdir -p "$D"; cd "$D"
if [[ -z "$REF" ]]; then
    REF=$(ls -d "$(dirname "$D")"/lean-batch-*/z3/.git 2>/dev/null | grep -v "^$D/" | tail -n 1 || true)
    REF=${REF%/.git}
fi
git clone -q ${REF:+--reference "$REF" --dissociate} "$UP_URL" z3
cd z3
git remote add fork "$FORK_URL"
git fetch -q fork "$BR"
[[ "$(git rev-parse FETCH_HEAD)" == "$HEAD" ]] || { echo "fork branch $BR is not at $HEAD"; exit 1; }
git checkout -q -b merge-preview "origin/$BASE"
git -c user.name="Lean loop" -c user.email=noreply@example.com merge -q --no-edit FETCH_HEAD
cd "$D"
git clone -q --depth 1 https://github.com/Z3Prover/z3test.git z3test
echo "PREVIEW $(git -C z3 rev-parse HEAD) $(git -C z3 rev-parse "origin/$BASE") $(git -C z3test rev-parse --short HEAD)"
