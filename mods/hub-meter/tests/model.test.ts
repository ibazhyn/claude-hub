import { describe, expect, test } from 'claude-code/testing'

import {
  alerts,
  boardSummary,
  budgetOf,
  contextView,
  contextZone,
  EMPTY_HUB,
  EMPTY_USAGE,
  fmtIn,
  fmtReset,
  fmtTokens,
  fmtUsd,
  limitLabel,
  limitShort,
  networkOverdue,
  orderLimits,
  parseChain,
  parseNetwork,
  parseResources,
  parseSlots,
  statusLine,
  titleMark,
} from '../hooks/model'
import { gaugesSvg } from '../hooks/svg'
import { textBar } from '../hooks/view'

// Local times, so the expectations hold in any time zone the suite runs in.
const NOW = new Date(2026, 9, 7, 13, 0).getTime() // Wednesday 13:00
const FIVE_RESET = new Date(2026, 9, 7, 17, 40).toISOString()
const WEEK_RESET = new Date(2026, 9, 9, 9, 0).toISOString() // Friday
const local = (h: number, m: number) => `2026-10-07T${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00`

describe('limits', () => {
  test('labels for the known windows and per-model weeks', () => {
    expect(limitLabel('five_hour')).toBe('5-hour')
    expect(limitLabel('seven_day')).toBe('Week')
    expect(limitLabel('seven_day_opus')).toBe('Week · Opus')
    expect(limitLabel('seven_day_sonnet')).toBe('Week · Sonnet')
    expect(limitLabel('spend_limit')).toBe('Spend')
    expect(limitLabel('some_new_window')).toBe('Some New Window')
    expect(limitShort('five_hour')).toBe('5h')
    expect(limitShort('seven_day_opus')).toBe('wk·Opus')
  })

  test('order: 5-hour, week, per-model weeks, the rest', () => {
    const kinds = orderLimits([
      { kind: 'spend_limit', percentUsed: 1 },
      { kind: 'seven_day_opus', percentUsed: 1 },
      { kind: 'seven_day', percentUsed: 1 },
      { kind: 'five_hour', percentUsed: 1 },
    ]).map(l => l.kind)
    expect(kinds).toEqual(['five_hour', 'seven_day', 'seven_day_opus', 'spend_limit'])
  })

  test('reset times: clock today, weekday on another day, countdown', () => {
    expect(fmtReset(FIVE_RESET, NOW)).toBe('17:40')
    expect(fmtReset(WEEK_RESET, NOW)).toBe('Fri 09:00')
    expect(fmtReset(undefined, NOW)).toBe('')
    expect(fmtReset('not a date', NOW)).toBe('')
    expect(fmtIn(FIVE_RESET, NOW)).toBe('4h 40m')
    expect(fmtIn(new Date(NOW - 1000).toISOString(), NOW)).toBe('')
  })

  test('number formats', () => {
    expect(fmtTokens(950)).toBe('950')
    expect(fmtTokens(142_400)).toBe('142k')
    expect(fmtTokens(1_200_000)).toBe('1.2M')
    expect(fmtTokens(undefined)).toBe('—')
    expect(fmtUsd(0.4249)).toBe('$0.42')
    expect(fmtUsd(1204.4)).toBe('$1,204')
    expect(fmtUsd(undefined)).toBe('—')
  })
})

describe('context budget', () => {
  const config = { context_budget: { context_window: 200_000, warn_tokens: 80_000, handoff_tokens: 120_000, stop_tokens: 140_000 } }

  test('the config wins for its own window; refresh and early derive from handoff', () => {
    const b = budgetOf(config, 200_000)
    expect(b).toMatchObject({ window: 200_000, warn: 80_000, handoff: 120_000, stop: 140_000, source: 'config' })
    expect(b.refresh).toBe(68_571)
    expect(b.early).toBe(85_714)
  })

  test('a 1M live window over a 200k config takes the hook calibration', () => {
    expect(budgetOf(config, 1_000_000)).toMatchObject({ warn: 150_000, refresh: 200_000, early: 250_000, handoff: 350_000, stop: 400_000, source: 'calibrated' })
  })

  test('no config: the shipped defaults; garbage values ignored', () => {
    expect(budgetOf(undefined, 0)).toMatchObject({ handoff: 120_000, source: 'default' })
    expect(budgetOf({ context_budget: { handoff_tokens: -5, warn_tokens: 'x' } }, 200_000)).toMatchObject({ warn: 80_000, handoff: 120_000 })
  })

  test('zones follow the thresholds', () => {
    const b = budgetOf(undefined, 1_000_000)
    expect(contextZone(undefined, b)).toBe('fresh')
    expect(contextZone(100_000, b)).toBe('fresh')
    expect(contextZone(160_000, b)).toBe('warn')
    expect(contextZone(210_000, b)).toBe('refresh')
    expect(contextZone(260_000, b)).toBe('early')
    expect(contextZone(360_000, b)).toBe('handoff')
    expect(contextZone(410_000, b)).toBe('stop')
    const v = contextView({ ...EMPTY_USAGE, contextTokens: 175_000, contextWindow: 1_000_000 }, b)
    expect(v.handoffPercent).toBe(50)
    expect(Math.round(v.windowPercent ?? 0)).toBe(18)
  })
})

