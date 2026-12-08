#!/usr/bin/env bash
# Verify an upstream batch (run by upstream.sh on this machine, or copied to ripper and run there;
# VERIFY_ON in config.env). Runs on Linux and macOS (GNU bash 4+, coreutils `nproc` and `env -C`).
# usage: verify_batch.sh BATCH_DIR
# BATCH_DIR holds z3/ (the merge preview: upstream master merged with the batch branch, already
# checked out) and z3test/ (a fresh clone). Results go to BATCH_DIR/out/verify.log as "RESULT |
# name | pass/FAIL | Ns" lines, ending with "===== [time] DONE". Every Lean-using command runs one
# at a time, under a watchdog that kills a lean above 12 GB RSS or older than 30 minutes.
set -u
LOOP=$1; REPO=$LOOP/z3; BUILD=$REPO/build; Z3TEST=$LOOP/z3test; OUTD=$LOOP/out; mkdir -p "$OUTD"
LOG=$OUTD/verify.log; : > "$LOG"
export PYTHONPATH=$BUILD/python Z3_EXE=$BUILD/z3 Z3_SOURCE=$REPO
cd "$REPO" || exit 1
# The Python certificate tools: lean/python since 2026-12-07, examples/python before.
if [[ -f lean/python/proof_to_lean.py ]]; then TOOLS=lean/python; else TOOLS=examples/python; fi
# Watchdog. Skips editor lean --server/--worker processes. `ps` sometimes reports an elapsed time
# of hundreds of millions of days (seen on ripper on 2026-11-03 and 2026-11-07); an elapsed time of
# a year or more counts as 0 minutes (an earlier version fell through to minutes = days and killed
# a healthy lean, failing a test).
( while sleep 15; do
    ps -eo pid=,rss=,etime=,comm=,args= | grep -v -e ' --server' -e ' --worker' | awk '$4 ~ /(^|\/)lean$/ {
        n = split($3, a, "[-:]"); mins = 0
        if (n == 4) { if (a[1] < 365) mins = a[1]*1440 + a[2]*60 + a[3] }
        else if (n == 3) mins = a[1]*60 + a[2]
        else mins = a[1]
        if ($2 > 12582912 || mins >= 30) print $1, $2, $3 }' | while read -r pid rss et; do
      echo "[$(date '+%H:%M:%S')] WATCHDOG kill lean pid=$pid rss_kb=$rss elapsed=$et" >> "$LOG"
      kill "$pid" 2>/dev/null; sleep 5; kill -9 "$pid" 2>/dev/null; done
  done ) & WD=$!
trap 'kill $WD 2>/dev/null' EXIT
say() { printf '\n===== [%s] %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$LOG"; }
step() { local name="$1"; shift; local s=$SECONDS; say "$name"; printf '$ %s\n' "$*" >> "$LOG"
  if "$@" >> "$LOG" 2>&1; then echo "RESULT | $name | pass | $((SECONDS-s))s" | tee -a "$LOG"
  else echo "RESULT | $name | FAIL | $((SECONDS-s))s" | tee -a "$LOG"; fi; }

say "HEAD $(git rev-parse HEAD)"
if [[ -r /etc/os-release ]]; then os=$(. /etc/os-release && echo "$PRETTY_NAME"); else os="macOS $(sw_vers -productVersion 2>/dev/null)"; fi
echo "PLATFORM | $os $(uname -m) | $( (gcc --version || cc --version) 2>/dev/null | head -n 1)" | tee -a "$LOG"
step "Release build with Python bindings" bash -c "cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DZ3_BUILD_PYTHON_BINDINGS=ON && cmake --build build --parallel $(nproc)"
step "\`test-z3\` target" ninja -C build test-z3
step "\`test-z3 proof_replay\`" ./build/test-z3 proof_replay
step "\`test-z3 -a\`" ./build/test-z3 -a
step "\`test_proof_certificate.py\`" python3 -m unittest discover --durations 0 -s "$TOOLS" -p 'test_proof_certificate.py'
step "z3test \`scripts/proofs/test_proof*.py\`" python3 -m unittest discover -s "$Z3TEST/scripts/proofs" -p 'test_proof*.py'
step "\`scripts/tests\`" python3 -m unittest discover -s scripts/tests -p 'test_*.py'
step "\`scripts/check_lean.sh\`" ./scripts/check_lean.sh
lean=$Z3TEST/regressions/proofs/lean; art=$OUTD/matrix-artifacts; rm -rf "$art"; : > "$OUTD/matrix.jsonl"
step "Lean-certified Boolean matrix, legacy proof object" python3 "$Z3TEST/scripts/proofs/proof_matrix.py" --z3 "$BUILD/z3" --z3-source "$REPO" --lean --cells legacy-proof-object --timeout 30 --lean-artifacts "$art" --out "$OUTD/matrix.jsonl" "$lean"/boolean_*.smt2 "$lean/unit_resolution.smt2"
step "Lean-certified QF_LRA matrix, clause log" python3 "$Z3TEST/scripts/proofs/proof_matrix.py" --z3 "$BUILD/z3" --z3-source "$REPO" --lean --cells smt-clause-log-nopp --timeout 30 --lean-artifacts "$art" --out "$OUTD/matrix.jsonl" "$lean"/lra_*.smt2
step "\`test_proof_to_lean*.py\`" python3 -m unittest discover --durations 0 -s "$TOOLS" -p 'test_proof_to_lean*.py'
# The slow tier: every test decorated with lean_test_support.slow, found by parsing the test files
# (no hand-kept list; the 2026-11-06 run skipped a new slow test that was missing from one).
mapfile -t SLOW < <(python3 - "$TOOLS" <<'EOF'
import ast, pathlib, sys
for path in sorted(pathlib.Path(sys.argv[1]).glob("test_proof_to_lean*.py")):
    for cls in ast.parse(path.read_text()).body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            # The decorator is written @lean_test_support.slow("reason"): a Call around the name.
            names = [d.func if isinstance(d, ast.Call) else d for d in fn.decorator_list]
            if any((isinstance(d, ast.Attribute) and d.attr == "slow") or (isinstance(d, ast.Name) and d.id == "slow")
                   for d in names):
                print(f"{path.stem}.{cls.name}.{fn.name}")
EOF
)
echo "SLOW TESTS | ${#SLOW[@]} | ${SLOW[*]}" >> "$LOG"
if (( ${#SLOW[@]} )); then
    step "Slow tier (\`Z3_LEAN_SLOW_TESTS=1\`)" env -C "$TOOLS" Z3_LEAN_SLOW_TESTS=1 python3 -m unittest --durations 0 "${SLOW[@]}"
else  # the suite always has slow tests; finding none means the discovery above broke
    step "Slow tier (\`Z3_LEAN_SLOW_TESTS=1\`)" sh -c 'echo "no test decorated with lean_test_support.slow was found" >&2; exit 1'
fi
step "SMT2 regression corpus (\`z3test/regressions/smt2\`)" python3 "$Z3TEST/scripts/test_benchmarks.py" "$BUILD/z3" "$Z3TEST/regressions/smt2"
say "DONE"
