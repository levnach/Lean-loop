You are writing the title and description of a pull request to `{{UPSTREAM}}` for an automated improvement loop. The loop has merged a batch of pull requests into the fork `{{FORK}}`, and this one upstream pull request submits all of them. You work alone; nobody will answer questions. Do not change the repository, do not push, and do not touch remotes: only read, and write the two output files below.

## The batch

- Branch: `{{FORK}}:{{BATCH_BRANCH}}` at `{{BATCH_HEAD}}`. Its commits are `git log --reverse upstream/{{BASE_BRANCH}}..{{BATCH_HEAD}}` in {{REPO_DIR}}, one per fork PR, plus the commits of the C++ fork PR if there is one.
- Fork PRs in the batch: {{BATCH_FORK_PRS}}. C++ fork PR not merged on the fork, submitted here as its own commits: {{BATCH_CPP_PR}}.
- Why the loop opened it now: {{BATCH_REASON}}.
- Merge preview: {{MERGE_NOTE}}
- The fork PRs' titles and descriptions are in {{ITER_DIR}}/fork-prs.md. Each fork PR the loop opened has an HTML report at `{{PAGES_URL}}/reports/pr-N.html`, linked in its description; a fork PR opened by hand links none and has no report.
- The verification of the merge preview on Linux is in {{ITER_DIR}}/VERIFY.md (the table the driver will insert) and {{ITER_DIR}}/VERIFY.json (platform, head, step details). With `"verdict": "unverified"` nothing ran before submission: VERIFY.md says why, and this PR's CI is the verification.
- The full diff: `git diff upstream/{{BASE_BRANCH}}...{{BATCH_HEAD}}` in {{REPO_DIR}}; `--stat` for the file list.

## What to write

{{ITER_DIR}}/UPSTREAM_TITLE.txt: one line, under 110 characters, saying what the batch certifies or improves (for example "Certify arrays of enumerations, constant-array rewrites, and distincts of more than 32 terms in Lean"). No "Iterations N-M" and no PR numbers.

{{ITER_DIR}}/UPSTREAM_BODY.md, in Markdown, following the structure and tone of the previous upstream description, {{STYLE_EXAMPLE}}:

1. `## Summary`: which fork PRs, kept as separate commits for review; which ones change C++ (name the files) and which are Python, test, and documentation only; then a short bullet list of what they do together. Then one paragraph on the branch: what it is based on, and the merge preview.
2. `## Included changes`: a table with one row per fork PR: `levnach/z3#N`, a short description, and `[Report]({{PAGES_URL}}/reports/pr-N.html)` (`-` for a fork PR without a report).
3. One `##` section per group of related fork PRs (C++ change first if there is one), each saying what was wrong or missing before and what changes, with the main functions, files, and new tests named. Be concrete; take facts from the fork PR descriptions and the diff, not from guesses.
4. `## Trust boundary and review focus`: whether any `.lean` file, axiom, `sorry`, or `--trust` setting changes (check the diff), and the two or three places a reviewer should look first.
5. `## Verification`: one sentence saying how the fork PRs were gated on the fork (the merged ones on the loop's local gate, since the fork runs no GitHub workflows; a C++ fork PR, if any, on the loop's review only; this PR's CI is the first CI run for all of them), then a sentence naming the platform from VERIFY.json (and, if VERIFY.json has `how`, what ran) and saying the checks ran on a merge of this branch with current upstream `{{BASE_BRANCH}}` (if VERIFY.json's verdict is `unverified`, say instead that the branch was not verified before submission and that this PR's CI is its verification). Then a line containing exactly `<!-- VERIFICATION -->` and nothing else: the driver replaces it with the table and its notes from VERIFY.md. Do not copy or restate the table's numbers anywhere else.
6. `## Scope limits`: what the batch still does not certify, from the fork PRs' descriptions and `doc/lean-proof-plan.md`.

Do not add a "Generated with" line; the driver appends it. Write plainly, in full sentences, without hype. Claim only what the fork PR descriptions, the diff, or VERIFY.md support.

Final message: the title, on one line.
