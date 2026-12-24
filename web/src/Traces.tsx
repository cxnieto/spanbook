import { type CSSProperties, useState } from 'react'
import { type DatasetVersion, type Kind, type Overview, post, query, type SpanRow, type TraceRow, useApi } from './api'
import { count, ms, percent, show, usd, waterfall, when } from './format'
import { Fact, Field, go, KINDS, Status, Timeline, Wait } from './ui'

export function OverviewPage() {
  const [hours, setHours] = useState('24')
  const [app, setApp] = useState('')
  const found = useApi<Overview>(`/api/overview?${query({ hours, app_name: app })}`, 10_000)
  return (
    <>
      <div className="head">
        <h1>Overview</h1>
        <div className="bar">
          <select aria-label="App" value={app} onChange={(e) => setApp(e.target.value)}>
            <option value="">all apps</option>
            {found.data?.apps.map((a) => <option key={a}>{a}</option>)}
          </select>
          <select aria-label="Period" value={hours} onChange={(e) => setHours(e.target.value)}>
            <option value="1">last hour</option>
            <option value="24">last 24 hours</option>
            <option value="168">last 7 days</option>
            <option value="720">last 30 days</option>
          </select>
        </div>
      </div>
      <Wait of={found}>
        {(o) =>
          o.traces === 0 ? (
            <p>
              No traces in this period. Point an app at this address with <code>Client("my-app", "{location.origin}")</code>, or run{' '}
              <code>python evals/demo.py</code> to fill the panel with sample data.
            </p>
          ) : (
            <>
              <div className="facts">
                <Fact name="traces">{count(o.traces)}</Fact>
                <Fact name="with errors">{percent(o.errors / o.traces)}</Fact>
                <Fact name="cut short">{count(o.cut)}</Fact>
                <Fact name="half take less than">{ms(o.p50_ms)}</Fact>
                <Fact name="95% take less than">{ms(o.p95_ms)}</Fact>
              </div>
              {o.lost > 0 && <p className="note">{count(o.lost)} spans were lost on the way, so these numbers are not complete.</p>}
              <Timeline bars={o.timeline} />
              <h2>Models</h2>
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th className="n">Calls</th>
                      <th className="n">Errors</th>
                      <th className="n">First token p50</th>
                      <th className="n">p50</th>
                      <th className="n">p95</th>
                      <th className="n">Tokens in</th>
                      <th className="n">Tokens out</th>
                      <th className="n">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {o.models.map((m) => (
                      <tr key={m.model}>
                        <td>{m.model ?? 'unknown'}</td>
                        <td className="n">{count(m.calls)}</td>
                        <td className="n">{count(m.errors)}</td>
                        <td className="n">{ms(m.ttft_p50_ms)}</td>
                        <td className="n">{ms(m.p50_ms)}</td>
                        <td className="n">{ms(m.p95_ms)}</td>
                        <td className="n">{count(m.input_tokens)}</td>
                        <td className="n">
                          {count(m.output_tokens)}
                          {m.unknown_tokens > 0 && <div className="soft">{m.unknown_tokens} unknown</div>}
                        </td>
                        <td className="n">{usd(m.usd, m.unknown_cost)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <h2>Slowest steps</h2>
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Step</th>
                      <th>Kind</th>
                      <th className="n">Times</th>
                      <th className="n">p50</th>
                      <th className="n">p95</th>
                    </tr>
                  </thead>
                  <tbody>
                    {o.stages.map((s) => (
                      <tr key={s.name + s.kind}>
                        <td>{s.name}</td>
                        <td className="soft">{KINDS[s.kind]}</td>
                        <td className="n">{count(s.calls)}</td>
                        <td className="n">{ms(s.p50_ms)}</td>
                        <td className="n">{ms(s.p95_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )
        }
      </Wait>
    </>
  )
}

export function TracesPage() {
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [pages, setPages] = useState<string[]>([])
  const before = pages.at(-1)
  const found = useApi<TraceRow[]>(`/api/traces?${query({ q, status, before })}`, before ? undefined : 5000)
  const filter = (set: (v: string) => void) => (e: { target: { value: string } }) => {
    set(e.target.value)
    setPages([])
  }
  return (
    <>
      <div className="head">
        <h1>Traces</h1>
        <div className="bar">
          <input type="search" placeholder="Name, session or id" value={q} onChange={filter(setQ)} />
          <select aria-label="Status" value={status} onChange={filter(setStatus)}>
            <option value="">any status</option>
            <option>ok</option>
            <option>error</option>
            <option>cut</option>
          </select>
        </div>
      </div>
      <Wait of={found}>
        {(rows) => (
          <>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Trace</th>
                    <th>Status</th>
                    <th>App</th>
                    <th>Started</th>
                    <th className="n">Time</th>
                    <th className="n">Model calls</th>
                    <th className="n">Tokens in / out</th>
                    <th className="n">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((t) => (
                    <tr key={t.id} className="go" onClick={() => go(`traces/${t.id}`)}>
                      <td>
                        <a className="link" href={`#traces/${t.id}`}>
                          {t.name ?? '(root not here yet)'}
                        </a>
                      </td>
                      <td>
                        <Status value={t.status} />
                      </td>
                      <td className="soft">
                        {t.app} {t.version}
                      </td>
                      <td className="soft">{when(t.start)}</td>
                      <td className="n">{ms(t.duration_ms)}</td>
                      <td className="n">{t.llm_calls}</td>
                      <td className="n">
                        {count(t.input_tokens)} / {count(t.output_tokens)}
                      </td>
                      <td className="n">{t.llm_calls ? usd(t.usd, t.usd === null ? 0 : t.unknown_cost) : '–'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!rows.length && <p className="soft">Nothing matches.</p>}
            <div className="bar" style={{ marginTop: 14 }}>
              <button disabled={!pages.length} onClick={() => setPages(pages.slice(0, -1))}>
                Newer
              </button>
              <button disabled={rows.length < 50} onClick={() => setPages([...pages, rows.at(-1)!.start])}>
                Older
              </button>
            </div>
          </>
        )}
      </Wait>
    </>
  )
}

const color = (kind: Kind) => ({ '--c': `var(--${kind})` }) as CSSProperties

export function TracePage({ id }: { id: string }) {
  const found = useApi<Omit<TraceRow, 'spans'> & { spans: SpanRow[] }>(`/api/traces/${encodeURIComponent(id)}`)
  const [chosen, setChosen] = useState<string>()
  return (
    <Wait of={found}>
      {(t) => {
        const rows = waterfall(t.spans)
        const span = t.spans.find((s) => s.span_id === chosen) ?? t.spans.find((s) => s.kind === 'llm') ?? t.spans[0]
        const used = [...new Set(t.spans.map((s) => s.kind))]
        return (
          <>
            <div className="head">
              <h1>{t.name ?? '(root not here yet)'}</h1>
              <Status value={t.status} />
            </div>
            <p className="soft">
              {t.app} {t.version} {t.commit && <span className="mono">{t.commit}</span>} · {when(t.start)} · {ms(t.duration_ms)}
              {t.session && ` · session ${t.session}`}
            </p>
            <div className="fall">
              {rows.map(({ span: s, depth, left, width }) => (
                <button key={s.span_id} aria-pressed={s === span} onClick={() => setChosen(s.span_id)} style={color(s.kind)}>
                  <span className="name" style={{ paddingLeft: depth * 16 }} title={s.name}>
                    <i className="dot" />
                    {s.name}
                    {s.status !== 'ok' && <Status value={s.status} />}
                  </span>
                  <span className="track">
                    <i style={{ left: `${left * 100}%`, width: `${width * 100}%` }} />
                    {s.ttft_ms !== null && s.duration_ms > 0 && <u title={`first token at ${ms(s.ttft_ms)}`} style={{ left: `${(left + width * (s.ttft_ms / s.duration_ms)) * 100}%` }} />}
                  </span>
                  <span className="time mono">{ms(s.duration_ms)}</span>
                </button>
              ))}
            </div>
            <div className="legend">
              {used.map((k) => (
                <span key={k} style={color(k)}>
                  <i className="dot" /> {KINDS[k]}
                </span>
              ))}
              {t.spans.some((s) => s.ttft_ms !== null) && <span>white line: first token</span>}
            </div>
            {span && <SpanDetail key={span.span_id} span={span} />}
          </>
        )
      }}
    </Wait>
  )
}

function SpanDetail({ span: s }: { span: SpanRow }) {
  const [adding, setAdding] = useState(false)
  return (
    <section>
      <div className="head" style={{ margin: '0 0 10px' }}>
        <h2 style={{ margin: 0 }}>{s.name}</h2>
        {s.input !== null && <button onClick={() => setAdding(!adding)}>Turn into a test case</button>}
      </div>
      {s.error && <p className="note error">{s.error}</p>}
      {adding && <AddCase span={s} done={() => setAdding(false)} />}
      <div className="facts">
        {s.model && <Fact name={s.provider ?? 'model'}>{s.model}</Fact>}
        {s.kind === 'llm' && (
          <>
            <Fact name="tokens in / out">
              {count(s.input_tokens)} / {count(s.output_tokens)}
            </Fact>
            <Fact name="first token">{ms(s.ttft_ms)}</Fact>
            <Fact name="cost">{usd(s.usd)}</Fact>
          </>
        )}
      </div>
      {s.input === null && s.output === null ? (
        <p className="soft">There is no content: it was not recorded, or it expired.</p>
      ) : (
        <div className="two">
          <div>
            <p className="soft small">Input</p>
            <pre>{show(s.input)}</pre>
          </div>
          <div>
            <p className="soft small">Output</p>
            <pre>{show(s.output)}</pre>
          </div>
        </div>
      )}
      {Object.keys(s.attrs).length > 0 && (
        <>
          <h2>Attributes</h2>
          <pre>{show(s.attrs)}</pre>
        </>
      )}
    </section>
  )
}

function AddCase({ span, done }: { span: SpanRow; done: () => void }) {
  const versions = useApi<DatasetVersion[]>('/api/datasets')
  const [name, setName] = useState('')
  const last = Array.isArray(span.input) ? (span.input.at(-1) as { content?: unknown } | undefined)?.content : span.input
  const [text, setText] = useState(() => JSON.stringify({ id: span.span_id, input: { question: last ?? '' }, expected: {} }, null, 2))
  const [error, setError] = useState('')
  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await post(`/api/datasets/${encodeURIComponent(name)}/items`, JSON.parse(text))
      done()
      go(`datasets/${encodeURIComponent(name)}`)
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <form className="grid" onSubmit={save}>
      <Field name="Dataset, new or existing">
        <input required list="datasets" value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <datalist id="datasets">{[...new Set(versions.data?.map((v) => v.name))].map((n) => <option key={n} value={n} />)}</datalist>
      <Field name="Case. Write in `expected` what the evaluators need" wide>
        <textarea rows={9} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      {error && <p className="note error wide">{error}</p>}
      <button className="main">Save as a new version</button>
    </form>
  )
}
