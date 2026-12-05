// Pure logic of the meter: parsing the hub's files, the context budget, the
// figures as a person reads them. No `$` here, so every function is testable
// on plain data.

import type {
  MeterAgent,
  MeterBudget,
  MeterChain,
  MeterHub,
  MeterLimit,
  MeterNetwork,
  MeterResources,
  MeterSlot,
  MeterUsage,
} from '../types'

export type Tone = 'ok' | 'warn' | 'crit' | 'muted' | 'info'

// ---------------------------------------------------------------- defaults

export const EMPTY_USAGE: MeterUsage = { limits: [], contextWindow: 0, turns: 0, model: '', startedAt: 0 }

export const EMPTY_HUB: MeterHub = {
  isHub: false,
  root: '',
  budget: null,
  resources: null,
  slots: [],
  chains: [],
  network: null,
  readAt: 0,
}

/** The context-budget hook's values (.claude/hooks/context_budget.py): a 200k window, and the 1M calibration. */
const DEFAULT_BUDGET = { window: 200_000, warn: 80_000, handoff: 120_000, stop: 140_000 }
const CALIBRATED_BUDGET = { window: 1_000_000, warn: 150_000, handoff: 350_000, stop: 400_000, refresh: 200_000, early: 250_000 }

/** Usage thresholds of the hub's usage guard: launch nothing new from 85 %, pause from 95 %. */
export const LIMIT_WARN = 85
export const LIMIT_CRIT = 95
/** A slot not refreshed for this long is stale (tools/stand_slot.py STALE_MIN). */
export const SLOT_STALE_MIN = 120
/** A running board line not updated for this long is shown as possibly stale (tools/board.py STALE_H). */
export const BOARD_STALE_H = 2

// ---------------------------------------------------------------- small helpers

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined)
const str = (v: unknown): string => (typeof v === 'string' ? v : '')
const posInt = (v: unknown): number | undefined => {
  const n = num(v)
  return n !== undefined && n > 0 ? Math.round(n) : undefined
}

/** JSON.parse that never throws; a leading BOM is ignored. */
export function parseJson(text: string): unknown {
  try {
    return JSON.parse(text.replace(/^﻿/, ''))
  } catch {
    return undefined
  }
}

export const slashes = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '')

export function truncate(s: string, max: number): string {
  if (max <= 1) return s.length > 0 ? '…' : ''
  return s.length <= max ? s : `${s.slice(0, max - 1)}…`
}

// ---------------------------------------------------------------- formatting

const pad = (n: number) => String(n).padStart(2, '0')
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

export const fmtClock = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`

/** `17:40` today, `Fri 09:00` on another day; '' when unknown. Local time. */
export function fmtReset(iso: string | undefined, now: number): string {
  if (iso === undefined || iso === '') return ''
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return ''
  const sameDay = at.toDateString() === new Date(now).toDateString()
  return sameDay ? fmtClock(at) : `${WEEKDAYS[at.getDay()] ?? ''} ${fmtClock(at)}`
}

/** `2h 05m`, `45m`, `3d 4h`; '' for a moment in the past or unknown. */
export function fmtIn(iso: string | undefined, now: number): string {
  if (iso === undefined || iso === '') return ''
  const at = new Date(iso).getTime()
  if (Number.isNaN(at) || at <= now) return ''
  return fmtSpan(at - now)
}

/** A duration: `45s`, `12m`, `2h 05m`, `3d 4h`. */
export function fmtSpan(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ${pad(m % 60)}m`
  const d = Math.floor(h / 24)
  return `${d}d ${h % 24}h`
}

/** `950`, `12k`, `142k`, `1.2M`. */
export function fmtTokens(n: number | undefined): string {
  if (n === undefined || !Number.isFinite(n)) return '—'
  if (n < 1000) return String(Math.round(n))
  if (n < 1_000_000) return `${Math.round(n / 1000)}k`
  const m = n / 1_000_000
  return `${m >= 10 ? Math.round(m) : Math.round(m * 10) / 10}M`
}

/** `$0.42`, `$12.30`, `$1,204`; '—' when unknown. */
export function fmtUsd(usd: number | undefined): string {
  if (usd === undefined || !Number.isFinite(usd)) return '—'
  if (usd >= 1000) return `$${Math.round(usd).toLocaleString('en-US')}`
  return `$${usd.toFixed(2)}`
}

export const fmtPercent = (p: number | undefined) => (p === undefined || !Number.isFinite(p) ? '—' : `${Math.round(p)}%`)

