import {
  BlocksIcon,
  CircleDashedIcon,
  ComponentIcon,
  FileCodeIcon,
  FileTerminalIcon,
  FolderIcon,
  FolderOpenIcon,
  FolderRootIcon,
  LibraryIcon,
  type LucideIcon,
  PackageIcon,
  PackageOpenIcon,
} from 'lucide-react'
import type { MapNode, MapNodeKind } from '../projection/types'

/** The glyph of a node's kind (DESIGN.md, Graph vocabulary); an open package or folder is drawn
 * with its open glyph. Kinds are told apart by glyph, name and surface, never by hue. A component
 * has its own glyph, and the code no component holds (`Not in the model`) a dashed circle: the
 * model's own nodes are never mistaken for a package or a folder. */
export function glyphOf(
  node: Pick<MapNode, 'languageKind'> & { kind: MapNodeKind },
  open = false,
): LucideIcon {
  switch (node.kind) {
    case 'directory':
      if (node.languageKind === 'source root') return FolderRootIcon
      return open ? FolderOpenIcon : FolderIcon
    case 'package':
      return open ? PackageOpenIcon : PackageIcon
    case 'module':
      return node.languageKind === 'script' ? FileTerminalIcon : FileCodeIcon
    case 'external':
      return node.languageKind === 'stdlib' ? LibraryIcon : BlocksIcon
    case 'component':
      return ComponentIcon
    case 'unmapped':
      return CircleDashedIcon
  }
}
