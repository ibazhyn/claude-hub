import { expect, mock, test } from 'claude-code/testing'

const SURFACES = ['terminal', 'desktop'] as const
const ROOT = '/work/hub'
const NOW = new Date(2026, 9, 7, 13, 0).getTime() // Wednesday 13:00, local
const FIVE_RESET = new Date(2026, 9, 7, 17, 40).toISOString()
const WEEK_RESET = new Date(2026, 9, 9, 9, 0).toISOString()
const PANE = 'hub-meter'
const local = (h: number, m: number) => `2026-10-07T${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00`

const HUB_FILES: Record<string, string> = {
  'tools/hub.py': '# hub',
  'control/hub-config.json': JSON.stringify({
    context_budget: { context_window: 1_000_000, warn_tokens: 150_000, handoff_tokens: 350_000, stop_tokens: 400_000 },
    network: { enabled: true, hub_name: 'desk', pull_interval_min: 60 },
  }),
  'tmp/_hub/resources.json': JSON.stringify({ total_gb: 31.8, free_gb: 14.2, tier: 'medium', limits: { max_stands: 3, max_parallel_agents: 6, min_free_ram_gb: 8 } }),
  'tmp/_hub/stand-slots/slot-1.json': JSON.stringify({ owner: 'worker-login', since: local(12, 50) }),
  'tmp/_hub/stand-slots/slot-2.json': JSON.stringify({ owner: null, since: local(12, 40) }),
  'control/board/CHECKOUT.md': 'chain: CHECKOUT\nsession: sess-1\ntitle: \u{1F7E2} shop-api — checkout fix — part 3\nstate: running\nnow: QA on the batch\nnext: merge to staging\nuser: -\nupdated: 2026-10-07 12:50\n',
  'control/board/DOCS.md': 'chain: DOCS\ntitle: \u{1F535} docs — guide\nstate: user\nuser: push origin\nupdated: 2026-10-07 11:00\n',
  'control/board/README.md': '# Status board\n',
  'control/network/cursor.json': JSON.stringify({ last_pull: new Date(NOW - 20 * 60_000).toISOString(), summary: { pending_bc: ['BC-3'], reviews_to_me: [], requests_to_me: [], my_claims: ['T-7 claimed'], queue_position: null, red_wip: [], stale: 0 } }),
}

const DIRS: Record<string, string[]> = {
  'tmp/_hub/stand-slots': ['slot-1.json', 'slot-2.json'],
  'control/board': ['CHECKOUT.md', 'DOCS.md', 'README.md'],
}

const LIMITS = [
  { kind: 'five_hour', percentUsed: 34.4, resetsAt: FIVE_RESET },
  { kind: 'seven_day', percentUsed: 61, resetsAt: WEEK_RESET },
  { kind: 'seven_day_opus', percentUsed: 22, resetsAt: WEEK_RESET },
]

