# Plan: a compiled, verified checker for Z3 proofs, written in Lean

Status: proposal, 2026-12-08. The loop stays stopped until the Phase 1 decision.

## 1. The idea in one paragraph

Today Z3 writes a clause log, Python (`lean/python/proof_clause_log.py`, `proof_to_lean.py`,
about 15,000 lines) turns each proof into a Lean file of tactic proofs, and Lean's elaborator
and kernel check that file step by step. The work grows with the size of the proof text:
plan-21 became 76.9 MB of Lean and took 893 s after one upstream change to `solve_eqs`.
The proposal is to write the checker once, in Lean, as an ordinary program
(`check : Problem → Certificate → Bool`), prove once that it is sound
(`check p c = true → p has no model`), and let Lean compile it to C. A proof is then
checked by running compiled code over a compact certificate, not by elaborating megabytes of
tactics. Lean stops being the place where every proof is checked and becomes the compiler of
one checker whose correctness it has proved.

## 2. What already exists

- **The certificate is already produced.** Z3's `sat.smt` clause log records the clauses
  assumed after simplification, every inferred clause with a justification hint (Farkas
  coefficients, bounds, cuts, EUF congruence, arrays, nonlinear lemmas, or none for a
  reverse-unit-propagation step), and deletions. The current Python reads exactly this. The
  new checker reads the same log, so Z3 needs no change to start.
- **Lean ships a verified, compiled SAT-proof checker.** Lean 4.34 contains
  `Std.Tactic.BVDecide.LRAT`: `check (proof : Array IntAction) (cnf : CNF Nat) : Bool`
  with `check_sound`. `bv_decide` runs it compiled. Its propositional core can be reused or
  copied.
- **The pattern already exists in this repository.** `lean/Z3SeqProofs` (BisimCheck,
  BisimDecide) checks regular-expression facts with a Lean function plus a soundness theorem,
  run by `decide`.
