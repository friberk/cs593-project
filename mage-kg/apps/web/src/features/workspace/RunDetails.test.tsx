import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import type { RunOut } from '@/shared/api/generated/model/runOut'
import {
  publishedDerive,
  pyDddModel,
  runningDerive,
  staleModel,
  supersededDerive,
} from '@/test/models'
import { server } from '@/test/msw/server'
import { renderInWorkspaceRoute } from '@/test/renderInWorkspaceRoute'
import { RunDetails, RunHead } from './RunDetails'

async function openRun(
  runId: string,
  {
    runs = [publishedDerive],
    model = pyDddModel,
    onSelect = () => {},
  }: {
    runs?: RunOut[]
    model?: ModelOut | null
    onSelect?: (id: string | null) => void
  } = {},
) {
  server.use(getListRunsMockHandler(runs))
  return renderInWorkspaceRoute(() => (
    <RunDetails
      repositoryId="shop"
      runId={runId}
      model={model}
      onSelect={onSelect}
    />
  ))
}

/** The rows of the Steps list, as the words a reader hears: `Pin the version, Done`. */
async function steps() {
  const list = await screen.findByRole('list', { name: 'Steps' })
  return within(list)
    .getAllByRole('listitem')
    .map((item) => item.textContent?.replace(/\s+/g, ' ').trim())
}

describe('a derive run in the details card', () => {
  it('lists the derive steps with their labels and states', async () => {
    await openRun('run-2', { runs: [runningDerive] })

    expect(await steps()).toEqual([
      'Pin the versionDone',
      'Find componentsRunning',
      'Check the modelWaiting',
      'PublishWaiting',
    ])
  })

  it('shows every step done for a run that published', async () => {
    await openRun('run-1')

    expect(await steps()).toEqual([
      'Pin the versionDone',
      'Find componentsDone',
      'Check the modelDone',
      'PublishDone',
    ])
  })

  it('shows the record in the product’s words, with no id and no engine field names', async () => {
    await openRun('run-1')
    await steps()

    const record = await screen.findByRole('region', { name: 'Record' })
    const rows = Object.fromEntries(
      within(record)
        .getAllByRole('term')
        .map((term) => [
          term.textContent,
          term.nextElementSibling?.textContent,
        ]),
    )
    expect(rows).toEqual({
      Version: 'This version',
      Model: 'Structure',
      Depth: '1 level',
      Rules: 'version 1',
      Checker: 'version 1',
      Outcome: 'Published',
      Finished: expect.any(String),
    })
    expect(within(record).getByText('No AI used')).toBeVisible()
  })

  it('says how many levels the model was derived to, in the plural too', async () => {
    const deeper: ModelOut = {
      ...pyDddModel,
      run: { ...pyDddModel.run, level: 2 } as ModelOut['run'],
    }
    await openRun('run-1', { model: deeper })

    const record = await screen.findByRole('region', { name: 'Record' })
    expect(within(record).getByText('2 levels')).toBeVisible()
  })

  it('names a kind of model the card has no word for with its own word, capitalised', async () => {
    const other: ModelOut = {
      ...pyDddModel,
      run: { ...pyDddModel.run, concern: 'behavior' } as ModelOut['run'],
    }
    await openRun('run-1', { model: other })

    const record = await screen.findByRole('region', { name: 'Record' })
    expect(within(record).getByText('Behavior')).toBeVisible()
  })

  it('says A previous version when the run read other code than the map shows, with no id', async () => {
    await openRun('run-1', { model: staleModel })

    const record = await screen.findByRole('region', { name: 'Record' })
    const version = within(record).getByText('A previous version')
    expect(version).toBeVisible()
    expect(version.className).not.toContain('font-mono')
    expect(record.textContent).not.toContain('tree-1')
  })

  it('says A previous version while the model is the previous tree’s, whatever tree it names', async () => {
    // the placeholder `useModel` keeps while the next tree's answer loads: the run read the
    // tree it names, but that is no longer the tree the map shows
    await openRun('run-1', { model: { ...pyDddModel, stale: true } })

    const record = await screen.findByRole('region', { name: 'Record' })
    expect(within(record).getByText('A previous version')).toBeVisible()
  })

  it('says Unchanged for a run that changed nothing', async () => {
    const unchanged: ModelOut = {
      ...pyDddModel,
      run: { ...pyDddModel.run, outcome: 'unchanged' } as ModelOut['run'],
    }
    await openRun('run-1', { model: unchanged })

    expect(await screen.findByText('Unchanged')).toBeVisible()
  })

  it('has no record while the run is under way', async () => {
    await openRun('run-2', { runs: [runningDerive] })
    await steps()

    expect(screen.queryByRole('region', { name: 'Record' })).toBeNull()
    expect(screen.queryByText('No AI used')).toBeNull()
  })

  it('has no record when the model has no run (the moment before it lands)', async () => {
    await openRun('run-1', { model: { ...pyDddModel, run: null } })
    await steps()

    expect(screen.queryByRole('region', { name: 'Record' })).toBeNull()
  })

  it('has no record for another run than the one the model was derived by', async () => {
    await openRun('run-3', { runs: [supersededDerive] })
    await steps()

    expect(screen.queryByRole('region', { name: 'Record' })).toBeNull()
  })

  it('says why a run failed, in the engine’s words, and at which step', async () => {
    await openRun('run-3', { runs: [supersededDerive] })

    expect(await steps()).toEqual([
      'Pin the versionDone',
      'Find componentsDone',
      'Check the modelFailed',
      'PublishWaiting',
    ])
    expect(
      screen.getByRole('alert').textContent?.replace(/\s+/g, ' '),
    ).toContain('The code changed while the models were derived. Derive again.')
  })

  it('shows the record without steps when the run has left the list', async () => {
    await openRun('run-1', { runs: [] })

    expect(await screen.findByRole('region', { name: 'Record' })).toBeVisible()
    expect(screen.queryByRole('list', { name: 'Steps' })).toBeNull()
  })

  it('clears the selection of a run nothing knows', async () => {
    let cleared = false
    const { user } = await openRun('run-9', {
      runs: [],
      model: null,
      onSelect: () => {
        cleared = true
      },
    })

    expect(await screen.findByText('Run not found')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Clear selection' }))

    expect(cleared).toBe(true)
  })
})

describe('the head of a derive run', () => {
  async function head(runId: string, runs: RunOut[]) {
    server.use(getListRunsMockHandler(runs))
    const Title = (props: { id?: string; children?: React.ReactNode }) => (
      <h2 {...props} />
    )
    return renderInWorkspaceRoute(() => (
      <RunHead repositoryId="shop" runId={runId} Title={Title} />
    ))
  }

  it('names the run and says its state', async () => {
    await head('run-2', [runningDerive])

    expect(
      await screen.findByRole('heading', { name: 'Derive models' }),
    ).toBeVisible()
    expect(await screen.findByText('Running')).toBeVisible()
  })

  it('says Failed for a run that failed', async () => {
    await head('run-3', [supersededDerive])

    expect(await screen.findByText('Failed')).toBeVisible()
  })

  it('names the run before it is known', async () => {
    await head('run-9', [])

    expect(
      await screen.findByRole('heading', { name: 'Derive models' }),
    ).toBeVisible()
  })
})
