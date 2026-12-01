// Executed by tsx from the macOS verifier against its own hidden Electron renderer.
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { randomUUID } = require('node:crypto')
const { createInterface } = require('node:readline')
const [profile, deps, source] = process.argv.slice(2)
const { chromium } = require(join(deps, 'node_modules/playwright-core'))
const {
  structuredAgentSessionCreateFingerprint,
  structuredAgentSessionPayloadFingerprint,
} = require(join(source, 'src/shared/agent-session/lifecycle/operations/structured-agent-session-mutation.ts'))

async function connect() {
  const [port, ws] = readFileSync(join(profile, 'DevToolsActivePort'), 'utf8').trim().split('\n')
  const browser = await chromium.connectOverCDP('ws://127.0.0.1:' + Number(port) + ws)
  const page = browser.contexts()[0].pages().find(p => p.url().includes('index.html'))
  if (!page) throw Error('Isolated desktop renderer unavailable')
  return page
}

async function run(page, { action, sessionId, text, worktreeId }) {
  if (action === 'tabs') {
    for (const label of ['继续使用终端', '暂不', '稍后', 'Keep using terminals', 'Not now', 'Later']) {
      const button = page.getByText(label, { exact: true }).first()
      if (await button.count()) await button.dispatchEvent('click')
    }
    const option = page.getByRole('option').and(page.locator('[data-worktree-id="' + worktreeId + '"]')).first()
    await option.dispatchEvent('click')
    const surface = option.locator('[data-worktree-card-surface]').first()
    if (await surface.count()) await surface.click({ force: true })
    for (const id of [sessionId, text, sessionId]) {
      const tabId = 'structured-agent-session-' + id
      const tab = page.locator('[data-tab-id="' + tabId + '"]')
      await tab.click({ force: true, timeout: 6000 })
      await page.waitForFunction(id => document.querySelector('[data-tab-id="' + id + '"]')?.getAttribute('data-active') === 'true', tabId, { timeout: 3000 })
    }
    return
  }
  async function rpc(method, params) {
    const result = await page.evaluate(arg => window.api.runtime.call(arg), { method, params })
    if (!result.ok || result.result?.ok === false) throw Error(JSON.stringify(result))
    return result.result
  }
  async function settledHistory() {
    const until = Date.now() + 10000
    do {
      const history = await rpc('agentSession.history', { sessionId, direction: 'tail', limit: 80 })
      const active = history.page.items.some(item => item.body?.kind === 'turn' && item.body.state === 'running')
      if (!active && !history.page.queuedMessages?.length) return history
      await new Promise(resolve => setTimeout(resolve, 40))
    } while (Date.now() < until)
    throw Error('Previous native turn still active')
  }
  const history = await settledHistory()
  if (action === 'settled') return
  const fence = history.page.fence ?? history.fence
  const clientOperationId = Date.now() + '-' + randomUUID().replaceAll('-', '')
  if (action === 'fork') {
    const through = history.page.items.filter(row => row.body.role === 'assistant').at(-1)
    const forkFrom = { sessionId, throughItemId: through.itemId }
    const newId = randomUUID()
    const params = { sessionId: newId, worktree: 'id:' + worktreeId, agent: text, forkFrom }
    await rpc('agentSession.create', {
      envelope: { sessionId: newId, clientOperationId, expectedRuntimeFence: null,
        payloadFingerprint: structuredAgentSessionCreateFingerprint(params) },
      worktree: params.worktree, agent: text, forkFrom,
    })
    return newId
  }
  if (!['clear', 'send'].includes(action)) throw Error('Unknown chat action')
  const method = action === 'clear' ? 'agentSession.conversationCommand' : 'agentSession.send'
  const fields = action === 'clear' ? { command: 'clear' }
    : { body: { kind: 'message', role: 'user', blocks: [{ type: 'text', text }] } }
  await rpc(method, { ...fields, envelope: { sessionId, clientOperationId, expectedRuntimeFence: fence,
    payloadFingerprint: structuredAgentSessionPayloadFingerprint({ sessionId, method, fields }) } })
}
async function serve() {
  const input = createInterface({ input: process.stdin })
  let page
  for await (const line of input) {
    let reply
    try {
      page ??= await connect()
      reply = { ok: true, value: await run(page, JSON.parse(line)) }
    } catch (error) {
      reply = { ok: false, error: error.message }
    }
    process.stdout.write(JSON.stringify(reply) + '\n')
  }
}

serve().then(() => process.exit(0)).catch(error => { console.error(error.message); process.exit(1) })
