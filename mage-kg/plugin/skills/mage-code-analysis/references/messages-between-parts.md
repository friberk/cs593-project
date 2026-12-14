# Messages Between Parts Analysis (Category A)

Use this reference when a part coordinates across network/service boundaries: RPC handlers, HTTP /
webhook endpoints, queues, outbox tables, durable stores, replication/consensus, timers, and crash
recovery. Inspect callers, callees, and handlers via `evidence`, `call_slice`, `graph_context`, and
`read`.

## 1. Reconnaissance Priorities and Concurrency Questions

| Surface | What to Look For |
|---|---|
| **State machine** | Main event loop, role/phase transitions |
| **Message types** | Request, response, event, webhook payload structs |
| **Incoming handlers** | Functions processing RPCs, queue items, HTTP requests, callbacks |
| **Log / journal management** | Append, truncate, replay, compaction, outbox sequence |
| **Persistence** | Stable store commits, transactions, metadata vs. payload writes |
| **Configuration changes** | Membership add/remove, routing changes, epoch transitions |
| **Snapshots** | Snapshot creation, transfer, install, catchup on restart |
| **Network / transport** | Send/receive, retries, idempotency keys, timeouts, backpressure |

Useful search terms: handler names (`handle*`, `on_*`, webhook endpoints), `Request`/`Response`/`Msg`,
`persist`/`commit`/`recover`/`rollback`/`outbox`/`retry`/`timeout`/`idempoten`.

| Concurrency Question | Why It Matters |
|---|---|
| What runs inside one main loop or single DB transaction? | Identifies what is atomic vs. interruptible |
| What runs on separate workers, threads, or async callbacks? | Concurrent paths can see stale state or bypass checks |
| What timers, heartbeats, or background sweepers run independently? | Independent schedules race with foreground requests |
| What locks or row locks protect shared persistent state? | Reveals synchronization vs. unguarded windows |
| What persistent writes happen in what order? | Crash windows live between separate durable writes |

## 2. Seven High-Value Analysis Patterns

### 2.1 Code Path Inconsistency
Locate multiple handlers handling the same protocol rule and check differences (for example, one
response handler validates epoch/version while a fallback/retry handler skips it; one read path checks
lease validity while another reads raw state).

### 2.2 Non-Atomic Persistence and Persistent-vs.-Volatile Split
Look for multi-step durable writes outside a single atomic transaction (write metadata, then payload;
external call, then DB record; install snapshot, then trim log). When code keeps both in-memory and
durable state across crash windows, model them in separate TLA+ variables so a `Crash` action resets
volatile state to persisted truth and **runs no `catch` or `finally` blocks**.

### 2.3 Missing Guards / Validation
Enumerate preconditions across sibling handlers: role/phase validation, epoch/version/sequence check,
only-if-committed/durable guard, idempotency key check.

### 2.4 Reference / Contract Deviation
Look for departures between stated contract/docs and actual handlers: extra fast/optimization path
bypassing normal checks, split execution across async workers, alternate state representation, or
lease timers assumed without fence validation.

### 2.5 Independent Control Loops
Find behavior split across independently scheduled actors: heartbeat/renewal timer vs. foreground
request handler, outbox/snapshot sender vs. main state machine, timeout retry loop vs. webhook
arrival. Each independent loop becomes its own `AgentNext` disjunct.

### 2.6 Recovery / Snapshot / Membership Cross-Product
Check interactions where restarts or background catchup race with live mutations: crash recovery
mid-configuration change, snapshot install racing append/truncate, recovering durable metadata that
lags live state.

### 2.7 Error Handling Gaps
Inspect `if err != nil`, HTTP failure branches, and `catch`/`except` blocks: does an error roll back
earlier durable writes, trigger an idempotent retry, or log and proceed with partially updated state?

## 3. Strong vs. Weak Scenarios and Modeling Implications

- **Strong scenarios** isolate one concrete mechanism: missing message-acceptance guard, non-atomic
  persistence crash window, config/epoch transition race, recovery vs. live-state divergence,
  independent timer/retry loop race, or snapshot lifecycle mismatch.
- **Weak / out of scope:** vague "network bug" buckets with no shared mechanism or trivial logging /
  formatting mistakes (`@nothing`).
- **Modeling implications in `<N>Fill.tla`:** split one handler into multiple guarded variants where
  branches differ; keep separate persistent vs. volatile variables; add explicit crash/recovery and
  timer actions as separate `AgentNext` disjuncts.

## 4. Fault Model — Vocabulary, Not Checklist

Use only failure modes supported by your part's real code and deployment context:

- **Crash and recovery *(canonical headline)*:** server stops, volatile memory is lost (skipping
  `catch`/`finally`), persisted state remains, and restarted state may lag peer views.
- **Situational modes** *(keep bounded counters at `0` in `Bound_*` when scenario-only, enabled via
  `Scenario_*` + `@assumption`)*:
  - Message loss / partition / reorder / duplicate retry delivery
  - Timeout / independent timer firing (caller times out while peer already committed)
  - Non-atomic persistence across separate commits
  - Configuration / membership / epoch change mid-flight
  - Snapshot / catchup transfer racing live updates (plus clock skew or log truncation if code shows it)
- **Composition:** realistic protocol failures often compose two mechanisms (crash mid-non-atomic
  persist, timeout + duplicate delivery, recovery during epoch change).
- **No fabricated adversaries:** preserve all existing idempotency keys, locks, and guards backed by
  `@code` rather than deleting existing code protections.

## 5. Boundary Calls in `<N>Fill.tla`

Every cross-boundary call listed in your `evidence` must have at least one end cited by `@code` in an
action, or carry `\* @not-specified <source> <target> "<why omitted>"` (`spec-boundary-unanswered`).
Calls whose ends are both inside your own part never take `@not-specified`; explain any internal
omissions in your summary instead.

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/netresearch/formal-model-checking-skill>
