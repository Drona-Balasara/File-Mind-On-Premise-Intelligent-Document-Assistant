import type { ReactNode } from 'react'
import { useNavigate } from 'react-router'
import type { Source } from '../api'
import type { SketchNote } from '../pages/Board'
import { Button } from './sketch'
import './answer.css'

const CITATION = /\[(\d+(?:\s*,\s*\d+)*)\]/g

/** The answer as plain text, with [n] citations linked to their sources. React text nodes
 * only, never HTML: the answer comes from a model that read untrusted documents. */
function withCitations(answer: string, idPrefix: string, known: Set<number>): ReactNode[] {
  const parts: ReactNode[] = []
  let last = 0
  for (const match of answer.matchAll(CITATION)) {
    parts.push(answer.slice(last, match.index))
    const numbers = match[1].split(',').map((n) => Number(n.trim()))
    parts.push(
      <sup key={match.index} className="cite">
        [
        {numbers.map((n, i) => (
          <span key={n}>
            {i > 0 && ', '}
            {known.has(n) ? <a href={`#${idPrefix}-source-${n}`}>{n}</a> : n}
          </span>
        ))}
        ]
      </sup>,
    )
    last = match.index + match[0].length
  }
  parts.push(answer.slice(last))
  return parts
}

function pages(s: Source): string {
  return s.page_start === s.page_end ? `page ${s.page_start}` : `pages ${s.page_start}–${s.page_end}`
}

type AnswerProps = { id: string; question: string; answer: string; sources: Source[]; done: boolean }

export function Answer({ id, question, answer, sources, done }: AnswerProps) {
  const navigate = useNavigate()
  const known = new Set(sources.map((s) => s.n))
  // The board of the document the answer leans on most: its first cited source.
  const target = (sources.find((s) => s.cited) ?? sources[0])?.document_id
  const sketch = () => {
    const note: SketchNote = { question, answer }
    navigate(`/app/documents/${target}/board`, { state: { note } })
  }
  return (
    <>
      <div className="answer-text">{withCitations(answer, id, known)}</div>
      {sources.length > 0 && (
        <details className="sources" open>
          <summary className="hand">Sources</summary>
          <ol>
            {sources.map((s) => (
              <li key={s.n} id={`${id}-source-${s.n}`} value={s.n} className={s.cited ? 'is-cited' : ''}>
                {s.filename}, {pages(s)}
                {s.cited && <span className="visually-hidden"> (cited)</span>}
              </li>
            ))}
          </ol>
        </details>
      )}
      {done && target && (
        <Button seed={`sketch-${id}`} className="sketch-answer" onClick={sketch}>
          Sketch this answer
        </Button>
      )}
    </>
  )
}
