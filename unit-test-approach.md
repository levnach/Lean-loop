# Unit tests for each inference rule

Plan of 2026-12-29, in answer to Nikolaj's comments on the Lean Arena page.
Numbers are from the fork's `lean/arena/results.json` of that day (round 195).

## The concerns, and the short answers

**Is there a single unit test for `nnf-pos` and a single one for `nnf-neg`?**
Yes. The `nnf-pos` formula is also shared with four other rules, so no test is
aimed at `nnf-pos` alone.

**How do I get to the tests?** The page has no links. The tests are at
<https://github.com/levnach/z3/tree/master/lean/python/data/arena/rules>, one
directory per rule, one subdirectory per test, each with `input.smt2` and
`test.json`.

**One test per rule is not enough.** Agreed. The directory layout asked for
exists, but it is nearly empty: 187 tests for 78 rules, 151 of them aimed at one
rule. 54 rules have at most one aimed test, and only 5 have ten or more.

**Are you checking just 78 rules?** 78 is the size of the catalog, not the
number of rules checked:

| | rules |
| --- | --- |
| in the catalog | 78 |
| with at least one test | 57 |
| accepted in every test by at least one Lean checker | 35 |
| tested, but not fully accepted by either checker | 22 |
| without a test | 21 |

The catalog counts sub-rules, such as each Tseitin gate and arithmetic hint, and
covers two proof formats: 44 rules of the legacy proof object and 34 of the
clause log. The compiled checker `z3check` reads clause logs only, so it is
"N/A" for the 44.

**"1/1 passed" next to "UNSUPPORTED".** This is misleading. A test with no
expectation passes when Z3 uses the rule and no wrong variant is accepted. It
does not say that Lean checked the rule. 32 tests have no expectation.

## Why the loop did not produce the tests

- It ranked only gaps of `z3check`. Rules that are N/A there, such as `nnf-pos`,
  were never selected.
- A round had to consist of at most six tests that fail. Tests that document a
  rule's other code paths did not fit.
- Nothing measured how many tests a rule has.

## What changes in this repository

1. **Suite rounds.** PRs now rotate through `coverage`, `suite` and `scale`. A
   suite round takes up to 3 rules and brings each directory to at least 10
   small formulas, starting with `nnf-pos`, `nnf-neg` and `sk`.
2. **One formula per code path.** The test generator finds the places in Z3's
   source that emit the rule, lists the paths to them, and writes one formula
   for each. Its report maps every path to a test or says why it is unreachable.
3. **The driver enforces it** (`tools/rule_suites.py`). It rejects a round when a
   directory is below the minimum, a formula is a copy, a description is
   repeated, or an existing test changed. Every new test must reach its rule. A
   rule with fewer than 10 paths needs a written reason, which the reviewer checks.
4. **A page with links** (`lean-arena/tests.html`). It shows each rule's tests with
   their formulas, links each to GitHub, and says "gap recorded, nothing
   asserted" instead of "passed" where that is the case.

The settings are `RULE_SUITE_MIN`, `RULE_SUITE_RULES` and `RULE_SUITE_FIRST` in
`config.env`.

## What to expect for `nnf-pos` and `nnf-neg`

We probed 20 small formulas. All of them reach a rule, but only four step shapes
appear: `nnf-pos` on `forall`, `iff` and `ite`, and `nnf-neg` on `exists`.
Connectives inside a quantifier-free body give no step of their own. The
source (`src/ast/normal_forms/nnf.cpp`) has more paths, for example `and`, `or`,
`implies` and `not` under negative polarity. Some may need `nnf.mode`, which the
arena does not accept in an input. The first suite round has to settle which are
reachable.

## Decision: `z3check` reads legacy proof objects

Decided on 2026-12-29. The Python scripts are on their way out, and `z3check` reads
clause logs only, so without this the 44 legacy rules would lose their only Lean
checker. Coverage rounds now rank those rules as gaps, in this order:

1. Propositional, equality and arithmetic rules that the scripts accept today.
2. `quant-inst` and `quant-intro`, which need quantified formulas in the checker
   and in its soundness proof.
3. `nnf-pos`, `nnf-neg` and `sk`. Their `~` steps preserve satisfiability only, so
   the soundness proof has to extend the model with the Skolem functions.

`rewrite` steps do not say which rewrite Z3 used. That rule grows case by case from
its suite. `nnf-pos` and `nnf-neg` therefore stay unsupported until the third stage.

## Still open

1. **Supporting these rules in Lean.** More tests will show the gap, not close
   it. See the next section for the decision; the work itself is ahead.
2. **The page Nikolaj used.** `z3prover.github.io/coz3/lean-arena.html` is generated
   in the Z3 repository. The change that links its rules and dots to the tests, and
   says "as expected" instead of "passed", is made on the fork. It shows on that
   page after the next upstream batch and nightly run.
3. **Solver options in tests.** Paths that need `nnf.mode` require a change to the
   arena runner in the Z3 repository.
4. **Pace.** 73 of 78 rules are below the minimum. At 3 rules per suite round that
   is about 25 suite rounds, or 75 PRs at the current rotation. Raise
   `RULE_SUITE_RULES` or give suites more of the rotation to go faster.
5. **Gate time.** Up to four times as many tests will make the arena part of the
   local gate and of CI slower. Measure it after the first suite rounds.

## Done when

- Every rule has 10 tests aimed at it, or a reviewed reason for fewer.
- Every rule without a test has a reason why no formula reaches it.
- Every test can be opened from the page, and no page calls an unsupported rule
  "passed".
