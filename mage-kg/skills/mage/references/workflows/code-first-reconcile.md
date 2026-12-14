# Code-First Reconcile

**Not for a session MAGE started.** If the first message of this session begins `Piece of work:` or
`Review of the piece of work:`, follow that prompt and do not use this playbook.

Use this workflow when making a brownfield bugfix or refactor in code while keeping changes inside
the repository's derived model boundaries and verifying every cited verification case.

## 1. Check model state and ownership before editing

1. Call `repositories` to confirm the `repository` id and whether the published model is current or
   stale. If stale, state that before relying on model links.
2. For each file or symbol you expect to edit, run `inspect_code(repository=..., target=...,
   include_source=True)` or `touches(repository=..., paths=[...], include_callers=True, depth=2)`
   to identify:
   - the owning SysML part and any sibling parts that call into it;
   - the ports, crossings, requirements, and TLA+ specifications tied to that code;
   - the cited verification cases and test files.

## 2. Keep the change within model boundaries

- Use `inspect_model(repository=..., element="<PartName>", include_source=True)` and
  `view(repository=..., name=...)` to inspect the owning part's incoming port behaviors, exit paths,
  and cross-part crossings.
- Keep bugfixes and refactors aligned with existing port contracts and shared-state invariants. If a
  fix must alter an external contract, crossing, or error exit, call that out explicitly so the
  model can be reconciled afterward.
- Never edit anything under `<repo>/.mage/` yourself. Only MAGE's own engine and indexing tools
  write there.

## 3. Reproduce, fix, and verify cited verification cases

1. Inspect the verification cases linked by `inspect_code` / `inspect_model` (or read the part's
   SysML file with `model(repository=..., file=...)` to see the exact quoted test assertions and
   observations).
2. Write or update a failing test first that reproduces the bug or guards the refactored behavior.
3. Implement the minimal fix inside the part's boundaries.
4. Run the test suite covering the affected files and every cited verification case, confirming all
   observed checks pass without skipped or relaxed assertions.

## 4. Reconcile model drift after verification

- Summarize:
  - files changed and owning model parts;
  - requirements and verification cases checked (and their observed results);
  - any boundary, behavior, or new test cases that now differ from the published model.
- When code behavior, boundaries, or tests changed relative to the published model, offer to run
  `derive(repository=...)` and follow `run(run=...)` until the refreshed model publishes. To edit
  SysML or TLA+ files manually, switch to the `mage-modeling` skill.
