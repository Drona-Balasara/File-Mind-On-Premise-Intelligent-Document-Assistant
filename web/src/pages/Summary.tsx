import { useCallback, useEffect, useState } from 'react'
import { ApiError, type Summary, getSummary, startSummary } from '../api'
import { Button } from '../ui/sketch'

const POLL_MS = 2000

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

function seconds(s: Summary): string {
  if (!s.finished_at) return ''
  const took = (Date.parse(s.finished_at) - Date.parse(s.created_at)) / 1000
  return ` in ${took < 10 ? took.toFixed(1) : Math.round(took)} s`
}

/** One box per part, filled as the workers finish them: the map-reduce, drawn. */
function Parts({ s }: { s: Summary }) {
  const together = s.parts_done === s.parts
  const text = together
    ? `Putting the ${s.parts} parts together`
    : `Summarizing: ${s.parts_done} of ${s.parts} parts done` +
      (s.workers > 1 ? `, on ${s.workers} PCs at once` : '')
  return (
    <>
      <p role="status" className="hand summary-progress">
        {text}…
      </p>
      <div className="summary-parts" aria-hidden="true">
        {Array.from({ length: s.parts }, (_, i) => (
          <span key={i} className={i < s.parts_done ? 'is-done' : ''} style={{ rotate: `${((i * 37) % 7) - 3}deg` }} />
        ))}
      </div>
    </>
  )
}

/** The summary of one document, or a button to write it. */
export function SummaryPanel({ id, docId }: { id: string; docId: string }) {
  // undefined: loading; null: none yet
  const [summary, setSummary] = useState<Summary | null | undefined>(undefined)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)

  const load = useCallback(
    () =>
      getSummary(docId).then(setSummary, (e: Error) =>
        e instanceof ApiError && e.status === 404 ? setSummary(null) : setError(e.message),
      ),
    [docId],
  )

  useEffect(() => {
    load()
  }, [load])

  const pending = summary?.status === 'pending'
  useEffect(() => {
    if (!pending) return
    const timer = setInterval(load, POLL_MS)
    return () => clearInterval(timer)
  }, [pending, load])

  const start = async () => {
    setStarting(true)
    setError('')
    try {
      setSummary(await startSummary(docId))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setStarting(false)
    }
  }

  return (
    <div className="summary" id={id}>
      {summary === undefined && !error && <p className="muted">Loading…</p>}
      {summary === null && (
        <>
          <p className="muted">
            No summary yet. File Mind cuts the document into parts, and the workers summarize them side by side.
          </p>
          <Button seed={`summarize-${docId}`} variant="primary" disabled={starting} onClick={start}>
            Summarize
          </Button>
        </>
      )}
      {summary?.status === 'pending' && <Parts s={summary} />}
      {summary?.status === 'done' && (
        <>
          <p className="summary-text">{summary.summary}</p>
          <p className="muted summary-meta">
            {plural(summary.parts, 'part', 'parts')} on {plural(summary.workers, 'PC', 'PCs')}
            {seconds(summary)}, written by {summary.model}
          </p>
          <Button seed={`summarize-again-${docId}`} variant="quiet" disabled={starting} onClick={start}>
            Summarize again
          </Button>
        </>
      )}
      {summary?.status === 'failed' && (
        <>
          <p className="error">{summary.error}</p>
          <Button seed={`summarize-retry-${docId}`} disabled={starting} onClick={start}>
            Try again
          </Button>
        </>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </div>
  )
}
