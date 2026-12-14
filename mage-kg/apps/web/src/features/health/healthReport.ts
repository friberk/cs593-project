import { getHealth } from '@/shared/api/generated/endpoints/health/health'
import type { HealthOut } from '@/shared/api/generated/model'
import { HttpError } from '@/shared/api/mutator'

function isReport(data: unknown): data is HealthOut {
  return (
    typeof data === 'object' &&
    data !== null &&
    'components' in data &&
    Array.isArray(data.components)
  )
}

// The engine answers 503 with the same report body when a component is down, so both statuses
// carry a report. The generated `getHealth` throws on the 503; this turns it back into the report.
// It is one request: using the generated query hook directly would retry the 503 and keep showing
// the last "ok" beside the error.
export async function getHealthReport(
  signal?: AbortSignal,
): Promise<HealthOut> {
  try {
    return (await getHealth({ signal })).data
  } catch (error) {
    if (
      error instanceof HttpError &&
      error.status === 503 &&
      isReport(error.data)
    ) {
      return error.data
    }
    throw error
  }
}
