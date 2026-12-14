# Auditing Implicit and Hybrid State Machines

**Scope note:** Use this checklist for the TLA+ **`specification` pass ONLY**. Never invent SysML
`state def` elements during `behavior` unless the code explicitly declares a named state enum or
state chart.

Codebases already run state machines that rarely carry the label: a status column, pairs of booleans
that can contradict each other, nullable timestamps, retry counters, queues, and webhook handlers
that each enforce only part of the rules. The common trap is dumping an obvious enum or describing
the intended design rather than reconstructing the rules executed in code.

## 1. Six-Stratum Coverage Inventory

Enumerate every stratum present in your part before modeling so hidden writers are not missed:

| Stratum | What to Enumerate |
|---|---|
| **Persistence** | Status/phase/stage columns, enum types, lifecycle timestamps, defaults, DB constraints |
| **Inbound events** | Request mutations, webhooks, queue consumers, scheduled/cron jobs, admin endpoints |
| **Outbound effects** | External payments/calls, published events, outbox rows |
| **Coordination** | Locks, leases, transactions, idempotency keys, dedup records, compare-and-set |
| **Integrations** | External/provider status mirrors, OAuth/token lifecycles, sync cursors |
| **Explicit machinery** | State enums, workflow engines, retry wrappers, sagas |

## 2. Nine Writers-First Signals

Start where state changes (**writers first, then readers, then guards**), not from filenames:

| Code Signal | Why It Is a Lead |
|---|---|
| `status`, `state`, `phase`, `stage`, `result` | Explicit case — still verify every writer and permitted transition |
| `*_at` timestamps and nullable lifecycle columns | Encodes state by presence or age; expiry and deletion hide here |
| `is_*`, `has_*`, `can_*`, `enabled`, `active`, `verified` | Paired booleans that can enter mutually contradictory states |
| `retry`, `attempt`, `backoff`, `dead_letter` | Retry and terminal semantics often duplicated unevenly across workers |
| Locks, leases, claims, `version`, CAS on `updated_at` | Implicit concurrency lifecycle protecting shared transitions |
| Queue messages, outbox rows, events, callbacks | Distributed transitions where message presence itself encodes state |
| Sessions, tokens, `expires_at`, `revoked_at` | Time- and revocation-driven state lifecycles |
| Provider payloads and local status mirrors | External states copied incompletely or out of order into local fields |
| Tests, fixtures, ADRs, comments | Claims about intent — compare against code, never substitute for code |

Group fields transitioned together by one writer group; split fields owned by separate subsystems (one
table row often holds multiple distinct machines, such as payment vs. notification state).

## 3. Taxonomy and Reconstruct, Do Not Redesign

Classify each machine's representation:

- **Explicit:** declared enum or state table with transitions managed in one place.
- **Implicit:** state inferred from paired booleans, nullability, timestamps, counters, or queue rows.
- **Hybrid:** named status that separate fields or async side effects can contradict.

Read writers and guards in evaluation order across every layer (input validation, service logic, ORM
hooks, DB constraints/triggers, background jobs, consumers, webhooks), noting branch selectors (config,
environment, callbacks, clocks). Reconstruct what **runs today** — including conflicting guards,
dead branches, and legacy data paths — rather than what someone intended, and tie every write/guard
with `@code` (never line numbers).

## 4. Flag Grouping, Combination Counting, and State x Event Matrix

- **Group flags moving together:** list booleans, status strings, and nullable columns modified in
  the same handler or tested together in one guard condition.
- **Count combinations vs. named states:** compare `2^k` / product combinations against valid states
  (for example, 3 booleans = 8 combinations with only 4 valid states leaves 4 impossible combinations).
  Trace every reachable impossible state back to the line or error path producing it (such as an error
  handler that fails to clear an in-progress flag), and list unreachable combinations explicitly.
- **Build a state x event matrix:** cross every inferred state row against every inbound event,
  timer, retry, and error column, writing the next state or `ignored` in each cell (keep scratch
  matrices in working reasoning, recording only verified transitions if updating `notes`) — blank or
  ambiguous cells expose missing guards and racing handlers.
- **Spot derived vs. stored state and racing async replies:** state copied from another source drifts
  on edits; awaited responses lacking a sequence/abort check let an earlier slow response overwrite a
  newer state.
- **Requirement provenance and enforced-by discipline:** every assumed invariant counts only when a
  reading line relies on it; record whether it is **enforced by code** (type, schema parse, DB
  constraint, or writer guard), **claimed by docs**, **asserted by tests**, or **assumed with no
  enforcer** (*a comment is not enforcement*). Inspect fragile assumption shapes: quiet `default:`
  branches swallowing new enum states, fallback defaults (`?? []`, `?? ""`, `?? 0`) masking missing
  data, unchecked `[0]` indexing, non-null assertions, and mismatched input vs. storage limits.

## 5. Nine Reconstruction Checks (Concrete-Path Discipline)

Before deciding an edge belongs in `<N>Fill.tla`, check each machine for:

1. Safety invariants
2. Reachability, dead ends, and stuck non-terminal states
3. Idempotency and duplicate deliveries
4. Out-of-order and stale events
5. Concurrent races and atomicity boundaries
6. Partial failure and crash windows
7. Overlapping or competing writers
8. Time, expiry, and timeouts
9. External/provider state divergence

*"This looks fragile"* without a concrete transition sequence or conflicting guard is an open
question, not a specification scenario — verify the exact sequence in code before modeling it.

Sourced/adapted from: <https://github.com/keejkrej/skills>, <https://github.com/raphaelsalaja/skills>
