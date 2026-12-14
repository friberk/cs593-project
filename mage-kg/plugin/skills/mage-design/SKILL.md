---
name: mage-design
description: "Use when designing new capabilities, changing system boundaries, or retiring modeled parts top-down in a MAGE model draft before editing code, using MagicGrid stages, @Mage::Planned delta tags, and formal verification."
metadata:
  mage-managed: "true"
---

# Top-Down Model-First Design with MAGE

**Not for a session MAGE started.** MAGE also starts sessions of its own, each for one piece of its
own work. If the first message of this session begins `Piece of work:` or `Review of the piece of
work:`, follow that message and do not use this skill.

Use this skill when Model-Map-First navigation reveals a gap on the map — a greenfield system, a
new capability, a port/boundary/invariant adjustment, or an obsolete part to retire — and you want
to design and check the delta in a durable model draft **before** editing production code.

For bugfixes or refactors that stay inside existing model boundaries, use `mage`
(`code-first-reconcile`) instead. To learn SysML v2 syntax or TLA+ fill authoring in detail, pair
this skill with `mage-modeling`, `mage-sysml-v2`, `mage-spec-generation`, and `mage-code-analysis`.

## The Model-First Draft Lifecycle

Follow these seven steps in order for every Add, Adjust, or Remove change:

1. **Orient on the model map first (Model-Map-First):**
   - Call `repositories` to get the repository id, index status, and published model status.
   - When a published model exists, navigate with `views`, `view`, `search`, `inspect_model`,
     `inspect_code`, and `trace` before reading raw code files so you see existing parts, ports,
     crossings, requirements, verification cases, and TLA+ specs.
   - When no model exists yet (greenfield), confirm the repository state with `repositories` and
     `search` (code search still works before a model is published).

2. **Open a named draft (`draft_open`):**
   - Brownfield: `draft_open(repository=..., title=..., base="current", parts=...)`.
   - Greenfield: `draft_open(repository=..., title=..., base="greenfield")`.
   - The draft lives in `<repo>/.mage/history.sqlite3` and materializes editable files in the
     returned `workspace_path`. While a draft is in `drafting` status, code edits are blocked by
     MAGE hooks until the design is approved.

3. **Author the delta in the draft workspace (Add / Adjust / Remove):**
   - Follow [references/magicgrid-process.md](references/magicgrid-process.md) for top-down
     MagicGrid progression (Context & Requirements -> Logical Architecture & Ports -> Behavior ->
     Verification Cases -> TLA+ Specification) and
     [references/model-artifact-checklist.md](references/model-artifact-checklist.md) for quality
     gates.
   - **Add:** Mark newly planned SysML definitions (`part def`, `action def`, `requirement def`,
     `verification def`) with `@Mage::Planned { target = "<repo-relative-glob-or-path>"; reason = "..."; }`.
     Never combine `@Mage::Planned` with `@Mage::Realization` or `@Mage::WayIn`
     (`planned-already-realized`); `@Mage::Source` is allowed so planned requirements can cite docs.
   - **Adjust:** Modify existing parts, ports, connections, behaviors, requirements, and TLA+
     invariants/actions in the draft workspace so neighbor contracts stay coherent.
   - **Remove:** Delete obsolete parts, ports, connections, requirements, and verification cases
     cleanly so zero dangling `connection`, `bind`, `satisfy`, `verify`, `import`, or
     `@Mage::Crossing` references remain.
   - **Decide what needs TLA+:** Apply the 4-condition suitability gate in
     `mage-code-analysis/references/deciding-what-to-specify.md` before adding `.tla` / `.cfg`
     specs — specify where multi-actor interleavings, crashes, retries, or shared state can break an
     invariant, and skip trivial stateless CRUD.

4. **Check the draft (`draft_check`):**
   - Run `draft_check(repository=..., draft_id=..., run_tlc=True, timeout_s=60)`.
   - `draft_check` validates OpenSysML + MAGE tie-free structural/form rules + SANY/TLC over the
     draft's `.tla`/`.cfg` files, with **zero code-grounding checks**, so pre-edit Add, Adjust, and
     Remove drafts pass when internally consistent while catching broken neighbor ports, dangling
     references, `planned-already-realized`, and TLA+ invariant violations before code changes.
   - Fix every reported problem or violated invariant and re-run `draft_check` until clean.

5. **Present `draft_diff` and obtain explicit human confirmation before `draft_approve`:**
   - Call `draft_diff(repository=..., draft_id=...)` to compute the delta across `parts`, `ports`,
     `connections`, `actions`, `requirements`, `verification_cases`, `tla_properties`, `@Mage::Planned`
     items, and `DraftScope` (`added_targets`, `modified_targets`, `removed_targets`, `touched_parts`).
   - Present the `draft_diff` summary, `DraftScope`, open assumptions/TBDs, and `draft_check`
     (OpenSysML + TLC) outcomes to the user.
   - **Never silently self-approve.** A passing `draft_check` is not human acceptance of changed
     obligations or design decisions. Wait for explicit human confirmation, then call
     `draft_approve(repository=..., draft_id=..., note=...)` (or let the user confirm via the
     host approval prompt or `mage draft approve <draft_id>`).
   - Editing draft files after approval invalidates `approved_tree_sha`, requiring a fresh
     `draft_check` and re-approval.

6. **Implement scoped codegen, tests, and cleanup:**
   - With `status == "approved"`, write code, tests, and deletions matching the approved
     `DraftScope` (`added_targets`, `modified_targets`, `removed_targets`).
   - Replace `@Mage::Planned` on implemented elements with real `@Mage::Realization`, `@Mage::WayIn`,
     `@Mage::Exit`, and `@Mage::Source` ties grounded in the written code and tests, and remove
     obsolete code/tests for retired elements.
   - If implementation exposes a needed contract change, update the draft, re-run `draft_check`,
     present the updated `draft_diff`, and obtain re-approval before continuing.
   - Run the repository tests covering every affected and added verification case.

7. **Reconcile and follow up with `derive(scope="drifted")`:**
   - Run `draft_reconcile(repository=..., draft_id=...)` to verify full live-index code grounding
     and conformance (`check_conformance`) and publish the reconciled model version.
   - For intentional multi-PR rollouts where some `@Mage::Planned` items remain unimplemented, pass
     `allow_remaining_planned=True` so remaining items stay visible in `findings` under
     `planned-unimplemented` rather than being hidden. Pass `abandon=True` to discard an unmerged
     draft cleanly without publishing.
   - Follow up with `derive(repository=..., scope="drifted")` (tracked with `run`) whenever
     generated TLA+ specifications, spec ties, or TLC verdicts need refreshing against finalized code.

## Reference Guides

- [MagicGrid Top-Down Process](references/magicgrid-process.md): problem-space boundary and
  requirements, logical vs. realized architecture, behavioral/formal allocation, and Add/Adjust/Remove
  SysML patterns with `@Mage::Planned`.
- [Model-Artifact Checklist](references/model-artifact-checklist.md): concrete pre-`draft_approve`
  and pre-`draft_reconcile` quality gates for requirements, architecture deltas, TLA+ fidelity, and
  reconciliation closure.
- Sibling guides: `mage-code-analysis/references/deciding-what-to-specify.md`, `mage-sysml-v2`,
  `mage-spec-generation`, `mage-modeling`, and `mage`.

Sourced/adapted from: <https://github.com/dynamicalsystemsgroup/mbse_skills>, <https://github.com/davepoon/buildwithclaude>, <https://github.com/dmoka/skills>, <https://github.com/melodic-software/claude-code-plugins>, <https://github.com/jgsystemsconsulting/jgs-se-knowledge-packs>
