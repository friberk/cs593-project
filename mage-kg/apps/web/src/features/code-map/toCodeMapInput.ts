import type { CodeMapOut } from '@/shared/api/generated/model'
import type { CodeMapInput, MapNode } from './projection/types'

/**
 * The engine's code-map payload (snake_case, as the engine stored it) as the projection's input
 * (camelCase). The one place the two vocabularies meet.
 */
export function toCodeMapInput(map: CodeMapOut): CodeMapInput {
  return {
    nodes: map.nodes.map(
      (node): MapNode => ({
        id: node.id,
        kind: node.kind,
        name: node.name,
        parent: node.parent,
        languageKind: node.language_kind,
        path: node.path,
        roles: node.roles,
        counts: {
          modules: node.counts.modules,
          classes: node.counts.classes,
          functions: node.counts.functions,
        },
      }),
    ),
    edges: map.edges.map((edge) => ({
      source: edge.source,
      target: edge.target,
      count: edge.count,
      typeOnly: edge.type_only,
    })),
    sccs: map.sccs,
  }
}
