import { useState } from 'react'
import { type Compared, type DatasetVersion, type Evaluator, type Item, post, type Prompt, query, type RunFull, type RunRow, useApi } from './api'
import { count, ms, percent, points, show, usd, when } from './format'
import { Field, Interval, Status, Wait } from './ui'

const last = <T extends { name: string }>(rows: T[] | undefined) => [...new Map((rows ?? []).toReversed().map((r) => [r.name, r])).values()]

export function RunsPage() {
  const runs = useApi<RunRow[]>('/api/runs', 3000)
  const [open, setOpen] = useState(false)
  const [marked, setMarked] = useState<number[]>([])
  const base = runs.data?.find((r) => r.id === marked[0])
  const toggle = (id: number) => setMarked(marked.includes(id) ? marked.filter((m) => m !== id) : [...marked, id])
  return (
    <>
      <div className="head">
        <h1>Runs</h1>
        <div className="bar">
          <a href={marked.length > 1 ? `#compare/${marked[0]}/${marked.slice(1).join(',')}` : undefined}>
            <button disabled={marked.length < 2}>{marked.length > 1 ? `Compare with run ${marked[0]}` : 'Mark two or more to compare'}</button>
          </a>
          <Upload done={runs.reload} />
          <button className="main" onClick={() => setOpen(!open)}>
            New run
          </button>
        </div>
      </div>
      {open && <NewRun done={() => (setOpen(false), runs.reload())} />}
      <Wait of={runs}>
        {(rows) => (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th />
                  <th>Run</th>
                  <th>Status</th>
                  <th>Dataset</th>
                  <th>Prompt</th>
                  <th>Model</th>
                  <th>Scores</th>
                  <th className="n">p50</th>
                  <th className="n">Cost</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <input type="checkbox" aria-label={`Mark run ${r.id}`} checked={marked.includes(r.id)} disabled={r.status !== 'done' || (!!base && base.dataset_sha !== r.dataset_sha)} onChange={() => toggle(r.id)} />
                    </td>
                    <td>
                      <a className="link" href={`#runs/${r.id}`}>
                        {r.id}
                      </a>
                    </td>
                    <td>
                      <Status value={r.status} />
                      {r.status === 'running' && <progress value={r.progress} max={r.total} />}
                      {r.errors > 0 && r.status === 'done' && <div className="small soft">{r.errors} calls failed</div>}
                    </td>
                    <td>
                      {r.dataset} <span className="soft">v{r.number}</span>
                    </td>
                    <td>
                      {r.prompt_name} <span className="mono soft">{r.prompt_sha.slice(0, 7)}</span>
                    </td>
                    <td>{r.model}</td>
                    <td>
                      {r.scores?.map((s) => (
                        <div key={s.name}>
                          <span className="soft">{s.name}</span> <span className="mono">{percent(s.mean)}</span>
                          {s.unknown > 0 && <span className="soft small"> {s.unknown} without a score</span>}
                        </div>
                      ))}
                    </td>
                    <td className="n">{ms(r.p50_ms)}</td>
                    <td className="n">{r.status === 'done' ? usd(r.usd) : '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p className="soft">No runs yet. Start one here, or bring one with `spanbook push run.json`.</p>}
          </div>
        )}
      </Wait>
    </>
  )
}

function Upload({ done }: { done: () => void }) {
  const [error, setError] = useState('')
  const send = async (files: FileList | null) => {
    try {
      for (const file of files ?? []) await post('/api/runs/import', JSON.parse(await file.text()))
      setError('')
      done()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <>
      {error && <span className="note error">{error}</span>}
      <button onClick={(e) => (e.currentTarget.nextElementSibling as HTMLInputElement).click()}>Import</button>
      <input hidden type="file" accept=".json" multiple onChange={(e) => send(e.target.files)} />
    </>
  )
}

function NewRun({ done }: { done: () => void }) {
  const datasets = useApi<DatasetVersion[]>('/api/datasets')
  const prompts = useApi<Prompt[]>('/api/prompts')
  const evaluators = useApi<Evaluator[]>('/api/evaluators')
  const [error, setError] = useState('')
  const save = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const text = (k: string) => String(form.get(k))
    try {
      await post('/api/runs', { dataset: text('dataset'), prompt: text('prompt'), model: text('model'), repeat: Number(text('repeat')), evaluators: form.getAll('evaluators') })
      done()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  const names = (rows: { name: string }[] | undefined) => last(rows).map((r) => <option key={r.name}>{r.name}</option>)
  return (
    <form className="grid" onSubmit={save}>
      <Field name="Dataset, last version">
        <select name="dataset" required>{names(datasets.data)}</select>
      </Field>
      <Field name="Prompt, last version">
        <select name="prompt" required>{names(prompts.data)}</select>
      </Field>
      <Field name="Model">
        <input name="model" required placeholder="qwen2.5:7b" />
      </Field>
      <Field name="Answers per case">
        <input name="repeat" type="number" min={1} max={20} defaultValue={1} />
      </Field>
      <fieldset className="wide bar" style={{ border: 0, padding: 0 }}>
        {last(evaluators.data).map((e) => (
          <label key={e.name}>
            <input type="checkbox" name="evaluators" value={e.name} /> {e.name}
          </label>
        ))}
        {evaluators.data?.length === 0 && <span className="soft">Add an evaluator first, in Setup.</span>}
      </fieldset>
      {error && <p className="note error wide">{error}</p>}
      <button className="main">Start</button>
    </form>
  )
}

export function RunPage({ id }: { id: string }) {
  const run = useApi<RunFull>(`/api/runs/${id}`)
  const evaluators = useApi<Evaluator[]>('/api/evaluators')
  const [only, setOnly] = useState('')
  const [asked, setAsked] = useState('')
  const score = async (name: string) => {
    try {
      await post(`/api/runs/${id}/score`, { name })
      setAsked(`${name} is on its way. Reload in a moment.`)
    } catch (e) {
      setAsked((e as Error).message)
    }
  }
  return (
    <Wait of={run}>
      {(r) => {
        const items = new Map(r.items.map((i) => [i.id, i]))
        const shown = r.outputs.filter((o) => !only || (o.scores[only]?.value ?? 0) < 0.5)
        return (
          <>
            <div className="head">
              <h1>
                Run {r.id}: {r.prompt.name} on {r.dataset.name} v{r.dataset.number}
              </h1>
              <div className="bar">
                <select value="" aria-label="Score with" onChange={(e) => score(e.target.value)}>
                  <option value="">Score with…</option>
                  {last(evaluators.data).map((e) => (
                    <option key={e.name}>{e.name}</option>
                  ))}
                </select>
                <a href={`#judge/${r.id}`}>
                  <button>Label</button>
                </a>
                <a href={`/api/runs/${r.id}/export`}>
                  <button>Download</button>
                </a>
              </div>
            </div>
            {asked && <p className="note">{asked}</p>}
            {r.error && <p className="note error">{r.error}</p>}
            <p className="soft">
              {r.model} · {r.machine} {r.commit && <span className="mono">{r.commit}</span>}
            </p>
            <details style={{ marginBottom: 16 }}>
              <summary>Prompt</summary>
              <pre>{r.prompt.system ? `${r.prompt.system}\n\n---\n\n${r.prompt.text}` : r.prompt.text}</pre>
            </details>
            <div className="bar" style={{ marginBottom: 8 }}>
              <select aria-label="Filter" value={only} onChange={(e) => setOnly(e.target.value)}>
                <option value="">all outputs</option>
                {r.evaluators.map((e) => (
                  <option key={e.name} value={e.name}>
                    failed {e.name}
                  </option>
                ))}
              </select>
              <span className="soft">{count(shown.length)}</span>
            </div>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Case</th>
                    <th>Input</th>
                    <th>Output</th>
                    {r.evaluators.map((e) => <th key={e.name}>{e.name}</th>)}
                    <th className="n">Time</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.slice(0, 300).map((o) => (
                    <tr key={o.id}>
                      <td className="mono">{o.item}</td>
                      <td className="text soft">
                        <Short text={brief(items.get(o.item))} />
                      </td>
                      <td className="text">{o.error ? <span className="soft">{o.error}</span> : <Short text={o.text} />}</td>
                      {r.evaluators.map((e) => (
                        <td key={e.name} title={o.scores[e.name]?.reason}>
                          <Score value={o.scores[e.name]?.value} />
                        </td>
                      ))}
                      <td className="n">{ms(o.ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {shown.length > 300 && <p className="soft">Only the first 300 are shown. Download the run to see them all.</p>}
            </div>
          </>
        )
      }}
    </Wait>
  )
}

const brief = (item: Item | undefined) => (item ? Object.entries(item.input).map(([k, v]) => `${k}: ${show(v)}`).join('\n') : '')

const Short = ({ text }: { text: string }) =>
  text.length < 220 ? (
    <>{text}</>
  ) : (
    <details>
      <summary>{text.slice(0, 200)}…</summary>
      <div style={{ whiteSpace: 'pre-wrap' }}>{text}</div>
    </details>
  )

function Score({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="soft">no score</span>
  if (value === 1 || value === 0) return <span className={`status ${value ? 'ok' : 'error'}`}>{value ? 'pass' : 'fail'}</span>
  return <span className="mono">{value.toFixed(2)}</span>
}

export function ComparePage({ base, ids }: { base: string; ids: string }) {
  const runs = useApi<RunRow[]>('/api/runs')
  const first = useApi<RunFull>(`/api/runs/${base}`)
  const [picked, setPicked] = useState('')
  const evaluator = picked || first.data?.evaluators[0]?.name || ''
  const found = useApi<Compared>(evaluator ? `/api/compare?${query({ base, candidates: ids, evaluator })}` : null)
  const row = (id: number) => runs.data?.find((r) => r.id === id)
  const name = (id: number) => (row(id) ? `${row(id)!.prompt_name} on ${row(id)!.model}` : '')
  return (
    <>
      <div className="head">
        <h1>
          Run {base} against {ids.split(',').join(', ')}
        </h1>
        <select aria-label="Evaluator" value={evaluator} onChange={(e) => setPicked(e.target.value)}>
          {first.data?.evaluators.map((e) => <option key={e.name}>{e.name}</option>)}
        </select>
      </div>
      <p className="soft">Base: {name(Number(base))}</p>
      <Wait of={found}>
        {(c) => {
          const scale = Math.max(0.05, ...c.results.flatMap((r) => [Math.abs(r.low), Math.abs(r.high)]))
          const real = c.corrected[c.base]
          return (
            <>
              {c.judge && !c.calibrated && <p className="note">This judge has not been compared with a person, so nobody knows how often it is wrong. Label a run and calibrate it before you believe these numbers.</p>}
              {c.judge && c.calibrated && real && (
                <p className="note">
                  The judge gives the base {percent(real.raw)}. Corrected for its known mistakes, the real rate is about {percent(real.value)}, between {percent(real.low)} and {percent(real.high)}.
                </p>
              )}
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Candidate</th>
                      <th>Verdict</th>
                      <th className="n">Base</th>
                      <th className="n">Candidate</th>
                      <th className="n">Points</th>
                      <th>
                        95% interval, −{(scale * 100).toFixed(0)} to +{(scale * 100).toFixed(0)}
                      </th>
                      <th className="n">p{c.results.length > 1 && ', Holm'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {c.results.map((r) => (
                      <tr key={r.id}>
                        <td>
                          <a className="link" href={`#runs/${r.id}`}>
                            {r.id}
                          </a>{' '}
                          {name(r.id)}
                          {c.corrected[r.id] && <div className="soft small">corrected: {percent(c.corrected[r.id]!.value)}</div>}
                        </td>
                        <td>
                          <span className={`status ${r.verdict}`}>{r.verdict}</span>
                        </td>
                        <td className="n">{percent(r.base)}</td>
                        <td className="n">{percent(r.candidate)}</td>
                        <td className="n">{points(r.change)}</td>
                        <td>
                          <Interval low={r.low} high={r.high} value={r.change} scale={scale} />
                        </td>
                        <td className="n">{r.p_corrected < 0.0001 ? '<0.0001' : r.p_corrected.toFixed(4)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {c.results.map((r) => (
                <section key={r.id}>
                  <h2>
                    Run {r.id}: {r.broken.length} got worse, {r.fixed.length} got better
                  </h2>
                  <p className="soft">
                    {r.cases} cases in {r.groups} groups{r.skipped > 0 && `, ${r.skipped} left out because they have no score`}. A real change under {(r.detectable * 100).toFixed(0)} points could go unnoticed with this many.
                  </p>
                  <Changed run={r.id} base={first.data} ids={[...r.broken.slice(0, 20), ...r.fixed.slice(0, 20)]} evaluator={evaluator} />
                </section>
              ))}
            </>
          )
        }}
      </Wait>
    </>
  )
}

function Changed({ run, base, ids, evaluator }: { run: number; base: RunFull | undefined; ids: string[]; evaluator: string }) {
  const other = useApi<RunFull>(ids.length ? `/api/runs/${run}` : null)
  if (!base || !other.data || !ids.length) return null
  const find = (r: RunFull, id: string) => r.outputs.find((o) => o.item === id)
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th>Case</th>
            <th>Base</th>
            <th>Run {run}</th>
          </tr>
        </thead>
        <tbody>
          {ids.map((id) => (
            <tr key={id}>
              <td className="mono">{id}</td>
              {[find(base, id), find(other.data!, id)].map((o, i) => (
                <td key={i} className="text">
                  <Score value={o?.scores[evaluator]?.value} />
                  <div>
                    <Short text={o?.text ?? ''} />
                  </div>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function DatasetsPage({ name }: { name?: string }) {
  const versions = useApi<DatasetVersion[]>('/api/datasets')
  const [number, setNumber] = useState('')
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState('')
  const found = useApi<{ number: number; sha: string; items: Item[] }>(name ? `/api/datasets/${encodeURIComponent(name)}?${query({ number })}` : null)
  const save = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    try {
      const items = String(form.get('items')).split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l))
      await post(`/api/datasets/${encodeURIComponent(String(form.get('name')))}/versions`, { items, note: String(form.get('note')) })
      setAdding(false)
      setError('')
      setNumber('')
      versions.reload()
      found.reload()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <>
      <div className="head">
        <h1>{name ?? 'Datasets'}</h1>
        <div className="bar">
          {name && (
            <select aria-label="Version" value={number} onChange={(e) => setNumber(e.target.value)}>
              <option value="">last version</option>
              {versions.data?.filter((v) => v.name === name).map((v) => (
                <option key={v.id} value={v.number}>
                  v{v.number} · {v.items} cases {v.note && `· ${v.note}`}
                </option>
              ))}
            </select>
          )}
          <button className="main" onClick={() => setAdding(!adding)}>
            New version
          </button>
        </div>
      </div>
      {adding && (
        <form className="grid" onSubmit={save}>
          <Field name="Dataset">
            <input name="name" required defaultValue={name} />
          </Field>
          <Field name="Note">
            <input name="note" placeholder="what changed" />
          </Field>
          <Field name="Cases, one JSON per line: id, input, expected, tags, group" wide>
            <textarea name="items" rows={12} required defaultValue={found.data?.items.map((i) => JSON.stringify(i)).join('\n')} />
          </Field>
          {error && <p className="note error wide">{error}</p>}
          <button className="main">Save</button>
        </form>
      )}
      {name ? (
        <Wait of={found}>
          {(d) => (
            <>
              <p className="soft">
                Version {d.number}, {d.items.length} cases, <span className="mono">{d.sha.slice(0, 12)}</span>. Versions never change, so old runs keep meaning the same.
              </p>
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Case</th>
                      <th>Input</th>
                      <th>Expected</th>
                      <th>Tags</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.slice(0, 300).map((i) => (
                      <tr key={i.id}>
                        <td className="mono">{i.id}</td>
                        <td className="text">
                          <Short text={brief(i)} />
                        </td>
                        <td className="text soft">{Object.keys(i.expected).length > 0 && <Short text={show(i.expected)} />}</td>
                        <td className="soft">{i.tags.join(', ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Wait>
      ) : (
        <Wait of={versions}>
          {(rows) => (
            <table>
              <thead>
                <tr>
                  <th>Dataset</th>
                  <th className="n">Versions</th>
                  <th className="n">Cases</th>
                  <th>Last change</th>
                </tr>
              </thead>
              <tbody>
                {last(rows).map((v) => (
                  <tr key={v.name}>
                    <td>
                      <a className="link" href={`#datasets/${encodeURIComponent(v.name)}`}>
                        {v.name}
                      </a>
                    </td>
                    <td className="n">{v.number}</td>
                    <td className="n">{v.items}</td>
                    <td className="soft">
                      {when(v.created)} {v.note}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Wait>
      )}
    </>
  )
}

