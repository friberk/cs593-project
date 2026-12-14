# Faults and Bounds

MAGE generates all `.cfg` files from your tags and operators in `<N>Fill.tla`. You control state
space and fault injection through three naming conventions:

1. `Bound_<const> == ...` (`\* @bound <const> "<reason>"` or `@code`) — base bounds checked in the
   main configuration and in `@premise` checks.
2. `Scenario_<name>_<const> == ...` + `\* @assumption <name> "<why code allows it>"` — per-scenario
   constant overrides activating faults or wider concurrency only under that scenario.
3. `TestBound_<outcome>_<const> == ...` — per-test-outcome overrides used only when checking that
   outcome's `.cfg`.

## Bound Non-Deterministic Faults; Never Bound Reactive Progress

Derive every fault action from concrete code evidence in your part — never copy generic wrappers or
model removing an existing guard/lock fixed in code:

- **Bound actions that inject non-determinism:** crashes and restarts, message drops or
  reordering, duplicate retries, timeouts, worker pauses, stale snapshots, premature reclaim. Keep
  these at **`0` in `Bound_<const>`** when only a scenario assumes them, and raise them in
  `Scenario_<name>_<const>`. Check `faultCount < MaxFault` AND increment `faultCount' = faultCount + 1`
  in the **exact same transition** (checking without incrementing allows an unbounded fault loop).
- **Never bound reactive progress:** normal completion of in-flight actions, handlers reacting to
  already-sent requests, dropping an already-flagged stale message, publishing/confirming queued
  work, releasing resources, or reclamation scans. Bounding reactive completion steps hides real
  bugs and leaves model steps unreachable (`spec-step-unreached`).

## MAGE Fault-Bound Pattern (`Bound_*` / `Scenario_*` with Counter Check & Increment)

```tla
---- MODULE RetryFaultPattern ----
EXTENDS Naturals

CONSTANTS MaxRetries
\* @bound MaxRetries "Base check disables retries; Scenario_RetryStorm enables up to two retries."
Bound_MaxRetries == 0

\* @assumption RetryStorm "Client retries up to twice when HTTP acknowledgement drops."
Scenario_RetryStorm_MaxRetries == 2

VARIABLES retries, pending, delivered
agentVars == <<retries, pending, delivered>>

AgentInit ==
    /\ retries = 0
    /\ pending = 1
    /\ delivered = 0

\* Bounded fault: drops ack and schedules retry; check and increment in the same transition.
RetryDelivery ==
    /\ pending > 0
    /\ retries < MaxRetries
    /\ retries' = retries + 1
    /\ delivered' = delivered + 1
    /\ UNCHANGED pending

\* Unbounded reactive progress: completes in-flight delivery without consuming retry budget.
CompleteDelivery ==
    /\ pending > 0
    /\ pending' = pending - 1
    /\ delivered' = delivered + 1
    /\ UNCHANGED retries

\* In a real <N>Fill.tla, end every AgentNext disjunct with /\ UNCHANGED genVars.
AgentNext == RetryDelivery \/ CompleteDelivery
====
```

## Concurrent & Multi-Action Scenarios (`Bound_Req`, `Bound_<A>Inst`)

- **Never redefine `Bound_Req` or `Bound_<A>Inst`:** `<N>State.tla` already defines one request
  and one instance per action for base runs; redefining either causes a duplicate-definition error.
- **Set concurrency via `Scenario_<s>_Req` and `Scenario_<s>_<A>Inst`:** Example from MAGE's
  `BillingFill`: `Scenario_concurrent_Req == {"r1", "r2"}` and
  `Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}`.
- **Multi-action pitfall:** Whenever a scenario defines any `Scenario_<s>_<A>Inst`, MAGE sets every
  unmentioned `<B>Inst` to `{}` in that scenario's `.cfg`. Always list **all** action-instance sets
  required for a cross-action race (such as both `Scenario_<s>_ChargeOrderInst` and
  `Scenario_<s>_RefundInst`).

## Small-Bound Heuristics

Start with the smallest finite sets that preserve all relevant interleavings and expand carefully:

| Dimension | Small Starting Bound | Rationale & Finite-Space Caution |
|---|---|---|
| Concurrent instances in scenario | `2` (or `1` each across two actions) | Minimum needed to expose a two-writer race |
| Distinct keys / slots / items | `2`–`3` | Separates same-key contention from independent keys |
| Monotonic counters / epochs / seqs | Capped (`<= Max`, bound via `Bound_Max`) or wrapping modulo small `N` | An unbounded growing counter never finishes finite BFS |
| Fault injection counters | `0` in base `Bound_*`; `1`–`2` in `Scenario_*` | `1` exposes crash windows; `2` exposes double-retry/reorder |

Remember that an unfinished or depth-truncated check explores no states beyond where it stopped: keep
bounds small enough for complete exhaustive search on the targeted mechanism.

## Resolving `spec-check-error`, `spec-check-incomplete`, and `spec-check-unfinished`

- **`spec-check-error`:** A TLC runtime, type, or domain error (`CHOOSE` on empty set, uninitialized
  variable, subtraction underflow). Fix the operator or guard using TLC's printed words — never adjust
  bounds to mask a TLC error.
- **`spec-check-incomplete` (base check timed out) & `spec-check-unfinished` (scenario, `@premise`,
  or outcome `.cfg` timed out):**
  1. Shrink unrelated domain sets (`Req`, keys, items) and unrelated bounds first.
  2. Cap unbounded monotonic counters (`counter < MaxCounter`, setting `Bound_MaxCounter` for base
     and `Scenario_<s>_MaxCounter` for scenarios) and lower unrelated fault limits rather than
     touching the target mechanism's necessary concurrency. Always guard against the declared
     `CONSTANT` (`MaxCounter`), never `Bound_MaxCounter`, so `Scenario_*` and `TestBound_*`
     overrides take effect.
  3. Never silence a timeout by collapsing split actions (`references/writing-a-fill.md`) or deleting
     properties.

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/paralin/tla-skill>, <https://github.com/dmoka/skills>