describe('hub files', () => {
  test('resources: the profile, or null when absent or broken', () => {
    const text = JSON.stringify({ total_gb: 31.8, free_gb: 9.5, tier: 'medium', limits: { max_stands: 3, max_parallel_agents: 6, min_free_ram_gb: 8 } })
    expect(parseResources(text, 5)).toEqual({ tier: 'medium', totalGb: 31.8, freeGb: 9.5, writtenAt: 5, maxStands: 3, maxAgents: 6, minFreeGb: 8 })
    expect(parseResources('﻿' + text, 0)?.tier).toBe('medium')
    expect(parseResources(undefined, 0)).toBeNull()
    expect(parseResources('{not json', 0)).toBeNull()
  })

  test('slots: only live, owned ones count', () => {
    const slots = parseSlots(
      [
        { name: 'slot-2.json', text: JSON.stringify({ owner: 'qa-run', since: local(12, 30) }) },
        { name: 'slot-1.json', text: JSON.stringify({ owner: 'worker-a', since: local(12, 55) }) },
        { name: 'slot-3.json', text: JSON.stringify({ owner: null, since: local(12, 50) }) },
        { name: 'slot-4.json', text: JSON.stringify({ owner: 'dead', since: local(9, 0) }) },
        { name: 'slot-5.json.tmp', text: '{}' },
        { name: 'slot-6.json', text: 'garbage' },
      ],
      NOW,
    )
    expect(slots.map(s => s.owner)).toEqual(['worker-a', 'qa-run'])
  })

  test('board lines, title markers and the summary', () => {
    const a = parseChain('CHECKOUT.md', 'chain: CHECKOUT\nsession: abc-123\ntitle: \u{1F7E2} shop-api — checkout fix — part 3\nstate: running\nnow: QA on the batch  # note\nnext: merge\nuser: -\nupdated: 2026-10-07 12:40\n')
    const b = parseChain('DOCS.md', '# comment: ignored\ntitle: \u{1F535} docs — guide\nstate: user\nuser: push origin\n')
    const c = parseChain('OLD.md', 'title: docs — guide — part 1\nstate: stalled\n')
    expect(parseChain('README.md', '# Status board\nNothing here.')).toBeNull()
    expect(a?.now).toBe('QA on the batch')
    expect(titleMark(a?.title ?? '')).toBe('live')
    expect(titleMark(b?.title ?? '')).toBe('done')
    expect(titleMark(c?.title ?? '')).toBe('superseded')
    expect(titleMark('📌 daily report')).toBe('pinned')
    expect(titleMark('')).toBe('unknown')
    const s = boardSummary([a, b, c].filter(x => x !== null) as never, 'abc-123')
    expect(s).toMatchObject({ running: 1, waitingUser: 1, stalled: 1 })
    expect(s.mine?.chain).toBe('CHECKOUT')
    expect(s.needsUser.map(x => x.chain)).toEqual(['OLD', 'DOCS'])
  })

  test('network: off unless enabled; counts and overdue pull from the cursor', () => {
    expect(parseNetwork({ network: { enabled: false } }, '{}')).toBeNull()
    expect(parseNetwork(undefined, undefined)).toBeNull()
    const cursor = JSON.stringify({
      last_pull: new Date(NOW - 30 * 60_000).toISOString(),
      summary: { pending_bc: ['BC-1', 'BC-2'], reviews_to_me: ['REV-1'], requests_to_me: [], my_claims: ['T-4 claimed'], queue_position: 2, red_wip: [], stale: 1 },
    })
    const n = parseNetwork({ network: { enabled: true, hub_name: 'desk', pull_interval_min: 60 } }, cursor)
    expect(n).toMatchObject({ hubName: 'desk', pendingAck: 2, reviewsToMe: 1, myClaims: 1, queuePosition: 2, stale: 1 })
    expect(networkOverdue(n!, NOW)).toBe(false)
    expect(networkOverdue(n!, NOW + 3 * 3_600_000)).toBe(true)
    const never = parseNetwork({ network: { enabled: true } }, undefined)
    expect(never?.lastPull).toBe('')
    expect(networkOverdue(never!, NOW)).toBe(true)
  })
})

