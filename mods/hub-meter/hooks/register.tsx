import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions, Register, Timer } from 'claude-code'

import type { MeterAgent, MeterChain, MeterHub, MeterUsage, MeterView } from '../types'
import {
  alerts,
  budgetOf,
  EMPTY_HUB,
  EMPTY_USAGE,
  parseChain,
  parseJson,
  parseNetwork,
  parseResources,
  parseSlots,
  plainAgents,
  plainLimit,
  slashes,
  statusLine,
} from './model'
import { attentionBand, meterPane, type ViewActions } from './view'

// Hub meter: plan limits, context against the handoff threshold, spend,
// agents, stands against the RAM tier, the status board and the hub network,
// at a glance. It reads the session's own figures and the hub's files; it
// writes nothing, runs no process and adds nothing to the model's context.

const PANE = 'hub-meter'
const TITLE = 'Hub meter'
const SCAN_MS = 30_000
const AGENTS_MS = 5_000
const TICK_MS = 30_000
const MAX_BOARD_FILES = 40

const usageAtom = atom({ plugin: 'hub-meter', key: 'usage' } as const, EMPTY_USAGE, { shape: 'usage-1' })
const hubAtom = atom({ plugin: 'hub-meter', key: 'hub' } as const, EMPTY_HUB, { shape: 'hub-1' })
const agentsAtom = atom({ plugin: 'hub-meter', key: 'agents' } as const, [] as MeterAgent[], { shape: 'agents-1' })
const viewAtom = atom({ plugin: 'hub-meter', key: 'view' } as const, { opened: false } as MeterView, { shape: 'view-1' })
const tickAtom = atom({ plugin: 'hub-meter', key: 'tick' } as const, 0)

type Settings = { openOnStart: 'hub' | 'always' | 'never'; band: boolean; statusLine: boolean }

// The module's own variables start over on a reload; session.start sets them again.
let settings: Settings = { openOnStart: 'hub', band: true, statusLine: true }
let root = ''
let sessionId = ''
let lastStatus: string | undefined
let lastAgents = '[]'
let timers: Timer[] = []

function settingsOf(options: PluginOptions): Settings {
  const open = options['openOnStart']
  return {
    openOnStart: open === 'always' || open === 'never' ? open : 'hub',
    band: options['band'] !== false,
    statusLine: options['statusLine'] !== false,
  }
}

// ---------------------------------------------------------------- reading the hub
// Every function handed `$` is declared at the top of the file: the engine
// follows `$` only into those.

async function readText($: EngineInterface, path: string): Promise<string | undefined> {
  try {
    return await $.fs.read(path)
  } catch {
    return undefined
  }
}

async function exists($: EngineInterface, path: string): Promise<boolean> {
  try {
    return await $.fs.exists(path)
  } catch {
    return false
  }
}

async function listDir($: EngineInterface, path: string): Promise<{ name: string; mtimeMs?: number }[]> {
  try {
    return (await $.fs.list(path)).map(e => ({ name: e.name, ...(typeof e.mtimeMs === 'number' ? { mtimeMs: e.mtimeMs } : {}) }))
  } catch {
    return []
  }
}

async function scanHub($: EngineInterface) {
  const now = await $.clock.now()
  const at = (rel: string) => (root === '' ? rel : `${root}/${rel}`)
  const isHub = (await exists($, at('control/hub-config.json'))) && (await exists($, at('tools/hub.py')))
  if (!isHub) {
    await update($, hubAtom, () => ({ ...EMPTY_HUB, root, readAt: now }))
    return
  }
  const usage = await read($, usageAtom)
  const config = parseJson((await readText($, at('control/hub-config.json'))) ?? '')

  let writtenAt = 0
  try {
    writtenAt = (await $.fs.stat(at('tmp/_hub/resources.json'))).mtimeMs
  } catch {
    writtenAt = 0
  }
  const resources = parseResources(await readText($, at('tmp/_hub/resources.json')), writtenAt)

  const slotFiles: { name: string; text: string }[] = []
  for (const e of await listDir($, at('tmp/_hub/stand-slots'))) {
    if (!/^slot-\d+\.json$/.test(e.name)) continue
    const text = await readText($, at(`tmp/_hub/stand-slots/${e.name}`))
    if (text !== undefined) slotFiles.push({ name: e.name, text })
  }

  const chains: MeterChain[] = []
  const boardFiles = (await listDir($, at('control/board')))
    .filter(e => e.name.endsWith('.md') && e.name.toLowerCase() !== 'readme.md')
    .slice(0, MAX_BOARD_FILES)
  for (const e of boardFiles) {
    const text = await readText($, at(`control/board/${e.name}`))
    const c = text === undefined ? null : parseChain(e.name, text)
    if (c !== null) chains.push(c)
  }

  const network = parseNetwork(config, await readText($, at('control/network/cursor.json')))
  const hub: MeterHub = {
    isHub: true,
    root,
    budget: budgetOf(config, usage.contextWindow),
    resources,
    slots: parseSlots(slotFiles, now),
    chains,
    network,
    readAt: now,
  }
  await update($, hubAtom, () => hub)
  await showStatus($)
}

// ---------------------------------------------------------------- the session's own figures

async function readUsage($: EngineInterface) {
  try {
    const [u, turns, model] = await Promise.all([$.session.usage(), $.session.turns(), $.session.model()])
    const next: MeterUsage = {
      limits: u.rateLimits.map(plainLimit),
      contextWindow: u.context.window,
      turns,
      model,
      startedAt: u.startedAt,
    }
    if (u.context.tokens !== undefined) next.contextTokens = u.context.tokens
    if (u.cost !== undefined) next.costUsd = u.cost.usd
    await update($, usageAtom, () => next)
  } catch {
    // The figures arrive with the first measurement instead.
  }
}

