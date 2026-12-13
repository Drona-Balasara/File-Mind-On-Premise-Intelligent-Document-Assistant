import { type FormEvent, useState } from 'react'
import { admin, type ModelSetting, type Worker } from '../api'
import { Confirm } from '../ui/Confirm'
import { Button, Field, Island } from '../ui/sketch'
import { usePoll } from './usePoll'
import './admin.css'

type Page = { settings: ModelSetting[]; workers: Worker[] }

const loadPage = async (): Promise<Page> => {
  const [settings, workers] = await Promise.all([admin.models(), admin.workers()])
  return { settings, workers }
}

const ABOUT = {
  EMBED: {
    title: 'Embedding model',
    what: 'Turns document passages and questions into vectors for search. Every worker must use the same one.',
    fallback: (s: ModelSetting) => `${s.default_tag}, from the server's settings`,
  },
  GENERATE: {
    title: 'Chat model',
    what: 'Writes the answers. By default each worker uses the model in its own settings, so a stronger GPU can run a bigger one.',
    fallback: () => "each worker's own model",
  },
} as const

/** Online workers that can run this capability, split by whether Ollama there has the tag. */
function whoHas(workers: Worker[], s: ModelSetting, tag: string) {
  const able = workers.filter((w) => w.online && w.state === 'active' && w.capabilities.includes(s.capability))
  const has = able.filter((w) => w.metrics.models?.includes(tag))
  return { has, lacks: able.filter((w) => !has.includes(w)) }
}

function ModelCard({ s, workers, onSaved }: { s: ModelSetting; workers: Worker[]; onSaved: () => void }) {
  const about = ABOUT[s.capability]
  const [tag, setTag] = useState('')
  const [failure, setFailure] = useState('')
  const [asking, setAsking] = useState<string | null | undefined>(undefined) // undefined: not asking
  const current = s.tag ?? s.default_tag
  const typed = tag.trim()
  const preview = typed ? whoHas(workers, s, typed) : null
  const known = [...new Set(workers.flatMap((w) => w.metrics.models ?? []))]
    .filter((n) => !n.endsWith(':latest'))
    .sort()

  const save = async (next: string | null) => {
    setAsking(undefined)
    setFailure('')
    try {
      await admin.setModel(s.capability, next)
      setTag('')
      onSaved()
    } catch (e) {
      setFailure((e as Error).message)
    }
  }

  // A new embedding model re-embeds every document: ask first.
  const choose = (next: string | null) => (s.capability === 'EMBED' ? setAsking(next) : save(next))

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (typed && typed !== s.tag) choose(typed)
  }

  const now = current ? whoHas(workers, s, current) : null

  return (
    <Island seed={`model-${s.capability}`} aria-labelledby={`model-${s.capability}`}>
      <h2 id={`model-${s.capability}`}>{about.title}</h2>
      <p className="muted">{about.what}</p>
      <p className="model-now">{s.tag ?? <span className="muted">{about.fallback(s)}</span>}</p>
      {now && now.lacks.length > 0 && (
        <p className="warning">
          {now.lacks.map((w) => w.name).join(', ')} {now.lacks.length === 1 ? 'does' : 'do'} not have {current}, so{' '}
          {now.lacks.length === 1 ? 'it gets' : 'they get'} no {s.capability} tasks. On that PC, run{' '}
          <code>ollama pull {current}</code>.
        </p>
      )}
      <form className="row" onSubmit={submit}>
        <Field
          seed={`model-tag-${s.capability}`}
          label="Use this model"
          placeholder="e.g. qwen3.5:4b"
          list={`known-models-${s.capability}`}
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          pattern="[A-Za-z0-9][A-Za-z0-9._:/\-]*"
          title="An Ollama model tag, such as qwen3.5:4b"
          maxLength={200}
        />
        <datalist id={`known-models-${s.capability}`}>
          {known.map((n) => (
            <option key={n} value={n} />
          ))}
        </datalist>
        <Button seed={`model-save-${s.capability}`} variant="primary" type="submit" disabled={!typed || typed === s.tag}>
          Save
        </Button>
        {s.tag && (
          <Button seed={`model-default-${s.capability}`} variant="quiet" onClick={() => choose(null)}>
            Back to the default
          </Button>
        )}
      </form>
      {preview && typed !== s.tag && (
        <p className="muted" role="status">
          {preview.has.length === 0
            ? `No online worker has ${typed} yet.`
            : `${preview.has.map((w) => w.name).join(', ')} ${preview.has.length === 1 ? 'has' : 'have'} it.`}
        </p>
      )}
      {failure && (
        <p role="alert" className="error">
          {failure}
        </p>
      )}
      {s.capability === 'EMBED' && (
        <Confirm
          open={asking !== undefined}
          title={`Use ${asking ?? s.default_tag} for embeddings?`}
          confirmLabel="Change and re-embed"
          onConfirm={() => asking !== undefined && save(asking)}
          onCancel={() => setAsking(undefined)}
        >
          <p>
            Every document is embedded again with the new model. Until that is done, search finds those documents by
            their words only.
          </p>
          <p>The model must output vectors of 768 numbers, as nomic-embed-text does, or every embedding fails.</p>
        </Confirm>
      )}
    </Island>
  )
}

export function Models() {
  const { data, error, reload } = usePoll(loadPage, 10000)
  return (
    <div className="stack">
      <Island seed="models-island">
        <h1>Models</h1>
        <p className="muted">
          The models the workers run in Ollama. A task that names a model goes only to a worker that has it.
        </p>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {!data && !error && <p className="muted">Loading…</p>}
      </Island>
      {data?.settings.map((s) => (
        <ModelCard key={s.capability} s={s} workers={data.workers} onSaved={reload} />
      ))}
    </div>
  )
}
