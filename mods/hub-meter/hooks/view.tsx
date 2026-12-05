// The meter's drawing: plain data in, a tree of the surface's elements out.
// No `$` here: the hook resolves the table and hands the actions in.

import type { Elements, RenderElement, RenderSurface } from 'claude-code'

import type { MeterAgent, MeterChain, MeterHub, MeterUsage } from '../types'
import {
  ageHours,
  alerts,
  BOARD_STALE_H,
  boardSummary,
  budgetOf,
  contextView,
  fmtGb,
  fmtIn,
  fmtPercent,
  fmtReset,
  fmtSpan,
  fmtTokens,
  fmtUsd,
  isRunning,
  limitLabel,
  limitTone,
  MARK_GLYPH,
  MARK_TEXT,
  networkOverdue,
  orderLimits,
  parseLocal,
  titleMark,
  truncate,
  ZONE_TEXT,
  ZONE_TONE,
  type Alert,
  type ContextView,
  type Tone,
} from './model'
import { gaugesSvg, type Bar, type Ring } from './svg'

type Table = Elements[RenderSurface]

/** Theme keys, so light and dark themes both paint the meaning, never a hex. */
export const COLOR: Record<Tone, string> = {
  ok: 'success',
  warn: 'warning',
  crit: 'error',
  info: 'suggestion',
  muted: 'inactive',
}

export type ViewData = {
  surface: RenderSurface
  columns: number
  now: number
  usage: MeterUsage
  hub: MeterHub
  agents: readonly MeterAgent[]
  sessionId: string
}

export type ViewActions = {
  refresh: () => void
}

// ---------------------------------------------------------------- pieces

/** `██████░░░░` — a text bar for the terminal. */
export function textBar(percent: number | undefined, width: number): string {
  const w = Math.max(4, width)
  if (percent === undefined || !Number.isFinite(percent)) return '·'.repeat(w)
  const n = Math.round((Math.max(0, Math.min(100, percent)) / 100) * w)
  return `${'█'.repeat(n)}${'░'.repeat(w - n)}`
}

function section(E: Table, key: string, title: string, right: string, body: RenderElement[]): RenderElement {
  const { Box, Text } = E
  return (
    <Box key={key} flexDirection="column" gap="xs">
      <Box flexDirection="row" columnGap={1}>
        <Text weight="semibold">{title}</Text>
        {right !== '' ? <Text dimColor size="caption">{right}</Text> : null}
      </Box>
      {body}
    </Box>
  )
}

function row(E: Table, key: string, label: string, value: string, tone?: Tone, hint?: string): RenderElement {
  const { Box, Text } = E
  return (
    <Box key={key} flexDirection="row" columnGap={1}>
      <Text dimColor>{label.padEnd(12, ' ')}</Text>
      <Text weight="medium" tabular {...(tone !== undefined ? { color: COLOR[tone] } : {})}>
        {value}
      </Text>
      {hint !== undefined && hint !== '' ? (
        <Text dimColor size="caption" wrap="truncate-end">
          {hint}
        </Text>
      ) : null}
    </Box>
  )
}

function barRow(E: Table, key: string, label: string, percent: number | undefined, tone: Tone, tail: string, width: number): RenderElement {
  const { Box, Text } = E
  return (
    <Box key={key} flexDirection="row" columnGap={1}>
      <Text dimColor>{label.padEnd(12, ' ')}</Text>
      <Text color={COLOR[tone]}>{textBar(percent, width)}</Text>
      <Text weight="semibold" tabular color={COLOR[tone]}>
        {fmtPercent(percent).padStart(4, ' ')}
      </Text>
      <Text dimColor size="caption" wrap="truncate-end">
        {tail}
      </Text>
    </Box>
  )
}

// ---------------------------------------------------------------- gauges

function resetText(resetsAt: string | undefined, now: number): string {
  const at = fmtReset(resetsAt, now)
  const left = fmtIn(resetsAt, now)
  if (at === '') return 'reset time unknown'
  return left === '' ? `resets ${at}` : `resets ${at} · in ${left}`
}

function contextRing(c: ContextView): Ring {
  const b = c.budget
  return {
    key: 'context',
    label: 'Context',
    ...(c.handoffPercent !== undefined ? { percent: c.handoffPercent } : {}),
    figure: c.tokens === undefined ? '—' : fmtTokens(c.tokens),
    sub: `of ${fmtTokens(b.handoff)} handoff`,
    tone: c.tokens === undefined ? 'muted' : ZONE_TONE[c.zone],
    marks: [b.warn, b.refresh, b.early].map(t => (t / b.handoff) * 100),
  }
}

