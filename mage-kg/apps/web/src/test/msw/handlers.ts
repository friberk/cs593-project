import { getGetHealthMockHandler } from '@/shared/api/generated/endpoints/health/health.msw'
import { getGetModelMockHandler204 } from '@/shared/api/generated/endpoints/models/models.msw'
import {
  getGetCodeMapViewMockHandler204,
  getListRepositoriesMockHandler,
  getSaveCodeMapViewMockHandler204,
} from '@/shared/api/generated/endpoints/repositories/repositories.msw'
import type { HealthOut } from '@/shared/api/generated/model'
import { idleEventStreamHandler } from './sse'

export const healthyBody: HealthOut = {
  status: 'ok',
  components: [{ name: 'database', ok: true, detail: null }],
}

// Defaults for the requests every page makes. Each generated factory gets an explicit payload:
// without one it would invent a random body with faker. A test sets its own payloads with
// `server.use(…)`; this file is not edited per test.
export const handlers = [
  getGetHealthMockHandler(healthyBody),
  getListRepositoriesMockHandler([]),
  // A repository's code map has no saved view, and saving one is taken.
  getGetCodeMapViewMockHandler204(),
  getSaveCodeMapViewMockHandler204(),
  // A repository has not been derived: no model (204).
  getGetModelMockHandler204(),
  // The app shell's stream, with nothing happening on it.
  idleEventStreamHandler(),
]
