# Model-Artifact Checklist (Pre-Approve & Pre-Reconcile)

Use this checklist before asking a human to approve a design draft (`draft_approve`) and again
before publishing the reconciled model (`draft_reconcile`).

## 1. Requirements and Boundary Checklist

Run this check over every new or edited `requirement def`, `use case def`, and boundary `port def`:

- [ ] **Single obligation per requirement:** No compound `"and"` joining two independent obligations;
      split multi-obligation sentences into separate `requirement def` elements.
- [ ] **EARS pattern clarity:** Each obligation fits one clear form — Ubiquitous (`shall ...`),
      Event-driven (`When ..., shall ...`), State-driven (`While ..., shall ...`), Unwanted behavior
      (`If ..., then ... shall ...`), or Optional feature (`Where ..., shall ...`).
- [ ] **Measurable criteria and units:** Quantitative claims carry a number, unit, tolerance, or
      latency bound and measurement condition (no vague `"fast"`, `"robust"`, `"real-time"`, or
      `"handle gracefully"`).
- [ ] **No design leakage in obligations:** Requirements state *what* and *how well*; algorithm or
      storage choices sit in `part def` / `action def` allocations, not inside requirement text.
- [ ] **One quantity, one place:** Shared limits (timeouts, capacities, retries) are defined once
      and cited rather than duplicated across conflicting requirements.
- [ ] **No silent guesses:** Missing thresholds or stakeholder choices stay marked as owned TBDs
      with open questions surfaced to the human, never silently defaulted.
- [ ] **Assumptions separated from obligations:** External preconditions are separated from what
      the system guarantees, and every monitored input accounts for invalid/stale/missing status.

## 2. Architecture and Delta Integrity Checklist

Run this check after editing `.sysml` files and running `draft_check`:

- [ ] **Add (`@Mage::Planned`):** Every new unimplemented `part def`, `action def`,
      `requirement def`, or `verification def` carries `@Mage::Planned` with non-empty repo-relative
      `target` and `reason`, and does **not** carry `@Mage::Realization` or `@Mage::WayIn`.
- [ ] **Adjust:** Modified `port def` types, directions (`in`/`out`), conjugations (`~`),
      `connection` endpoints, `bind` delegations, and `perform` bindings stay consistent across all
      callers and callees.
- [ ] **Remove:** Deleted parts, ports, requirements, and verification cases leave zero dangling
      `connection`, `satisfy`, `verify`, `import`, or `@Mage::Crossing` references, and
      `DraftScope.removed_targets` accurately reflects files/code slated for retirement.
- [ ] **Observable state machines only:** Any `state def` reflects an explicit named mode or state
      enum in code/design, has every state reachable from `entry`, and has conflict-free guards.

## 3. Formal TLA+ Design Check Checklist

When the draft includes `.tla` / `.cfg` specifications (per
`mage-code-analysis/references/deciding-what-to-specify.md`):

- [ ] **Faithful atomicity boundaries:** Each single lock or DB transaction is one atomic action;
      any `await`, RPC/network boundary, or multi-step durable write is split into separate steps
      that can interleave or fail partway.
- [ ] **Bounded yet non-trivial constants:** Finite bounds are small enough for TLC to finish
      promptly while still exercising multi-actor races (for example, at least 2 concurrent actors
      and an enabled retry/fault budget in adversarial scenarios).
- [ ] **Able to fail (non-vacuous pass):** Confirm invariants are not passing merely because of
      zero reachable states, dead actions, or over-tight assumptions; verify that removing a key
      guard or enabling a fault triggers the expected violation.
- [ ] **Trace replay before fixing:** Walk any TLC counterexample step-by-step against the planned
      design: if the design genuinely allows the bad sequence, repair the design/spec; never delete
      an invariant, shrink bounds, or invent an unbacked assumption just to silence TLC.

## 4. Human Approval and Reconcile Closure Checklist

### Before calling `draft_approve`

- [ ] `draft_check(repository=..., draft_id=..., run_tlc=True)` passed with zero OpenSysML/form
      errors and zero TLC violations on the current snapshot.
- [ ] `draft_diff(repository=..., draft_id=...)` was run and its full delta (`parts`, `ports`,
      `connections`, `actions`, `requirements`, `verification_cases`, `tla_properties`, `@Mage::Planned`,
      and `DraftScope`) was presented to the human along with open questions/TBDs.
- [ ] Explicit human confirmation was obtained before calling `draft_approve` (remembering that a
      passing tool check is not human acceptance).
- [ ] No draft files were edited after approval (which invalidates `approved_tree_sha`).

### Before calling `draft_reconcile`

- [ ] Code additions, adjustments, and obsolete-file removals were implemented strictly within the
      approved `DraftScope` (or the draft was amended, re-checked, and re-approved first).
- [ ] `@Mage::Planned` annotations on implemented elements were replaced by real
      `@Mage::Realization`, `@Mage::WayIn`, `@Mage::Exit`, and `@Mage::Source` ties (unless
      deliberately deferring remaining items with `allow_remaining_planned=True`, which surfaces
      `planned-unimplemented` findings).
- [ ] Verification tests covering affected and new `verification def` cases ran and passed without
      skipped or weakened assertions.
- [ ] After `draft_reconcile` publishes, schedule `derive(repository=..., scope="drifted")` whenever
      generated TLA+ specs, spec ties, or TLC verdicts need refreshing against the final code.

Sourced/adapted from: <https://github.com/dynamicalsystemsgroup/mbse_skills>, <https://github.com/davepoon/buildwithclaude>, <https://github.com/dmoka/skills>, <https://github.com/melodic-software/claude-code-plugins>, <https://github.com/jgsystemsconsulting/jgs-se-knowledge-packs>
