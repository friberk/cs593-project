import type { ComponentOut } from '@/shared/api/generated/model/componentOut'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import type { RealizationOut } from '@/shared/api/generated/model/realizationOut'
import type { Layers } from '../layers'
import type { ProjectionOptions } from './types'

// A repository's structural model as the structural projection takes it: the engine's `ModelOut`
// (the generated type, snake_case as the engine writes it) picked down to the projection's own
// vocabulary (camelCase, as `CodeMapInput` is). `toStructuralInput` is the one place it is
// converted.

/** A component as the projection takes it. */
export type StructuralComponent = Readonly<
  Pick<ComponentOut, 'id' | 'label' | 'parent' | 'files' | 'realized'>
> & {
  /** Its own member module nodes, as the engine computed them. */
  readonly modules: readonly string[]
  /** Its own member nodes that are no modules (packages, namespace packages and folders), as the
   * engine computed them. */
  readonly folders: readonly string[]
  /** `realized_by`, in the projection's camelCase. */
  readonly realizedBy: readonly RealizationOut[]
}

/** The projection's view of a component as the engine serves it. */
export function structuralComponentOf(
  component: ComponentOut,
): StructuralComponent {
  return {
    id: component.id,
    label: component.label,
    parent: component.parent,
    realizedBy: component.realized_by,
    files: component.files,
    modules: component.modules,
    folders: component.folders,
    realized: component.realized,
  }
}

/** A relation as the projection takes it: its two components, its import count, and whether
 * every import behind it is type-only (`sites.every((site) => site.type_only)`; never for a
 * relation with no import left). */
export type StructuralRelation = {
  readonly source: string
  readonly target: string
  readonly importCount: number
  readonly typeOnly: boolean
}

/** A structural model, in the projection's vocabulary (camelCase, as `CodeMapInput` is). The code
 * no component lists is `Not in the model`, read from the code map itself. */
export type StructuralInput = {
  readonly components: readonly StructuralComponent[]
  readonly relations: readonly StructuralRelation[]
}

/** The projection's options and the two layers it draws: the four rows of the design's §22.2 table
 * (Code alone, Code and Structural, Structural alone, nothing). */
export type StructuralOptions = ProjectionOptions &
  Pick<Layers, 'code' | 'structural'>

/** A model as the projection takes it: each component through `structuralComponentOf`, and each
 * relation with whether every import behind it is type-only. */
export function toStructuralInput(model: ModelOut): StructuralInput {
  return {
    components: model.components.map(structuralComponentOf),
    relations: model.relations.map((relation) => ({
      source: relation.source,
      target: relation.target,
      importCount: relation.import_count,
      // a relation with no import left has no site to be type-only: vacuous truth would draw it so
      typeOnly:
        relation.sites.length > 0 &&
        relation.sites.every((site) => site.type_only),
    })),
  }
}
