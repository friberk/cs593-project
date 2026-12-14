import { describe, expect, expectTypeOf, it } from 'vitest'
import type { Problem, RunEventOut } from './generated/model'

describe('the generated client', () => {
  it('has no stream operations', () => {
    // The event stream is read by `events.ts` with fetch and eventsource-parser, so Orval skips the
    // `events` tag; its schemas are still generated.
    const modules = import.meta.glob('./generated/endpoints/**/*.ts', {
      eager: true,
    })
    const exported = Object.values(modules).flatMap((module) =>
      Object.keys(module as object),
    )

    expect(Object.keys(modules).filter((path) => /events/i.test(path))).toEqual(
      [],
    )
    expect(exported.filter((name) => /stream/i.test(name))).toEqual([])
    expect(exported).toContain('listRepositories')
  })

  it('declares the event union and the problem document', () => {
    expectTypeOf<RunEventOut['type']>().toEqualTypeOf<
      | 'repository.added'
      | 'repository.removed'
      | 'repository.tree_changed'
      | 'repository.index_changed'
      | 'repository.model_changed'
      | 'run.queued'
      | 'run.started'
      | 'step.started'
      | 'step.progress'
      | 'step.finished'
      | 'run.finished'
    >()
    expectTypeOf<Problem>().toHaveProperty('title').toEqualTypeOf<string>()
    expectTypeOf<Problem>().toHaveProperty('status').toEqualTypeOf<number>()
  })
})
