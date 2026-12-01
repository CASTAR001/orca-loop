import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { callProject } from '../src/exchange.js'
import { projectAdapter } from '../src/project.js'

test('publish only a committed checkpoint, recover after restart and respect the current sharing policy', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'Loop 项目 '))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const values = new Map()
  const storage = { get: k => values.get(k), set: (k, v) => values.set(k, v), remove: k => values.delete(k) }
  const contexts = new Map()
  let calls = 0
  const make = () => projectAdapter({ location: { directory }, storage,
    session: { context: ({ sessionID }) => contexts.get(sessionID) ?? [] } }, undefined, (...args) => {
    calls++
    return callProject(...args)
  })
  let adapter = make()
  const invoke = async (sessionID, op, args = {}) => {
    const reply = JSON.parse((await adapter.tool.execute({ op, ...args }, { sessionID })).content)
    assert.equal(reply.ok, true, JSON.stringify(reply))
    return reply.data
  }
  const a = 'native-A'
  const b = 'native-B'
  await invoke(a, 'enable')
  await invoke(a, 'join', { alias: '实现' })
  assert.equal((await invoke(b, 'self')).member, null)
  const allow = { fields: ['done'], expected: 0, key: 'enable-done' }
  await invoke(a, 'share', allow)
  const fields = { constraints: ['private'], superseded: ['private'], done: ['test passed'], next: ['private'] }
  const row = input => ({ type: 'assistant', content: [{ type: 'tool', name: 'loop_checkpoint',
    state: { status: 'completed', input } }] })
  contexts.set(a, [row({ ...fields, done: ['prior'] })])
  await adapter.markPending(a, fields)
  await adapter.settle(a)
  assert.equal((await invoke(b, 'summary')).entries.length, 0)
  contexts.get(a).push(row(fields))
  adapter = make()
  await Promise.all([adapter.settle(a), adapter.settle(a)])
  const records = (await invoke(b, 'summary')).entries
  assert.deepEqual(records.map(r => JSON.parse(r.text)), [{ done: ['test passed'] }])
  const baseline = calls
  for (let i = 0; i < 100; i++) await adapter.settle(a)
  assert.equal(calls, baseline)
  await invoke(a, 'share', { fields: [], expected: 1, key: 'disable' })
  await invoke(a, 'share', allow)
  assert.equal(await adapter.markPending(a, fields), '')
  assert.deepEqual((await invoke(b, 'summary')).entries, [])
  const spoof = await adapter.tool.execute({ op: 'refresh', native_progress: fields }, { sessionID: b })
  assert.equal(JSON.parse(spoof.content).ok, false)
})

test('project core matches the pinned source', async () => {
  const file = new URL('../exchange/project_loop.py', import.meta.url)
  const pin = JSON.parse(await readFile(new URL('./project-upstream.json', file), 'utf8'))
  assert.equal(createHash('sha256').update(await readFile(file)).digest('hex'), pin.sha256)
  assert.match(pin.revision, /^[0-9a-f]{40}$/)
  for (const [name, expected] of Object.entries(pin.dependencies)) {
    const source = await readFile(new URL(name, file))
    assert.equal(createHash('sha256').update(source).digest('hex'), expected, name)
  }
})
