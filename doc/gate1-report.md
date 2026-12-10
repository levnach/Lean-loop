# Gate 1 report: the verified Lean checker for Z3 proofs

Date: 2026-12-08. Plan: `doc/certified-checker-plan.md`. The code is uncommitted in the
worktree `work/checker` (branch `lean-checker`, from upstream master 51ae75bd3), under
`lean/Z3Checker/` and `lean/checker/`.

## Result

Gate 1's go conditions are met, apart from your decision on the trust route.

- **Soundness proof complete.** `Z3Checker.check_sound` and `check_unsat`
  (`lean/Z3Checker/Proof/`) have no `sorry`. `#print axioms` lists only `propext`,
  `Classical.choice` and `Quot.sound`.
- **plan-21 and DTP certify in under a second.** Today's Lean route takes 893 s and 389 s.
  - Compiled checker (route C): 0.13 s and 0.06 s.
  - The same check inside Lean (route B): 0.63 s and 0.54 s.
  - End to end, including Z3's clause log and the normalizer: about 35 s and 10 s.
- **It covers the whole loggable QF_IDL set.** 17 of the 17 QF_IDL files in `state/SCALE.md`
  whose clause log Z3 writes within 600 s are checked, with no failed step. 16 have no
  obligation; one (RTCL `ckt_PROP1_tf_20`) has one.
- **The largest files are faster than today too.** PO4-10-PO4: 4.1 s (today 73.2 s).
  parity 13.400: 6.9 s (today 50.7 s). parity 10.700: 30.4 s (today 162.7 s).
- **Farkas plus RUP did not need the special cases.**
  - Trusted checker: about 680 lines of Lean.
  - Proof: about 1,800 lines.
  - Untrusted normalizer (Python): about 900 lines.
  - Today's pipeline: about 15,000 lines of Python, which produce tactic text.

## What was built

| Piece | Where | Trusted? |
|---|---|---|
| Certificate format `z3cert 1` | header of `lean/checker/z3cert.py` | the format is what the theorem talks about |
| Normalizer: SMT-LIB input + `sat.smt` clause log → certificate | `lean/checker/z3cert.py` | no: every step it writes is checked |
| Checker `check : Cert → Result`, executable `z3check` | `lean/Z3Checker/{Basic,Keys,Check,Parse,Main}.lean` | its code is what the proof covers |
| Soundness proof | `lean/Z3Checker/Proof/{Lin,Rup,Tab,Implies,Flatten,Node,Sound}.lean` | checked by Lean's kernel |
| Reference checker in Python (same semantics, for differential tests) | `lean/checker/refcheck.py` | no |

The checker takes the certificate's graph of terms and formulas and maps each literal to a
canonical key. Keys are hash-consed, and each key is stored with its complement. The checker
then accepts these steps:
- input clauses that an assertion implies structurally;
- tautologies, found by a bounded case-split search;
- Farkas lemmas over linear integer arithmetic, with a split for one disequality;
- reverse unit propagation (RUP) with ordered hints;
- obligations, which the final theorem assumes.

Two normalizer techniques removed every failure and all obligations but one:
- **Tseitin lemmas and simplified input clauses.** Z3 logs some of these as clauses that
  the bounded tautology search cannot justify. The normalizer adds the gate clauses of the
  subformulas involved, each a small tautology. It then runs a small CDCL search; every
  clause it learns is emitted as a RUP step. The checker needs no new rule for this.
- **Linear arithmetic over the integers.** The normalizer recomputes Farkas coefficients
  with an exact rational LP through z3. It does not trust the logged coefficients.

The statement proved:

```lean
theorem check_sound (c : Cert) (h : (check c).empty = true) (ρ : Nat → Int) (β : Nat → Bool)
    (hA : ∀ a ∈ c.assertions.toList, holds c.nodes ρ β a = true)
    (hO : ∀ o ∈ (check c).obligations.toList, clauseHolds c.nodes ρ β o = true) : False
```

## Measurements (QF_IDL, this Mac)

| File | Lean today | z3 + log (s) | normalize (s) | cert (MB) | route C (s) | peak (MB) | obligations |
|---|---|---|---|---|---|---|---|
| planning/plan-21.cvc | 76.9 MB, 893 s | 17.9 | 16.3 | 2.44 | 0.13 | 20 | 0 |
| DTP/DTP_k2_n35_c245_s9 | 33.4 MB, 389 s | 2.8 | 7.2 | 1.03 | 0.06 | 11 | 0 |
| 20210312-Bouvier/vlsat3_c27 | 133.6 MB, not checked since iter-146 | 17.7 | 5.7 | 2.68 | 0.13 | 24 | 0 |
| qlock/qlock-4-10-9.base.cvc | 73.4 MB, 224.8 s | 6.9 | 10.7 | 3.99 | 0.22 | 36 | 0 |
| qlock/qlock-4-10-8.base.cvc | 24.6 MB | 1.6 | 6.1 | 2.40 | 0.15 | 21 | 0 |
| RTCL/b13_tf_30/ckt_PROP3_tf_30 | 18.1 MB, 59.6 s | 0.4 | 1.5 | 1.71 | 0.10 | 20 | 0 |
| RTCL/b13_tf_20/ckt_PROP1_tf_20 | 9.6 MB | 0.3 | 1.5 | 0.34 | 0.02 | 10 | **1** |
| RTCL/b13_tf_10/ckt_PROP1_tf_10 | 0.84 MB, 3.1 s | 0.7 | 0.2 | 0.19 | 0.01 | 7 | 0 |
| Averest/buble_sort/BubbleSort_safe_bgmc007 | 2.95 MB | 0.4 | 0.7 | 1.38 | 0.10 | 19 | 0 |
| Averest/min_max/MinMax_live_blmc002 | 2.79 MB | 0.2 | 0.7 | 0.70 | 0.08 | 20 | 0 |
| Averest/binary_search/BinarySearch_safe_bgmc002 | 0.20 MB, 0.8 s | 0.7 | 0.1 | 0.04 | 0.02 | 5 | 0 |
| mathsat/fischer/FISCHER6-4-ninc | 1.57 MB, 3.0 s | 0.1 | 0.6 | 0.41 | 0.09 | 15 | 0 |
| parity/24.100.graph | 1.13 MB, 3.4 s | 0.2 | 0.4 | 0.21 | 0.10 | 10 | 0 |
| sep/hardware/OOO_neg.3steps | 0.88 MB, 2.4 s | 0.1 | 0.3 | 0.08 | 0.01 | 19 | 0 |
| mathsat/post_office/PO4-10-PO4 | 20.88 MB, 73.2 s | 1.2 | 21.4 | 11.95 | 4.05 | 218 | 0 |
| parity/13.400.graph | 14.42 MB, 50.7 s | 1.7 | 4.4 | 2.74 | 6.86 | 62 | 0 |
| parity/10.700.graph | 45.36 MB, 162.7 s (2026-11-16) | 8.3 | 13.0 | 8.60 | 30.40 | 170 | 0 |

