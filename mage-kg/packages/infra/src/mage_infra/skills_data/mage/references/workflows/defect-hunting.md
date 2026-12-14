# Defect Hunting

**Not for a session MAGE started.** If the first message of this session begins `Piece of work:` or
`Review of the piece of work:`, follow that prompt and do not use this playbook.

Use this workflow when investigating MAGE `findings` and violated TLC counterexample traces to
separate specification gaps from real code defects, and fix real defects with tests.

## 1. Read `findings` without hiding unavailable checks

1. Call `repositories` to confirm the `repository` id and whether the published model is stale.
2. Call `findings(repository=...)` to collect:
   - unmet requirements, unverified cases, and open items;
   - graph-backed reach gaps (parts no test file reaches, cases backed by a reading);
   - source-backed tie gaps (untied ways in, claims resting on no observation);
   - violated TLA+ specification verdicts.
3. Check the unavailable-lists header right after the model version. If any list could not be
   computed (missing frozen graph or changed source digests), report it as unavailable rather than
   claiming zero findings.

## 2. Inspect violated TLC traces (`inspect_model` / `model`)

1. For each violated verdict, call `inspect_model(repository=..., element="<Part>::<Verdict>" or
   "spec:<SpecName>.<property>", include_source=True)` to fetch the verdict, linked specification,
   realizing code, and counterexample trace.
2. Use `model(repository=..., file="<spec-path>", first=..., last=...)` when you need the full
   `<N>Fill.tla`, scenario `.cfg`, or SysML specification context.
3. Read the counterexample backward from the final violating state to State 1:
   - record the exact variable values that falsify the property;
   - find the earliest transition where a permissive guard, stale snapshot, retry, or concurrent
     interleaving enabled the bad path;
   - write down the concrete preconditions in one sentence.

## 3. Separate specification bugs from real code races

Open the realizing code files named by `inspect_model` / `inspect_code(include_source=True)` and
check every transition in the trace against real code guards:

- **Locks and mutual exclusion:** mutexes, leases, DB row locks, unique constraints, or status checks.
- **Conditional acceptance:** epoch, version, sequence, token, or quorum checks before mutating state.
- **Reactive suppression:** replies, heartbeats, or cancellations resetting a pending timer or retry.
- **Atomicity boundaries:** `await` points, lock releases, or separate non-atomic durable writes.

Decide cleanly between the two outcomes:

| Comparison | Diagnosis | Next step |
|---|---|---|
| Code already enforces a guard or atomic step that `<N>Fill.tla` omitted or weakened (or relies on an ungrounded scenario bound) | **Specification gap** | Tighten `<N>Fill.tla` with a `@code` tie via `mage-modeling` (never weaken a valid property to silence TLC). |
| Code has no guard preventing the trace's precondition and interleaving | **Real code race or defect** | Fix the code and lock the interleaving down with a test (Step 4). |

## 4. Fix real code defects with a deterministic test

1. Write a failing test reproducing the exact counterexample preconditions or interleaving (using
   events, barriers, or deterministic hooks rather than arbitrary sleeps).
2. Implement the missing guard, lock, status check, or atomic transaction boundary in code.
3. Re-run the test suite and cited verification cases to confirm green, then offer to run
   `derive(repository=...)` so MAGE re-checks the TLA+ verdicts against the updated code.
