# Code-First Reconciliation

**Not for a session MAGE started.** If the first message of this session begins `Piece of work:` or
`Review of the piece of work:`, follow that prompt and do not use this playbook.

Use this workflow after merges, refactors, or edits have already changed code and `check_conformance`
reports `drifted_parts` or violated ties, to decide whether code broke a promise or the model needs
updating. For making a planned bugfix inside model boundaries from the start, see
[Code-First Reconcile](code-first-reconcile.md).

## 1. Run baseline conformance and inspect `drifted_parts`

1. Call `repositories` to confirm the `repository` id, index status, and published model staleness.
2. Run `check_conformance(repository=...)` (optionally scoped with `paths=[...]`).
3. Read `ledger` before interpreting results: if graph-dependent families (`ways_in`, `exits`,
   `crossings`) are `"skipped"` because the live index is catching up to the working tree, wait for
   indexing to settle and re-run instead of assuming zero drift.
4. Collect `changed_files`, `drifted_parts`, and each finding's `code`, `path`,
   `affected_requirements`, `affected_cases`, and `affected_specs`.

## 2. Classify each change four ways from real code

For each changed file, moved or renamed symbol, and new caller (`inspect_code`, `touches`), trace
dependencies up to requirements and checks (`trace`) and classify the change from code evidence:

| Observed code change vs. model | Diagnosis | Next step |
|---|---|---|
| Formatting, comments, or internal refactor with `summary_status == "clean"` | **No boundary effect** | No model update needed; preserve existing baseline. |
| Code legitimately moved, split, or added a new path (`spec-code-*`, `way-in-unmodelled`, `crossing-unanswered`, `exit-unanswered`, `quote-not-found`) | **Model or spec drifted** | Update SysML/TLA+ descriptions from the real code; keep historical checks distinct until refreshed. |
| Tests, docs, or commit history confirm an intentional contract change | **Promise changed on purpose** | Update affected requirements, cases, and specs; cite the evidence and request human review of the changed obligation. |
| Code violates an existing port contract, guard, or TLA+ invariant with no authorized change | **Promise broken (code defect)** | Fix the code and add a test; never weaken a property or invent an assumption to silence conformance. |

Remember: a passing tool check or hash match is not human acceptance of a changed obligation, and
prior verification results apply only to the prior code revision until re-run.

## 3. Prototype and verify updates statelessly before refreshing

1. Inspect the current model files and TLA+ specs via `model(repository=..., file=...)` and
   `inspect_model(repository=..., element=..., include_source=True)`.
2. Before publishing, validate draft SysML edits statelessly with
   `validate_model(documents=[...])` and draft TLA+ edits statelessly with `check_spec` (passing
   the draft `.tla` and `.cfg` files, entry specification name, configuration name, and bounded
   `timeout_s`).
3. Confirm an updated TLA+ specification can still catch a real violation (for example, by checking
   that removing the guarded check in a draft produces a counterexample) rather than passing
   vacuously.

## 4. Apply the fix or refresh and report outcomes

Never edit `<repo>/.mage/` manually.

- If code broke a promise: repair the code, run the affected test suite and cited verification
  cases, and re-run `check_conformance` until `"clean"`.
- If the model or specification drifted legitimately: run `derive(repository=..., scope="drifted")`
  (passing `parts=[...]` when refreshing after an internal-only fix) and follow
  `run(run=...)` until the refreshed model publishes (or use `mage-modeling` for manual edits),
  then re-run `check_conformance`.

Report each part in `drifted_parts` with an explicit outcome — **in sync**, **reconciled**,
**code defect**, or **incomplete** — naming the evidence inspected and any remaining unverified gaps.

Sourced/adapted from: <https://github.com/cursor/plugins>, <https://github.com/dynamicalsystemsgroup/mbse_skills>
