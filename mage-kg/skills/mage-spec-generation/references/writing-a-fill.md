# Writing a `<N>Fill.tla`

Your `<N>Fill.tla` supplies only what cannot be read from the SysML v2 model alone: your part's
internal state (`agentVars`, `AgentInit`), the steps MAGE does not show (`AgentNext`), each
generated step's `<A>_<step>_Guard` and `<A>_<step>_Effect`, finite bounds, scenarios, `@code`
ties, properties, and test outcomes.

## Generated vs. Fill Boundary

MAGE generates two files before each round and overwrites any edits to them:

- **`<N>State.tla`** declares `Req`, `<A>Inst`, generated variables (`step_<A>`, `cur_<A>`,
  `got_<A>_<step>`, `attr_<A>_<name>`, `ch_<port>_<elem>`, `env_<port>_<elem>`), `Bound_Req`,
  `Bound_<A>Inst`, `genVars`, and `structVars` (all generated variables except `attr_` attributes).
- **`<N>.tla`** defines `Init`, `PartNext == ModelNext \/ AgentNext`, `EnvNext`, fairness-free
  `Spec`, and `AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars`.

Never redefine `GenInit`, `Init`, `ModelNext`, `PartNext`, `EnvNext`, `vars`, `Spec`,
`AgentKeepsGenerated`, `Bound_Req`, or `Bound_<A>Inst` in `<N>Fill.tla`, and do not define
`Next` (MAGE checks any unreferenced top-level operator as a property).
Crucially, **MAGE does NOT inject `UNCHANGED structVars` automatically into `AgentNext`**: every
`AgentNext` disjunct that sets no `attr_` variable must end with `/\ UNCHANGED genVars`, and one
that sets an `attr_` variable must write `/\ UNCHANGED structVars` and explicitly leave every other
`attr_` variable unchanged.

A complete valid `BillingFill` module extending `BillingState` looks like this:

```tla
---- MODULE BillingFill ----
EXTENDS BillingState

\* @model BillingFill Billing::Billing

\* The invoice counter, and the invoices issued.
VARIABLES counter, loaded, phase, invoices
\* @model counter Billing::IssueInvoice
\* @code counter services/billing.py issue_invoice "_counter += 1"
\* @model loaded Billing::IssueInvoice
\* @code loaded services/billing.py issue_invoice "_counter += 1"
\* @model phase Billing::IssueInvoice
\* @code phase services/billing.py issue_invoice "global _counter"
\* @model invoices Billing::Invoice
\* @code invoices services/billing.py Invoice "number: str"
agentVars == <<counter, loaded, phase, invoices>>
AgentInit ==
    /\ counter = 0
    /\ loaded = [p \in IssueInvoiceInst |-> 0]
    /\ phase = [p \in IssueInvoiceInst |-> "idle"]
    /\ invoices = {}

\* @assumption concurrent "Nothing in billing.py keeps two calls of issue_invoice apart."
Scenario_concurrent_Req == {"r1", "r2"}
Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}
\* A scenario runs only the actions it names: one that meant an invoice and a refund at once
\* would name both, Scenario_<s>_IssueInvoiceInst and Scenario_<s>_RefundInst.

\* @code IssueInvoice_takeRequest services/billing.py issue_invoice "def issue_invoice("
IssueInvoice_takeRequest_Guard(p, m) == phase[p] = "idle"
IssueInvoice_takeRequest_Effect(p, m) ==
    /\ phase' = [phase EXCEPT ![p] = "toLoad"]
    /\ UNCHANGED <<counter, loaded, invoices>>

\* The number is read from _counter again, after the store.
\* @code IssueInvoice_issue services/billing.py issue_invoice "number=f\"INV-{_counter:05d}\""
IssueInvoice_issue_Guard(p) == phase[p] = "stored"
IssueInvoice_issue_Effect(p) ==
    /\ invoices' = invoices \cup {<<cur_IssueInvoice[p], counter>>}
    /\ phase' = [phase EXCEPT ![p] = "idle"]
    /\ UNCHANGED <<counter, loaded>>

\* @code ch_invoices_amount services/billing.py issue_invoice "total: float"
\* @code ch_invoices_invoice services/billing.py issue_invoice "return Invoice(order_id=order_id"

\* `_counter += 1` is a load and a store: another request can come between them.
\* @model IssueInvoice_Load Billing::IssueInvoice
\* @code IssueInvoice_Load services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Load(p) ==
    /\ phase[p] = "toLoad"
    /\ loaded' = [loaded EXCEPT ![p] = counter]
    /\ phase' = [phase EXCEPT ![p] = "toStore"]
    /\ UNCHANGED <<counter, invoices>>
    /\ UNCHANGED genVars

\* @model IssueInvoice_Store Billing::IssueInvoice
\* @code IssueInvoice_Store services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Store(p) ==
    /\ phase[p] = "toStore"
    /\ counter' = loaded[p] + 1
    /\ phase' = [phase EXCEPT ![p] = "stored"]
    /\ UNCHANGED <<loaded, invoices>>
    /\ UNCHANGED genVars

AgentNext == \E p \in IssueInvoiceInst : IssueInvoice_Load(p) \/ IssueInvoice_Store(p)

\* @model InvoicesHaveANumber Billing::Invoice
\* @requirement InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
InvoicesHaveANumber == \A i \in invoices : i[2] >= 1

\* @model InvoiceNumbersUnique Billing::Invoice
\* @unstated InvoiceNumbersUnique "No file says that an invoice's number is its own."
\* @says InvoiceNumbersUnique "No two invoices have one number."
InvoiceNumbersUnique == \A a, b \in invoices : a[2] = b[2] => a = b

\* @test numbered tests/test_billing.py test_issue_invoice_assigns_an_invoice_number "INV-"
Outcome_numbered == \E i \in invoices : i[2] = 1
====
```