function gauges(E: Table, d: ViewData, c: ContextView): RenderElement {
  const { Box, Text } = E
  const limits = orderLimits(d.usage.limits)
  const main = limits.filter(l => l.kind === 'five_hour' || l.kind === 'seven_day')
  const extra = limits.filter(l => l.kind !== 'five_hour' && l.kind !== 'seven_day')
  const graphical = d.surface !== 'terminal' && d.columns >= 40

  if (graphical) {
    const { Svg } = E as Elements['desktop']
    const rings: Ring[] = main.map(l => ({
      key: l.kind,
      label: limitLabel(l.kind),
      percent: l.percentUsed,
      sub: resetText(l.resetsAt, d.now).replace(/ · in .*$/, ''),
      tone: limitTone(l.percentUsed),
    }))
    rings.push(contextRing(c))
    const bars: Bar[] = extra.map(l => ({
      key: l.kind,
      label: limitLabel(l.kind),
      percent: l.percentUsed,
      sub: resetText(l.resetsAt, d.now).replace(/ · in .*$/, ''),
      tone: limitTone(l.percentUsed),
    }))
    const perRow = d.columns >= 70 ? 3 : d.columns >= 48 ? 2 : 1
    const svg = gaugesSvg(rings, bars, perRow)
    return (
      <Box key="gauges" flexDirection="column" gap="xs">
        <Svg key="gauges-svg" source={svg.source} alt={svg.alt} isInteractive />
        {limits.length === 0 ? (
          <Text dimColor size="caption">
            Plan limits appear after the first reply (none are reported off a subscription).
          </Text>
        ) : (
          <Text dimColor size="caption">
            {main.map(l => `${limitLabel(l.kind)} ${resetText(l.resetsAt, d.now)}`).join('   ')}
          </Text>
        )}
      </Box>
    )
  }

  const width = Math.max(8, Math.min(28, d.columns - 40))
  const body: RenderElement[] = limits.map(l =>
    barRow(E, `limit-${l.kind}`, limitLabel(l.kind), l.percentUsed, limitTone(l.percentUsed), resetText(l.resetsAt, d.now), width),
  )
  if (limits.length === 0) {
    body.push(
      <Text key="no-limits" dimColor>
        Plan limits appear after the first reply.
      </Text>,
    )
  }
  body.push(
    barRow(
      E,
      'context',
      'Context',
      c.handoffPercent,
      c.tokens === undefined ? 'muted' : ZONE_TONE[c.zone],
      c.tokens === undefined ? 'no reply yet' : `${fmtTokens(c.tokens)} of ${fmtTokens(c.budget.handoff)} handoff`,
      width,
    ),
  )
  return (
    <Box key="gauges" flexDirection="column">
      {body}
    </Box>
  )
}

// ---------------------------------------------------------------- sections

function alertBlock(E: Table, list: readonly Alert[]): RenderElement | null {
  const { Box, Text } = E
  if (list.length === 0) return null
  return (
    <Box key="alerts" flexDirection="column">
      {list.map(a => (
        <Box key={`alert-${a.key}`} flexDirection="row" columnGap={1}>
          <Text color={COLOR[a.tone]} weight="bold">
            {a.tone === 'crit' ? '●' : a.tone === 'warn' ? '▲' : '◆'}
          </Text>
          <Text color={COLOR[a.tone]} wrap="wrap">
            {a.text}
          </Text>
        </Box>
      ))}
    </Box>
  )
}

function sessionSection(E: Table, d: ViewData, c: ContextView, mine: MeterChain | null): RenderElement {
  const { Text } = E
  const body: RenderElement[] = []
  if (d.hub.isHub) {
    const mark = titleMark(mine?.title ?? '')
    body.push(
      row(E, 'mark', 'Marker', `${MARK_GLYPH[mark]} ${MARK_TEXT[mark]}`, mark === 'live' ? 'ok' : mark === 'done' ? 'info' : 'muted'),
    )
    if (mine !== null && mine.title !== '') {
      body.push(
        <Text key="title" weight="medium" wrap="truncate-end">
          {truncate(mine.title, Math.max(20, d.columns - 4))}
        </Text>,
      )
    }
    if (mine !== null && mine.now !== '') body.push(row(E, 'now', 'Now', truncate(mine.now, Math.max(16, d.columns - 16))))
    if (mine !== null && mine.next !== '') body.push(row(E, 'next', 'Next', truncate(mine.next, Math.max(16, d.columns - 16))))
  }
  body.push(row(E, 'model', 'Model', d.usage.model === '' ? '—' : d.usage.model))
  const up = d.usage.startedAt > 0 ? fmtSpan(d.now - d.usage.startedAt) : '—'
  body.push(row(E, 'prompts', 'Prompts', String(d.usage.turns), undefined, `running ${up}`))
  body.push(row(E, 'spend', 'Spend', fmtUsd(d.usage.costUsd), undefined, d.usage.costUsd === undefined ? '' : 'estimate at API list price, not a bill'))
  if (c.tokens !== undefined) {
    body.push(
      row(
        E,
        'ctx',
        'Context',
        `${fmtTokens(c.tokens)} · ${fmtPercent(c.windowPercent)} of ${fmtTokens(c.window)}`,
        ZONE_TONE[c.zone],
        ZONE_TEXT[c.zone],
      ),
    )
  }
  return section(E, 'session', 'This session', '', body)
}

