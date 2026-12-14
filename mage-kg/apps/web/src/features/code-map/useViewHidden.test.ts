import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { hiddenCounts, srcLayout } from './projection/fixtures'
import { initialExpanded, project } from './projection/project'
import { projectStructural } from './projection/structural'
import {
  dddCode,
  dddModel,
  structuralOptions,
} from './projection/structuralFixtures'
import { useCodeMapStore } from './useCodeMapStore'
import { useViewHidden } from './useViewHidden'

describe('useViewHidden', () => {
  it('says nothing is hidden while there is no map', () => {
    const { result } = renderHook(() =>
      useViewHidden('repo', undefined, 'module'),
    )

    expect(result.current).toEqual(hiddenCounts())
  })

  it('is what the projection of the repository’s view leaves out, from its first visit', () => {
    const { result } = renderHook(() =>
      useViewHidden('repo', srcLayout, 'module'),
    )

    expect(result.current).toEqual(
      project(srcLayout, {
        expanded: initialExpanded(srcLayout),
        showTests: false,
        level: 'module',
        hiddenKinds: new Set(),
      }).hidden,
    )
    // the corpus's test modules are hidden until asked for
    expect(result.current.tests).toBeGreaterThan(0)
  })

  it('follows the filters the user changes', () => {
    const { result } = renderHook(() =>
      useViewHidden('repo', srcLayout, 'module'),
    )
    expect(result.current.kinds.stdlib).toBe(0)

    act(() => useCodeMapStore.getState().setKindHidden('repo', 'stdlib', true))

    expect(result.current.kinds.stdlib).toBeGreaterThan(0)
  })

  it('counts the modules the Packages level folds away', () => {
    const { result } = renderHook(() =>
      useViewHidden('repo', srcLayout, 'package'),
    )

    expect(result.current.level).toBeGreaterThan(0)
  })

  it('keeps one view for one repository, and not the next one’s', () => {
    useCodeMapStore.getState().setShowTests('other', true)

    const { result } = renderHook(() =>
      useViewHidden('repo', srcLayout, 'module'),
    )

    expect(result.current.tests).toBeGreaterThan(0)
  })
})

// The header's counts say what the canvas draws, so with the structural grouping on screen they are
// the structural projection's (the design's §22.2 table), not the code's.
describe('useViewHidden with a structural model', () => {
  const actions = () => useCodeMapStore.getState()
  // py-ddd with the standard library hidden: a filter that hides `dataclasses`
  const hide = () => actions().setKindHidden('repo', 'stdlib', true)
  const counts = (level: 'module' | 'package' = 'module') =>
    renderHook(() => useViewHidden('repo', dddCode, level, dddModel)).result
      .current

  it('is what the structural projection leaves out, with Code and Structural on', () => {
    hide()

    expect(counts('package')).toEqual(
      projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ hiddenKinds: ['stdlib'], level: 'package' }),
      ).hidden,
    )
    // the filter and the level hide something, so this is not two empty counts agreeing
    expect(counts('package').kinds.stdlib).toBe(1)
    expect(counts('package').level).toBeGreaterThan(0)
  })

  it('is what the structural projection leaves out, with Code off', () => {
    hide()
    actions().setLayer('repo', 'code', false)

    const hidden = counts()

    expect(hidden).toEqual(
      projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ code: false, hiddenKinds: ['stdlib'] }),
      ).hidden,
    )
    // each component is one node: the filters hide none of the code
    expect(hidden.kinds.stdlib).toBe(0)
  })

  it('is the code’s own while the structural layer is off, or there is no model', () => {
    hide()
    const codeOnly = project(
      dddCode,
      structuralOptions({ hiddenKinds: ['stdlib'] }),
    ).hidden

    expect(counts().kinds.stdlib).toBe(1)
    actions().setLayer('repo', 'structural', false)
    expect(counts()).toEqual(codeOnly)

    actions().setLayer('repo', 'structural', true)
    expect(
      renderHook(() => useViewHidden('repo', dddCode, 'module', null)).result
        .current,
    ).toEqual(codeOnly)
  })

  it('is the code’s own, which the Packages level counts differently, while a model is given and its layer is off', () => {
    hide()
    // the Packages level folds the modules of each package, and of each outline: not the same
    // modules, so a map that says the structural counts of a code map is plain to see
    const asStructural = counts('package')
    const asCode = project(dddCode, {
      expanded: initialExpanded(dddCode),
      showTests: false,
      level: 'package',
      hiddenKinds: new Set(['stdlib']),
    }).hidden
    expect(asStructural).not.toEqual(asCode)

    actions().setLayer('repo', 'structural', false)

    expect(counts('package')).toEqual(asCode)
  })
})
