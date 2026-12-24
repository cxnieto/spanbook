import { type ReactNode, useEffect, useState } from 'react'
import type { Kind, Loaded, Rate } from './api'
import { count, percent } from './format'

export const KINDS: Record<Kind, string> = {
  trace: 'whole trace',
  stage: 'stage',
  llm: 'model call',
  tool: 'tool',
  retrieval: 'retrieval',
}

/** The page is in the address, so that links and the back button work. */
export function useRoute(): string[] {
  const read = () => location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent)
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const change = () => setRoute(read())
    addEventListener('hashchange', change)
    return () => removeEventListener('hashchange', change)
  }, [])
  return route
}

export const go = (path: string) => void (location.hash = path)

export const Status = ({ value }: { value: string | null }) => <span className={`status ${value ?? ''}`}>{value ?? 'open'}</span>

export const Fact = ({ name, children }: { name: string; children: ReactNode }) => (
  <div>
    <b>{children}</b>
    <span>{name}</span>
  </div>
)

export function Wait<T>({ of, children }: { of: Loaded<T>; children: (data: T) => ReactNode }) {
  return (
    <>
      {of.error && <p className="note error">{of.error}</p>}
      {of.data !== undefined ? children(of.data) : !of.error && <p className="soft">Loading…</p>}
    </>
  )
}

export const Field = ({ name, wide, children }: { name: string; wide?: boolean; children: ReactNode }) => (
  <label className={wide ? 'field wide' : 'field'}>
    {name}
    {children}
  </label>
)

export function RateLine({ rate, asPercent = true }: { rate: Rate; asPercent?: boolean }) {
  const f = (v: number | null) => (v === null ? '–' : asPercent ? percent(v, 0) : v.toFixed(2))
  return (
    <>
      {f(rate.value)} <span className="soft">{rate.low === null ? '' : `${f(rate.low)} to ${f(rate.high)}`}</span>
    </>
  )
}

export function Timeline({ bars }: { bars: { at: string; total: number; errors: number }[] }) {
  const top = Math.max(1, ...bars.map((b) => b.total))
  const step = 1000 / bars.length
  const time = (iso: string) => new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
  return (
    <figure className="timeline" style={{ margin: '0 0 24px' }}>
      <svg viewBox="0 0 1000 110" preserveAspectRatio="none" role="img" aria-label={`Traces over time, at most ${top} per bar`}>
        <line x1="0" x2="1000" y1="109.5" y2="109.5" stroke="var(--line)" />
        {bars.map((b, i) => {
          const high = (v: number) => (v / top) * 100
          return (
            <g key={b.at}>
              <title>{`${time(b.at)}\n${count(b.total)} traces, ${count(b.errors)} with errors`}</title>
              <rect className="hit" x={i * step} width={step} y="0" height="110" />
              <rect x={i * step + 2} width={step - 4} y={109 - high(b.total)} height={high(b.total)} fill="var(--stage)" />
              <rect x={i * step + 2} width={step - 4} y={109 - high(b.errors)} height={high(b.errors)} fill="var(--bad)" />
            </g>
          )
        })}
      </svg>
      <figcaption className="axis">
        <span>{bars[0] && time(bars[0].at)}</span>
        <span>
          traces, at most {count(top)} per bar <i className="dot" style={{ '--c': 'var(--bad)', display: 'inline-block', marginLeft: 10 } as React.CSSProperties} /> with errors
        </span>
        <span>now</span>
      </figcaption>
    </figure>
  )
}

/** The change with its 95% interval, on one scale for all the rows. Zero in the middle. */
export function Interval({ low, high, value, scale }: { low: number; high: number; value: number; scale: number }) {
  const x = (v: number) => 150 + (Math.max(-scale, Math.min(scale, v)) / scale) * 140
  return (
    <svg className="interval" viewBox="0 0 300 26" role="img" aria-label={`from ${percent(low)} to ${percent(high)}`}>
      <title>{`${percent(low)} to ${percent(high)}`}</title>
      <line x1="150" x2="150" y1="0" y2="26" stroke="var(--soft)" strokeDasharray="2 3" />
      <line x1={x(low)} x2={x(high)} y1="13" y2="13" stroke="var(--stage)" strokeWidth="2" />
      <circle cx={x(value)} cy="13" r="5" fill="var(--ink)" stroke="var(--page)" strokeWidth="2" />
    </svg>
  )
}

export function useSaved(key: string, initial: string): [string, (v: string) => void] {
  const [value, setValue] = useState(() => {
    try {
      return localStorage.getItem(key) ?? initial
    } catch {
      return initial
    }
  })
  return [
    value,
    (v) => {
      setValue(v)
      try {
        localStorage.setItem(key, v)
      } catch {}
    },
  ]
}
