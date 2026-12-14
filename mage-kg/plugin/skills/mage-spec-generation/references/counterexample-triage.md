# Counterexample Triage

When MAGE reports a violated property, TLC has found the shortest finite trace breaking that property
under your specification and scenario bounds. Implementation is ground truth: never weaken a
property to hide a counterexample. MAGE automatically re-runs each violated configuration with
the failed property removed until remaining properties settle; later properties remain `unchecked`
only if the configuration's deadline expires mid-settle, `AgentKeepsGenerated` (`spec-hold-broken`)
fails, or an unnamed multi-temporal violation occurs.

## 1. Read the Trace Backward and Extract Preconditions

Work backward from the final violating state toward State 1:

1. Record the **exact variable assignments** in the last state that falsify the invariant.
2. Diff consecutive states backward along those variables until you reach the **earliest transition**
   whose guard was too permissive, snapshot became stale, or fault fired.
3. State the exact **preconditions** the trace requires (for example, *"worker A held a stale version
   snapshot while worker B completed commit X"*, never vague summaries).

## 2. Code-Fidelity Guard Audit (Search Before Concluding a Fault Exists)

If your reaction to the trace is *"this couldn't happen because..."*, open the real source files with
`read` and check whether an existing guard blocks that precondition:

| Mechanism Category | What to Search For in Code |
|---|---|
| **Reactive suppression** | Receiving X resets or clears state Y (a reply clears a retry flag, a heartbeat resets a timer) |
| **Conditional acceptance** | Handler acts only if epoch, version, status, sequence number, or checksum matches |
| **Mutual exclusion / leases / DB locks** | Mutex, lease, row lock (`SELECT ... FOR UPDATE`), unique constraint, or status check blocking concurrent writes |
| **Reentrancy / in-progress guards** | Action runs only while an `in_progress` / pending flag is clear |
| **Authentication / quorum / token checks** | Action proceeds only when certified by valid token, owner check, or quorum threshold |
| **Rate limits / counters / budgets** | Action stops once an enforced retry counter or quota reaches its limit |

Also check atomicity boundaries (`await`, lock release, non-atomic persistence writes) and note the
core heuristic: **if developers wrote `if !x { return }`, they believed `x` could occur** — allow `x`
to happen in `<N>Fill.tla` while modeling the guard itself.

## 3. Compare Code vs. `<N>Fill.tla` (Four-Branch Decision & Iteration)

| What Code Does vs. Your Fill | Classification & Action |
|---|---|
| Fill models the exact same precondition as code | **Faithful** — check the next precondition in the trace |
| Fill models a weaker precondition than code | **Spec gap** — tighten the action guard and add a `@code` tie |
| Code enforces a guard that Fill omits entirely | **Spec gap** — add the missing guard to `<N>Fill.tla` backed by `@code` |
| Code has no guard stopping this precondition | **Real reachable code behavior** — keep the violation as a finding |

After tightening a guard and running `submit`, if the violation persists, repeat from Step 1: a
second under-modeled guard often hides behind the first.

## 4. Known Fidelity Traps to Double-Check

- **Timeout/timer suppression:** Does receiving progress suppress/reset the timer itself, rather
  than only updating a local counter?
- **Fast-path / fallback gating:** Does `<N>Fill.tla` check the exact lease/token precondition on
  both fast and fallback handlers?
- **Version / epoch advancement:** Does `<N>Fill.tla` require the same state evidence to advance
  an epoch/version as code does?
- **Cleanup / reclaim safety:** Does `<N>Fill.tla` enforce the same reference-count, epoch, or
  visibility check before reclaiming shared state?

## 5. Strictly Two Allowed Outcomes (and Forbidden Escape Hatches)

1. **Missing real code guard (fix `<N>Fill.tla`):** Add the exact guard enforced in code with a
   `\* @code` quote citing the enforcing symbol.
2. **Real reachable trace (keep violation as a finding):** Keep the violated property in
   `<N>Fill.tla` and explain the counterexample trace step by step, the concrete trigger in code,
   and any scenario `@assumption` it relies on in your summary.

**Forbidden:** Never weaken or delete a property, add an ungrounded `@premise` to filter out valid
reachable states, encode wished-for behavior as an unbacked guard, or collapse interruptible steps
into one atomic action. A `review` raises a `fidelity` objection if a property or `@premise` hides
a real code path, or if a guard/atomic step conceals an interruptible window without a `@code` tie.

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/dmoka/skills>