/** The engine beneath the plugin: a hub on disk (or not), the session's figures, a clock that moves only when told. */
function world(on: any, opts: { isHub?: boolean; limits?: unknown[]; agents?: unknown[]; usage?: unknown } = {}) {
  const isHub = opts.isHub ?? true
  const clock = mock.clock(on, { now: NOW })
  const files = isHub ? HUB_FILES : {}
  const dirs = isHub ? DIRS : {}
  const statuses: (string | undefined)[] = []
  const opened: string[] = []
  const commands: string[] = []
  const rel = (path: string, keys: string[]) => {
    const p = path.replace(/\\/g, '/')
    // The engine hands the fs calls absolute paths (with a drive letter on Windows).
    return keys.find(k => p === k || p.endsWith(`${ROOT}/${k}`))
  }
  on('ui.render', ($: any, e: any) => {
    const { Box } = $.ui.resolve(e)
    return <Box key="engine" />
  })
  on('session.start', (_$: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  on('session.end', () => ({}))
  on('session.measure', (_$: unknown, e: { changed: unknown }) => ({ changed: e.changed }))
  on('session.root', () => ({ value: ROOT }))
  on('session.id', () => ({ value: 'sess-1' }))
  on('session.turns', () => ({ value: 4 }))
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.usage', () => ({
    value: opts.usage ?? {
      startedAt: NOW - 50 * 60_000,
      context: { tokens: 142_000, window: 1_000_000, percent: 14 },
      rateLimits: opts.limits ?? LIMITS,
      cost: { usd: 3.4 },
    },
  }))
  on('agent.list', () => ({ value: opts.agents ?? [] }))
  on('command.register', (_$: unknown, e: { name: string }) => {
    commands.push(e.name)
    return { value: { command: e.name } }
  })
  on('ui.open', (_$: unknown, e: { id: string }) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('ui.status', (_$: unknown, e: { text?: string }) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('fs.exists', (_$: unknown, e: { path: string }) => ({ value: rel(e.path, Object.keys(files)) !== undefined }))
  on('fs.read', (_$: unknown, e: { path: string }) => {
    const k = rel(e.path, Object.keys(files))
    return k === undefined ? { deny: `ENOENT ${e.path}` } : { value: files[k] }
  })
  on('fs.stat', (_$: unknown, e: { path: string }) => {
    const k = rel(e.path, Object.keys(files))
    return k === undefined ? { deny: `ENOENT ${e.path}` } : { value: { kind: 'file', size: 10, mtimeMs: NOW - 5 * 60_000, isLink: false } }
  })
  on('fs.list', (_$: unknown, e: { path: string }) => {
    const k = rel(e.path, Object.keys(dirs))
    if (k === undefined) return { deny: `ENOENT ${e.path}` }
    return { value: (dirs[k] ?? []).map(name => ({ name, kind: 'file', size: 10, mtimeMs: NOW, isLink: false })) }
  })
  return { clock, statuses, opened, commands }
}

async function start($: any, w: ReturnType<typeof world>, cwd = ROOT) {
  await $.session.start({ cwd, surface: 'desktop', isInteractive: true })
  await w.clock.settle()
}

const mountPane = ($: any, surface: (typeof SURFACES)[number], bodyColumns = 100) =>
  $.ui.mount({ plugin: 'hub-meter', surface, component: 'Pane', requestId: PANE, props: { title: 'Hub meter', isFocused: false, bodyColumns, placement: 'dock' } as never })

const mountBand = ($: any, surface: (typeof SURFACES)[number]) =>
  $.ui.mount({ plugin: 'hub-meter', surface, component: 'AbovePrompt', props: { hasSurvey: false, isWorking: false, maxRows: 10, bodyColumns: 120 } as never })

test('in a hub: /meter registered, the pane opened once, the status line set', async ($, on) => {
  const w = world(on)
  await start($, w)
  expect(w.commands).toEqual(['meter'])
  expect(w.opened).toEqual([PANE])
  expect(w.statuses.at(-1)).toBe('5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k')
})

test('the pane draws every section on both surfaces', async ($, on) => {
  const w = world(on, { agents: [{ id: 'ag1', description: 'fix the login form', type: 'hub-session-worker', status: 'running', kind: 'local_agent' }] })
  await start($, w)
  await w.clock.advance(5_000)
  for (const surface of SURFACES) {
    const ui = await mountPane($, surface)
    expect(await ui.find({ type: 'Text', text: '◆ Hub meter' })).toBeDefined()
    if (surface === 'desktop') {
      const svg = await ui.find({ type: 'Svg' })
      expect(svg?.props.alt).toContain('5-hour 34%')
      expect(svg?.props.alt).toContain('Week · Opus 22%')
      expect(svg?.props.alt).toContain('Context 41%')
    } else {
      expect(await ui.find({ type: 'Text', text: /█+░+/ })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: /resets 17:40 · in 4h 39m/ })).toBeDefined()
    }
    const wanted: (string | RegExp)[] = [
      /live part of its chain/,
      /checkout fix — part 3/,
      /QA on the batch/,
      '$3.40',
      /1 of 6 in flight/,
      /fix the login form/,
      '1 of 3',
      /medium/,
      /1 need you/,
      /push origin/,
      'desk',
      '20m ago',
      /My claims/,
    ]
    const missing: string[] = []
    for (const text of wanted) {
      if ((await ui.find({ type: 'Text', text })) === undefined) missing.push(`${surface}: ${String(text)}`)
    }
    if (missing.length > 0) {
      const texts = (await ui.findAll({ type: 'Text' })).map((t: { text?: string }) => t.text)
      missing.push(`drawn: ${JSON.stringify(texts)}`)
    }
    expect(missing).toEqual([])
    await ui.unmount()
  }
  expect(w.statuses.at(-1)).toBe('5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k · ▶1')
})

