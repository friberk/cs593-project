// What a node's surface and border become while the spotlight is on a component elsewhere (the
// component lens, ADR 0028): each fades to `--graph-dimmed` of its colour, by mixing the colour
// with nothing, so its text, which is not in these classes, keeps the colour it has. The type glyph
// is an icon, not text, and fades with them (`glyph`). The token is a
// percentage because `color-mix` takes one. Written whole, one string a kind of surface, so that
// Tailwind finds every class.
//
// One convention: every `DIMMED` string goes **last** in its `cn(...)` call, after the node's own
// surface, its dash and the cycle's ink, so that tailwind-merge lets it win. A guard such as
// `!dimmed` on those earlier classes is never needed, and the order is what the tests hold.
export const DIMMED = {
  /** A module or a closed package: the card, and its hairline. */
  node: 'bg-graph-node/(--graph-dimmed) border-graph-node-border/(--graph-dimmed)',
  /** A closed folder: its stroke alone, since it has no fill. */
  folder: 'bg-graph-folder border-graph-node-border/(--graph-dimmed)',
  /** An outside package: filled and unstroked. */
  external: 'border-transparent bg-graph-external/(--graph-dimmed)',
  /** A component that holds nothing drawn: the card in the model's border. */
  row: 'bg-graph-node/(--graph-dimmed) border-graph-component-border/(--graph-dimmed)',
  /** An open component: the model's fill and border. */
  outline:
    'bg-graph-component/(--graph-dimmed) border-graph-component-border/(--graph-dimmed) hover:bg-graph-component/(--graph-dimmed)',
  /** The tab of an open component. */
  outlineTab: 'bg-graph-component-label/(--graph-dimmed)',
  /** `Not in the model` while it holds modules: a group of the code's own, not the model's. */
  group:
    'bg-graph-group/(--graph-dimmed) border-graph-group-border/(--graph-dimmed) hover:bg-graph-group/(--graph-dimmed)',
  /** Its tab. */
  groupTab: 'bg-graph-group-label/(--graph-dimmed)',
  /** A node's type glyph (its icon, which is not text): faded as the surface round it is, so the
   * lens fades the whole node and not a card with a bright icon in it. The name and the counts keep
   * their colour. */
  glyph: 'opacity-(--graph-dimmed)',
} as const
