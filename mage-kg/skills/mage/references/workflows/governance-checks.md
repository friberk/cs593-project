# Governance Checks

**Not for a session MAGE started.** If the first message of this session begins `Piece of work:` or
`Review of the piece of work:`, follow that prompt and do not use this playbook.

Use this workflow when `check_conformance`, `findings`, or violated TLA+ checks expose a recurring
failure pattern and you need to convert the lesson into a durable check without creating pointless
ceremony.

## 1. Apply the recurrence gate first

Not every failure deserves a new guardrail. Every standing check, lint, or hook adds friction to
future work. Convert a failure into a durable mechanism only when at least one holds:

- **Recurred:** The same conformance violation, broken tie, missing exit, or race happened a second
  time.
- **Structurally certain to recur:** The same pattern repeats across sibling parts or files.
- **High cost:** A single occurrence risks data loss, security boundary breach, or silent state
  corruption.

If the failure was an isolated typo or benign one-off, fix the instance and stop.

## 2. Diagnose where the gap lives

Gather concrete evidence with `check_conformance(repository=...)`, `findings(repository=...)`, and
`inspect_model(repository=..., element=..., include_source=True)` to classify what failed:

- **Missing model truth:** Unmodeled entry point, crossing, exit, or stale `@code` tie
  (`way-in-unmodelled`, `crossing-unanswered`, `exit-unanswered`, `spec-code-*`).
- **Missing test observation:** Behavioral change or requirement with no exercising verification case
  or observation (`not-covered`, `observation-uncited`, `quote-not-found`).
- **Missing concurrency or boundary invariant:** Shared-state interleaving or recovery rule never
  checked by TLA+ (`check_spec` or `derive`).
- **Skipped model navigation or unaddressed drift:** Repeated raw edits on modeled files without
  consulting MAGE's map or resolving conformance findings before finishing.

## 3. Pick the smallest durable control

Choose the lightest mechanism that prevents or detects the failure pattern reliably:

1. **Tighten the model or TLA+ specification:** Add the missing requirement, port contract,
   verification case, or invariant (prototype with `validate_model` and `check_spec`, then refresh
   via `derive` or `mage-modeling`).
2. **Add a deterministic test, lint, or type boundary:** Prefer compile-time or fast test failure in
   the repository's own suite over prose reminders.
3. **Tune the `mage hook` enforcement profile (`off | advisory | guided | strict`):**
   - Keep `guided` when advisory model-map nudges and single stop-time conformance prompts suffice.
   - Recommend `strict` when recurring drift slips past advisory prompts: `strict` gates raw reads
     on modeled source files once per session until the model map has been consulted, and blocks
     stop once when `check_conformance` reports `"violated"` (while still failing open on
     `"incomplete"` if the engine is not running).

## 4. Distinguish enforced controls from recommendations

Never claim a proposed check is enforced until it is implemented, wired, and verified. In your
summary, state plainly:

- the recurring failure pattern targeted (and why it passed the recurrence gate);
- what is now **enforced** (tests, model checks, or hook profile changes verified locally);
- what is only **recommended** (left for a human or future change);
- any residual blind spots that automated checks still cannot reach.

Sourced/adapted from: <https://github.com/davisjam/model-based-agentic-software-engineering>
