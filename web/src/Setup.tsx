import { type FormEvent, useState } from 'react'
import { type Evaluator, post, type Prompt, useApi } from './api'
import { show, when } from './format'
import { Field, RateLine, Wait } from './ui'

function useForm(path: string, body: (get: (k: string) => string) => unknown, done: () => void) {
  const [error, setError] = useState('')
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    try {
      await post(path, body((k) => String(form.get(k) ?? '')))
      setError('')
      done()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return { submit, error: error && <p className="note error wide">{error}</p> }
}

const EXAMPLES: Record<string, unknown> = {
  rule: { checks: [{ contains: '{{answer}}' }, { max_words: 60 }] },
  tool_call: {},
  hit: { k: 5 },
  mrr: {},
  refusal: { marker: 'NOT_FOUND' },
  judge: { model: 'gemma3:4b' },
}

export function SetupPage() {
  const prompts = useApi<Prompt[]>('/api/prompts')
  const evaluators = useApi<Evaluator[]>('/api/evaluators')
  const prices = useApi<{ model: string; since: string; input: number; output: number; cached: number | null; source: string }[]>('/api/prices')
  const [kind, setKind] = useState('rule')
  const prompt = useForm('/api/prompts', (f) => ({ name: f('name'), text: f('text'), system: f('system'), temperature: Number(f('temperature')), max_tokens: Number(f('max_tokens')) }), prompts.reload)
  const evaluator = useForm('/api/evaluators', (f) => ({ name: f('name'), kind: f('kind'), config: JSON.parse(f('config')) }), evaluators.reload)
  const price = useForm('/api/prices', (f) => ({ model: f('model'), since: f('since'), input: Number(f('input')), output: Number(f('output')), cached: f('cached') ? Number(f('cached')) : null, source: f('source') }), prices.reload)
  return (
    <>
      <div className="head">
        <h1>Setup</h1>
      </div>
      <h2 style={{ marginTop: 0 }}>Prompts</h2>
      <Wait of={prompts}>
        {(rows) => (
          <table>
            <tbody>
              {rows.map((p) => (
                <tr key={p.name + p.sha}>
                  <td>
                    {p.name} <span className="mono soft">{p.sha.slice(0, 7)}</span>
                  </td>
                  <td className="soft">{when(p.created)}</td>
                  <td>
                    <details>
                      <summary>text</summary>
                      <pre>{p.system ? `${p.system}\n\n---\n\n${p.text}` : p.text}</pre>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Wait>
      <details>
        <summary>Add a prompt, or a new version of one</summary>
        <form className="grid" onSubmit={prompt.submit}>
          <Field name="Name">
            <input name="name" required />
          </Field>
          <Field name="Temperature">
            <input name="temperature" type="number" step="0.1" min="0" max="2" defaultValue="0" />
          </Field>
          <Field name="Most tokens in the answer">
            <input name="max_tokens" type="number" min="1" defaultValue="400" />
          </Field>
          <Field name="System" wide>
            <textarea name="system" rows={3} />
          </Field>
          <Field name="Text. {{name}} is replaced with that field of the input" wide>
            <textarea name="text" rows={6} required />
          </Field>
          {prompt.error}
          <button className="main">Save prompt</button>
        </form>
      </details>

      <h2>Evaluators</h2>
      <Wait of={evaluators}>
        {(rows) => (
          <table>
            <tbody>
              {rows.map((e) => (
                <tr key={e.name + e.sha}>
                  <td>
                    {e.name} <span className="mono soft">{e.sha.slice(0, 7)}</span>
                  </td>
                  <td className="soft">{e.kind}</td>
                  <td className="mono">
                    {e.kind === 'judge' && (e.calibration ? <>kappa <RateLine rate={e.calibration.kappa} asPercent={false} /></> : <span className="soft">not calibrated</span>)}
                  </td>
                  <td>
                    <details>
                      <summary>settings</summary>
                      <pre>{show(e.config)}</pre>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Wait>
      <details>
        <summary>Add an evaluator, or a new version of one</summary>
        <form className="grid" onSubmit={evaluator.submit}>
          <Field name="Name">
            <input name="name" required />
          </Field>
          <Field name="Kind">
            <select name="kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.keys(EXAMPLES).map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </Field>
          <Field name="Settings, JSON" wide>
            <textarea key={kind} name="config" rows={6} defaultValue={JSON.stringify(EXAMPLES[kind], null, 2)} />
          </Field>
          {evaluator.error}
          <button className="main">Save evaluator</button>
        </form>
      </details>

      <h2>Prices</h2>
      <p className="soft">In dollars per million tokens. They count for the calls that arrive after you save them. A model without a price has an unknown cost, not zero. Ollama is always $0.</p>
      <Wait of={prices}>
        {(rows) => (
          <table>
            <tbody>
              {rows.map((p) => (
                <tr key={p.model + p.since}>
                  <td>{p.model}</td>
                  <td className="soft">since {p.since}</td>
                  <td className="mono">
                    {p.input} in, {p.output} out{p.cached !== null && `, ${p.cached} cached`}
                  </td>
                  <td className="soft text">{p.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Wait>
      <details>
        <summary>Add a price</summary>
        <form className="grid" onSubmit={price.submit}>
          <Field name="Model">
            <input name="model" required />
          </Field>
          <Field name="Since">
            <input name="since" type="date" required />
          </Field>
          <Field name="Input">
            <input name="input" type="number" step="any" min="0" required />
          </Field>
          <Field name="Output">
            <input name="output" type="number" step="any" min="0" required />
          </Field>
          <Field name="Cached input, if different">
            <input name="cached" type="number" step="any" min="0" />
          </Field>
          <Field name="Where you saw it">
            <input name="source" required placeholder="https://" />
          </Field>
          {price.error}
          <button className="main">Save price</button>
        </form>
      </details>
    </>
  )
}