describe('what the person sees first', () => {
  const usage = {
    ...EMPTY_USAGE,
    limits: [
      { kind: 'seven_day', percentUsed: 61, resetsAt: WEEK_RESET },
      { kind: 'five_hour', percentUsed: 34.4, resetsAt: FIVE_RESET },
      { kind: 'seven_day_opus', percentUsed: 40 },
    ],
    contextTokens: 142_000,
    contextWindow: 1_000_000,
  }
  const hub = { ...EMPTY_HUB, isHub: true, budget: budgetOf(undefined, 1_000_000) }
  const agents = [
    { id: 'a1', description: 'fix login', type: 'worker', status: 'running' },
    { id: 'a2', description: 'old', type: 'qa', status: 'completed' },
  ]

  test('the status line', () => {
    expect(statusLine({ usage, hub, agents, sessionId: '' }, NOW)).toBe('5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k · ▶1')
    expect(statusLine({ usage: EMPTY_USAGE, hub: EMPTY_HUB, agents: [], sessionId: '' }, NOW)).toBeUndefined()
  })

  test('a high per-model week joins the line; marks at 85 and 95', () => {
    const hot = { ...usage, limits: [{ kind: 'five_hour', percentUsed: 96, resetsAt: FIVE_RESET }, { kind: 'seven_day_opus', percentUsed: 88 }] }
    expect(statusLine({ usage: hot, hub, agents: [], sessionId: '' }, NOW)).toBe('\u{1F534} 5h 96% ↻17:40 · \u{1F7E1} wk·Opus 88% · ctx 142k/350k')
  })

  test('alerts: limits, context past the early handoff, RAM floor, broadcasts', () => {
    expect(alerts({ usage, hub, agents, sessionId: '' }, NOW)).toEqual([])
    const tight = {
      usage: { ...usage, limits: [{ kind: 'five_hour', percentUsed: 96, resetsAt: FIVE_RESET }, { kind: 'seven_day', percentUsed: 86 }], contextTokens: 360_000 },
      hub: {
        ...hub,
        resources: { tier: 'small', writtenAt: 0, freeGb: 3, minFreeGb: 4 },
        network: parseNetwork({ network: { enabled: true } }, JSON.stringify({ summary: { pending_bc: ['BC-9'] } })),
      },
      agents: [],
      sessionId: '',
    }
    const list = alerts(tight, NOW)
    expect(list.map(a => a.key)).toEqual(['limit-five_hour', 'limit-seven_day', 'context', 'ram', 'net-ack'])
    expect(list[0]?.text).toBe('5-hour limit 96%: pause agents until the reset (resets 17:40)')
    expect(list[1]?.tone).toBe('warn')
    expect(list[2]?.text).toBe('Context 360k of 350k handoff: hand off now')
  })
})

describe('drawing helpers', () => {
  test('text bars', () => {
    expect(textBar(50, 10)).toBe('█████░░░░░')
    expect(textBar(150, 4)).toBe('████')
    expect(textBar(undefined, 4)).toBe('····')
  })

  test('the gauges SVG: one ring per window, bars for the rest, escaped text, light and dark', () => {
    const svg = gaugesSvg(
      [
        { key: 'five_hour', label: '5-hour', percent: 34, sub: 'resets 17:40', tone: 'ok' },
        { key: 'context', label: 'Context <ctx>', figure: '142k', percent: 40, sub: 'of 350k', tone: 'ok', marks: [43, 57, 71] },
      ],
      [{ key: 'seven_day_opus', label: 'Week · Opus', percent: 40, sub: 'resets Fri 09:00', tone: 'ok' }],
      3,
    )
    expect(svg.source.startsWith('<svg')).toBe(true)
    expect(svg.source).toContain('id="ring-five_hour"')
    expect(svg.source).toContain('id="bar-seven_day_opus"')
    expect(svg.source).toContain('Context &lt;ctx&gt;')
    expect(svg.source).toContain('prefers-color-scheme: dark')
    expect(svg.source.length).toBeLessThan(131_072)
    expect(svg.alt).toBe('5-hour 34% (resets 17:40); Context <ctx> 40% (of 350k); Week · Opus 40% (resets Fri 09:00)')
    expect(gaugesSvg([], [], 3).alt).toBe('No usage figures yet')
  })
})