- "Lean today" is from `state/SCALE.md`.
- "route C" is the wall time of `z3check`.
- Six files (jobshop18, vlsat3_c25/c32/c89/c95, and the rest the batch reports) produce no
  clause log within 600 s. This is Z3's solve time with `sat.smt` and logging, as in
  SCALE.md. It is not the checker.

**Route B** (`native_decide` on `parse (include_str "x.cert")`, then `check_unsat`, giving
`∃ c, parse text = .ok c ∧ ¬∃ ρ β, all assertions hold`) took, including about 0.4 s of Lean
startup:

| File | route B (s) | route C (s) |
|---|---|---|
| DTP | 0.54 | 0.06 |
| plan-21 | 0.63 | 0.13 |
| PO4-10-PO4 | 4.67 | 4.05 |
| parity 10.700 | 32.1 | 30.4 |

This needs `precompileModules = true` on the `Z3Checker` library (now in `lakefile.toml`), so
that `native_decide` runs the checker as native code. Without it Lean interprets the checker
and is about 40 times slower: PO4 took 168 s. The axioms are the three standard ones plus the
`native_decide` axiom. The scripts are in `$CLAUDE_JOB_DIR/tmp/routes`.

**Route A** (kernel `decide`) does not work with this checker, even on a 700-byte
certificate. The kernel gets stuck on primitives it cannot reduce:
- string operations in the parser;
- the `HashMap` hashing (an `extern` function).

A kernel-friendly variant would need its own data structures. Given the numbers above, I
don't recommend that.

**Differential test.** On all 17 final certificates, and on every earlier one produced while
developing, the compiled Lean checker and the Python reference agree on every verdict.

**Two size bounds keep the large files linear.**
- PO4-10-PO4 asserts chains of 41,822 nested binary conjunctions. Flattening each level into
  its parent cost quadratic space: an earlier version took 122 s and 14.8 GB. The key table
  now splices a nested conjunction (or disjunction) into its parent only when it has at most
  256 members (`spliceMax`). The tautology search still splices every disjunction one level,
  because the gate clauses of a wide disjunction need it.
- The parity files assert one conjunction of up to 115,040 members. The normalizer assumes
  only the conjuncts connected to the clause it derives (by shared variables, at radius 1, 2,
  4, then all), not the whole conjunction.

## What the theorem does not cover yet

1. **The input bridge.** The theorem is about the certificate's graph of assertions. The
   graph is not proved to be the SMT-LIB input. Today the untrusted normalizer builds it
   from z3's own parse of the input, so a normalizer bug could check a different problem.
   Two ways to close this:
   - (a) `z3check` parses SMT-LIB itself, as the F\* checker does. Its parser is then
     trusted, but it is small and written in Lean.
   - (b) For route B, the generated Lean file states the input as a proposition, and a
     lemma `denote graph ↔ proposition` is proved by `simp`/`decide` (the plan's design).

   This is the first item of Phase 2, before switching anything over.
2. **One remaining obligation.** The RTCL `tf_20` input clause comes from Z3 simplifying an
   assertion. Proving it needs arithmetic between atoms, not only the propositional gate
   encoding. Theory-aware input simplification is Phase 2 work.
3. **One cost left in parity 10.700.** Its 30 s go to `a` steps: the checker tests each
   step's clause against the 115,040 conjuncts in order. Naming the conjunct in the step (a
   format change, with a small proof change) would make this constant per step.
4. **Logic coverage.** So far QF_IDL only: integers, linear, Boolean structure. QF_LRA needs
   rational Farkas without integer tightening. EUF, arrays and the other theories are the
   Phase 2 rules.

## Decisions for you

1. **Trust route.** B (`native_decide`, the same trust as `bv_decide`) or C (the
   executable) or both. A is not practical.
2. **The input bridge.** (a) or (b) above.
3. **Code location.** `lean/Z3Checker` in upstream next to `Z3Proofs`, as in the plan. Is it
   time to open a fork PR with Phases 0–1?
4. **The loop.** Resume it on Phase 2, on the current design, or keep it stopped.
