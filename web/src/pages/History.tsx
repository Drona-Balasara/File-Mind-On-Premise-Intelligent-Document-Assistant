import { useEffect, useState } from 'react'
import { listQueries, type Query } from '../api'
import { Answer } from '../ui/Answer'
import { Island } from '../ui/sketch'
import './history.css'

const when = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

export function History() {
  const [queries, setQueries] = useState<Query[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    listQueries().then(setQueries, (e: Error) => setError(e.message))
  }, [])

  return (
    <Island seed="history-island">
      <h1>History</h1>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {queries === null && !error && <p className="muted">Loading…</p>}
      {queries?.length === 0 && <p className="muted">No questions yet. Ask one and it appears here.</p>}
      {queries && queries.length > 0 && (
        <ul className="history">
          {queries.map((q) => (
            <li key={q.id}>
              <details>
                <summary>
                  <span className="history-question">{q.question}</span>
                  <time className="muted" dateTime={q.created_at}>
                    {when.format(new Date(q.created_at))}
                  </time>
                </summary>
                {q.status === 'failed' ? (
                  <p className="error">{q.error ?? 'This question failed.'}</p>
                ) : q.status === 'stopped' ? (
                  <p className="muted">You stopped this question before it was answered.</p>
                ) : q.status === 'done' ? (
                  <Answer id={q.id} question={q.question} answer={q.answer} sources={q.sources} done />
                ) : (
                  <p className="muted">Still being answered. Open History again in a moment.</p>
                )}
              </details>
            </li>
          ))}
        </ul>
      )}
    </Island>
  )
}
