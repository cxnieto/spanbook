import { useCallback, useEffect, useState } from 'react'
import { type Agreement, type Calibration, type NextLabel, post, query, remove, type RunRow, useApi } from './api'
import { count, show } from './format'
import { Field, go, RateLine, useSaved, Wait } from './ui'

export function JudgePage({ run }: { run: string | undefined }) {
  const runs = useApi<RunRow[]>('/api/runs')
  const [labeler, setLabeler] = useSaved('spanbook.labeler', 'me')
  const [criterion, setCriterion] = useSaved('spanbook.criterion', 'faithful')
  const [round, setRound] = useState(1)
  const [changes, setChanges] = useState(0)
  return (
    <>
      <div className="head">
        <h1>Labels and judges</h1>
      </div>
      <p className="soft">
        Say if each claim is supported by its passage. You don't see which model wrote it or what the judges said, so that they don't influence you. A third of the labels are for adjusting the judge's prompt, the rest only for measuring it.
      </p>
      <form className="grid" onSubmit={(e) => e.preventDefault()}>
        <Field name="Run">
          <select value={run ?? ''} onChange={(e) => go(`judge/${e.target.value}`)}>
            <option value="">choose…</option>
            {runs.data?.filter((r) => r.status === 'done').map((r) => (
              <option key={r.id} value={r.id}>
                {r.id} · {r.dataset} · {r.model}
              </option>
            ))}
          </select>
        </Field>
        <Field name="Criterion">
          <input value={criterion} onChange={(e) => setCriterion(e.target.value)} />
        </Field>
        <Field name="Your name">
          <input value={labeler} onChange={(e) => setLabeler(e.target.value)} />
        </Field>
        <Field name="Round">
          <select value={round} onChange={(e) => setRound(Number(e.target.value))}>
            <option value={1}>first time</option>
            <option value={2}>again, 40 of them, 3 days later</option>
          </select>
        </Field>
      </form>
      {run && labeler && criterion && (
        <>
          <Labels key={`${run} ${criterion} ${labeler} ${round}`} run={run} criterion={criterion} labeler={labeler} round={round} changed={() => setChanges((c) => c + 1)} />
          <Results run={run} criterion={criterion} labeler={labeler} changes={changes} />
        </>
      )}
    </>
  )
}

function Labels(p: { run: string; criterion: string; labeler: string; round: number; changed: () => void }) {
  const who = { criterion: p.criterion, labeler: p.labeler }
  const found = useApi<NextLabel>(`/api/labels/next?${query({ run_id: p.run, ...who, round: p.round })}`)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const id = found.data?.next?.output_id
  const { reload } = found
  const { changed, run, criterion, labeler, round } = p
  const act = useCallback(
    async (work: () => Promise<unknown>) => {
      setBusy(true)
      try {
        await work()
        setError('')
        reload()
        changed()
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setBusy(false)
      }
    },
    [reload, changed],
  )
  const answer = useCallback((value: boolean) => act(() => post('/api/labels', { output_id: id, criterion, labeler, round, value })), [act, id, criterion, labeler, round])
  const undo = useCallback(() => act(() => remove(`/api/labels/last?${query({ run_id: run, criterion, labeler })}`)), [act, run, criterion, labeler])
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement).closest('input, select, textarea')
      if (typing || busy || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return
      if (id !== undefined && e.key === 'ArrowRight') answer(true)
      if (id !== undefined && e.key === 'ArrowLeft') answer(false)
      if (e.key === 'Backspace') undo()
    }
    addEventListener('keydown', press)
    return () => removeEventListener('keydown', press)
  }, [answer, undo, busy, id])
  return (
    <Wait of={found}>
      {(d) => (
        <section>
          <div className="bar soft" style={{ justifyContent: 'space-between' }}>
            <span>
              {count(d.done)} of {count(d.total)}
            </span>
          </div>
          <progress value={d.done} max={Math.max(d.total, 1)} />
          {error && <p className="note error">{error}</p>}
          {d.next ? (
            <>
              <p className="claim">{d.next.text}</p>
              {Object.entries(d.next.input).map(([k, v]) => (
                <div key={k} style={{ marginBottom: 12 }}>
                  <p className="soft small" style={{ margin: 0 }}>
                    {k}
                  </p>
                  <div className={k === 'passage' ? 'passage' : ''}>{show(v)}</div>
                </div>
              ))}
              <div className="answers">
                <button disabled={busy} onClick={() => answer(false)}>
                  Not supported <kbd>←</kbd>
                </button>
                <button disabled={busy} onClick={() => answer(true)}>
                  Supported <kbd>→</kbd>
                </button>
                <button disabled={busy || !d.done} onClick={undo}>
                  Undo <kbd>Backspace</kbd>
                </button>
              </div>
            </>
          ) : (
            <p style={{ marginTop: 14 }}>{d.total ? 'All done.' : p.round === 2 ? 'Nothing to repeat yet. This opens three days after your first labels.' : 'This run has nothing to label.'}</p>
          )}
        </section>
      )}
    </Wait>
  )
}

