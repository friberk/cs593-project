import { defineConfig, type InputTransformerFn } from 'orval'

// FastAPI describes a `fastapi.sse` route with `itemSchema`, which belongs to OpenAPI 3.2; Orval's
// 3.1 validator rejects it. Drop it (`src/shared/api/events.ts` reads the stream by hand) rather
// than switching validation off for the whole document.
const withoutSseItemSchema: InputTransformerFn = (spec) => {
  for (const item of Object.values(spec.paths ?? {})) {
    for (const operation of Object.values(item ?? {})) {
      if (
        typeof operation !== 'object' ||
        operation === null ||
        !('responses' in operation)
      ) {
        continue
      }
      for (const response of Object.values(operation.responses ?? {})) {
        const content = (
          response as { content?: Record<string, Record<string, unknown>> }
        ).content
        delete content?.['text/event-stream']?.itemSchema
      }
    }
  }
  return spec
}

// `mise run gen:client` (scripts/web/gen_client.py) exports the engine's OpenAPI document to
// `openapi.json`, runs this, then formats the output with Biome.
export default defineConfig({
  mage: {
    input: {
      target: './openapi.json',
      override: { transformer: withoutSseItemSchema },
      // Operations tagged `events` are not generated, but every schema stays, so `RunEventOut`
      // and its members are still emitted for the stream client.
      filters: {
        mode: 'exclude',
        tags: ['events'],
        includeUnreferencedSchemas: true,
      },
    },
    output: {
      mode: 'tags-split',
      target: 'src/shared/api/generated/endpoints',
      schemas: 'src/shared/api/generated/model',
      client: 'react-query',
      httpClient: 'fetch',
      clean: true,
      // MSW handler factories, one per declared status: `getAddRepositoryMockHandler409(problem)`.
      // The files import `@faker-js/faker` for the payload a factory makes when called without
      // one. Tests always pass their own payload, so faker is never called.
      mock: { generators: [{ type: 'msw', generateEachHttpStatus: true }] },
      override: {
        mutator: { path: 'src/shared/api/mutator.ts', name: 'mutator' },
        // A 2xx returns `{ data, status, headers }`; every other answer throws. The mutator gets
        // the operation's declared error statuses as its third argument.
        fetch: {
          includeHttpResponseReturnType: true,
          forceSuccessResponse: true,
          includeHttpErrorResponse: true,
        },
      },
    },
  },
})