## Match Real Code to a Proven Pattern

| Code Shape | Pattern | Core State to Model | What It Catches |
|---|---|---|---|
| Read-modify-write, counters, check-then-act, locks | `LostUpdate` | Per-worker `pc`/snapshot, shared store, lock owner | Interleaved reads before writes |
| Async fill vs. invalidate, cached views | `CacheAside` | Stale cache slot + backing truth + invalidation step | Stale async fill overwriting newer delete or update |
| Retries, webhooks, at-least-once delivery | `IdempotentRetry` | Request bag, dedup/idempotency key table, side-effect count | Duplicate execution across retry windows |
| Leases, job claiming, pauses, fencing tokens | `JobLease` | Lease holder + epoch/token + stale-worker pause step | Expired lease holder mutating state under a stale token |
| Streams, queues, batching, backpressure | `BatchPipeline` | Bounded queue/batch buffer + worker phase | Lost items, duplicate drain, stuck consumers |
| DAG executors, workflow engines | `DagScheduler` | Node statuses + dependency readiness | Premature dispatch or missed wakeup |
| Persisted status fields + multiple writers | `OrderStateMachine` | Durable status + per-writer transition guards | Conflicting writes or illegal terminal transitions |

## Abstracting Code Without Dropping Real Boundaries

| Source Concept | TLA+ Abstraction in `<N>Fill.tla` |
|---|---|
| Object / workflow with phases | Variables + per-instance `pc[p]` or `phase[p]` states |
| `enum` status | Small set of constants (`{"idle", "loaded", "stored"}`) |
| `atomic<T>` / shared cell | Variable (atomicity is implicit per single TLA+ action) |
| `compare_exchange` | Guarded action testing expected value and updating atomically |
| Thread / worker / request | Element of `<A>Inst` / worker set with `pc[p]` |
| Handle / reference / ownership slot | Logical pointer (present/absent) or reference count |
| Mutex-protected section | Single atomic action (only when one lock spans the whole section) |
| Queue / FIFO buffer | `Seq(Element)` with `Append`, `Head`, `Tail` (or bounded set when unordered) |
| Counter | Bounded `Nat` with increment / decrement |

**Real-boundary preservation rules:**

- **Separate pending and committed state:** When persistence happens across separate writes or a
  remote call precedes a durable write, keep separate pending vs. durable variables.
- **Crashes run no `catch` or `finally`:** Model a crash recovery path by reverting volatile memory
  to persisted state without assuming exception handlers ran.
