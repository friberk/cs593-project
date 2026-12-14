import { useMemo } from 'react'
import {
  CodeIndex,
  ComponentTree,
  Membership,
} from '@/features/code-map/projection/structuralIndex'
import {
  type StructuralComponent,
  structuralComponentOf,
} from '@/features/code-map/projection/structuralTypes'
import type { CodeMapInput } from '@/features/code-map/projection/types'
import type { ComponentOut } from '@/shared/api/generated/model/componentOut'

// What the details card says about how components and code meet. It looks things up the way the
// canvas does (`ComponentTree`, `CodeIndex`, `Membership`), so the card and the map never disagree.

type Components = { readonly components: readonly StructuralComponent[] }

/** Test code is part of no component, and nothing is filtered here: the card describes the model,
 * not what the filters leave on the map. */
const UNFILTERED = { showTests: true, hiddenKinds: new Set<never>() }

/**
 * The facts of one model over one map: which component each node is part of, and how many files
 * realize each component. A card reads many of them (every part's count, a node's component), so they
 * are built once per `(model, input)` and looked up.
 */
export class ComponentFacts {
  private readonly components: ComponentTree
  private readonly code: CodeIndex
  private readonly membership: Membership

  constructor(model: Components, input: CodeMapInput) {
    this.components = new ComponentTree(model.components)
    this.code = new CodeIndex(input, UNFILTERED)
    this.membership = new Membership(this.components)
  }

  /** The component a module, a package or a plain folder is part of (its id), or `null`: a node
   * no component lists, test code, and every other kind of node. */
  idOf(nodeId: string): string | null {
    const node = this.code.byId.get(nodeId)
    return node === undefined ? null : this.membership.of(node)
  }

  /**
   * How many files realize a component: its own and its parts', at any depth, as the engine counts
   * them (`files`). `null` for a component no code realizes, and for one the model does not hold.
   */
  fileCount(componentId: string): number | null {
    const component = this.components.byId.get(componentId)
    if (component === undefined || !component.realized) return null
    return this.filesBelow(component)
  }

  private filesBelow(component: StructuralComponent): number {
    return (this.components.partsOf.get(component.id) ?? []).reduce(
      (sum, part) => sum + this.filesBelow(part),
      component.files,
    )
  }
}

/** The facts of a model over a map, built once while both stay the same; none without a model. */
export function useComponentFacts(
  model: { readonly components: readonly ComponentOut[] } | null,
  input: CodeMapInput,
): ComponentFacts | null {
  return useMemo(
    () =>
      model === null
        ? null
        : new ComponentFacts(
            { components: model.components.map(structuralComponentOf) },
            input,
          ),
    [model, input],
  )
}
