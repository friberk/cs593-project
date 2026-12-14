# Explore and Impact

**Not for a session MAGE started.** If the first message of this session begins `Piece of work:` or
`Review of the piece of work:`, follow that prompt and do not use this playbook.

Use this workflow when answering *"how does this work?"*, *"where does this live?"*, or *"what does
a change here touch?"* in a repository with a MAGE model.

## 1. Anchor on repository and model state

1. Call `repositories` to get the `repository` id, index status, and published model version.
2. Note whether the model is stale relative to the repository's current code. If stale, say so
   before relying on model links and offer to refresh with `derive`.

## 2. Survey the map (`views` / `view` / `search`)

- **System & part overview:** call `views(repository=...)` to list available views, then
  `view(repository=..., name=...)` to inspect parts, ports, connections, and realizing file patterns.
- **Keyword or symbol lookup:** call `search(repository=..., text=..., domain="both")` (narrow
  with `domain="code"` or `"model"`, or `kinds` such as `function`, `type`, `file`, `part def`,
  `requirement def`, `verification def`). `search` works on the code graph even before a model is
  published.

## 3. Inspect ties either way (`inspect_code` / `inspect_model`)

- **From code to model:** call `inspect_code(repository=..., target="<path>#<symbol>", depth=1,
  include_source=True)` (accepts `<path>`, `<path>#<symbol>`, symbol name, or graph node id). Read:
  - live call neighbors (`depth` 1-3, filtered by `min_confidence`);
  - explicit symbol ties and realization owners (which part owns the file);
  - linked actions, requirements, verification cases, TLA+ specifications, and verdicts;
  - SHA-256-verified source lines when `include_source=True`.
- **From model to code:** call `inspect_model(repository=..., element="<Qualified::Name>",
  include_source=True)` (also accepts short names, conjugated ports `~Port`, requirements, or
  `spec:<SpecName>.<item>`). Read ports, relations, realizing files, crossings, specifications,
  verdicts, and open findings.

## 4. Walk chains (`trace`)

- **Cross-domain traceability:** `trace(repository=..., start=..., mode="traceability",
  direction="both")` walks between requirements, specifications, model elements, and code (`"up"`
  toward requirements, `"down"` toward code).
- **Live call chains:** `trace(repository=..., start=..., mode="callers" | "callees", depth=3,
  min_confidence="INFERRED")` walks bounded call graphs from the live index.

## 5. Measure change impact (`touches`)

Before modifying code or reviewing a patch, call:

```text
touches(repository=..., paths=[...], symbols=[...], include_callers=True, depth=2)
```

This reports the realized model elements, cited requirements, verification cases, TLA+
specifications, and transitive reverse callers from the model's frozen code graph.

- Present `touches` output factually (*"the model links this file to these parts, requirements, and
  verification cases"*), never as a claim that a change is safe.
- Open raw repository files only after steps 2-5 have established the owning part, port contracts,
  and callers.
