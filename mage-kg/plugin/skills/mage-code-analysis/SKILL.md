---
name: mage-code-analysis
description: MAGE concurrency and distributed protocol analysis checklist; use only inside MAGE derivation sessions or when explicitly auditing part boundaries.
metadata:
  mage-managed: "true"
---

# MAGE Code Analysis Guide

Use this skill during `"Decide what to specify, before you write"` before editing `<N>Fill.tla`.
Inspect repository code read-only using `read`, `list_files`, `graph_context`, `call_slice`,
`evidence`, and `other_kept`. Keep temporary scratch tables in your working reasoning — use
`notes` only for verified facts preserved alongside existing notes, because `notes` overwrites the
file whole and later agents read it as truth.
Where this skill and `specification` stage instructions differ, the stage instructions govern.
There is no git history, issue tracker, shell, network, or helper agent: read core files in full
yourself.

## Step 0 — Classify Your Part and Route to Mechanisms

1. **Always start with [references/deciding-what-to-specify.md](references/deciding-what-to-specify.md):**
   apply the 4-part suitability gate (`@nothing` vs. specifying), predictive smells with the YAGNI
   gate, cross-cutting atomicity & error-gap patterns, 5-point verification checklist, and full MAGE
   tag map.
2. **Category A — Messages Between Parts (`references/messages-between-parts.md`):** read when
   the part handles RPCs, HTTP/webhooks, queues, outbox tables, durable storage, retries, crashes,
   independent timers/loops, membership, or state snapshots.
3. **Category B — Shared State (`references/shared-state.md`):** read when requests/tasks/threads
   share mutable state, locks, leases, caches, counters, queues, `async`/`await` suspension windows,
   cancellation, ownership transfers, or reclaim lifecycles.
4. **Implicit or Hybrid Lifecycles (`references/state-machines.md`):** read when behavior hides
   across `status`/`phase` strings, paired booleans, nullable timestamps, retry counters, or
   multiple writers *(use for TLA+ `specification` only; never invent SysML `state def` during
   `behavior`)*.

Translate chosen mechanisms into `<N>Fill.tla` with sibling skill `mage-spec-generation`.

Sourced/adapted from: <https://github.com/specular-org/Specular>, <https://github.com/davisjam/model-based-agentic-software-engineering>, <https://github.com/kerberosmansour/sunlitorchestra>, <https://github.com/keejkrej/skills>
