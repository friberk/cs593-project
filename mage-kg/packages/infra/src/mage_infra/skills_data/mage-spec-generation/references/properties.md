# Properties, Premises, and TLA+ Syntax Gotchas

Any top-level operator in `<N>Fill.tla` that no other operator references (outside `Bound_*`,
`Scenario_*`, `Outcome_*`, `TestBound_*`, `AgentInit`, `AgentNext`, `agentVars`, and
`<A>_<step>_{Guard,Effect}`) is treated by MAGE as a property to check. Every property needs
`\* @model <prop> <qualified>` plus either `\* @requirement <prop> <req>` or `\* @unstated <prop>` +
`\* @says <prop>`.

## State Invariants, Quiescence Guards, and Action Formulas

Use the three property categories cleanly:

1. **Core protocol / contract invariants:** Safety properties tied to requirements or `@says`
   (e.g., distinct numbers across issued invoices). For shared variables with multiple writers,
   state a property comparing two writers/outputs (`\* @shared <var> <prop>`) unless exempted.
2. **Scenario / extension invariants:** MAGE checks **all** Fill properties in **both** the base
   `.cfg` and every scenario `.cfg`, so scenario-targeted invariants must still hold (often via an
   implication premise) under base bounds as well as under `Scenario_*` assumptions.
3. **Action formulas and quiescence-guarded coherence:**
   - Use **quiescence-guarded coherence** (`AllSettled => BackingAndCacheAgree`) whenever
     mid-flight staleness between split steps is normal and agreement is required only once in-flight
     work settles.
   - Use **action properties** (`[][status' # status => <<status, status'>> \in Allowed]_status`)
     to enforce valid monotonic state transitions across steps.

Example Fill-shaped module demonstrating a non-vacuous 2-step pending write (`BeginWrite` creates a
dirty mid-flight state before `SyncCache` restores coherence), mutual exclusion (`i # j => ...`),
and a monotonic transition action formula:

```tla
---- MODULE PropertyPatterns ----
EXTENDS Naturals, FiniteSets

CONSTANTS Workers, MaxLedger
Bound_Workers == {"w1", "w2"}
Bound_MaxLedger == 3

VARIABLES phase, ledger, cache, owner
agentVars == <<phase, ledger, cache, owner>>

AgentInit ==
    /\ phase = [w \in Workers |-> "idle"]
    /\ ledger = 0
    /\ cache = 0
    /\ owner = [w \in Workers |-> 0]

\* Step 1: writer updates ledger while cache stays temporarily stale until SyncCache runs.
BeginWrite(w) ==
    /\ phase[w] = "idle"
    /\ ledger < MaxLedger
    /\ phase' = [phase EXCEPT ![w] = "dirty"]
    /\ ledger' = ledger + 1
    /\ owner' = [owner EXCEPT ![w] = ledger + 1]
    /\ UNCHANGED cache

\* Step 2: writer syncs cache back to ledger, releases ownership, and returns to idle.
SyncCache(w) ==
    /\ phase[w] = "dirty"
    /\ cache' = ledger
    /\ phase' = [phase EXCEPT ![w] = "idle"]
    /\ owner' = [owner EXCEPT ![w] = 0]
    /\ UNCHANGED ledger

\* In a real <N>Fill.tla, end every AgentNext disjunct with /\ UNCHANGED genVars.
AgentNext == \E w \in Workers : BeginWrite(w) \/ SyncCache(w)

AllSettled == \A w \in Workers : phase[w] = "idle"
QuiescentCoherence == AllSettled => cache = ledger

DistinctNonZeroOwners ==
    \A i, j \in Workers : (i # j /\ owner[i] # 0) => owner[i] # owner[j]

ValidTransitions ==
    [][ledger' >= ledger]_ledger
====
```

## Premise Reachability (`spec-premise-unreached`, `spec-step-unreached`)

MAGE checks `\* @premise <prop> <PremiseOp>` under the **base bounds** (never under `Scenario_*`
overrides) to prove `<PremiseOp>` is genuinely reachable and the property does not pass vacuously:

- **When `spec-premise-unreached` fires:** Either ensure base bounds reach `<PremiseOp>`, or — when
  `<PremiseOp>` only becomes true under a scenario fault or two concurrent requests — remove
  `\* @premise` from that property, verify it under the scenario, and document in your summary that
  its premise depends on that scenario.
- **When `spec-step-unreached` fires:** Check why an action or `<A>_<step>_Guard` stayed `FALSE`
  under base or scenario bounds (for example, an `UNCHANGED genVars` pinning an `attr_` variable, an
  over-tight guard starving a `decide` branch, or a multi-action scenario setting an unmentioned
  action's `<B>Inst` to `{}`).

## Why MAGE's `Spec` Omits Fairness (Stuttering Breaks `<>` and `~>`)

MAGE's generated `Spec == Init /\ [][PartNext \/ EnvNext]_vars` intentionally contains **no
fairness** (`WF_`, `SF_`). Under standard TLA+ semantics without fairness, any execution is allowed to
stutter forever immediately after a state change: a behavior can satisfy a premise `P` and then halt
before ever taking the step toward `Q`, making `<>Q` or `P ~> Q` fail even when the next action is
enabled.

- A violated eventuality verdict shows only that nothing in MAGE's fairness-free specification forces
  the step — never that the code fails to take it.
- Do **not** write `WF_`, `SF_`, `LiveSpec`, `SYMMETRY`, or `VIEW` in `<N>Fill.tla`: MAGE's generated
  `.cfg` files reject fairness, symmetry, and view directives, and any unreferenced operator such as
  `VIEW` or `LiveSpec` is itself checked as a property.

## TLA+ Syntax and TLC Gotchas

```text
= vs ==          Use == for definitions and = for equality tests ("Was expecting ====" = wrong one).
|-> vs ->        Functions/records use |-> ([k \in Keys |-> 0]); type sets use -> ([Keys -> Nat]).
1-indexed Seq    Sequences are indexed 1..Len(s); s[0] fails in TLC.
IF/ELSE and LET  Parenthesize inside /\ : /\ x' = (IF c THEN a ELSE b); otherwise IF swallows trailing /\.
Negation (-1)    EXTENDS Integers when using negative numbers (e.g., None == -1); Naturals has no unary -.
Mixed types      Keep one type per variable; comparing strings, model values, and integers is legal only when comparing model values.
String < / >     String < and > comparisons are unreliable in TLC; map ordered names to integers instead,
                 e.g. Rank == [idle |-> 1, pending |-> 2, done |-> 3] and compare Rank[a] < Rank[b].
\subseteq        Always write S \subseteq T instead of S \in SUBSET T (SUBSET enumerates 2^|T| elements).
/\ and \/ align  Indentation defines conjunction/disjunction nesting; align bullets carefully.
CHOOSE           CHOOSE x \in S : P(x) throws a TLC error if no element in S satisfies P (or S is empty).
Quantifier pairs Guard two-variable \A: \A i, j \in S : i # j => ..., otherwise i = j self-pairs fail.
Missing UNCHANGED Leaving a variable neither primed nor in UNCHANGED lets TLC assign it arbitrary next values.
```

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/opum-ai/proof-skills>, <https://github.com/basseko/skills>