export function fmtGb(gb: number | undefined): string {
  if (gb === undefined || !Number.isFinite(gb)) return '—'
  return `${gb >= 100 ? Math.round(gb) : Math.round(gb * 10) / 10} GB`
}

// ---------------------------------------------------------------- rate limits

const MODEL_WORDS: Record<string, string> = { opus: 'Opus', sonnet: 'Sonnet', haiku: 'Haiku', fable: 'Fable' }
const cap = (w: string) => (w.length === 0 ? w : `${w[0]?.toUpperCase() ?? ''}${w.slice(1)}`)

/** The window as a person reads it: `5-hour`, `Week`, `Week · Opus`, `Spend`, else the kind in words. */
export function limitLabel(kind: string): string {
  if (kind === 'five_hour') return '5-hour'
  if (kind === 'seven_day') return 'Week'
  if (kind === 'spend_limit') return 'Spend'
  const weekly = /^seven_day_(.+)$/.exec(kind)
  if (weekly !== null) {
    const rest = (weekly[1] ?? '').split('_').map(w => MODEL_WORDS[w] ?? cap(w)).join(' ')
    return `Week · ${rest}`
  }
  return kind.split('_').map(cap).join(' ')
}

/** The short form for the status line: `5h`, `wk`, `wk·Opus`, `spend`. */
export function limitShort(kind: string): string {
  if (kind === 'five_hour') return '5h'
  if (kind === 'seven_day') return 'wk'
  if (kind === 'spend_limit') return 'spend'
  const weekly = /^seven_day_(.+)$/.exec(kind)
  if (weekly !== null) return `wk·${(weekly[1] ?? '').split('_').map(w => MODEL_WORDS[w] ?? w).join(' ')}`
  return kind.replace(/_/g, ' ')
}

const LIMIT_ORDER = (kind: string) =>
  kind === 'five_hour' ? 0 : kind === 'seven_day' ? 1 : kind.startsWith('seven_day_') ? 2 : 3

/** The 5-hour window first, then the week, then per-model weeks, then the rest; stable by kind. */
export function orderLimits(limits: readonly MeterLimit[]): MeterLimit[] {
  return [...limits].sort((a, b) => LIMIT_ORDER(a.kind) - LIMIT_ORDER(b.kind) || a.kind.localeCompare(b.kind))
}

export function limitTone(percent: number): Tone {
  return percent >= LIMIT_CRIT ? 'crit' : percent >= LIMIT_WARN ? 'warn' : 'ok'
}

/** Plain data from the engine's SessionRateLimit (no extra keys, no proxies). */
export function plainLimit(l: { kind: string; percentUsed: number; resetsAt?: string }): MeterLimit {
  return l.resetsAt === undefined
    ? { kind: l.kind, percentUsed: l.percentUsed }
    : { kind: l.kind, percentUsed: l.percentUsed, resetsAt: l.resetsAt }
}

// ---------------------------------------------------------------- context budget

/**
 * The thresholds the context-budget hook applies to a session whose model has
 * `liveWindow` tokens. The config section wins when it was written for this
 * window (or the window is unknown); a larger live window than the config's
 * gets the hook's own 1M calibration, as the hook itself rewrites it the first
 * time a session passes 200k.
 */
export function budgetOf(config: unknown, liveWindow: number): MeterBudget {
  const sec = isObj(config) && isObj(config['context_budget']) ? config['context_budget'] : undefined
  const fromConfig = sec !== undefined
  const window = posInt(sec?.['context_window']) ?? DEFAULT_BUDGET.window
  const warn = posInt(sec?.['warn_tokens']) ?? DEFAULT_BUDGET.warn
  const handoff = posInt(sec?.['handoff_tokens']) ?? DEFAULT_BUDGET.handoff
  const stop = posInt(sec?.['stop_tokens']) ?? DEFAULT_BUDGET.stop
  if (liveWindow > window * 1.05 && liveWindow > 200_000) {
    return { ...CALIBRATED_BUDGET, window: liveWindow, source: 'calibrated' }
  }
  return {
    window,
    warn,
    handoff,
    stop,
    refresh: posInt(sec?.['prompt_refresh_tokens']) ?? Math.floor((handoff * 4) / 7),
    early: posInt(sec?.['early_handoff_tokens']) ?? Math.floor((handoff * 5) / 7),
    source: fromConfig ? 'config' : 'default',
  }
}