function Results(p: { run: string; criterion: string; labeler: string; changes: number }) {
  const found = useApi<Agreement>(`/api/agreement?${query({ run_id: p.run, criterion: p.criterion, labeler: p.labeler, v: p.changes })}`)
  const [message, setMessage] = useState('')
  const [seen, setSeen] = useState(false)
  const save = async (evaluator: string) => {
    try {
      const result = await post<Calibration>('/api/calibrations', { run_id: Number(p.run), evaluator, criterion: p.criterion, labeler: p.labeler })
      const link = document.createElement('a')
      link.href = URL.createObjectURL(new Blob([JSON.stringify(result, null, 1)], { type: 'application/json' }))
      link.download = `calibration-${evaluator}.json`
      link.click()
      setMessage(`${evaluator} is calibrated. The file that was downloaded is the one the CI gate asks for.`)
    } catch (e) {
      setMessage((e as Error).message)
    }
  }
  if (!found.data && !found.error) return null
  return (
    <section>
      <h2>How well the judges do</h2>
      <Wait of={found}>
        {(a) => {
          const judges = Object.entries(a.judges)
          if (a.labels.dev + a.labels.test === 0) return <p className="soft">This fills in when you label.</p>
          if (!seen)
            return (
              <p>
                <button onClick={() => setSeen(true)}>Show the results</button> <span className="soft">Better when you finish labelling, so they don't influence you.</span>
              </p>
            )
          return (
            <>
              {message && <p className="note">{message}</p>}
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Judge</th>
                      <th>Labels</th>
                      <th className="n">n</th>
                      <th>Agreement</th>
                      <th>Kappa</th>
                      <th>Finds the good ones</th>
                      <th>Finds the bad ones</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {judges.flatMap(([name, j]) =>
                      (['dev', 'test'] as const).map((split) => {
                        const c = j[split]
                        return (
                          c && (
                            <tr key={name + split}>
                              <td>{name}</td>
                              <td className="soft">{split === 'dev' ? 'for adjusting' : 'for measuring'}</td>
                              <Cells of={c} />
                              <td>{split === 'test' && <button onClick={() => save(name)}>Calibrate</button>}</td>
                            </tr>
                          )
                        )
                      }),
                    )}
                    {a.self && (
                      <tr>
                        <td>{p.labeler}, second time</td>
                        <td className="soft">the ceiling</td>
                        <Cells of={a.self} />
                        <td />
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <p className="soft small" style={{ marginTop: 10 }}>
                Next to each number is its 95% interval. Kappa is the agreement that is left after taking away what chance would give: 0 is chance, 1 is perfect.
              </p>
            </>
          )
        }}
      </Wait>
    </section>
  )
}

const Cells = ({ of: c }: { of: Calibration }) => (
  <>
    <td className="n">{c.n}</td>
    <td className="mono">
      <RateLine rate={c.agreement} />
    </td>
    <td className="mono">
      <RateLine rate={c.kappa} asPercent={false} />
    </td>
    <td className="mono">
      <RateLine rate={c.sensitivity} />
    </td>
    <td className="mono">
      <RateLine rate={c.specificity} />
    </td>
  </>
)
