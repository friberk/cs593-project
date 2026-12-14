// What React Flow logs, once and only in development, when its attribution is hidden:
// `React Flow: It seems like you are hiding the attribution. Please only do this when you are
// subscribed to React Flow Pro: …`. The user chose to have no watermark on the canvas, so the
// line is noise. Tests (`NODE_ENV=test`) and production builds never log it.
const ATTRIBUTION_WARNING =
  'React Flow: It seems like you are hiding the attribution.'

/** Whether a `console.warn` call is React Flow's note about the hidden attribution. */
export function isReactFlowAttributionWarning(args: readonly unknown[]) {
  const [first] = args
  return typeof first === 'string' && first.startsWith(ATTRIBUTION_WARNING)
}

/**
 * Drops React Flow's note about the hidden attribution from `warn` and nothing else: every other
 * warning, React Flow's included, still reaches the console as it was logged. Install it once, in
 * development, before the canvas mounts.
 */
export function quietReactFlowAttribution(
  target: Pick<Console, 'warn'> = console,
) {
  const warn = target.warn
  target.warn = function (this: unknown, ...args: unknown[]) {
    if (isReactFlowAttributionWarning(args)) return
    warn.apply(this, args)
  }
}