export type ContextZone = 'fresh' | 'warn' | 'refresh' | 'early' | 'handoff' | 'stop'

export type ContextView = {
  tokens?: number
  window: number
  /** Fill of the model's window, 0..100; undefined before the first response. */
  windowPercent?: number
  /** Fill relative to the handoff threshold, 0..100+ (the gauge's value). */
  handoffPercent?: number
  zone: ContextZone
  budget: MeterBudget
}

export function contextZone(tokens: number | undefined, b: MeterBudget): ContextZone {
  if (tokens === undefined) return 'fresh'
  if (tokens >= b.stop) return 'stop'
  if (tokens >= b.handoff) return 'handoff'
  if (tokens >= b.early) return 'early'
  if (tokens >= b.refresh) return 'refresh'
  if (tokens >= b.warn) return 'warn'
  return 'fresh'
}

export function contextView(usage: MeterUsage, budget: MeterBudget): ContextView {
  const window = usage.contextWindow > 0 ? usage.contextWindow : budget.window
  const tokens = usage.contextTokens
  const view: ContextView = { window, zone: contextZone(tokens, budget), budget }
  if (tokens !== undefined) {
    view.tokens = tokens
    view.windowPercent = Math.min(100, (tokens / window) * 100)
    view.handoffPercent = (tokens / budget.handoff) * 100
  }
  return view
}

export const ZONE_TONE: Record<ContextZone, Tone> = {
  fresh: 'ok',
  warn: 'ok',
  refresh: 'info',
  early: 'warn',
  handoff: 'crit',
  stop: 'crit',
}

export const ZONE_TEXT: Record<ContextZone, string> = {
  fresh: 'healthy',
  warn: 'keep raw output out of this context',
  refresh: 'keep the handoff prompt current',
  early: 'early handoff window: start the next part on your next message',
  handoff: 'hand off now',
  stop: 'start nothing new here',
}

// ---------------------------------------------------------------- hub files

/** The resource profile (tmp/_hub/resources.json); null when absent or unreadable. */
export function parseResources(text: string | undefined, writtenAt: number): MeterResources | null {
  if (text === undefined) return null
  const d = parseJson(text)
  if (!isObj(d)) return null
  const limits = isObj(d['limits']) ? d['limits'] : {}
  const r: MeterResources = { tier: str(d['tier']) || '—', writtenAt }
  const total = num(d['total_gb'])
  const free = num(d['free_gb'])
  const stands = posInt(limits['max_stands'])
  const agents = posInt(limits['max_parallel_agents'])
  const minFree = num(limits['min_free_ram_gb'])
  if (total !== undefined) r.totalGb = total
  if (free !== undefined) r.freeGb = free
  if (stands !== undefined) r.maxStands = stands
  if (agents !== undefined) r.maxAgents = agents
  if (minFree !== undefined) r.minFreeGb = minFree
  return r
}

/** Parses `2026-12-05T14:03:00` (local, as tools/stand_slot.py writes it) or any ISO form; NaN when not a time. */
export function parseLocal(iso: string): number {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(iso.trim())
  if (m !== null) {
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6] ?? 0)).getTime()
  }
  return new Date(iso).getTime()
}

/** The held, live stand slots: an owner and a heartbeat younger than SLOT_STALE_MIN. */
export function parseSlots(files: readonly { name: string; text: string }[], now: number): MeterSlot[] {
  const out: MeterSlot[] = []
  for (const f of files) {
    const m = /^slot-(\d+)\.json$/.exec(f.name)
    if (m === null) continue
    const d = parseJson(f.text)
    if (!isObj(d)) continue
    const owner = str(d['owner'])
    const since = str(d['since'])
    const at = parseLocal(since)
    if (owner === '' || Number.isNaN(at) || now - at >= SLOT_STALE_MIN * 60_000) continue
    out.push({ slot: Number(m[1]), owner, since })
  }
  return out.sort((a, b) => a.slot - b.slot)
}

/** One status-board file (control/board/<CHAIN>.md): `key: value` lines, `#` comments ignored. */
export function parseChain(fileName: string, text: string): MeterChain | null {
  const d: Record<string, string> = {}
  for (const line of text.split(/\r?\n/)) {
    if (line.trimStart().startsWith('#')) continue
    const i = line.indexOf(':')
    if (i <= 0) continue
    const key = line.slice(0, i).trim().toLowerCase()
    if (!/^[a-z_]+$/.test(key) || key in d) continue
    d[key] = (line.slice(i + 1).split('  #')[0] ?? '').trim()
  }
  if (d['state'] === undefined && d['title'] === undefined) return null
  return {
    chain: d['chain'] || fileName.replace(/\.md$/i, ''),
    title: d['title'] ?? '',
    state: (d['state'] ?? '').toLowerCase(),
    now: d['now'] ?? '',
    next: d['next'] ?? '',
    user: d['user'] ?? '',
    session: d['session'] ?? '',
    updated: d['updated'] ?? '',
  }
}

