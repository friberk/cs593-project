---
name: mage-spec-generation
description: MAGE TLA+ specification and Fill.tla patterns; use only inside MAGE derivation sessions or when explicitly authoring MAGE .tla/.cfg artifacts.
metadata:
  mage-managed: "true"
---

# MAGE TLA+ Specification Guide

Write only `<N>Fill.tla` (and `<Piece>Fill.tla` for any piece modelled in place). MAGE writes
`<N>State.tla`, `<N>.tla`, and every `.cfg` file, and checks every step with SANY and TLC when
you call `submit` (or SANY via `check`). Where this skill and the `specification` stage instructions
differ, the stage instructions (`mage-modeling/references/stages/specification-task.md`) govern.

## Index by Task Step and Problem Code

| Stage Step or Problem Code | Read | What It Covers |
|---|---|---|
| Steps 3–5, `spec-decision-unset`, `spec-hold-broken`, `AgentKeepsGenerated`, `UNCHANGED` | [references/writing-a-fill.md](references/writing-a-fill.md) | Generated vs. Fill boundary, real `BillingFill`, 7 concurrency patterns, abstraction mapping, `AgentNext` action splitting, 6-question granularity audit, `attr_` hooks, variable-addition checklist |
| Steps 6 & 8, `spec-check-incomplete`, `spec-check-unfinished`, `spec-check-error` | [references/faults-and-bounds.md](references/faults-and-bounds.md) | Fault counters (`0` in base `Bound_*`, raised in `Scenario_*` + `@assumption`), unbounded reactive steps, `Bound_Req`/`Bound_<A>Inst` rules, multi-action scenarios, small-bound heuristics |
| Step 7, `spec-premise-unreached`, `spec-step-unreached` | [references/properties.md](references/properties.md) | Safety, quiescence-guarded coherence, action formulas, base-bound `@premise` reachability, fairness-free `Spec` stuttering (`<>`/`~>`), TLA+ syntax gotchas |
| `"When a property is violated"` | [references/counterexample-triage.md](references/counterexample-triage.md) | Backward trace reading, 6-category code-fidelity guard audit, 4-branch comparison table, 4 known traps, two allowed outcomes (model missing real guard with `@code` vs. keep violation as finding) |

Before modeling, decide what is worth specifying and classify mechanisms with sibling skill
`mage-code-analysis` (`deciding-what-to-specify.md`, `shared-state.md`, `messages-between-parts.md`,
`state-machines.md`).

Sourced/adapted from: <https://github.com/specular-org/Specular>