function agentsSection(E: Table, d: ViewData): RenderElement {
  const { Box, Text } = E
  const running = d.agents.filter(isRunning)
  const cap = d.hub.resources?.maxAgents
  const right = cap !== undefined ? `${running.length} of ${cap} in flight` : `${running.length} running`
  const body: RenderElement[] =
    running.length === 0
      ? [
          <Text key="none" dimColor>
            No agent running
          </Text>,
        ]
      : running.slice(0, 5).map(a => (
          <Box key={`agent-${a.id}`} flexDirection="row" columnGap={1}>
            <Text color={COLOR.info}>▶</Text>
            <Text weight="medium" wrap="truncate-end">
              {truncate(a.description || a.id, Math.max(16, d.columns - 26))}
            </Text>
            <Text dimColor size="caption">
              {a.type}
            </Text>
          </Box>
        ))
  if (running.length > 5) {
    body.push(
      <Text key="more" dimColor>
        and {running.length - 5} more
      </Text>,
    )
  }
  return section(E, 'agents', 'Agents', right, body)
}

function machineSection(E: Table, d: ViewData): RenderElement | null {
  const r = d.hub.resources
  if (!d.hub.isHub) return null
  const body: RenderElement[] = []
  if (r === null) {
    body.push(row(E, 'tier', 'RAM tier', '—', 'muted', 'run: python tools/hub.py resources'))
  } else {
    const freeAt = r.writtenAt > 0 ? `free at ${fmtReset(new Date(r.writtenAt).toISOString(), d.now)}` : 'free'
    const low = r.freeGb !== undefined && r.minFreeGb !== undefined && r.freeGb < r.minFreeGb
    body.push(row(E, 'tier', 'RAM tier', r.tier, undefined, `${fmtGb(r.totalGb)} total · ${fmtGb(r.freeGb)} ${freeAt}`))
    if (low) body.push(row(E, 'low', 'Free RAM', fmtGb(r.freeGb), 'warn', `under the ${fmtGb(r.minFreeGb)} floor: new stands wait`))
  }
  const cap = r?.maxStands
  const held = d.hub.slots.length
  const tone: Tone = cap === undefined ? 'muted' : held >= cap ? 'warn' : 'ok'
  const width = Math.max(4, Math.min(12, cap ?? 4))
  const pips = cap === undefined ? '' : `${'■'.repeat(Math.min(held, cap))}${'□'.repeat(Math.max(0, cap - held))}`
  body.push(
    row(
      E,
      'stands',
      'Stands',
      cap === undefined ? `${held} up` : `${held} of ${cap}`,
      tone,
      [pips.slice(0, width), d.hub.slots.map(s => s.owner).slice(0, 3).join(', ')].filter(x => x !== '').join('  '),
    ),
  )
  return section(E, 'machine', 'Machine', '', body)
}

function boardSection(E: Table, d: ViewData): RenderElement | null {
  const { Box, Text } = E
  if (!d.hub.isHub) return null
  const s = boardSummary(d.hub.chains, d.sessionId)
  const total = d.hub.chains.length
  if (total === 0) {
    return section(E, 'board', 'Chains', '', [
      <Text key="empty" dimColor>
        No chain on the status board yet
      </Text>,
    ])
  }
  const counts = [
    s.running > 0 ? `${MARK_GLYPH.live} ${s.running} working` : '',
    s.waitingUser > 0 ? `🟡 ${s.waitingUser} need you` : '',
    s.stalled > 0 ? `🔴 ${s.stalled} stalled` : '',
    s.paused > 0 ? `⏸ ${s.paused} paused` : '',
    s.done > 0 ? `✓ ${s.done} done` : '',
  ].filter(x => x !== '')
  const stale = d.hub.chains.filter(c => c.state === 'running' && (ageHours(c.updated, d.now) ?? 0) > BOARD_STALE_H).length
  const body: RenderElement[] = [
    <Text key="counts" weight="medium">
      {counts.join('   ')}
      {stale > 0 ? `   (${stale} not updated for ${BOARD_STALE_H}h+)` : ''}
    </Text>,
  ]
  for (const c of s.needsUser.slice(0, 3)) {
    body.push(
      <Box key={`need-${c.chain}`} flexDirection="row" columnGap={1}>
        <Text color={c.state === 'stalled' ? COLOR.crit : COLOR.warn}>{c.state === 'stalled' ? '●' : '▲'}</Text>
        <Text weight="medium">{c.chain}</Text>
        <Text dimColor wrap="truncate-end">
          {truncate(c.user !== '' && c.user !== '-' ? c.user : c.now, Math.max(16, d.columns - c.chain.length - 8))}
        </Text>
      </Box>,
    )
  }
  return section(E, 'board', 'Chains', `${total} on the board`, body)
}