- **F\* has built the same idea.** `fstar/` in upstream (500+ files, #11718 on 2026-12-06):
  a verified checker extracted to an OCaml executable. It reads SMT-LIB and the clause trail
  (`--clause-proofs`), elaborates RUP steps, and reports ACCEPT, PARTIAL (pending
  obligations), UNKNOWN or TIMEOUT. A Lean checker reading the same log gives two
  independently verified checkers of one format. Their disagreements become test cases.

## 3. Architecture

```
SMT-LIB input ──► Z3 (untrusted) ──► clause log ──► normalizer (untrusted, Python or C++)
                                                          │ compact certificate
                                                          ▼
   Lean: Problem (deep embedding of the input)  +  Certificate (ByteArray)
         check : Problem → Certificate → Result         ◄── compiled to C
         check_sound : check p c = ok → ¬ (∃ M, M ⊨ p)  ◄── proved once, by the kernel
```

Parts of the checker, each with its own soundness lemma:

1. **Clause database and RUP/LRAT.** Unit propagation over the database, deletions, the
   empty clause. From Std's LRAT checker or written fresh, with hash-consed literals.
2. **Theory lemma checkers.** Each hint kind gets a function `Hint → Clause → Bool` and a
   lemma saying that the clause holds in every model when the function says yes:
   - LRA, IDL: Farkas, a rational linear combination that sums to `0 < 0`.
   - LIA: integer tightening, cuts, gcd, branch, bound lemmas.
   - EUF: congruence closure along the paths in the hint.
   - Arrays: read-over-write and extensionality instances.
   - Datatypes, enumerations: constructor distinctness, injectivity, recognizers.
   - NLA: the lemmas the current pipeline accepts, last.
3. **The input bridge.** This connects the formula the user wrote to the clauses the log
   starts from: Z3's preprocessing (`solve_eqs`, rewriting, Tseitin, `elim_unused`) has to be
   justified. It is the hardest part, and it is where upstream changes hurt today (#11737).
   Two options:
   (a) The checker re-derives the assumed clauses with its own verified, small preprocessor.
   (b) The certificate carries rewrite steps that the checker checks one by one.
   Start with (b), restricted to the step kinds the current replay already handles.
4. **Obligations instead of failure.** `check` returns `ok` or a list of steps it could not
   check. The theorem becomes `check p c = obligations os → (∀ o ∈ os, holds o) → unsat p`.
   The current tactic pipeline proves the remaining obligations. That is the hybrid route:
   any rule the checker does not cover yet still certifies the old way, and the switch is
   gradual and per rule. (F\*'s PARTIAL verdict is the same idea.)

### Where the result is trusted: three routes

| Route | How the final theorem is obtained | Trusted beyond Lean's kernel | Expected speed |
|---|---|---|---|
| A. Kernel `decide` | `by decide` on `check p c = ok`; the kernel evaluates the checker | nothing (standard axioms only) | slow: kernel evaluation; fine for small certificates |
| B. `native_decide` | the compiled checker runs inside Lean; the theorem cites `Lean.ofReduceBool` | the Lean compiler and runtime (what `bv_decide` trusts) | fast: compiled C |
| C. Standalone executable | `lake build` an executable `z3check input.smt2 cert` | compiler, runtime, and the executable's SMT-LIB parser | fastest; no `.lean` file per proof |

Route B keeps the statement visible: the generated Lean file is small, with the input as a
Lean proposition, the certificate as a byte literal or file, and one `native_decide` line.
The kernel still checks that the proposition is the input's meaning, by `denote p ↔ formula`,
proved by `rfl` or `simp` at a cost linear in the input. Route C is what F\* chose. It is also
the route to the "certified C code" in the original idea: the compiled checker could be
linked into Z3 as a C library (`@[export]` functions) for self-checking at run time.

## 4. Phases and decision gates

**Phase 0: freeze a certificate and a benchmark set (2–3 days).**
- A normalizer that writes the clause log as a compact certificate. It is untrusted, a
  thin layer over the existing `_Terms` and `hint` parsing in `proof_clause_log.py`.
- Benchmarks:
  - plan-21 (76.9 MB of Lean, 893 s) and DTP_k2_n35_c245_s9 (33.4 MB, 389 s), both QF_IDL;
  - three mid-size rows from `state/SCALE.md` in QF_LRA and QF_UF;
  - the z3test `regressions/proofs/lean` matrices for coverage.
- Record today's numbers for each: Lean text size, time, peak memory.

**Phase 1: prototype for propositional logic plus Farkas (1–2 weeks).**
- `lean/Z3Checker/`: clause DB, RUP, Farkas for LRA/IDL with integer tightening, and the
  `Problem` embedding for QF_IDL/QF_LRA.
- `check_sound` proved with no `sorry`. `#print axioms` shows only `propext`,
  `Classical.choice` and `Quot.sound`, plus `Lean.ofReduceBool` for route B.
- The input bridge only for the preprocessing steps plan-21 and DTP need, or with those
  steps returned as obligations and closed by the existing pipeline.
- Measure on plan-21 and DTP: routes A, B and C, time and memory, against 893 s and 389 s.

**Gate 1: decide on evidence.**
- Go: plan-21 and DTP certify by route B or C in under 60 s each (10× faster or more), the
  trust route is acceptable to you, and the soundness proof is complete.
- Stop: only route B is fast and `Lean.ofReduceBool` is not acceptable, or Farkas plus RUP
  already needs most of the 15,000 lines' special cases. Then the loop resumes the current
  design, with plan-21 and DTP as its scale backlog.

**Phase 2: coverage, rule by rule, through the hybrid (the loop's work).**
- Order by how often each hint appears across the z3test corpus and SCALE.md:
  EUF congruence, LIA cuts and bounds, arrays, datatypes and enumerations, the rest of
  preprocessing, NLA.
- Each rule is one iteration: a checker function, its soundness lemma, unit tests, and one
  benchmark whose obligations go away.
- Report per benchmark: verdict (ok / obligations n / failed), time, memory. The tactic
  pipeline keeps working and shrinks.

**Phase 3: switch the default.**
- When the checker covers the regression matrices with zero obligations, the matrices and
  `test_proof_to_lean*` run through the checker. The tactic exporter remains only for the
  obligations that are left, then retires.
- The upstream CI workflow (disabled on 2026-11-18) is re-enabled on the checker, which is
  fast enough for CI.

**Phase 4 (optional).** Link the compiled checker into Z3 as a C library, and run
differential testing against the F\* checker on the same logs.

## 5. What changes in the loop (from Phase 2)

- **Test generator.** Pins tests at three levels:
  - a unit test of the checker function for the rule;
  - a soundness test: a mutated certificate must be rejected;
  - one benchmark whose obligation count must drop.

  The 10-minute rule stays.
- **Implementer.** Writes Lean, not Python text generation. Every change must build with
  `lake build`, contain no `sorry`, and pass an axiom allowlist checked with `#print axioms`
  in the gate.
- **Reviewer.** Checks that every new `check_*` function has its soundness lemma and that the
  lemma's statement is the semantic one, not a restatement of the function.
- **Gate.** Adds `lake build Z3Checker`, the axiom check, the checker unit tests, and the
  benchmark table (time and obligations per benchmark, compared with the base).
- **Phases 0 and 1 are done by hand, not by the loop.** They contain the design decisions
  (embedding, certificate layout, trust route), which the loop's roles are not set up to make.

## 6. Risks

- **Input bridge.** Preprocessing is large and changes upstream. Mitigation: obligations
  first; check only rewrite steps that appear in the benchmarks; consider option (a), a small
  verified preprocessor, if the steps keep changing.
- **Statement mismatch.** The theorem must be about the user's formula, not the normalizer's
  copy. Route B handles this with the kernel-checked `denote p ↔ formula`. Route C has to
  trust or verify the executable's SMT-LIB parser.
- **Performance of Lean-compiled code on large inputs.** Parsing a certificate of tens of MB
  into persistent structures can be slow. Use `ByteArray`, `Array` with in-place updates
  (unique references), and hash-consed term ids. Phase 1 measures this first.
- **Two pipelines at once.** The hybrid keeps both working. The cost is maintaining the
  obligations interface.
- **Clause log format drift** (as in #11718 with LP evidence). Version the certificate and
  keep a format test in the gate.
- **Duplication with F\*.** Agree on one certificate format with the F\* checker's authors
  before Phase 2, so Z3 emits one format that two checkers read.

## 7. Decisions needed from you

1. **Trust route.** Is `Lean.ofReduceBool` (route B, as `bv_decide` uses) acceptable, or
   only routes A and C?
2. **Where the code lives.** `lean/Z3Checker` in upstream Z3 next to `Z3Proofs` and
   `Z3SeqProofs` (recommended), or a separate repository.
3. **F\* coordination.** Contact the F\* checker's authors about a shared certificate format
   now, or after Gate 1.
4. **Phase 1 owner.** I can do Phases 0 and 1 in a branch of the fork, on ripper for the
   measurements, while the loop stays stopped.

## Glossary

- **Certificate**: data that lets a checker confirm a result without searching; here, the
  clause log plus hints.
- **Clause log**: Z3's record of the clauses it assumed, derived, and deleted while proving
  unsatisfiability.
- **RUP (reverse unit propagation)**: a clause is accepted if assuming its negation and
  propagating unit clauses yields a conflict.
- **LRAT**: a SAT proof format where each derived clause lists the clauses its RUP check uses.
- **Farkas coefficients**: nonnegative multipliers of linear inequalities whose sum is a
  contradiction such as `0 < 0`; a certificate for linear real (and, with tightening,
  difference-logic) conflicts.
- **Deep embedding**: formulas represented as Lean data (`Problem`), with a function
  `denote` that gives their meaning, so a program can inspect them.
- **`decide`, `native_decide`**: Lean tactics that prove a decidable proposition by
  evaluation. The first evaluates in the kernel; the second runs compiled code and adds
  the axiom `Lean.ofReduceBool`.
- **Soundness theorem**: the proof that whenever the checker accepts, the input truly has no
  model.
- **Obligation**: a step the checker could not verify, handed to another prover.
