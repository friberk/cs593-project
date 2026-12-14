# Shared State and Concurrency Analysis (Category B)

Use this reference when a part coordinates concurrent requests, async tasks, worker pools, caches,
locks, leases, queues, or lock-free shared state. Read core files completely via `read`, `list_files`,
`graph_context`, and `call_slice`.

## 1. Reconnaissance Priorities, Search Cues, and Concurrency Questions

| Area | What to Look For |
|---|---|
| **Linearization points** | `CAS`, `fetch_add`, `swap`, `compare_exchange`, mutex acquire/release |
| **Reclamation** | `epoch`, `hazard`, `debt`, `retire`, `reclaim`, `free`, deferred drop |
| **Resize / migration** | `grow`, `copy`, `transfer`, `promote`, `help`, `rehash` |
| **Fallback / slow path** | help paths, parking, blocking mode, async completion, cancel/abort handlers |
| **Ownership transfer** | `fulfill`, `cancel`, `drop`, `wake`, `unpark`, handoff, lease claim |
| **Bookkeeping state** | counters, flags, per-worker slots, `rem`/`refcount` fields, quotas |

**Concrete search cues and starting targets:**

- Look for synchronization primitives (`pthread_cond`, `pthread_mutex`, `atomic_`,
  `std::condition_variable`, `sync.Cond`, `chan`, `select`, `asyncio.Condition`, `Semaphore`,
  `async`/`await`, `atexit`, `setjmp`) and protocol state names (`ready`, `stop`, `done`,
  `finished`, `pending`, `inflight`, `head`, `tail`, `exiting`).
- Before modeling a concurrent mechanism, inventory before editing `<N>Fill.tla` (recording only
  verified facts in `notes` alongside existing notes): all actors/instances, shared variables,
  every wait point and what wakes it, terminal states (`joined`, `closed`), and resources whose
  ownership moves (slots, buffers, handles). Start first with **waits that have no escape**,
  **resources freed along two paths**, and **errors raised on a different worker/task from the one
  reporting them**.

**Six concurrency questions to map what can interleave:**

| Question | Why It Matters |
|---|---|
| Which atomics or shared variables participate in one logical operation? | Cross-variable ordering gaps hide here |
| What snapshots are cached locally and later re-checked? | Missing re-check bugs live here |
| When is a slot or object retired vs. actually reclaimed? | Use-after-retire / reuse bugs live in this gap |
| What ownership transfers across tasks or callbacks? | Completion-order / double-free bugs hide here |
| How does the fast path differ from the fallback or cancel path? | Asymmetric guard bugs diverge across paths |
| Which state is worker-local view vs. current shared truth? | `<N>Fill.tla` needs both to expose stale views |

## 2. Seven High-Value Analysis Patterns

### 2.1 Split Operation Windows
Inspect API calls that look atomic from outside but run in visible internal stages:
- read snapshot -> validate / confirm
- reserve -> write -> publish
- load pointer -> confirm -> access
- retire -> unlink -> reclaim
- enqueue wakeup -> decrement counter -> complete

### 2.2 Missing Re-Check After Stale Snapshot
Pattern: (1) actor reads shared state into a local snapshot; (2) another actor changes shared state;
(3) original actor writes without re-checking snapshot against current truth. Common sites: resize
helpers, fallback readers, batch operations, iterators, and async flows resuming after `await`.

### 2.3 Memory-Ordering Bridges Across Variables
Look for guarantees depending on ordering across **different** variables or atomics (tail update
implying payload write visible; hazard/slot publish before swap; epoch advance ordered before read;
wakeup visible after status write). Where safety relies only on comments rather than one transaction
or lock, treat ordering as unguarded in `<N>Fill.tla`.

### 2.4 Reclamation / Grace-Period Windows
Trace all four stages: (1) item becomes unreachable; (2) item is retired/queued; (3) readers holding
references drain; (4) item/slot is freed or reused. Ask what protects step 2 -> step 4, whether an
in-flight reader can still touch a retired entry, and whether a slot/generation can be reused early.

### 2.5 Ownership Transfer and Completion Ordering
Inspect detachable task completions, async cancel/drop paths, parker/unpark handoffs, and helper
paths finishing another worker's operation: check whether ownership transfer signals before all writes
from the previous owner have finished.

### 2.6 Fast Path vs. Slow Path Divergence
Compare checks across asymmetric paths touching the same state: single-item vs. batch, optimistic vs.
fallback, blocking vs. non-blocking, initiator vs. helper, normal completion vs. timeout/cancel. Remember
MAGE's shared-variable obligations: whenever multiple instances write a variable, specify a
property comparing two writers (bind two names `\A a, b \in ...`, or add `@shared <var> <prop>`
when the property does not bind two names) plus a 2-writer scenario — or waive the invariant with
`@no-invariant <var> "<reason>"` or the 2-writer scenario with
`@one-at-a-time <var> <path> <symbol> "<quote>" "<reason>"` citing the real lock or single caller.

### 2.7 Bookkeeping Boundary Violations
Check whether API guarantees rest on counters/flags that concurrent paths can skew: bounded capacity,
at-most-once dequeue/consume, no duplicate publication, no orphaned waiter, no stale refcount/epoch.

## 3. Strong vs. Weak Scenarios and Modeling Implications

- **Strong scenarios** group around concrete mechanisms: stale snapshot + missing re-check, memory
  ordering across variables, retire/reclaim lifetime mismatch, wrong wakeup/owner handoff, fast vs.
  fallback divergence, and partial completion/cancellation ordering.
- **Out of scope / weak:** generic statements ("this file uses locks"), data-parallel loops over
  disjoint indices, or language-level UB/aliasing/sub-mutex hardware details with no protocol-level
  state transition (`@nothing` or test-only).
- **Modeling implications in `<N>Fill.tla`:** represent worker-local `pc`/cached views separately
  from shared truth; split actions at load/confirm/publish/reclaim boundaries; model explicit
  retire/reclaim state; enable rare failure modes only in scenarios (`Bound_* == 0`, raised in
  `Scenario_*`).

## 4. Fault Model — Vocabulary, Not Checklist

Treat the failure modes below as vocabulary grounded in your part's actual code, never as a mandatory
checklist to invent where code has no supporting mechanism:

- **Action granularity / thread interleaving *(headline)*:** TLA+ interleaves actions automatically —
  preserve real preemption boundaries (`await`, lock release, `load -> check -> CAS`) rather than
  collapsing steps or adding synthetic preemption wrappers.
- **Situational modes:** cancellation / async drop / close; allocator failure; spurious check/try-lock
  failure; cross-variable visibility skew; ABA / slot or epoch reuse; caller misuse / out-of-order
  sequence; spurious or lost wakeup (plus any domain-specific mode shown in code).
- **Composition:** high-yield failures often combine modes (cancellation during partial cleanup, ABA
  plus missing re-check).
- **No fabricated adversaries:** preserve all existing locks, transactions, and guards backed by
  `@code` — never invent a scenario that removes a real code guard.

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/michael-denyer/agent-formal-verify>
