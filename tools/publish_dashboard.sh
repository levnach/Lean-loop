#!/usr/bin/env bash
# Regenerate the status dashboard and publish it on the report site (gh-pages) as dashboard.html.
#
#   tools/publish_dashboard.sh           regenerate, commit, push (under the pages lock)
#   tools/publish_dashboard.sh --local   only regenerate pages/dashboard.html, for `open` in a browser
#
# The runner (run_until_upstream.sh) and upstream.sh call it in the background at their
# milestones; a failure here never stops them. GitHub Pages can take 10 to 25 minutes to show
# a pushed update.
set -uo pipefail

LOOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
# shellcheck source=../config.env
source "$LOOP_DIR/config.env"
# shellcheck source=../lib.sh
source "$LOOP_DIR/lib.sh"
PAGES_DIR="$LOOP_DIR/pages"
ITER_LOG=""

[[ -d "$PAGES_DIR" ]] || { echo "no pages worktree at $PAGES_DIR (loop.sh creates it)" >&2; exit 1; }
if [[ "${1:-}" == --local ]]; then
    python3 "$LOOP_DIR/tools/make_dashboard.py" "$LOOP_DIR" "$PAGES_DIR/dashboard.html" || exit 1
    echo "$PAGES_DIR/dashboard.html"
    exit 0
fi

pages_lock || exit 1
trap pages_unlock EXIT
git -C "$PAGES_DIR" pull -q --ff-only origin "$PAGES_BRANCH" 2>/dev/null || true
# The rule coverage and the Lean Arena page come from the fork's master (ARENA_REF in make_dashboard.py).
git -C "$LOOP_DIR/repo" fetch -q origin master 2>/dev/null || true
python3 "$LOOP_DIR/tools/make_dashboard.py" "$LOOP_DIR" "$PAGES_DIR/dashboard.html" || exit 1
mkdir -p "$PAGES_DIR/lean-arena"
git -C "$LOOP_DIR/repo" show "${ARENA_REF:-origin/master}:doc/lean-arena/progress.html" \
    > "$PAGES_DIR/lean-arena/progress.html.new" 2>/dev/null \
    && sed "s#github.com/$UPSTREAM/tree/master/lean/python/data/arena#github.com/$FORK/tree/$BASE_BRANCH/lean/python/data/arena#g" \
        "$PAGES_DIR/lean-arena/progress.html.new" > "$PAGES_DIR/lean-arena/progress.html" \
    && rm -f "$PAGES_DIR/lean-arena/progress.html.new" \
    || rm -f "$PAGES_DIR/lean-arena/progress.html.new"
# Every unit test by rule, with its formula and a link to its directory.
python3 "$LOOP_DIR/tools/make_rule_tests.py" "$LOOP_DIR" "$PAGES_DIR/lean-arena/tests.html" \
    || echo "warning: lean-arena/tests.html was not updated" >&2
python3 "$LOOP_DIR/tools/make_index.py" "$PAGES_DIR" || exit 1
git -C "$PAGES_DIR" add dashboard.html index.html lean-arena || exit 1
git -C "$PAGES_DIR" diff --cached --quiet && exit 0
git -C "$PAGES_DIR" commit -q -m "Dashboard $(date '+%Y-%m-%d %H:%M')" || exit 1
git -C "$PAGES_DIR" push -q origin "$PAGES_BRANCH" || exit 1
echo "${PAGES_URL%/}/dashboard.html"