- **Retain operation history when claims cover history:** Keep a sequence/set of completed requests
  when invariants check uniqueness, ordering, or no double-execution across runs.
- **Never invent locks or coordinators absent from code:** Justify any combined atomic action from a
  real transaction or mutex held across the whole operation, and preserve existing code guards
  rather than removing current fixes.

## Action Granularity and Splitting (`AgentNext`)

TLA+'s default interleaving semantics **already supplies the concurrency adversary**. You express it
by splitting actions at real preemption points rather than adding synthetic scheduler actions.

Split a logical operation whenever:

1. Multiple shared reads or writes happen where another request can execute between them (load ->
   check -> store).
2. Different code paths check different preconditions or update state asymmetrically.
3. Non-atomic persistence writes create a crash window (write A then write B outside one transaction).
4. Independent tasks or callbacks observe shared state asynchronously, or cross an `await` /
   blocking RPC / lock-release boundary.
5. Lock-free or handoff code separates visibility stages (read snapshot -> confirm -> access;
   reserve -> write -> publish; retire -> reclaim; enqueue wakeup -> decrement counter -> complete).

**Wrong (collapsed) vs. Right (split) — `PushNode` vs. `PushLoad -> PushCheck -> PushCAS`:**

```text
\* Wrong (collapsed) — hides every interleaving between load and CAS:
PushNode(t, n) ==
    /\ shared.head /= NULL_PTR
    /\ shared' = [shared EXCEPT !.head =
                    IF @ = pcLocal[t].observed THEN n ELSE @]
    /\ UNCHANGED genVars

\* Right (split) — each boundary exposes an interleaving point:
PushLoad(t) ==
    /\ pcLocal[t].step = "ready"
    /\ pcLocal' = [pcLocal EXCEPT ![t] = [step |-> "loaded", observed |-> shared.head]]
    /\ UNCHANGED shared
    /\ UNCHANGED genVars

PushCheck(t) ==
    /\ pcLocal[t].step = "loaded"
    /\ ... \* validation logic
    /\ pcLocal' = [pcLocal EXCEPT ![t].step = "ready_to_cas"]
    /\ UNCHANGED shared
    /\ UNCHANGED genVars

PushCAS(t) ==
    /\ pcLocal[t].step = "ready_to_cas"
    /\ shared.head = pcLocal[t].observed   \* CAS expected check
    /\ shared' = [shared EXCEPT !.head = pcLocal[t].newNode]
    /\ pcLocal' = [pcLocal EXCEPT ![t].step = "ready"]
    /\ UNCHANGED genVars
```

**Granularity audit — walk every action in `AgentNext` and generated effects:**

| Question | If Yes -> Split Action | If No |
|---|---|---|
| More than one atomic operation that another actor can observe between? | Split | — |
| Releases a lock or yields within this step? | Split | — |
| Spans an `await` / blocking I/O / RPC suspension point? | Split | — |
| Performs `load -> conditional -> store` where the loaded value feeds the store? | Split | — |
| Single CAS, single atomic load, or single atomic store? | — | Already atomic |
| Single lock or DB transaction (`SELECT ... FOR UPDATE`) held across the whole step? | — | Atomic by construction |

Never collapse interruptible steps to shrink state space: bound state space explicitly using
`Bound_*` and `Scenario_*` instead (`references/faults-and-bounds.md`).

**Mechanical split procedure (`phase` / `pc` splitting):**

