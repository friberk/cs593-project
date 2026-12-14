import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import {
  appPids,
  engineStatus,
  isAlive,
  type MageResult,
  parseAppPids,
  runMage,
  runToExit,
  waitUntil,
} from './helpers.ts'

const running = {
  running: true,
  url: 'http://127.0.0.1:48765',
  pid: 4242,
  profile: 'e2e',
  version: '0.0.0',
  data_dir: '/tmp/mage',
  discovery_file: '/tmp/mage/engine.json',
}

function fakeMage(result: MageResult) {
  const calls: string[][] = []
  const run = async (args: readonly string[]) => {
    calls.push([...args])
    return result
  }
  return { run, calls }
}

test('engineStatus reads a running engine from the CLI facts', async () => {
  const mage = fakeMage({
    exitCode: 0,
    stdout: JSON.stringify(running),
    stderr: '',
  })

  assert.deepEqual(await engineStatus({ run: mage.run }), {
    running: true,
    pid: 4242,
    url: 'http://127.0.0.1:48765',
  })
  assert.deepEqual(mage.calls, [['status', '--profile', 'e2e', '--json']])
})

test('engineStatus reports no engine for the exit 1 that status uses for stopped', async () => {
  const stopped = { ...running, running: false, url: null, pid: null }
  const mage = fakeMage({
    exitCode: 1,
    stdout: JSON.stringify(stopped),
    stderr: '',
  })

  assert.deepEqual(await engineStatus({ run: mage.run }), {
    running: false,
    pid: null,
    url: null,
  })
})

test('engineStatus fails with the exit code and stderr when status itself fails', async () => {
  const mage = fakeMage({
    exitCode: 2,
    stdout: '',
    stderr: 'MAGE: invalid setting MAGE_PORT',
  })

  await assert.rejects(
    engineStatus({ run: mage.run }),
    /exit 2.*invalid setting MAGE_PORT/s,
  )
})

test('engineStatus asks the real CLI about a data folder with no engine', async () => {
  const dataDir = await mkdtemp(path.join(tmpdir(), 'mage-e2e-helpers-'))
  try {
    assert.deepEqual(await engineStatus({ run: runMage, dataDir }), {
      running: false,
      pid: null,
      url: null,
    })
  } finally {
    await rm(dataDir, { recursive: true, force: true })
  }
})

test('isAlive is true for this process and false once a child has exited', async () => {
  const child = spawn(process.execPath, ['-e', ''], { stdio: 'ignore' })
  const pid = child.pid
  assert.ok(pid)
  await new Promise((resolve) => child.once('exit', resolve))

  assert.equal(isAlive(process.pid), true)
  assert.equal(isAlive(pid), false)
})

test('isAlive rethrows an error that says nothing about whether the process exists', () => {
  // Node refuses a pid that is not an integer before it asks the system at all.
  assert.throws(() => isAlive(Number.NaN), { code: 'ERR_INVALID_ARG_TYPE' })
})

test('waitUntil resolves once the condition holds', async () => {
  let checks = 0

  await waitUntil(async () => ++checks === 3, {
    timeout: 5000,
    interval: 1,
    message: 'never',
  })

  assert.equal(checks, 3)
})

test('waitUntil rejects with its message at the deadline', async () => {
  await assert.rejects(
    waitUntil(() => false, {
      timeout: 30,
      interval: 5,
      message: 'the engine never stopped',
    }),
    /the engine never stopped.*30 ms/s,
  )
})

test('parseAppPids picks only processes running exactly the app binary', () => {
  const binary = '/work tree/target/debug/mage-desktop-e2e'
  const ps = [
    `  101 ${binary}`,
    `  102 ${binary}-helper`,
    '  103 /work tree/target/debug/mage-desktop',
    `   45 ${binary}`,
    '  200 /usr/bin/python3',
  ].join('\n')

  assert.deepEqual(parseAppPids(ps, binary), [101, 45])
})

test('appPids finds a process by its executable path', async () => {
  assert.ok((await appPids(process.execPath)).includes(process.pid))
})

test('runToExit resolves with the exit code of a process that finishes', async () => {
  assert.deepEqual(
    await runToExit(process.execPath, ['-e', 'process.exit(3)'], 10_000),
    { code: 3, signal: null },
  )
})

test('runToExit kills a process that outlives the deadline and rejects', async () => {
  await assert.rejects(
    runToExit(process.execPath, ['-e', 'setTimeout(() => {}, 60000)'], 200),
    /did not exit within 200 ms/,
  )
})