function networkSection(E: Table, d: ViewData): RenderElement | null {
  const n = d.hub.network
  if (n === null) return null
  const overdue = networkOverdue(n, d.now)
  const at = n.lastPull === '' ? NaN : parseLocal(n.lastPull)
  const pulled = Number.isNaN(at) ? 'never' : `${fmtSpan(d.now - at)} ago`
  const body: RenderElement[] = [
    row(E, 'pull', 'Last pull', pulled, overdue ? 'warn' : 'ok', overdue ? 'overdue: python tools/hub.py net sync' : `every ${n.pullIntervalMin} min`),
    row(E, 'ack', 'ACK pending', String(n.pendingAck), n.pendingAck > 0 ? 'warn' : undefined),
    row(E, 'reviews', 'Reviews', String(n.reviewsToMe), n.reviewsToMe > 0 ? 'info' : undefined, n.requestsToMe > 0 ? `${n.requestsToMe} request(s) to this hub` : ''),
    row(
      E,
      'claims',
      'My claims',
      String(n.myClaims),
      undefined,
      [n.queuePosition !== null ? `merge queue #${n.queuePosition}` : '', n.redWip > 0 ? `${n.redWip} red WIP` : '', n.stale > 0 ? `${n.stale} stale` : '']
        .filter(x => x !== '')
        .join(' · '),
    ),
  ]
  return section(E, 'network', 'Hub network', n.hubName, body)
}

// ---------------------------------------------------------------- the pane

export function meterPane(E: Table, d: ViewData, act: ViewActions): RenderElement {
  const { Box, Text, Button } = E
  const budget = d.hub.budget ?? budgetOf(undefined, d.usage.contextWindow)
  const c = contextView(d.usage, budget)
  const s = boardSummary(d.hub.chains, d.sessionId)
  const list = alerts({ usage: d.usage, hub: d.hub, agents: d.agents, sessionId: d.sessionId }, d.now)
  const updated = d.hub.readAt > 0 ? `read ${fmtReset(new Date(d.hub.readAt).toISOString(), d.now)}` : ''
  const blocks = [
    alertBlock(E, list),
    gauges(E, d, c),
    sessionSection(E, d, c, s.mine),
    agentsSection(E, d),
    machineSection(E, d),
    boardSection(E, d),
    networkSection(E, d),
  ].filter((b): b is RenderElement => b !== null)
  return (
    <Box key="meter" flexDirection="column" gap="sm">
      <Box key="head" flexDirection="row" columnGap={1}>
        <Text key="title" weight="bold" color="claude">
          ◆ Hub meter
        </Text>
        <Text dimColor size="caption">
          {d.hub.isHub ? 'hub session' : 'this session'}
          {updated !== '' ? ` · ${updated}` : ''}
        </Text>
        <Button key="refresh" label="Refresh" dimColor onPress={() => act.refresh()} />
      </Box>
      {blocks}
    </Box>
  )
}

/** The attention row above the prompt: only when something needs the person. */
export function attentionBand(E: Table, list: readonly Alert[], columns: number): RenderElement {
  const { Box, Text } = E
  const first = list[0]
  const more = list.length > 1 ? `  +${list.length - 1}` : ''
  if (first === undefined) return <Box key="meter-band" />
  return (
    <Box key="meter-band" flexDirection="row" columnGap={1}>
      <Text color={COLOR[first.tone]} weight="bold">
        {first.tone === 'crit' ? '●' : first.tone === 'warn' ? '▲' : '◆'}
      </Text>
      <Text color={COLOR[first.tone]} wrap="truncate-end">
        {truncate(first.text, Math.max(20, columns - 12))}
      </Text>
      {more !== '' ? <Text dimColor>{more}</Text> : null}
    </Box>
  )
}
