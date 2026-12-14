import { QueryClient } from '@tanstack/react-query'
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import { getGetHealthQueryKey } from '@/shared/api/generated/endpoints/health/health'
import {
  getGetHealthMockHandler,
  getGetHealthMockHandler503,
} from '@/shared/api/generated/endpoints/health/health.msw'
import type { HealthOut } from '@/shared/api/generated/model'
import { HttpError } from '@/shared/api/mutator'
import { server } from '@/test/msw/server'
import { getHealthReport } from './healthReport'

const healthy: HealthOut = {
  status: 'ok',
  components: [{ name: 'database', ok: true, detail: null }],
}
const degraded: HealthOut = {
  status: 'degraded',
  components: [{ name: 'database', ok: false, detail: 'connection refused' }],
}

describe('getHealthReport', () => {
  it('returns the report for a 200 answer', async () => {
    server.use(getGetHealthMockHandler(healthy))

    expect(await getHealthReport()).toEqual(healthy)
  })

  it('returns the report for a 503 health answer', async () => {
    server.use(getGetHealthMockHandler503(degraded))

    expect(await getHealthReport()).toEqual(degraded)
  })

  it('asks once for a degraded report, however many retries the query allows', async () => {
    let requests = 0
    server.use(
      getGetHealthMockHandler503(() => {
        requests += 1
        return degraded
      }),
    )
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: 2, retryDelay: 0 } },
    })

    const report = await queryClient.fetchQuery({
      queryKey: getGetHealthQueryKey(),
      queryFn: ({ signal }) => getHealthReport(signal),
    })

    expect(report).toEqual(degraded)
    expect(requests).toBe(1)
  })

  it('rejects when the engine answers 500', async () => {
    server.use(
      http.get('*/api/health', () =>
        HttpResponse.json({ detail: 'boom' }, { status: 500 }),
      ),
    )

    const error = await getHealthReport().catch((thrown: unknown) => thrown)

    expect(error).toBeInstanceOf(HttpError)
    expect(error).toMatchObject({ status: 500 })
  })

  it('rejects a 503 that is not a health report', async () => {
    server.use(
      http.get(
        '*/api/health',
        () =>
          new HttpResponse('<h1>Service Unavailable</h1>', {
            status: 503,
            headers: { 'Content-Type': 'text/html' },
          }),
      ),
    )

    const error = await getHealthReport().catch((thrown: unknown) => thrown)

    expect(error).toBeInstanceOf(HttpError)
    expect(error).toMatchObject({ status: 503 })
  })
})
