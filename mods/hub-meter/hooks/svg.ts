// The gauges as one SVG for the graphical surfaces: a ring per window (the
// 5-hour limit, the week, the context against the handoff threshold) and a
// slim bar per extra window (per-model weeks, a spend limit). Pure; tested.

import type { Tone } from './model'

export type Ring = {
  key: string
  label: string
  /** 0..100; undefined draws an empty ring with a dash. */
  percent?: number
  /** The big figure in the middle; default the whole percent. */
  figure?: string
  /** One line under the label (`resets 17:40`, `142k of 350k`). */
  sub: string
  tone: Tone
  /** Marks on the ring, 0..100 (thresholds). */
  marks?: readonly number[]
}

export type Bar = { key: string; label: string; percent: number; sub: string; tone: Tone }

export type GaugeSvg = { source: string; width: number; height: number; alt: string }

const RW = 156 // one ring's cell
const RH = 158
const R = 46
const SW = 11
const BAR_H = 30
const PAD = 8

export const esc = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

// Light first; the dark palette follows the surface's colour scheme.
const STYLE = `
.g{--fg:#1f2328;--mut:#656d76;--track:rgba(140,149,159,.22);--card:rgba(140,149,159,.07);--line:rgba(140,149,159,.28);--ok:#1a7f37;--warn:#9a6700;--crit:#cf222e;--info:#0969da;--muted:#8c959f;--glow:rgba(31,136,61,.10)}
@media (prefers-color-scheme: dark){.g{--fg:#e6edf3;--mut:#8d96a0;--track:rgba(110,118,129,.28);--card:rgba(110,118,129,.10);--line:rgba(110,118,129,.35);--ok:#3fb950;--warn:#d29922;--crit:#f85149;--info:#58a6ff;--muted:#6e7681;--glow:rgba(63,185,80,.12)}}
text{font-family:"Segoe UI Variable Text","Segoe UI",-apple-system,BlinkMacSystemFont,system-ui,sans-serif;font-variant-numeric:tabular-nums}
.card{fill:var(--card);stroke:var(--line);stroke-width:1}
.track{fill:none;stroke:var(--track)}
.arc{fill:none;stroke-linecap:round;transition:stroke-dasharray .6s ease}
.fig{font-size:24px;font-weight:700;fill:var(--fg)}
.lbl{font-size:12.5px;font-weight:600;fill:var(--fg)}
.sub{font-size:11px;fill:var(--mut)}
.mark{stroke:var(--fg);stroke-opacity:.55;stroke-width:2}
.ok{stroke:var(--ok);fill:var(--ok)}.warn{stroke:var(--warn);fill:var(--warn)}.crit{stroke:var(--crit);fill:var(--crit)}.info{stroke:var(--info);fill:var(--info)}.muted{stroke:var(--muted);fill:var(--muted)}
.arc.ok,.arc.warn,.arc.crit,.arc.info,.arc.muted{fill:none}
.pulse{animation:p 1.6s ease-in-out infinite}
@keyframes p{0%,100%{stroke-opacity:1}50%{stroke-opacity:.45}}
`

const clamp = (p: number) => Math.max(0, Math.min(100, p))
const f1 = (n: number) => String(Math.round(n * 10) / 10)

