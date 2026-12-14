import {
  CircleAlertIcon,
  RefreshCwIcon,
  ServerOffIcon,
  TriangleAlertIcon,
  UnplugIcon,
  XIcon,
} from 'lucide-react'
import { type ReactNode, useEffect } from 'react'
import {
  Alert,
  AlertAction,
  AlertDescription,
  AlertTitle,
} from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { useHealth } from '@/features/health/useHealth'
import {
  type ActionFailure,
  useRepositoryActionFailures,
} from '@/features/repositories/repositoryActions'
import { useListRepositories } from '@/shared/api/generated/endpoints/repositories/repositories'
import type { HealthOut } from '@/shared/api/generated/model'
import { setLiveUpdatesAlertShown } from '@/shared/api/liveUpdatesAlert'
import { useEngineConnection } from '@/shared/api/useEngineConnection'
import { useVisibleStreamStatus } from '@/shared/api/useVisibleStreamStatus'

// The destructive variant paints the description red as well; only the glyph and the title carry
// the alarm, and the sentence under them stays Graphite so a long line of red does not shout.
const QUIET_TEXT = '*:data-[slot=alert-description]:text-muted-foreground'

// What is wrong with the engine, at most one at a time. Starting and failed come from the desktop
// shell, which a browser page never hears from; unreachable is a health request that failed;
// degraded is a health report that names what is failing.
type EngineProblem =
  | { kind: 'starting' }
  | { kind: 'failed'; reason: string | null }
  | { kind: 'unreachable' }
  | { kind: 'degraded'; report: HealthOut }

// Read in this order: the shell's word on the engine outranks a health request, which cannot
// succeed while the shell says the engine is not running. The one `useHealth` observer is here.
function useEngineProblem(): EngineProblem | null {
  const { data: engine } = useEngineConnection()
  const health = useHealth()

  if (engine?.state === 'starting') return { kind: 'starting' }
  if (engine?.state === 'failed')
    return { kind: 'failed', reason: engine.reason }
  // From the failed request until a request succeeds, the engine is unreachable, whatever the
  // next attempt is doing: a query that never had an answer goes back to `pending` while it is
  // asked again, and the alert must not flicker then. (A reset, which forgets an old engine's
  // errors, also resets `errorUpdateCount`.)
  if (
    health.isError ||
    (health.data === undefined && health.errorUpdateCount > 0)
  ) {
    return { kind: 'unreachable' }
  }
  if (health.data !== undefined && health.data.status !== 'ok') {
    return { kind: 'degraded', report: health.data }
  }
  return null
}

function EngineAlert({ problem }: { problem: EngineProblem }) {
  switch (problem.kind) {
    case 'starting':
      return (
        <Alert role="status">
          {/* The alert is the status; the glyph only decorates it. */}
          <Spinner
            aria-hidden="true"
            className="text-warning motion-reduce:animate-none"
          />
          <AlertTitle>Starting engine…</AlertTitle>
        </Alert>
      )
    case 'failed':
      return (
        <Alert variant="destructive" className={QUIET_TEXT}>
          <ServerOffIcon aria-hidden="true" />
          <AlertTitle>Engine not running</AlertTitle>
          {/* The reason ends in an absolute console-log path with nowhere to break. */}
          <AlertDescription className="wrap-anywhere">
            {problem.reason ?? 'The engine stopped without saying why'}
          </AlertDescription>
        </Alert>
      )
    case 'unreachable':
      return (
        <Alert variant="destructive" className={QUIET_TEXT}>
          <UnplugIcon aria-hidden="true" />
          <AlertTitle>API unreachable</AlertTitle>
          <AlertDescription>
            MAGE cannot reach the engine. It keeps trying; until then, what you
            see may be out of date.
          </AlertDescription>
        </Alert>
      )
    case 'degraded': {
      const failing = problem.report.components.filter((c) => !c.ok)
      return (
        <Alert>
          <TriangleAlertIcon aria-hidden="true" className="text-warning" />
          <AlertTitle>
            {failing.length > 0
              ? `Degraded: ${failing.map((c) => c.name).join(', ')}`
              : 'Degraded'}
          </AlertTitle>
          {failing.length > 0 ? (
            <AlertDescription className="font-mono wrap-anywhere">
              {failing.map((c) => (
                <p key={c.name}>{`${c.name}: ${c.detail ?? 'failing'}`}</p>
              ))}
            </AlertDescription>
          ) : null}
        </Alert>
      )
    }
  }
}

