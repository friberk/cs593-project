import { describe, expect, it } from 'vitest'
import type {
  RunOut,
  RunStepOut,
  ScanErrorOut,
} from '@/shared/api/generated/model'
import {
  observationFixture,
  repositoryFixture,
  runFixture,
  stepFixture,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import { describeStatus } from './describeStatus'

function failed(
  error: ScanErrorOut,
  tree = treeFixture(),
  last_run: RunOut | null = null,
) {
  return repositoryFixture({
    tree,
    observation: observationFixture({ error }),
    last_run,
  })
}

describe('describeStatus: a derive run', () => {
  it('says Deriving while it runs or waits', () => {
    for (const status of ['queued', 'running'] as const) {
      expect(
        describeStatus(
          repositoryFixture({
            last_run: runFixture({ kind: 'derive', status }),
          }),
        ),
      ).toEqual({
        state: 'deriving',
        word: 'Deriving',
        value: 'Deriving',
        detail: 'Deriving',
        phrase: 'Deriving',
        reason: null,
      })
    }
  })

  it('is not a scan: a derive that failed leaves the folder Ready', () => {
    const status = describeStatus(
      repositoryFixture({
        observation: null,
        last_run: runFixture({
          kind: 'derive',
          status: 'failed',
          error: {
            type: 'tree-superseded',
            detail:
              'The code changed while the models were derived. Derive again.',
          },
        }),
      }),
    )

    expect(status).toMatchObject({ state: 'ready', reason: null })
  })

  it('is not a scan: a cancelled or interrupted derive leaves the folder Ready', () => {
    for (const status of ['cancelled', 'interrupted'] as const) {
      expect(
        describeStatus(
          repositoryFixture({
            last_run: runFixture({ kind: 'derive', status }),
          }),
        ).state,
      ).toBe('ready')
    }
  })

  it('leaves an unreadable folder showing its error', () => {
    const status = describeStatus(
      failed(
        { type: 'folder-missing', detail: 'It is gone.' },
        treeFixture(),
        runFixture({ kind: 'derive', status: 'succeeded' }),
      ),
    )

    expect(status.state).toBe('failed')
  })
})

describe('describeStatus', () => {
  describe('Ready', () => {
    it('says nothing: it is the resting state, so no word, value, detail or phrase', () => {
      const status = describeStatus(repositoryFixture())
      expect(status).toEqual({
        state: 'ready',
        word: '',
        value: '',
        detail: '',
        phrase: '',
        reason: null,
      })
    })

    it('stays Ready from the observation alone when no run is recorded', () => {
      expect(
        describeStatus(repositoryFixture({ last_run: null })),
      ).toMatchObject({ state: 'ready' })
    })

    it('stays Ready when the last run failed but the folder has been read since', () => {
      const status = describeStatus(
        repositoryFixture({
          last_run: runFixture({
            status: 'failed',
            error: { type: 'folder-missing', detail: 'It is gone.' },
          }),
        }),
      )
      expect(status.state).toBe('ready')
    })
  })

  describe('not scanned yet', () => {
    it('is not scanned yet before the first scan', () => {
      expect(describeStatus(unscannedRepositoryFixture())).toMatchObject({
        state: 'none',
        word: 'Not scanned yet',
        value: 'Not scanned',
        detail: 'Not scanned yet',
        phrase: 'Not scanned yet',
      })
    })
  })

  it('is Queued while the run waits', () => {
    const status = describeStatus(
      unscannedRepositoryFixture({
        last_run: runFixture({ status: 'queued' }),
      }),
    )
    expect(status).toMatchObject({
      state: 'queued',
      word: 'Queued',
      value: 'Queued',
      phrase: 'Queued',
    })
  })

  describe('Scanning', () => {
    function scanning(steps: (Partial<RunStepOut> & { name: string })[]) {
      return describeStatus(
        unscannedRepositoryFixture({
          last_run: runFixture({
            status: 'running',
            steps: steps.map(({ name, ...rest }) => stepFixture(name, rest)),
          }),
        }),
      )
    }

    it('is Scanning with n of m while a scan run is active', () => {
      const status = scanning([
        { name: 'list', status: 'succeeded' },
        { name: 'hash', status: 'running', done: 412, total: 5310 },
      ])
      expect(status).toMatchObject({
        state: 'scanning',
        word: 'Scanning',
        value: '412/5,310',
        detail: 'Scanning · 412 of 5,310 files',
        phrase: 'Scanning, 412 of 5,310 files',
      })
    })

    it('shows the word while the total is not known', () => {
      const status = scanning([
        { name: 'list', status: 'running', done: null, total: null },
      ])
      expect(status).toMatchObject({
        state: 'scanning',
        value: 'Scanning',
        detail: 'Scanning',
        phrase: 'Scanning',
      })
    })

    it('shows the word when no step has started yet', () => {
      const status = scanning([{ name: 'list', status: 'pending' }])
      expect(status).toMatchObject({ state: 'scanning', value: 'Scanning' })
    })

    it('counts a known total with no progress yet as 0', () => {
      const status = scanning([
        { name: 'hash', status: 'running', done: null, total: 40 },
      ])
      expect(status.value).toBe('0/40')
    })

    it('uses compact numbers above 9,999', () => {
      const status = scanning([
        { name: 'hash', status: 'running', done: 12_000, total: 48_000 },
      ])
      expect(status.value).toBe('12K/48K')
      expect(status.phrase).toBe('Scanning, 12,000 of 48,000 files')
    })

    it('stays grouped at 9,999', () => {
      const status = scanning([
        { name: 'hash', status: 'running', done: 9999, total: 9999 },
      ])
      expect(status.value).toBe('9,999/9,999')
    })

    it('keeps saying Scanning over an older failure', () => {
      const status = describeStatus(
        repositoryFixture({
          observation: observationFixture({
            error: { type: 'folder-missing', detail: 'It is gone.' },
          }),
          last_run: runFixture({ status: 'running' }),
        }),
      )
      expect(status.state).toBe('scanning')
    })
  })

  describe('a scan that could not read the folder', () => {
    const missing = {
      type: 'folder-missing',
      detail: '/Users/ana/code/app no longer exists.',
    } as const

    it('is Folder missing, showing the last good version', () => {
      expect(describeStatus(failed(missing))).toMatchObject({
        state: 'failed',
        word: 'Folder missing',
        value: 'Missing',
        detail: 'Folder missing · showing the last good version',
        phrase: 'Folder missing, showing the last good version',
      })
    })

    it('is Folder unreadable', () => {
      expect(
        describeStatus(
          failed({ type: 'folder-unreadable', detail: 'MAGE cannot read it.' }),
        ),
      ).toMatchObject({
        state: 'failed',
        word: 'Folder unreadable',
        value: 'Unreadable',
        phrase: 'Folder unreadable, showing the last good version',
      })
    })

    it('is Failed for an internal error', () => {
      expect(
        describeStatus(
          failed({ type: 'internal-error', detail: 'The scan failed.' }),
        ),
      ).toMatchObject({ word: 'Failed', value: 'Failed' })
    })

    it('does not claim a last good version before the first good scan', () => {
      const status = describeStatus(
        unscannedRepositoryFixture({
          observation: observationFixture({
            tree_id: null,
            error: missing,
          }),
        }),
      )
      expect(status).toMatchObject({
        state: 'failed',
        word: 'Folder missing',
        detail: 'Folder missing',
        phrase: 'Folder missing',
      })
    })

    it('reads a failed run that left no observation', () => {
      const status = describeStatus(
        unscannedRepositoryFixture({
          last_run: runFixture({ status: 'failed', error: missing }),
        }),
      )
      expect(status).toMatchObject({ state: 'failed', word: 'Folder missing' })
    })

    it('carries the reason the engine gave, beside the word', () => {
      expect(describeStatus(failed(missing)).reason).toBe(missing.detail)
    })

    it('carries the reason of a failed run that left no observation', () => {
      const status = describeStatus(
        unscannedRepositoryFixture({
          last_run: runFixture({
            status: 'failed',
            error: { type: 'internal-error', detail: 'Index crashed: boom.' },
          }),
        }),
      )
      expect(status.reason).toBe('Index crashed: boom.')
    })

    it('has no reason for a failed run that gave no error', () => {
      const status = describeStatus(
        unscannedRepositoryFixture({
          last_run: runFixture({ status: 'failed' }),
        }),
      )
      expect(status.reason).toBeNull()
    })

    it('has no reason when the folder reads fine', () => {
      expect(describeStatus(repositoryFixture()).reason).toBeNull()
    })

    it('shows a failed run with no error as Failed', () => {
      const status = describeStatus(
        unscannedRepositoryFixture({
          last_run: runFixture({ status: 'failed' }),
        }),
      )
      expect(status).toMatchObject({ state: 'failed', word: 'Failed' })
    })
  })

  describe('a run that was cancelled or interrupted', () => {
    const cases = [
      ['cancelled', 'Cancelled'],
      ['interrupted', 'Interrupted'],
    ] as const

    it.each(cases)(
      'is Interrupted or Cancelled from the last run: %s',
      (status, word) => {
        const described = describeStatus(
          unscannedRepositoryFixture({ last_run: runFixture({ status }) }),
        )
        expect(described).toMatchObject({
          state: status,
          word,
          value: word,
          detail: word,
          phrase: word,
        })
      },
    )

    it.each(cases)('is Folder missing over an older %s run', (status) => {
      const described = describeStatus(
        failed(
          { type: 'folder-missing', detail: 'It is gone.' },
          treeFixture(),
          runFixture({ status }),
        ),
      )
      expect(described).toMatchObject({
        state: 'failed',
        word: 'Folder missing',
        phrase: 'Folder missing, showing the last good version',
      })
    })

    it.each(cases)(
      'shows the word, and names no branch or commit, over an earlier scan: %s',
      (status, word) => {
        const described = describeStatus(
          repositoryFixture({ last_run: runFixture({ status }) }),
        )
        expect(described).toMatchObject({
          state: status,
          word,
          value: word,
          detail: word,
          phrase: word,
        })
      },
    )

    it.each([
      ['queued', 'Queued'],
      ['running', 'Scanning'],
    ] as const)(
      'keeps an active run ahead of the version: %s',
      (status, value) => {
        const described = describeStatus(
          repositoryFixture({ last_run: runFixture({ status }) }),
        )
        expect(described).toMatchObject({ value })
      },
    )

    it.each(cases)(
      'keeps the folder error ahead of the version: %s',
      (status) => {
        const failedFolder = describeStatus(
          failed(
            { type: 'folder-missing', detail: 'It is gone.' },
            treeFixture(),
            runFixture({ status }),
          ),
        )
        expect(failedFolder).toMatchObject({
          state: 'failed',
          value: 'Missing',
        })
      },
    )
  })
})
