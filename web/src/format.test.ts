import { expect, test } from 'vitest'
import type { SpanRow } from './api'
import { ms, points, usd, waterfall } from './format'

const span = (span_id: string, parent_id: string | null, at: number, duration_ms: number) =>
  ({ span_id, parent_id, start: new Date(at).toISOString(), duration_ms }) as SpanRow

test('children go under their parent and keep their place in time', () => {
  const rows = waterfall([span('a', null, 0, 100), span('c', 'a', 50, 50), span('d', 'b', 20, 10), span('b', 'a', 10, 30)])
  expect(rows.map((r) => [r.span.span_id, r.depth])).toEqual([['a', 0], ['c', 1], ['b', 1], ['d', 2]])
  expect(rows[1]).toMatchObject({ left: 0.5, width: 0.5 })
})

test('a span without its parent is still shown', () => {
  expect(waterfall([span('x', 'lost', 0, 0)])).toHaveLength(1)
  expect(waterfall([])).toEqual([])
})

test('unknown cost is never shown as free', () => {
  expect(usd(null)).toBe('unknown')
  expect(usd(0)).toBe('$0')
  expect(usd(0.5, 2)).toBe('$0.5000 + 2 unknown')
  expect(usd(0.0000525)).toBe('$0.0000525')
})

test('numbers', () => {
  expect([ms(null), ms(0.5), ms(9.94), ms(999), ms(1500), ms(61_000)]).toEqual(['–', '0.50 ms', '9.9 ms', '999 ms', '1.50 s', '1 m 1 s'])
  expect([points(0.05), points(-0.05)]).toEqual(['+5.0', '−5.0'])
})