export type TitleMark = 'live' | 'done' | 'superseded' | 'pinned' | 'unknown'

/** 🟢 = the live part of a chain, 🔵 = finished and waiting only for the user, no emoji = superseded. */
export function titleMark(title: string): TitleMark {
  const t = title.trim()
  if (t === '') return 'unknown'
  if (t.startsWith('\u{1F7E2}')) return 'live'
  if (t.startsWith('\u{1F535}')) return 'done'
  if (/^\p{Extended_Pictographic}/u.test(t)) return 'pinned'
  return 'superseded'
}

export const MARK_GLYPH: Record<TitleMark, string> = {
  live: '\u{1F7E2}',
  done: '\u{1F535}',
  superseded: '○',
  pinned: '📌',
  unknown: '·',
}

export const MARK_TEXT: Record<TitleMark, string> = {
  live: 'live part of its chain',
  done: 'finished, waiting only for you',
  superseded: 'superseded part',
  pinned: 'pinned utility session',
  unknown: 'not on the status board',
}

export type BoardSummary = {
  running: number
  waitingUser: number
  stalled: number
  paused: number
  done: number
  /** This session's own line, matched by session id; null when it has none. */
  mine: MeterChain | null
  /** Chains that need the user, most urgent first. */
  needsUser: MeterChain[]
}

/** Board ages: `updated: YYYY-MM-DD HH:MM` in local time; undefined when not a time. */
export function ageHours(updated: string, now: number): number | undefined {
  const at = parseLocal(updated.slice(0, 16))
  return Number.isNaN(at) ? undefined : (now - at) / 3_600_000
}

export function boardSummary(chains: readonly MeterChain[], sessionId: string): BoardSummary {
  const s: BoardSummary = { running: 0, waitingUser: 0, stalled: 0, paused: 0, done: 0, mine: null, needsUser: [] }
  const id = sessionId.trim()
  for (const c of chains) {
    if (c.state === 'running') s.running += 1
    else if (c.state === 'user') s.waitingUser += 1
    else if (c.state === 'stalled') s.stalled += 1
    else if (c.state === 'paused') s.paused += 1
    else if (c.state === 'done') s.done += 1
    if (c.state === 'user' || c.state === 'stalled') s.needsUser.push(c)
    if (id !== '' && c.session !== '' && (c.session === id || c.session.includes(id) || id.includes(c.session))) {
      s.mine = c
    }
  }
  s.needsUser.sort((a, b) => (a.state === b.state ? a.chain.localeCompare(b.chain) : a.state === 'stalled' ? -1 : 1))
  return s
}

/** The network section of hub-config.json plus control/network/cursor.json; null when the network is off. */
export function parseNetwork(config: unknown, cursorText: string | undefined): MeterNetwork | null {
  const net = isObj(config) && isObj(config['network']) ? config['network'] : undefined
  if (net === undefined || net['enabled'] !== true) return null
  const cursor = cursorText === undefined ? undefined : parseJson(cursorText)
  const c = isObj(cursor) ? cursor : {}
  const s = isObj(c['summary']) ? c['summary'] : {}
  const len = (v: unknown) => (Array.isArray(v) ? v.length : 0)
  const qp = num(s['queue_position'])
  return {
    enabled: true,
    hubName: str(net['hub_name']) || '—',
    pullIntervalMin: posInt(net['pull_interval_min']) ?? 60,
    lastPull: str(c['last_pull']),
    pendingAck: len(s['pending_bc']),
    reviewsToMe: len(s['reviews_to_me']),
    requestsToMe: len(s['requests_to_me']),
    myClaims: len(s['my_claims']),
    queuePosition: qp === undefined ? null : qp,
    redWip: len(s['red_wip']),
    stale: num(s['stale']) ?? 0,
  }
}

