import { useCallback, useEffect, useRef, useState } from 'react'

export type Status = 'ok' | 'error' | 'cut'
export type Kind = 'trace' | 'llm' | 'tool' | 'retrieval' | 'stage'
export type Json = unknown

export interface TraceRow {
  id: string
  app: string
  version: string
  commit: string
  session: string | null
  name: string | null
  status: Status | null
  error: string | null
  start: string
  duration_ms: number | null
  spans: number
  llm_calls: number
  input_tokens: number | null
  output_tokens: number | null
  usd: number | null
  unknown_cost: number
}

export interface SpanRow {
  span_id: string
  parent_id: string | null
  name: string
  kind: Kind
  status: Status
  error: string | null
  start: string
  duration_ms: number
  ttft_ms: number | null
  model: string | null
  provider: string | null
  input_tokens: number | null
  output_tokens: number | null
  cached_tokens: number | null
  usd: number | null
  attrs: Record<string, Json>
  input: Json
  output: Json
}


export interface Overview {
  traces: number
  errors: number
  cut: number
  p50_ms: number | null
  p95_ms: number | null
  lost: number
  apps: string[]
  models: {
    model: string | null
    calls: number
    errors: number
    input_tokens: number | null
    output_tokens: number | null
    unknown_tokens: number
    usd: number | null
    unknown_cost: number
    p50_ms: number
    p95_ms: number
    ttft_p50_ms: number | null
  }[]
  stages: { name: string; kind: Kind; calls: number; p50_ms: number; p95_ms: number }[]
  timeline: { at: string; total: number; errors: number }[]
}

export interface Item {
  id: string
  input: Record<string, Json>
  expected: Record<string, Json>
  tags: string[]
  group: string
}

export interface DatasetVersion {
  id: number
  name: string
  number: number
  sha: string
  note: string
  created: string
  items: number
}

export interface Prompt {
  name: string
  sha: string
  text: string
  system: string
  temperature: number
  max_tokens: number
  created: string
}

export interface Rate {
  value: number | null
  low: number | null
  high: number | null
  n: number
}

export interface Calibration {
  n: number
  matrix: { tp: number; fp: number; fn: number; tn: number }
  agreement: Rate
  kappa: Rate
  sensitivity: Rate
  specificity: Rate
}

export interface Evaluator {
  name: string
  sha: string
  kind: string
  config: Record<string, Json>
  created: string
  calibration: Calibration | null
}

export interface RunRow {
  id: number
  status: 'queued' | 'running' | 'done' | 'failed'
  error: string | null
  dataset: string
  number: number
  dataset_sha: string
  prompt_name: string
  prompt_sha: string
  model: string
  repeat: number
  commit: string
  machine: string
  created: string
  progress: number
  total: number
  errors: number
  p50_ms: number | null
  usd: number | null
  scores: { name: string; sha: string; mean: number | null; n: number; unknown: number }[] | null
}

export interface Output {
  id: number
  item: string
  sample: number
  text: string
  error: string | null
  ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  scores: Record<string, { value: number | null; reason: string }>
}

export interface RunFull {
  id: number
  status: RunRow['status']
  error: string | null
  dataset: { name: string; sha: string; number: number }
  prompt: Prompt
  model: string
  repeat: number
  machine: string
  commit: string
  evaluators: { name: string; kind: string; sha: string; config: Record<string, Json> }[]
  items: Item[]
  outputs: Output[]
}

export interface Comparison {
  id: number
  cases: number
  groups: number
  skipped: number
  base: number
  candidate: number
  change: number
  low: number
  high: number
  p_two_sided: number
  p_corrected: number
  detectable: number
  verdict: 'better' | 'worse' | 'no clear difference'
  fixed: string[]
  broken: string[]
}

export interface Compared {
  base: number
  judge: boolean
  calibrated: boolean
  results: Comparison[]
  corrected: Record<string, (Rate & { raw: number }) | null>
}

export interface NextLabel {
  done: number
  total: number
  next: { output_id: number; text: string; input: Record<string, Json> } | null
}

export interface Agreement {
  labels: { dev: number; test: number }
  self: Calibration | null
  judges: Record<string, { sha: string; unknown: number; dev: Calibration | null; test: Calibration | null }>
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Spanbook': '1' },
  })
  const text = await response.text()
  let body: { error?: Json; detail?: Json } | T | null = null
  try {
    body = JSON.parse(text)
  } catch {
    throw new Error(`The server answered ${response.status} without JSON. Is it running?`)
  }
  if (!response.ok) {
    const { error, detail } = body as { error?: Json; detail?: Json }
    const why = error ?? detail ?? response.status
    throw new Error(typeof why === 'string' ? why : JSON.stringify(why))
  }
  return body as T
}

export const get = <T,>(path: string) => call<T>(path)
export const post = <T,>(path: string, body: Json) => call<T>(path, { method: 'POST', body: JSON.stringify(body) })
export const remove = <T,>(path: string) => call<T>(path, { method: 'DELETE' })

export function query(values: Record<string, string | number | undefined | null>): string {
  const used = Object.entries(values).filter(([, v]) => v !== undefined && v !== null && v !== '')
  return new URLSearchParams(used.map(([k, v]) => [k, String(v)])).toString()
}

export interface Loaded<T> {
  data: T | undefined
  error: string | undefined
  reload: () => void
}

/** Keeps the last data on screen while it asks again, and ignores answers that arrive late. */
export function useApi<T>(path: string | null, every?: number): Loaded<T> {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null })
  const turn = useRef(0)
  const load = useCallback(() => {
    if (!path) return
    const mine = ++turn.current
    get<T>(path).then(
      (data) => mine === turn.current && setState({ path, data }),
      (e: Error) => mine === turn.current && setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: e.message })),
    )
  }, [path])
  useEffect(() => {
    load()
    if (!every) return () => void turn.current++
    const timer = setInterval(() => document.visibilityState === 'visible' && load(), every)
    return () => {
      turn.current++
      clearInterval(timer)
    }
  }, [load, every])
  const fresh = state.path === path
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload: load }
}
