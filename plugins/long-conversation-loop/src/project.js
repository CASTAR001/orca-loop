import { createHash } from 'node:crypto'
import { callProject } from './exchange.js'
import { boundary, key, readBoundary, readProgress } from './history.js'

const operations = ['capabilities', 'enable', 'join', 'self', 'share', 'summary', 'history',
  'publish', 'revise', 'withdraw', 'refresh', 'worktree_link', 'worktree_unlink', 'worktree_links', 'linked_summary', 'set_visibility']
const text = { type: 'string' }
const integer = { type: 'integer', minimum: 0 }
const properties = {
  op: { type: 'string', enum: operations }, alias: text, key: text, record: text, text, source: text,
  artifact: text, expected: integer, after: integer,
  path: text, workspace: text, scope: { type: 'string', enum: ['worktree', 'repository'] },
  basis: { type: 'object', maxProperties: 32, additionalProperties: integer },
  kind: { type: 'string', enum: ['decision', 'constraint', 'result', 'blocker', 'question'] },
  fields: { type: 'array', items: { type: 'string', enum: ['constraints', 'done', 'next'] } },
}

// A checkpoint tool executes before its result is durable in the host's history.
const signature = fields => createHash('sha256').update(JSON.stringify(fields)).digest('hex')

async function latestCheckpoint(ctx, sessionID, journal, waitingFor) {
  let latest
  const observe = fields => {
    if (!fields) return
    latest ??= fields
    if (!waitingFor || signature(fields) === waitingFor) return latest
  }
  const rows = await ctx.session.context({ sessionID })
  const marker = boundary(rows)
  for (let i = rows.length - 1; i >= (marker ? rows.indexOf(marker) + 1 : 0); i--) {
    if (rows[i].type !== 'assistant') continue
    for (const part of [...(rows[i].content ?? [])].reverse()) {
      if (part.type !== 'tool' || part.name !== 'loop_checkpoint' || part.state?.status !== 'completed') continue
      const fields = readProgress(part.state.input)
      const ready = observe(fields)
      if (ready) return ready
    }
  }
  return observe((await readBoundary(ctx.storage, sessionID, marker, journal))?.progress?.fields)
}

export function projectAdapter(ctx, journal, run = callProject) {
  const pending = new Map()
  const pendingKey = id => key(id, 'project', 'pending')
  const call = (id, args) => run(ctx.location.directory, id, args)
  const active = new Map()
  function serial(id, action) {
    const prior = active.get(id) ?? Promise.resolve()
    const work = prior.catch(() => {}).then(action)
    active.set(id, work)
    return work.finally(() => { if (active.get(id) === work) active.delete(id) })
  }
  async function clear(id) {
    await ctx.storage.remove(pendingKey(id))
    pending.set(id, false)
  }
  async function refresh(id, waitingFor) {
    const progress = await latestCheckpoint(ctx, id, journal, waitingFor)
    if (!progress && waitingFor) return
    if (!progress) throw new Error('等待本对话已完成的原生检查点。')
    const data = await call(id, { op: 'refresh', native_progress: progress })
    await clear(id)
    return data
  }
  return {
    forget: id => pending.delete(id),
    tool: {
      name: 'project_loop', options: { codemode: false },
      description: 'Use project-loop skill to publish versioned worktree records. Reads share only explicitly published entries. Private messages use loop_exchange.',
      input: { type: 'object', required: ['op'], additionalProperties: false, properties },
      async execute(args, context) {
        try {
          if (!operations.includes(args.op) || Object.keys(args).some(k => !Object.hasOwn(properties, k))) {
            throw new Error('Unknown project operation or argument.')
          }
          const id = context.sessionID
          const data = await serial(id, async () => {
            if (args.op === 'refresh') return refresh(id)
            const receipt = await call(id, args)
            if (args.op === 'share') {
              // A replay returns its historical receipt. Cache the current policy.
              const { member } = await call(id, { op: 'self' })
              const enabled = member.share.length > 0
              await ctx.storage.set(key(id, 'project', 'share'), enabled)
              if (!enabled) await clear(id)
            }
            return receipt
          })
          return { content: JSON.stringify({ ok: true, data }) }
        } catch (error) { return { content: JSON.stringify({ ok: false, error: error.message }) } }
      },
    },
    async markPending(id, progress) {
      try {
        return await serial(id, async () => {
          if (!await ctx.storage.get(key(id, 'project', 'share'))) return ''
          const fields = readProgress(progress)
          if (!fields) throw new Error('invalid checkpoint')
          const expected = signature(fields)
          await ctx.storage.set(pendingKey(id), expected)
          pending.set(id, expected)
          return ' 项目摘要会在此检查点保存后同步，亦可通过 project_loop refresh 重试。'
        })
      } catch { return ' 项目共享状态待核对。' }
    },
    settle(id) {
      return serial(id, async () => {
        if (pending.size >= 256 && !pending.has(id)) pending.delete(pending.keys().next().value)
        if (!pending.has(id)) pending.set(id, await ctx.storage.get(pendingKey(id)) || false)
        if (pending.get(id)) await refresh(id, pending.get(id))
      })
    },
  }
}
