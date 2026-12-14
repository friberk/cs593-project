type Features = {
  width: number
  prefersDark: boolean
  prefersReducedMotion: boolean
}

type Listener = (event: MediaQueryListEvent) => void

type Registered = {
  query: string
  matches: boolean
  listeners: Set<Listener>
}

const DEFAULTS: Features = {
  width: 1440,
  prefersDark: false,
  prefersReducedMotion: false,
}

let features: Features = { ...DEFAULTS }
const registered = new Set<Registered>()

function evaluate(query: string): boolean {
  const minWidth = query.match(/\(min-width:\s*(\d+)px\)/)
  if (minWidth) return features.width >= Number(minWidth[1])
  const maxWidth = query.match(/\(max-width:\s*(\d+)px\)/)
  if (maxWidth) return features.width <= Number(maxWidth[1])
  if (/\(prefers-color-scheme:\s*dark\)/.test(query))
    return features.prefersDark
  if (/\(prefers-reduced-motion:\s*reduce\)/.test(query))
    return features.prefersReducedMotion
  return false
}

// shadcn's useIsMobile reads window.innerWidth next to its media query, so keep both in step.
function applyWidth(): void {
  Object.defineProperty(window, 'innerWidth', {
    configurable: true,
    writable: true,
    value: features.width,
  })
}

export function installMatchMedia(): void {
  applyWidth()
  window.matchMedia = (query: string): MediaQueryList => {
    const entry: Registered = {
      query,
      matches: evaluate(query),
      listeners: new Set(),
    }
    registered.add(entry)
    return {
      get matches() {
        return entry.matches
      },
      media: query,
      onchange: null,
      addEventListener: (_type: string, listener: Listener) => {
        entry.listeners.add(listener)
      },
      removeEventListener: (_type: string, listener: Listener) => {
        entry.listeners.delete(listener)
      },
      addListener: (listener: Listener) => {
        entry.listeners.add(listener)
      },
      removeListener: (listener: Listener) => {
        entry.listeners.delete(listener)
      },
      dispatchEvent: () => true,
    } as MediaQueryList
  }
}

export function setMediaFeatures(next: Partial<Features>): void {
  features = { ...features, ...next }
  applyWidth()
  for (const entry of registered) {
    const matches = evaluate(entry.query)
    if (matches === entry.matches) continue
    entry.matches = matches
    const event = { matches, media: entry.query } as MediaQueryListEvent
    for (const listener of entry.listeners) listener(event)
  }
}
