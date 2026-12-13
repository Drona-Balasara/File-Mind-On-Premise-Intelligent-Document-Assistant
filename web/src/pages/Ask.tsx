import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from 'react'
import { ask, type Query, stopQuery } from '../api'
import { Answer } from '../ui/Answer'
import { Button, Field, Island } from '../ui/sketch'

type State =
  | { phase: 'idle' }
  | { phase: 'asking'; question: string; query?: Query; answer: string }
  | { phase: 'done'; query: Query }
  | { phase: 'failed'; question: string; message: string; query?: Query; answer: string }
  | { phase: 'stopped'; question: string; query?: Query; answer: string }

export function Ask() {
  const [state, setState] = useState<State>({ phase: 'idle' })
  const abort = useRef<AbortController | null>(null)
  const form = useRef<HTMLFormElement>(null)
  const answerTitle = useRef<HTMLHeadingElement>(null)
  const asking = state.phase === 'asking'

  useEffect(() => () => abort.current?.abort(), [])
  // After asking, focus moves from the question box to the answer: screen readers read it, and
  // the 1, 2, 3 tool keys work again (they never fire while you type).
  useEffect(() => {
    if (asking) answerTitle.current?.focus()
  }, [asking])

  const submit = async (e?: FormEvent<HTMLFormElement>) => {
    e?.preventDefault()
    if (!form.current) return
    const question = String(new FormData(form.current).get('question') ?? '').trim()
    if (!question || state.phase === 'asking') return
    abort.current = new AbortController()
    let current: Extract<State, { phase: 'asking' }> = { phase: 'asking', question, answer: '' }
    setState(current)
    const update = (next: typeof current) => setState((current = next))
    let ended = false // done, error or timeout arrived
    try {
      await ask(
        question,
        (ev) => {
          if (ev.event === 'query') update({ ...current, query: ev.data })
          else if (ev.event === 'delta') update({ ...current, answer: current.answer + ev.data.text })
          else if (ev.event === 'reset') update({ ...current, answer: ev.data.text })
          else if (ev.event === 'done') {
            ended = true
            setState({ phase: 'done', query: ev.data })
          } else if (ev.event === 'stopped') {
            ended = true
            setState({ ...current, phase: 'stopped' })
          } else {
            ended = true
            setState({ ...current, phase: 'failed', message: ev.data.message })
          }
        },
        abort.current.signal,
      )
      // The stream ended without done, error or timeout: a proxy or the network closed it.
      if (!ended)
        setState({ ...current, phase: 'failed', message: 'The connection closed before the answer finished.' })
    } catch (err) {
      if ((err as Error).name === 'AbortError') setState({ ...current, phase: 'stopped' })
      else setState({ ...current, phase: 'failed', message: (err as Error).message })
    }
  }

  // Stop the worker too, so its GPU is free for the next question. shortcut: before the query
  // event arrives (its first second or so) there is no id yet, so only the stream stops and the
  // answer still lands in history; wait for the id and stop it then, if that ever matters.
  const stop = () => {
    if (state.phase === 'asking' && state.query) stopQuery(state.query.id).catch(() => {})
    abort.current?.abort()
  }

  // Enter asks, Shift+Enter adds a line, as in a chat.
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement | HTMLInputElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      submit()
    }
  }

  const question = state.phase === 'done' ? state.query.question : state.phase === 'idle' ? '' : state.question
  const answer = state.phase === 'done' ? state.query.answer : state.phase === 'idle' ? '' : state.answer
  const sources = (state.phase === 'done' ? state.query : state.phase === 'idle' ? undefined : state.query)?.sources

  return (
    <div className="stack">
      <Island seed="ask-island">
        <h1>Ask your documents</h1>
        <form ref={form} className="stack" onSubmit={submit}>
          <Field
            seed="question"
            label="Question"
            name="question"
            multiline
            rows={3}
            maxLength={2000}
            required
            placeholder="What does the contract say about notice periods?"
            onKeyDown={onKeyDown}
          />
          <div className="row">
            <Button seed="ask-submit" variant="primary" type="submit" disabled={state.phase === 'asking'}>
              {state.phase === 'asking' ? 'Answering…' : 'Ask'}
            </Button>
            {state.phase === 'asking' && (
              <Button seed="ask-stop" variant="quiet" onClick={stop}>
                Stop
              </Button>
            )}
            <span className="muted keys-only">Enter to ask, Shift+Enter for a new line</span>
          </div>
        </form>
      </Island>

      {state.phase !== 'idle' && (
        <Island seed="answer-island" aria-labelledby="answer-title" aria-busy={state.phase === 'asking'}>
          <h2 id="answer-title" ref={answerTitle} tabIndex={-1} className="question-echo">
            {question}
          </h2>
          {state.phase === 'asking' && !answer && (
            <p className="muted hand thinking">Reading your documents and thinking…</p>
          )}
          {answer && (
            <Answer
              id="current"
              question={question}
              answer={answer}
              sources={sources ?? []}
              done={state.phase === 'done'}
            />
          )}
          {state.phase === 'failed' && (
            <p role="alert" className="error">
              {state.message}
            </p>
          )}
          {state.phase === 'stopped' && <p className="muted">You stopped this answer.</p>}
          <p className="visually-hidden" aria-live="polite">
            {state.phase === 'done' ? 'The answer is ready.' : state.phase === 'stopped' ? 'Stopped.' : ''}
          </p>
          {state.phase === 'done' && state.query.search_mode === 'keyword' && (
            <p className="muted note">Matched by keywords only: no embedding worker was online.</p>
          )}
        </Island>
      )}
    </div>
  )
}
