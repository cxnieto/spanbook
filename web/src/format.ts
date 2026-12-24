import type { SpanRow } from './api'

export const ms = (v: number | null | undefined): string => {
  if (v === null || v === undefined) return '–'
  if (v < 1) return `${v.toFixed(2)} ms`
  if (v < 1000) return `${v < 10 ? v.toFixed(1) : Math.round(v)} ms`
  return v < 60_000 ? `${(v / 1000).toFixed(2)} s` : `${Math.floor(v / 60_000)} m ${Math.round((v % 60_000) / 1000)} s`
}

export const count = (v: number | null | undefined): string => (v === null || v === undefined ? '–' : v.toLocaleString('en-US'))

export const percent = (v: number | null | undefined, digits = 1): string =>
  v === null || v === undefined ? '–' : `${(v * 100).toFixed(digits)}%`

export const points = (v: number): string => `${v >= 0 ? '+' : '−'}${Math.abs(v * 100).toFixed(1)}`

/** Unknown is not free: a cost with calls missing says so. */
export const usd = (v: number | null | undefined, unknown = 0): string => {
  if (v === null || v === undefined) return 'unknown'
  const shown = v === 0 ? '$0' : v < 0.01 ? `$${v.toPrecision(3)}` : `$${v.toFixed(v < 1 ? 4 : 2)}`
  return unknown ? `${shown} + ${unknown} unknown` : shown
}

export const when = (iso: string): string =>
  new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })

export const show = (v: unknown): string => (typeof v === 'string' ? v : JSON.stringify(v, null, 2))

export interface Row {
  span: SpanRow
  depth: number
  left: number
  width: number
}

/** Depth first, so children sit under their parent. A span whose parent never arrived is shown as a root. */
export function waterfall(spans: SpanRow[]): Row[] {
  if (!spans.length) return []
  const starts = spans.map((s) => Date.parse(s.start))
  const first = Math.min(...starts)
  const last = Math.max(...spans.map((s, i) => starts[i]! + s.duration_ms))
  const all = Math.max(last - first, 0.001)
  const ids = new Set(spans.map((s) => s.span_id))
  const children = new Map<string | null, SpanRow[]>()
  for (const s of spans) {
    const parent = s.parent_id && ids.has(s.parent_id) ? s.parent_id : null
    children.set(parent, [...(children.get(parent) ?? []), s])
  }
  const rows: Row[] = []
  const visit = (parent: string | null, depth: number) => {
    for (const span of children.get(parent) ?? []) {
      rows.push({ span, depth, left: (Date.parse(span.start) - first) / all, width: span.duration_ms / all })
      visit(span.span_id, depth + 1)
    }
  }
  visit(null, 0)
  return rows
}