function LiveUpdatesAlert({
  status,
}: {
  status: 'reconnecting' | 'offline'
}): ReactNode {
  if (status === 'reconnecting') {
    return (
      <Alert role="status">
        <RefreshCwIcon
          aria-hidden="true"
          className="text-warning motion-safe:animate-spin"
        />
        <AlertTitle>Reconnecting…</AlertTitle>
        <AlertDescription>
          MAGE lost its live connection to the engine and is reconnecting. What
          you see may be out of date.
        </AlertDescription>
      </Alert>
    )
  }
  return (
    <Alert variant="destructive" className={QUIET_TEXT}>
      <UnplugIcon aria-hidden="true" />
      <AlertTitle>Live updates stopped</AlertTitle>
      <AlertDescription>
        {
          "MAGE cannot reach the engine's live updates. It keeps trying; until then, what you see may be out of date."
        }
      </AlertDescription>
    </Alert>
  )
}

export type ShellAlertsModel = {
  engine: EngineProblem | null
  live: 'reconnecting' | 'offline' | null
  failures: ActionFailure[]
  dismiss: (id: number) => void
}

/**
 * What is wrong right now: one problem for the engine, one for the live updates (never beside an
 * engine problem that already says the engine is down), then every Rescan, Stop scan or Copy path
 * that did not work, until dismissed.
 *
 * The hook holds the state behind it (the health query's `everConnected`, the stream status the user
 * was last told, the 1 s grace), so the shell calls it once, where it lives as long as the app does.
 * The pages draw it (`ShellAlertsView`), and a page change loses none of it. It also tells the
 * run announcements whether the live-updates alert is drawn (`liveUpdatesAlert`).
 */
export function useShellAlerts(): ShellAlertsModel {
  const engine = useEngineProblem()
  const stream = useVisibleStreamStatus()
  const failures = useRepositoryActionFailures((state) => state.failures)
  const dismiss = useRepositoryActionFailures((state) => state.dismiss)
  const keepOnly = useRepositoryActionFailures((state) => state.keepOnly)

  // A failure of a repository that has since been removed has nothing left to be about.
  const { data: repositories } = useListRepositories()
  useEffect(() => {
    if (repositories === undefined) return
    keepOnly(new Set(repositories.data.map((repository) => repository.id)))
  }, [repositories, keepOnly])

  const engineDown =
    engine?.kind === 'starting' ||
    engine?.kind === 'failed' ||
    engine?.kind === 'unreachable'
  const live = stream !== 'connected' && !engineDown ? stream : null

  const liveShown = live !== null
  useEffect(() => {
    setLiveUpdatesAlertShown(liveShown)
    return () => setLiveUpdatesAlertShown(false)
  }, [liveShown])

  return { engine, live, failures, dismiss }
}

/**
 * The alerts, in a section directly under the page's header strip (the shell hands this to
 * `ShellHeader`, which draws it, so the strip keeps the title bar), and nothing at all while all is
 * well.
 */
export function ShellAlertsView({
  alerts: { engine, live, failures, dismiss },
}: {
  alerts: ShellAlertsModel
}) {
  if (engine === null && live === null && failures.length === 0) return null

  return (
    <section
      aria-label="Alerts"
      className="flex shrink-0 flex-col gap-1.5 border-b bg-background p-2"
    >
      {engine ? <EngineAlert problem={engine} /> : null}
      {live ? <LiveUpdatesAlert status={live} /> : null}
      {failures.map((failure) => (
        <Alert key={failure.id} variant="destructive" className={QUIET_TEXT}>
          <CircleAlertIcon aria-hidden="true" />
          <AlertTitle>{failure.title}</AlertTitle>
          <AlertDescription className="wrap-anywhere">
            {failure.detail}
          </AlertDescription>
          <AlertAction>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Dismiss"
              onClick={() => dismiss(failure.id)}
            >
              <XIcon />
            </Button>
          </AlertAction>
        </Alert>
      ))}
    </section>
  )
}
