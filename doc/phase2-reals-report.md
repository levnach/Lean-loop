# Phase 2 report: reals in the verified Lean checker

Date: 2026-12-09. Plan: `doc/certified-checker-plan.md`. The code is uncommitted in the
worktree `work/checker` (branch `lean-checker-reals`, from upstream master eff8deae2, which
has fork PR #164), under `lean/Z3Checker/` and `lean/checker/`.

## Result

- **The soundness proof covers reals.** `Z3Checker.check_sound` now quantifies over integer,
  rational and Boolean assignments (`ρ : Nat → Int`, `σ : Nat → Rat`, `β : Nat → Bool`). It
  has no `sorry`, and `#print axioms` still lists only `propext`, `Classical.choice` and
  `Quot.sound`. Route B (`native_decide`) works as before.
- **QF_LRA: 16 of the 17 files whose clause log Z3 writes are certified.**
  - 12 have no obligation, including three files that today's pipeline does not export:
    clocksynchro_9clocks induct, LassoRanker Harris Fig1 and Heizmann copyInit.
  - Four have obligations: mode_cntrl 1, current_frame 7, tta 11nodes 1, tta 15nodes 1.
  - uart-18: the normalizer did not finish within 1,200 s.
  - The other 8 files have no clause log. For uart-28 and three Heizmann files, Z3 took over
    600 s. Four LassoRanker files were not run: `state/SCALE.md` records over 120 s for each.
  - Today's pipeline verifies 13 of the 25.
- **The checker takes under 0.3 s on every QF_LRA file**, with at most 77 MB of memory
  (Heizmann copyInit, 67,587 steps). Today's Lean route takes 18.6 s on tta 15nodes and
  15.6 s on clocksynchro_8clocks main_invar.
- **The z3test tests pass.** All 8 `lra_*.smt2` files are certified with no obligation.
- **No regression.**
  - All 17 QF_IDL files and the 6 Boolean tests still certify, with no failed step.
  - The QF_IDL file that had an obligation in Phase 1 (ckt_PROP1_tf_20) now has none.
  - Checker times are within 10% of Phase 1 (parity 10.700: 33.2 s, was 30.4 s).
- **Both checkers agree** (the Lean one and the Python reference) on every certificate,
  including hand-made bad ones:
  - a Farkas step with wrong coefficients is rejected;
  - `x ≤ 0, x ≥ 0` is not refuted, but `x < 0, x ≥ 0` is;
  - `0 < x < 1` is refuted for an integer `x` and not for a real one.

## QF_LRA rows

The rows are the 25 QF_LRA files of `state/SCALE.md`, plus the z3test file.

| file | clause log | normalizer | obligations | checker |
| --- | --- | --- | --- | --- |
| bottom-plate-mixer-chunk-0016 | 0.0 s | 0.0 s | 0 | 0 ms |
| water_tank-node4029 | 0.0 s | 0.0 s | 0 | 0 ms |
| intersection-example-simple | 0.0 s | 0.0 s | 0 | 0 ms |
| clocksynchro_8clocks worst_case_skew | 0.0 s | 0.0 s | 0 | 0 ms |
| windowreal-safe-2 | 0.0 s | 0.1 s | 0 | 2 ms |
| mode_cntrl | 0.0 s | 74.7 s | 1 | 2 ms |
| clocksynchro_3clocks main_invar | 0.0 s | 0.2 s | 0 | 1 ms |
| Carpark2-t1-2 | 0.0 s | 0.1 s | 0 | 2 ms |
| current_frame | 0.1 s | 223 s | 7 | 2 ms |
| clocksynchro_8clocks main_invar | 0.2 s | 0.6 s | 0 | 4 ms |
| Carpark2-ausgabe-6 | 0.2 s | 0.4 s | 0 | 10 ms |
| uart-18 | 209 s | over 1,200 s | - | - |
| clocksynchro_9clocks induct | 124 s | 37.8 s | 0 | 61 ms |
| simple_startup_11nodes | 0.2 s | 141 s | 1 | 6 ms |
| LassoRanker Harris Fig1 | 148 s | 27.5 s | 0 | 9 ms |
| Heizmann copyInit | 534 s | 77.7 s | 0 | 277 ms |
| simple_startup_15nodes | 0.5 s | 300 s | 1 | 46 ms |
| uart-28, Heizmann copy4, init5, copy7 | over 600 s | - | - | - |

Not run: the four LassoRanker files above, and the z3test file `lra_lassoranker`, whose clause
log takes over 600 s.

The obligations are input clauses that Z3 rewrote before logging them. One example is an
assertion `x = ite(c, a, b)` that Z3 restated with its condition written another way. The
two `ite` terms are then different variables, and the normalizer's search does not connect
them within its limits. Proving these steps would mean improving the normalizer; the
checker needs no change.

## What changed

- **Checker** (`Basic`, `Keys`, `Check`, `Parse`; 769 lines in total, was about 680):
  - Linear forms are evaluated over `Rat`.
  - Variable `2n` is integer node `n` and `2n + 1` is real node `n`, so a form over even
    variables only is integer-valued. Its strict comparisons are tightened: `t < 0` becomes
    `t + 1 ≤ 0`.
  - A term's form is a fraction `lin / den`, and comparisons clear the denominators.
  - New key `t < 0`. Farkas allows strict premises: a zero sum with a strict premise of
    positive coefficient is a contradiction.
  - The split cases are `t < 0` and `-t < 0`.
  - An arithmetic `ite` is a variable of its own. The new step `d` cites its definition,
    `(c → v = a) ∧ (¬c → v = b)`.
  - Assumption steps may cite the members of a disjunction (`target`).
  - Forms are divided by their gcd. The quotient is checked by multiplying it back, so the
    proof needs no fact about gcds.
- **Proof** (2,264 lines, was about 1,800):
  - Signs of positive multiples over `Rat`.
  - `IVal`, a valuation whose even variables are integers. The model's valuation rounds
    even variables down, which changes nothing for integer terms.
  - Fractions represent their value (`Frac.Rep`). The arithmetic `ite` step and the new
    keys carry soundness lemmas.
- **Normalizer** (`z3cert.py`, untrusted):
  - It reads Real sorts, rational and decimal constants, and division by a numeral.
  - For input clauses it adds assumption steps backed by RUP (reverse unit propagation),
    and it emits `d` steps.
  - As a capped last attempt it runs a CDCL search with theory conflicts: at a full model,
    an LP finds a Farkas core.
- **Python reference checker** (`refcheck.py`): the same semantics as the Lean checker.

## Next

- Verify on ripper (build, axioms, the QF_IDL, Boolean and QF_LRA rows, route B), then a
  fork PR.
- Normalizer follow-ups:
  - relate equivalent `ite` terms (the obligations above);
  - the time spent in the capped theory search (current_frame 223 s, tta 15nodes 300 s);
  - uart-18.
- Mixed Int/Real problems were deferred. The checker's semantics already allows them, but
  nothing has tested them.
