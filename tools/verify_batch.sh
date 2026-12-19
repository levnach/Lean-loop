#!/usr/bin/env bash
# Verify an upstream batch (run by upstream.sh on this machine, or copied to ripper and run there;
# VERIFY_ON in config.env). Runs on Linux and macOS (GNU bash 4+, coreutils `nproc` and `env -C`).
# usage: verify_batch.sh BATCH_DIR [LEAN_WORKERS [SLOW_TIER]]
# BATCH_DIR holds z3/ (the merge preview: upstream master merged with the batch branch, already
# checked out) and z3test/ (a fresh clone). Results go to BATCH_DIR/out/verify.log as "RESULT |
# name | pass/FAIL | Ns" lines, ending with "===== [time] DONE". The Lean reconstruction modules
# run on LEAN_WORKERS processes (default 1; upstream.sh passes LEAN_VERIFY_WORKERS on ripper only),
# every other Lean-using command one at a time. SLOW_TIER is "run" (default) or "skip" (upstream.sh
# decides). A watchdog kills a lean above 12 GB RSS or older than 30 minutes, and the youngest lean
# while all of them together exceed LEAN_TOTAL_MAX_KB.
set -u
LOOP=$1; REPO=$LOOP/z3; BUILD=$REPO/build; Z3TEST=$LOOP/z3test; OUTD=$LOOP/out; mkdir -p "$OUTD"
LEAN_WORKERS=${2:-1} SLOW_TIER=${3:-run}
[[ "$LEAN_WORKERS" =~ ^[1-8]$ ]] || { echo "LEAN_WORKERS must be 1 to 8, not '$LEAN_WORKERS'" >&2; exit 2; }
[[ "$SLOW_TIER" == run || "$SLOW_TIER" == skip ]] || { echo "SLOW_TIER must be run or skip, not '$SLOW_TIER'" >&2; exit 2; }
LEAN_TOTAL_MAX_KB=${LEAN_TOTAL_MAX_KB:-44040192}  # 42 GB of ripper's 60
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
    ps -eo pid=,rss=,etime=,comm=,args= | grep -v -e ' --server' -e ' --worker' | awk -v total_max="$LEAN_TOTAL_MAX_KB" '$4 ~ /(^|\/)lean$/ {
        n = split($3, a, "[-:]"); mins = 0; secs = 0
        if (n == 4) { if (a[1] < 365) { mins = a[1]*1440 + a[2]*60 + a[3]; secs = mins*60 + a[4] } }
        else if (n == 3) { mins = a[1]*60 + a[2]; secs = mins*60 + a[3] }
        else { mins = a[1]; secs = a[1]*60 + a[2] }
        total += $2
        if ($2 > 12582912 || mins >= 30) { print $1, $2, $3; killed[$1] = 1 }
        else if (young == "" || secs < young_secs) { young = $1; young_secs = secs; young_line = $1 " " $2 " " $3 } }
        END { if (total > total_max && young != "" && !(young in killed)) print young_line, "total_rss_kb=" total }' | while read -r pid rss et _; do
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
printf '%s\n' "${SLOW[@]}" > "$OUTD/slow-tests.txt"
# The reconstruction modules (and, with the slow tier, their slow tests in the same processes) on
# LEAN_WORKERS workers. Modules go to workers longest first, timed by the newest earlier
# verification log next to this one (60 s for a module it does not time).
lean_modules() {
    local plans=$OUTD/lean-workers rc=0 plan pid history
    local -a pids=()
    rm -rf "$plans"; mkdir -p "$plans"
    history=$(ls -t "$(dirname "$LOOP")"/lean-batch-*/out/verify.log 2>/dev/null | grep -v "^$LOOP/" | head -n 1 || true)
    python3 - "$TOOLS" "$LEAN_WORKERS" "$SLOW_TIER" "$plans" "$OUTD/slow-tests.txt" "$history" <<'EOF' || return 1
import pathlib, re, sys
tools, workers, slow_tier, plans, slow_file, history = sys.argv[1:7]
workers, slow = int(workers), set(pathlib.Path(slow_file).read_text().split())
modules = sorted(p.stem for p in pathlib.Path(tools).glob("test_proof_to_lean*.py"))
times = {}
if history:
    for line in pathlib.Path(history).read_text(errors="replace").splitlines():
        m = re.match(r"^([0-9.]+)s\s+\S+ \(([\w.]+)\)$", line)
        if m and (slow_tier == "run" or m.group(2) not in slow):
            times[m.group(2)] = float(m.group(1))
weight = {m: sum(t for test, t in times.items() if test.split(".", 1)[0] == m) or 60.0 for m in modules}
loads = [[0.0, []] for _ in range(workers)]
for module in sorted(modules, key=lambda m: -weight[m]):
    load = min(loads, key=lambda l: l[0])
    load[0] += weight[module]
    load[1].append(module)
for k, (seconds, chosen) in enumerate(loads):
    if chosen:
        pathlib.Path(plans, f"plan.{k}").write_text("\n".join(chosen) + "\n")
        print(f"LEAN WORKER | {k} | about {seconds:.0f} s | {' '.join(chosen)}")
EOF
    for plan in "$plans"/plan.*; do
        if [[ "$SLOW_TIER" == run ]]; then
            (cd "$TOOLS" && Z3_LEAN_SLOW_TESTS=1 xargs python3 -m unittest --durations 0 < "$plan") > "$plan.log" 2>&1 &
        else
            (cd "$TOOLS" && xargs python3 -m unittest --durations 0 < "$plan") > "$plan.log" 2>&1 &
        fi
        pids+=("$!")
    done
    for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
    for plan in "$plans"/plan.*.log; do printf '\n--- %s\n' "$(basename "$plan" .log)"; cat "$plan"; done
    return $rc
}
if (( ! ${#SLOW[@]} )); then  # the suite always has slow tests; finding none means the discovery above broke
    step "Slow tier (\`Z3_LEAN_SLOW_TESTS=1\`)" sh -c 'echo "no test decorated with lean_test_support.slow was found" >&2; exit 1'
fi
echo "LEAN WORKERS | $LEAN_WORKERS" >> "$LOG"
if [[ "$SLOW_TIER" == run ]]; then
    step "\`test_proof_to_lean*.py\` with the slow tier (\`Z3_LEAN_SLOW_TESTS=1\`)" lean_modules
else
    echo "SKIPPED | Slow tier (\`Z3_LEAN_SLOW_TESTS=1\`) | the batch changes no C++, upstream changed no code since the batch's base, no file changed on both sides, and every fork PR passed the slow tier on the loop's local gate" >> "$LOG"
    step "\`test_proof_to_lean*.py\`" lean_modules
fi
step "SMT2 regression corpus (\`z3test/regressions/smt2\`)" python3 "$Z3TEST/scripts/test_benchmarks.py" "$BUILD/z3" "$Z3TEST/regressions/smt2"
say "DONE"