function ringOf(r: Ring, x: number, y: number): string {
  const cx = x + RW / 2
  const cy = y + 12 + R + SW / 2
  const c = 2 * Math.PI * R
  const p = r.percent === undefined ? 0 : clamp(r.percent)
  const len = (p / 100) * c
  const figure = r.figure ?? (r.percent === undefined ? '—' : `${Math.round(r.percent)}%`)
  const pulse = r.tone === 'crit' ? ' pulse' : ''
  const marks = (r.marks ?? [])
    .filter(m => m > 0 && m < 100)
    .map(m => {
      const a = (m / 100) * 2 * Math.PI - Math.PI / 2
      const r1 = R - SW / 2 - 1
      const r2 = R + SW / 2 + 1
      return `<line class="mark" x1="${f1(cx + r1 * Math.cos(a))}" y1="${f1(cy + r1 * Math.sin(a))}" x2="${f1(cx + r2 * Math.cos(a))}" y2="${f1(cy + r2 * Math.sin(a))}"/>`
    })
    .join('')
  const arc =
    len > 0
      ? `<circle class="arc ${r.tone}${pulse}" cx="${cx}" cy="${f1(cy)}" r="${R}" stroke-width="${SW}" stroke-dasharray="${f1(len)} ${f1(c)}" transform="rotate(-90 ${cx} ${f1(cy)})"/>`
      : ''
  return [
    `<g class="ring" id="ring-${esc(r.key)}">`,
    `<title>${esc(`${r.label}: ${figure}${r.sub === '' ? '' : ` — ${r.sub}`}`)}</title>`,
    `<rect class="card" x="${x + 3}" y="${y + 3}" width="${RW - 6}" height="${RH - 6}" rx="14"/>`,
    `<circle class="track" cx="${cx}" cy="${f1(cy)}" r="${R}" stroke-width="${SW}"/>`,
    arc,
    marks,
    `<text class="fig" x="${cx}" y="${f1(cy + 8)}" text-anchor="middle">${esc(figure)}</text>`,
    `<text class="lbl" x="${cx}" y="${y + RH - 28}" text-anchor="middle">${esc(r.label)}</text>`,
    `<text class="sub" x="${cx}" y="${y + RH - 13}" text-anchor="middle">${esc(r.sub)}</text>`,
    `</g>`,
  ].join('')
}

function barOf(b: Bar, x: number, y: number, w: number): string {
  const labelW = Math.min(150, Math.round(w * 0.32))
  const subW = Math.min(130, Math.round(w * 0.26))
  const bx = x + labelW
  const bw = Math.max(40, w - labelW - subW - 12)
  const fill = (clamp(b.percent) / 100) * bw
  const cy = y + BAR_H / 2
  return [
    `<g class="bar" id="bar-${esc(b.key)}">`,
    `<title>${esc(`${b.label}: ${Math.round(b.percent)}% — ${b.sub}`)}</title>`,
    `<text class="lbl" x="${x + 4}" y="${cy + 4}">${esc(b.label)}</text>`,
    `<rect class="track" x="${bx}" y="${cy - 5}" width="${bw}" height="10" rx="5" style="fill:var(--track);stroke:none"/>`,
    fill > 0 ? `<rect class="${b.tone}" x="${bx}" y="${cy - 5}" width="${f1(Math.max(10, fill))}" height="10" rx="5" style="stroke:none"/>` : '',
    `<text class="sub" x="${bx + bw + 8}" y="${cy + 4}">${esc(`${Math.round(b.percent)}%${b.sub === '' ? '' : ` · ${b.sub}`}`)}</text>`,
    `</g>`,
  ].join('')
}

/**
 * Rings side by side (wrapping to rows of `perRow`), then the bars under
 * them. `perRow` follows the pane's width: 3 on a wide pane, 2 or 1 on a
 * narrow one, so the drawing never shrinks the figures to unreadable.
 */
export function gaugesSvg(rings: readonly Ring[], bars: readonly Bar[], perRow: number): GaugeSvg {
  const cols = Math.max(1, Math.min(perRow, Math.max(1, rings.length)))
  const rows = Math.ceil(rings.length / cols)
  const width = cols * RW + PAD * 2
  const height = rows * RH + (bars.length > 0 ? bars.length * BAR_H + PAD : 0) + PAD * 2
  const parts = rings.map((r, i) => ringOf(r, PAD + (i % cols) * RW, PAD + Math.floor(i / cols) * RH))
  const barsTop = PAD + rows * RH + PAD / 2
  bars.forEach((b, i) => parts.push(barOf(b, PAD, barsTop + i * BAR_H, width - PAD * 2)))
  const alt = [
    ...rings.map(r => `${r.label} ${r.percent === undefined ? 'unknown' : `${Math.round(r.percent)}%`}${r.sub === '' ? '' : ` (${r.sub})`}`),
    ...bars.map(b => `${b.label} ${Math.round(b.percent)}%${b.sub === '' ? '' : ` (${b.sub})`}`),
  ].join('; ')
  const source =
    `<svg xmlns="http://www.w3.org/2000/svg" class="g" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img">` +
    `<style>${STYLE}</style>${parts.join('')}</svg>`
  return { source, width, height, alt: alt === '' ? 'No usage figures yet' : alt }
}