async function pollAgents($: EngineInterface) {
  try {
    const list = plainAgents(await $.agent.list())
    const key = JSON.stringify(list)
    if (key === lastAgents) return
    lastAgents = key
    await update($, agentsAtom, () => list)
    await showStatus($)
  } catch {
    // No agent noun on this host: the section stays empty.
  }
}

async function showStatus($: EngineInterface) {
  if (!settings.statusLine) return
  const [usage, hub, agents] = await Promise.all([read($, usageAtom), read($, hubAtom), read($, agentsAtom)])
  const line = statusLine({ usage, hub, agents, sessionId }, await $.clock.now())
  if (line !== lastStatus) {
    lastStatus = line
    $.ui.status(line)
  }
}

function startTimers($: EngineInterface) {
  for (const t of timers) t.cancel()
  timers = [
    $.clock.every(SCAN_MS, () => {
      void scanHub($)
    }),
    $.clock.every(AGENTS_MS, () => {
      void pollAgents($)
    }),
    $.clock.every(TICK_MS, () => {
      void update($, tickAtom, t => t + 1)
    }),
  ]
}

function stopTimers() {
  for (const t of timers) t.cancel()
  timers = []
}

async function refreshAll($: EngineInterface) {
  await readUsage($)
  await scanHub($)
  await pollAgents($)
  await showStatus($)
}

async function openPane($: EngineInterface) {
  try {
    await $.ui.open({ id: PANE, title: TITLE })
  } catch {
    // A host with no pane surface: the status line and /meter text still work.
  }
}

async function start($: EngineInterface) {
  try {
    root = slashes(await $.session.root())
  } catch {
    root = ''
  }
  try {
    sessionId = await $.session.id()
  } catch {
    sessionId = ''
  }
  await $.command.register({
    name: 'meter',
    description: 'Hub meter: plan limits, context vs handoff, spend, agents, stands, board, network',
    argumentHint: '[refresh|text]',
    immediate: true,
  })
  await refreshAll($)
  startTimers($)
  const hub = await read($, hubAtom)
  const view = await read($, viewAtom)
  const wants = settings.openOnStart === 'always' || (settings.openOnStart === 'hub' && hub.isHub)
  if (wants && !view.opened) {
    await update($, viewAtom, v => ({ ...v, opened: true }))
    void openPane($)
  }
}

/** The plain-text summary `/meter text` answers with (works on every surface). */
async function textSummary($: EngineInterface): Promise<string> {
  const [usage, hub, agents] = await Promise.all([read($, usageAtom), read($, hubAtom), read($, agentsAtom)])
  const now = await $.clock.now()
  const line = statusLine({ usage, hub, agents, sessionId }, now) ?? 'No figures yet: they arrive with the first reply.'
  const notes = alerts({ usage, hub, agents, sessionId }, now).map(a => `- ${a.text}`)
  return [line, ...notes].join('\n')
}

// ---------------------------------------------------------------- the mod

export const register: Register = (on, options) => {
  settings = settingsOf(options)

  on('session.start', async ($, e, next) => {
    const ran = await next(e)
    await start($)
    return ran
  })

  on('session.end', async ($, e, next) => {
    stopTimers()
    return next(e)
  })

  on('session.measure', async ($, e, next) => {
    const turns = await $.session.turns().catch(() => undefined)
    await update($, usageAtom, u => {
      const nextUsage: MeterUsage = {
        ...u,
        limits: e.rateLimits.length > 0 || e.changed.includes('rateLimits') ? e.rateLimits.map(plainLimit) : u.limits,
        contextWindow: e.context.window,
        ...(turns !== undefined ? { turns } : {}),
      }
      if (e.context.tokens !== undefined) nextUsage.contextTokens = e.context.tokens
      if (e.cost !== undefined) nextUsage.costUsd = e.cost.usd
      return nextUsage
    })
    if (e.changed.includes('context')) {
      const [usage, config] = await Promise.all([read($, usageAtom), readText($, root === '' ? 'control/hub-config.json' : `${root}/control/hub-config.json`)])
      await update($, hubAtom, h => (h.isHub ? { ...h, budget: budgetOf(parseJson(config ?? ''), usage.contextWindow) } : h))
    }
    await showStatus($)
    return next(e)
  })

  on('command.run', { command: 'meter' }, async ($, e) => {
    const arg = String(e.args ?? '').trim().toLowerCase()
    if (arg === 'refresh') {
      await refreshAll($)
      return { text: 'Hub meter refreshed.' }
    }
    if (arg === 'text') return { text: await textSummary($) }
    await refreshAll($)
    await openPane($)
    return { text: 'Hub meter opened.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const [usage, hub, agents] = await Promise.all([read($, usageAtom), read($, hubAtom), read($, agentsAtom), read($, tickAtom)])
    const now = await $.clock.now()
    const act: ViewActions = {
      refresh: () => {
        void refreshAll($)
      },
    }
    const columns = e.props.bodyColumns > 0 ? e.props.bodyColumns : (e.viewport?.columns ?? 100)
    return meterPane($.ui.resolve(e), { surface: e.surface, columns, now, usage, hub, agents, sessionId }, act)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (!settings.band || e.props.hasSurvey) return next(e)
    const [usage, hub, agents] = await Promise.all([read($, usageAtom), read($, hubAtom), read($, agentsAtom)])
    const list = alerts({ usage, hub, agents, sessionId }, await $.clock.now())
    if (list.length === 0) return next(e)
    const columns = e.props.bodyColumns > 0 ? e.props.bodyColumns : (e.viewport?.columns ?? 100)
    return attentionBand($.ui.resolve(e), list, columns)
  })
}
