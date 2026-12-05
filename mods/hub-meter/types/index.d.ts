/** One rate-limit window as the engine reports it (SessionRateLimit), kept as plain data. */
export type MeterLimit = {
  /** `five_hour`, `seven_day`, a per-model weekly window such as `seven_day_opus`, or `spend_limit`. */
  kind: string
  /** 0 to 100 (past 100 on an exceeded spend limit). */
  percentUsed: number
  /** When the window resets, ISO 8601; absent when the engine did not say. */
  resetsAt?: string
}

/** What the engine measured for this session. Missing figures stay absent, never zero. */
export type MeterUsage = {
  limits: MeterLimit[]
  /** Input tokens of the last response; absent before the first one. */
  contextTokens?: number
  /** The model's context window in tokens; 0 when unknown. */
  contextWindow: number
  /** Session cost estimate in US dollars (not a bill); absent where the host keeps no ledger. */
  costUsd?: number
  /** User prompts sent in this session. */
  turns: number
  /** The main loop's model, as /model shows it; '' when unknown. */
  model: string
  /** When the session began, in clock milliseconds; 0 when unknown. */
  startedAt: number
}

/** The context thresholds the hub's context-budget hook works with. */
export type MeterBudget = {
  window: number
  warn: number
  refresh: number
  early: number
  handoff: number
  stop: number
  /** `config` when read from control/hub-config.json, `calibrated` when the 1M-window values apply, `default` otherwise. */
  source: 'config' | 'calibrated' | 'default'
}

/** The machine's resource profile (tmp/_hub/resources.json, written by tools/hub_resources.py --write). */
export type MeterResources = {
  tier: string
  totalGb?: number
  freeGb?: number
  /** When the profile was written, clock milliseconds; 0 when unknown. */
  writtenAt: number
  maxStands?: number
  maxAgents?: number
  minFreeGb?: number
}

/** One held stand slot (tmp/_hub/stand-slots/slot-N.json). */
export type MeterSlot = { slot: number; owner: string; since: string }

/** One line of the status board (control/board/<CHAIN>.md). */
export type MeterChain = {
  chain: string
  title: string
  state: string
  now: string
  next: string
  user: string
  session: string
  updated: string
}

/** The hub network as this hub last saw it (control/network/cursor.json). */
export type MeterNetwork = {
  enabled: boolean
  hubName: string
  pullIntervalMin: number
  /** ISO 8601 of the last pull; '' when never. */
  lastPull: string
  pendingAck: number
  reviewsToMe: number
  requestsToMe: number
  myClaims: number
  queuePosition: number | null
  redWip: number
  stale: number
}

/** What the mod read from the hub's files at the last scan. */
export type MeterHub = {
  /** True when the session runs in a hub: control/hub-config.json and tools/hub.py exist. */
  isHub: boolean
  /** The session's project root, forward slashes; '' before the first scan. */
  root: string
  budget: MeterBudget | null
  resources: MeterResources | null
  slots: MeterSlot[]
  chains: MeterChain[]
  network: MeterNetwork | null
  /** When the scan ran, clock milliseconds; 0 before the first. */
  readAt: number
}

/** One of this session's agents, as `$.agent.list()` reports it. */
export type MeterAgent = {
  id: string
  description: string
  type: string
  status: string
}

/** Per-session view state. */
export type MeterView = {
  /** The pane was opened on its own once this session: a reload does not open it again. */
  opened: boolean
}

declare module 'claude-code' {
  interface PluginState {
    'hub-meter': {
      // Shaped: a reload whose code names another shape tag reads an older stored value as absent.
      usage: Shaped<MeterUsage>
      hub: Shaped<MeterHub>
      agents: Shaped<MeterAgent[]>
      view: Shaped<MeterView>
      tick: number
    }
  }
}
