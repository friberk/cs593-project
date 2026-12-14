import { describe, expect, it } from 'vitest'
import { runErrorDetail, stepActivity, stepLabel } from './copy'

describe('stepActivity', () => {
  it.each([
    ['list', 'listing files'],
    ['hash', 'hashing files'],
    ['index', 'indexing files'],
    ['pin', 'pinning the version'],
    ['candidates', 'finding components'],
    ['admit', 'checking the model'],
    ['publish', 'publishing the model'],
  ])('names the %s step as %s', (step, activity) => {
    expect(stepActivity(step)).toBe(activity)
  })

  it('speaks an unknown step as itself', () => {
    expect(stepActivity('derive')).toBe('derive')
  })

  it('does not mistake a step named like a built-in property for one it knows', () => {
    expect(stepActivity('constructor')).toBe('constructor')
  })
})

// The engine writes this wording (`_STOPPED` in mage_core/usecases/runs.py). The string is pinned
// here as the wording the UI compares against, so a change to it is visible in review. Nothing
// imports the engine, so a reworded engine message is not caught by this test on its own.
const ENGINE_STOPPED = 'The engine stopped before the run finished.'
const ENGINE_NOT_RESUMABLE =
  'Another version of MAGE started the run, and this one cannot resume it.'

describe('runErrorDetail', () => {
  it('drops the detail an interrupted run writes when its title says the same', () => {
    expect(
      runErrorDetail({ type: 'interrupted', detail: ENGINE_STOPPED }),
    ).toBeNull()
  })

  it('keeps an interrupted detail that says something new', () => {
    expect(
      runErrorDetail({ type: 'interrupted', detail: ENGINE_NOT_RESUMABLE }),
    ).toBe(ENGINE_NOT_RESUMABLE)
  })

  it('keeps the same words under another type', () => {
    expect(
      runErrorDetail({ type: 'internal-error', detail: ENGINE_STOPPED }),
    ).toBe(ENGINE_STOPPED)
  })

  it('keeps the detail of every other error', () => {
    expect(
      runErrorDetail({
        type: 'folder-missing',
        detail: '/x no longer exists.',
      }),
    ).toBe('/x no longer exists.')
  })
})

describe('stepLabel', () => {
  it.each([
    ['pin', 'Pin the version'],
    ['candidates', 'Find components'],
    ['admit', 'Check the model'],
    ['publish', 'Publish'],
    ['list', 'List files'],
    ['hash', 'Hash files'],
    ['index', 'Index files'],
  ])('labels the %s step %s', (step, label) => {
    expect(stepLabel(step)).toBe(label)
  })

  it('shows an unknown step as itself', () => {
    expect(stepLabel('constructor')).toBe('constructor')
  })
})
