import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { JudgePage } from './Judge'
import { ComparePage, DatasetsPage, RunPage, RunsPage } from './Runs'
import { SetupPage } from './Setup'
import './style.css'
import { OverviewPage, TracePage, TracesPage } from './Traces'
import { useRoute } from './ui'

const PAGES = [
  ['', 'Overview'],
  ['traces', 'Traces'],
  ['datasets', 'Datasets'],
  ['runs', 'Runs'],
  ['judge', 'Judges'],
  ['setup', 'Setup'],
] as const

function App() {
  const [page = '', a, b] = useRoute()
  const here = page === 'compare' ? 'runs' : page
  return (
    <>
      <nav>
        <strong>
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M2 3h12v2H2zM4 7h7v2H4zM7 11h7v2H7z" fill="var(--mint)" />
          </svg>
          spanbook
        </strong>
        {PAGES.map(([path, name]) => (
          <a key={path} href={`#${path}`} aria-current={here === path ? 'page' : undefined}>
            {name}
          </a>
        ))}
      </nav>
      <main>
        {page === 'traces' && a ? (
          <TracePage key={a} id={a} />
        ) : page === 'traces' ? (
          <TracesPage />
        ) : page === 'datasets' ? (
          <DatasetsPage key={a} name={a} />
        ) : page === 'runs' && a ? (
          <RunPage key={a} id={a} />
        ) : page === 'runs' ? (
          <RunsPage />
        ) : page === 'compare' && a && b ? (
          <ComparePage key={a + b} base={a} ids={b} />
        ) : page === 'judge' ? (
          <JudgePage run={a} />
        ) : page === 'setup' ? (
          <SetupPage />
        ) : (
          <OverviewPage />
        )}
      </main>
    </>
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