1. Add the new intermediate value (`"toStore"`) to your per-instance `phase[p]` / `pc[p]` set.
2. Update the first action's `phase'` target to the intermediate state, keeping only first-phase
   variable updates and adding later variables to its `UNCHANGED`.
3. Create the second action guarding `phase[p] = "toStore"`, transitioning to the original next
   state, updating remaining variables, adding earlier variables to `UNCHANGED`, and ending with
   `/\ UNCHANGED genVars`.
4. Add the new action disjunct to `AgentNext == ... \/ NewStep(p)`.

## Setting `attr_` Variables, `UNCHANGED` Order, and Adding Variables

When a generated `<A>_<step>_Effect(p)` sets Boolean decision attributes (`attr_<A>_<name>`), assign
every driven `attr_` variable from the code's tested condition — or choose once with `\E b \in BOOLEAN`
when the condition comes from outside your part — **before** leaving `agentVars` unchanged:

```text
\* @code attr_UpdateAccount_hasErrors accounts/views.py update_account "if form.errors:"
\* @code attr_UpdateAccount_idMatches accounts/views.py update_account "account.id != account_id"
UpdateAccount_validate_Effect(p) ==
    /\ \E e \in BOOLEAN :
        attr_UpdateAccount_hasErrors' = [attr_UpdateAccount_hasErrors EXCEPT ![p] = e]
    /\ \E m \in BOOLEAN :
        attr_UpdateAccount_idMatches' = [attr_UpdateAccount_idMatches EXCEPT ![p] = m]
    /\ UNCHANGED agentVars
```

- Inside `<A>_<step>_Effect(p)`, write **neither** `UNCHANGED genVars` nor `UNCHANGED structVars`
  (MAGE's generated `<A>_<step>(p)` already primes `step_<A>` and leaves untouched `genVars`
  unchanged; putting `UNCHANGED structVars` in `_Effect(p)` disables the step). Prime only the
  driven `attr_` variable(s) plus `agentVars`.
- Inside an `AgentNext` disjunct that sets an `attr_` variable, never pair `attr_<A>_<name>'` with
  `UNCHANGED genVars` (`genVars` includes `attr_`, pinning the attribute and triggering
  `spec-step-unreached`); write `UNCHANGED structVars` and list every untouched `attr_` variable
  instead.
- Never hardcode a decision attribute to one fixed truth value when both `decide` branches exist in
  the model (`spec-step-unreached`).
- Keep `UNCHANGED agentVars` **last** even when `agentVars == <<>>` (TLC refuses an empty tuple
  `UNCHANGED` before every other variable in the action has received its primed value).
- Parenthesize every `IF ... THEN ... ELSE ...` expression inside conjunctions:
  `x' = (IF cond THEN a ELSE b)`.

**Five-location checklist whenever adding a variable (`newVar`) to `<N>Fill.tla`:**

```text
1. VARIABLES ..., newVar          + \* @model and \* @code ties
2. agentVars == <<..., newVar>>
3. AgentInit == ... /\ newVar = initialValue
4. Every action / Effect / AgentNext disjunct:
   - Single var -> tuple:  UNCHANGED counter     ==>  UNCHANGED <<counter, newVar>>
   - Empty -> non-empty:   UNCHANGED agentVars (already covers <<newVar>>, but check Effects)
   - Both IF/THEN/ELSE branches assign or UNCHANGED newVar
   - Every \/ disjunct updates or includes newVar in UNCHANGED
5. Parenthesize IF/ELSE and LET/IN before any trailing /\ UNCHANGED
```

## Frequent `Fill.tla` Pitfalls

| Pitfall | Symptom | Fix |
|---|---|---|
| Redefining `GenInit`, `Init`, `ModelNext`, `PartNext`, `EnvNext`, `vars`, `Spec`, `Bound_Req`, or `Bound_<A>Inst` | SANY duplicate-operator error (`spec-invalid`); defining `Next` flags `spec-tie-missing` / `spec-property-untied` | Define only `AgentInit`, `AgentNext`, and `Scenario_<s>_{Req,<A>Inst}` |
| Omitting `UNCHANGED genVars` in an `AgentNext` disjunct | `AgentKeepsGenerated` violated (`spec-hold-broken`) | Add `/\ UNCHANGED genVars` to every `AgentNext` disjunct (or `UNCHANGED structVars` + other `attr_`) |
| Missing a variable in one branch of `\/` or `IF/ELSE` | Arbitrary next-state values / confusing counterexample | Check every branch primes or lists every variable in `UNCHANGED` |
| Citing line numbers in `@code` | `spec-code-path` / `spec-tie-missing` | Quote a verbatim substring inside `@code <elem> <path> <symbol> "<quote>"` |

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/opum-ai/proof-skills>, <https://github.com/tlaplus/agentskills>, <https://github.com/netresearch/formal-model-checking-skill>