/** A pull older than twice the interval (or none) is overdue, as `hub.py status --brief` says. */
export function networkOverdue(n: MeterNetwork, now: number): boolean {
  if (n.lastPull === '') return true
  const at = new Date(n.lastPull).getTime()
  return Number.isNaN(at) || now - at > 2 * n.pullIntervalMin * 60_000
}

// ---------------------------------------------------------------- agents

export const isRunning = (a: MeterAgent) => a.status === 'running' || a.status === 'pending' || a.status === 'waiting'

export function plainAgents(list: readonly { id: string; description: string; type: string; status: string }[]): MeterAgent[] {
  return list.map(a => ({ id: a.id, description: a.description, type: a.type, status: a.status }))
}

// ---------------------------------------------------------------- what the person sees first

export type MeterSnapshot = {
  usage: MeterUsage
  hub: MeterHub
  agents: readonly MeterAgent[]
  sessionId: string
}

/** One status line: `5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k · ▶2`; undefined when nothing is known yet. */
export function statusLine(s: MeterSnapshot, now: number): string | undefined {
  const parts: string[] = []
  for (const l of orderLimits(s.usage.limits)) {
    if (l.kind !== 'five_hour' && l.kind !== 'seven_day' && !(l.percentUsed >= LIMIT_WARN)) continue
    const mark = l.percentUsed >= LIMIT_CRIT ? '\u{1F534} ' : l.percentUsed >= LIMIT_WARN ? '\u{1F7E1} ' : ''
    const reset = fmtReset(l.resetsAt, now)
    parts.push(`${mark}${limitShort(l.kind)} ${Math.round(l.percentUsed)}%${reset === '' ? '' : ` ↻${reset}`}`)
  }
  if (s.usage.contextTokens !== undefined) {
    const b = s.hub.budget ?? budgetOf(undefined, s.usage.contextWindow)
    const zone = contextZone(s.usage.contextTokens, b)
    const mark = zone === 'handoff' || zone === 'stop' ? '\u{1F534} ' : zone === 'early' ? '\u{1F7E1} ' : ''
    parts.push(`${mark}ctx ${fmtTokens(s.usage.contextTokens)}/${fmtTokens(b.handoff)}`)
  }
  const running = s.agents.filter(isRunning).length
  if (running > 0) parts.push(`▶${running}`)
  return parts.length === 0 ? undefined : parts.join(' · ')
}

export type Alert = { key: string; tone: Tone; text: string }

/** What needs attention now, most urgent first: limits, context, RAM, the network. Empty when all is well. */
export function alerts(s: MeterSnapshot, now: number): Alert[] {
  const out: Alert[] = []
  for (const l of orderLimits(s.usage.limits)) {
    if (l.kind === 'spend_limit') continue
    const reset = fmtReset(l.resetsAt, now)
    const when = reset === '' ? '' : ` (resets ${reset})`
    if (l.percentUsed >= LIMIT_CRIT) {
      out.push({ key: `limit-${l.kind}`, tone: 'crit', text: `${limitLabel(l.kind)} limit ${Math.round(l.percentUsed)}%: pause agents until the reset${when}` })
    } else if (l.percentUsed >= LIMIT_WARN) {
      out.push({ key: `limit-${l.kind}`, tone: 'warn', text: `${limitLabel(l.kind)} limit ${Math.round(l.percentUsed)}%: launch nothing new${when}` })
    }
  }
  if (s.usage.contextTokens !== undefined && s.hub.isHub) {
    const b = s.hub.budget ?? budgetOf(undefined, s.usage.contextWindow)
    const zone = contextZone(s.usage.contextTokens, b)
    if (zone === 'early' || zone === 'handoff' || zone === 'stop') {
      out.push({ key: 'context', tone: ZONE_TONE[zone], text: `Context ${fmtTokens(s.usage.contextTokens)} of ${fmtTokens(b.handoff)} handoff: ${ZONE_TEXT[zone]}` })
    }
  }
  const r = s.hub.resources
  if (r !== null && r.freeGb !== undefined && r.minFreeGb !== undefined && r.freeGb < r.minFreeGb) {
    out.push({ key: 'ram', tone: 'warn', text: `Free RAM ${fmtGb(r.freeGb)} is under the ${fmtGb(r.minFreeGb)} floor: new stands wait` })
  }
  const n = s.hub.network
  if (n !== null && n.pendingAck > 0) {
    out.push({ key: 'net-ack', tone: 'info', text: `Hub network: ${n.pendingAck} broadcast${n.pendingAck === 1 ? '' : 's'} waiting for this hub's ACK` })
  }
  return out
}
