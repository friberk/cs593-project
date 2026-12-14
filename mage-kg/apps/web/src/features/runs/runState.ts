import type { RunOut } from '@/shared/api/generated/model'

/** A run is active while it is queued or running; a finished run never changes again. */
export function isActiveStatus(status: RunOut['status']): boolean {
  return status === 'queued' || status === 'running'
}

export function isActive(run: RunOut): boolean {
  return isActiveStatus(run.status)
}
