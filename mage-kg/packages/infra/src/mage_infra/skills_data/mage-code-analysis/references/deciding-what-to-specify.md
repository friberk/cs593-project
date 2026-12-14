# Deciding What to Specify

Refusing to specify trivial behavior is a first-class engineering decision ("no model-theater").
Model only the view where the ordering or concurrency failure lives, with the least unnecessary
detail.

## 1. Suitability Gate (Specify vs. `@nothing`)

Specify a part step by step in `<N>Fill.tla` only when all four conditions hold:

1. **Multi-actor or stateful environment:** two or more concurrent requests/actors OR one actor plus a
   stateful/failing environment (crashes, retries, timeouts, out-of-order replies) can observably
   interleave.
2. **Wrong reachable outcome:** a bad interleaving can violate a concrete contract or invariant.
3. **Order sensitivity:** correctness depends on the relative order of steps or partial progress.
4. **Namable scenario:** you can state the adversarial scenario in one clear sentence.

**Record `\* @nothing "<reason>"`** (a legitimate outcome) when a part performs only single-request
stateless validation, pure parsing/formatting/math, simple CRUD with no multi-writer conflict,
read-only mapping, log emission, data-parallel loops over disjoint indices, local mutexes with no
cross-step protocol, or sub-mutex aliasing/floating-point details. For library-owned channels, locks,
or executors, model your part's calling code rather than library internals.

## 2. Predictive Smells (With the YAGNI Gate)

**YAGNI gate:** before adding variables or scenarios for a smell below, name the near-certain
ordering failure it produces in this part's code — if none exists, skip it.

| Trait in Code | Near-Certain Failure Shape | Where to Look & Fill Strategy |
|---|---|---|
| Shared mutable state / read-modify-write | Interleaved read sees stale value before write commits | `references/shared-state.md`; split load and store in `AgentNext` |
| Multi-writer state with >1 terminal transition | Competing `cancel`/`fail`/`complete` writers corrupt record | Enumerate terminal edges; check CAS vs. blind overwrite |
| Implicit lifecycle across flags/timestamps | Impossible boolean combination or skipped cleanup | `references/state-machines.md`; reconstruct writers & state x event table |
| Retries, queues, or delayed jobs (T+1...T+N dynamics) | Duplicate execution, stale reply, or stuck retry tail | `references/messages-between-parts.md`; agent-added fault retry budget (`0` in base, raised in `Scenario_*`; generated SysML behavior loops keep their base repeat bound so steps stay reached) |
| Second copy of logic or state (fast vs. slow path; cache vs. store) | Paths enforce different checks or async fill overwrites delete | Compare every writer/reader; check quiescence coherence |
| External side effect paired with durable write | Crash or timeout between external call and commit | Split pending vs. committed state + explicit `Crash` action |
| Invariant stated only in comments ("only one", "never empty") | Callers or recovery violate unguarded assumption | Verify enforcer; record `@requirement` or `@unstated` + `@says` |
| Silent `catch`/`except` or step-1-done / step-2-failed write | Partial durable mutation without rollback or cleanup | Model partial failure transition explicitly (`Crash` skips `catch`/`finally`) |

## 3. Common Cross-Cutting Analysis Patterns

- **Map atomicity boundaries:** for each major operation, separate what reads/writes happen as a
  single atomic step (one lock or DB transaction) from what crosses an interleaving point (`await`,
  lock release, separate durable writes, RPC send/reply). This determines how `AgentNext` splits.
- **Code path inconsistency:** list all handlers touching the same state or operation and compare
  which preconditions and updates each path enforces vs. skips.
- **Developer signals:** while reading core files completely with `read`, check `TODO`, `FIXME`,
  `HACK`, `XXX`, `BUG`, and `WARN` comments as leads (verify against actual code, never trust blindly).
- **Error handling gaps:** inspect `if err != nil` and `catch`/`except` handlers — when step 1
  succeeds and step 2 fails, is step 1 rolled back or left inconsistent?
- **Read core files in full and group by mechanism:** never skim excerpts alone; group findings into
  one scenario per mechanism (for example, "stale reply resets newer phase") regardless of how many
  files it spans.

## 4. Five-Point Verification Checklist (Before Specifying a Scenario)

For every candidate failure mechanism, confirm from the code before claiming a scenario:

1. **Re-read exact lines in context:** surrounding callers or wrappers may hold guards.
2. **Compensating mechanisms:** check whether a lock, uniqueness constraint, sweeper, or timeout
   repairs or blocks the state elsewhere.
3. **Full execution path:** trace from entry point — can the preconditions actually hold together?
4. **Design intent:** inspect code comments and neighboring paths to confirm intended vs. accidental
   behavior.
5. **Triggerability:** verify a real boundary sequence or fault can reach the interleaving.

## 5. Recording Every Decision Inside `<N>Fill.tla`

Write every decision as MAGE tags inside `<N>Fill.tla` (no external brief or defect ledger):

- `@model <element> <qualified>` (every module, variable, constant, action, and property),
  `@code <element> <path> <symbol> "<quote>"` (exact substring; never line numbers), and
  `@bound <const> "<reason>"`.
- `@assumption <scenario> "<reason>"` + `Scenario_<scenario>_*` (remember: any scenario setting `<A>Inst` sets unmentioned `<B>Inst = {}`).
- Properties & obligations: `@requirement` / `@no-property`, `@unstated` + `@says`, `@premise`, `@shared` / `@no-invariant` / `@one-at-a-time`, `@exit-not-modelled`.
- Test outcomes: `@test` + `Outcome_*` (plus `TestBound_*`), `@not-expressible`, `@not-a-test-outcome`.
- Boundary scope: `@not-specified` (cross-boundary unanswered calls **only** — internal calls never take `@not-specified`, explain them in your summary) and `@nothing` (part skipped).

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/davisjam/model-based-agentic-software-engineering>, <https://github.com/kerberosmansour/sunlitorchestra>, <https://github.com/michael-denyer/agent-formal-verify>, <https://github.com/opum-ai/proof-skills>, <https://github.com/netresearch/formal-model-checking-skill>, <https://github.com/raphaelsalaja/skills>