test('a measurement moves the figures; the band speaks only when something needs you', async ($, on) => {
  const w = world(on)
  await start($, w)
  for (const surface of SURFACES) {
    // Limits and context are fine: the only note is the broadcast waiting for this hub's ACK.
    const calm = await mountBand($, surface)
    expect((await calm.find({ key: 'meter-band' }))?.text).toBe("◆Hub network: 1 broadcast waiting for this hub's ACK")
    await calm.unmount()
  }
  await $.session.measure({
    context: { tokens: 360_000, window: 1_000_000, percent: 36 },
    rateLimits: [{ kind: 'five_hour', percentUsed: 96, resetsAt: FIVE_RESET }, { kind: 'seven_day', percentUsed: 61, resetsAt: WEEK_RESET }],
    changed: ['context', 'rateLimits'],
  } as never)
  await w.clock.settle()
  expect(w.statuses.at(-1)).toBe('\u{1F534} 5h 96% ↻17:40 · wk 61% ↻Fri 09:00 · \u{1F534} ctx 360k/350k')
  for (const surface of SURFACES) {
    const ui = await mountBand($, surface)
    expect(await ui.find({ type: 'Text', text: /5-hour limit 96%: pause agents until the reset/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: '+2' })).toBeDefined()
    await ui.unmount()
  }
  const text = await $.command.run({ command: 'meter', args: 'text' } as never)
  expect(String((text as { text?: string }).text)).toContain('- Context 360k of 350k handoff: hand off now')
})

test('outside a hub: no pane on its own, no hub sections, the limits still shown', async ($, on) => {
  const w = world(on, { isHub: false })
  await start($, w, '/somewhere/else')
  expect(w.opened).toEqual([])
  expect(w.commands).toEqual(['meter'])
  expect(w.statuses.at(-1)).toBe('5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k')
  const ui = await mountPane($, 'desktop')
  expect(await ui.find({ type: 'Text', text: '◆ Hub meter' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Machine' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Hub network' })).toBeUndefined()
  await ui.unmount()
  // The context past a 200k-config handoff is not an alert outside a hub.
  const band = await mountBand($, 'desktop')
  expect(await band.find({ key: 'meter-band' })).toBeUndefined()
  await band.unmount()
  const opened = await $.command.run({ command: 'meter', args: '' } as never)
  expect((opened as { text?: string }).text).toBe('Hub meter opened.')
  expect(w.opened).toEqual([PANE])
})

test('no figures at all: dashes, never a crash', async ($, on) => {
  const w = world(on, { limits: [], usage: { startedAt: 0, context: { window: 0 }, rateLimits: [] } })
  await start($, w)
  for (const surface of SURFACES) {
    const ui = await mountPane($, surface, 36)
    expect(await ui.find({ type: 'Text', text: '◆ Hub meter' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Plan limits appear after the first reply/ })).toBeDefined()
    await ui.unmount()
  }
})

test('defaults: the pane opens in a hub and the status line is set', async ($, on) => {
  const w = world(on, { limits: [{ kind: 'five_hour', percentUsed: 97 }] })
  await start($, w)
  expect(w.opened).toEqual([PANE])
  expect(w.statuses.length).toBeGreaterThan(0)
})

test('options are honoured', { options: { openOnStart: 'never', band: false, statusLine: false } }, async ($, on) => {
  const w = world(on, { limits: [{ kind: 'five_hour', percentUsed: 97 }] })
  await start($, w)
  expect(w.opened).toEqual([])
  expect(w.statuses).toEqual([])
  const band = await mountBand($, 'desktop')
  expect(await band.find({ key: 'meter-band' })).toBeUndefined()
  await band.unmount()
})
