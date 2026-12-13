import { useCallback, useEffect, useRef, useState } from 'react'
import { type Account, admin, type AuditEntry, type Worker } from '../api'
import { Button, Island } from '../ui/sketch'
import './admin.css'

const PAGE = 50

const KINDS = [
  { prefix: '', label: 'Everything' },
  { prefix: 'auth.', label: 'Sign-ins' },
  { prefix: 'user.', label: 'Users' },
  { prefix: 'document.', label: 'Documents' },
  { prefix: 'query.', label: 'Questions' },
  { prefix: 'worker.', label: 'Workers' },
  { prefix: 'task.', label: 'Tasks' },
  { prefix: 'model.', label: 'Models' },
]

const ACTIONS: Record<string, string> = {
  'auth.login': 'Signed in',
  'auth.login_failed': 'Failed to sign in',
  'auth.logout': 'Signed out',
  'auth.refresh_reuse': 'Reused an old session token (possible theft)',
  'document.upload': 'Uploaded a document',
  'document.delete': 'Deleted a document',
  'query.ask': 'Asked a question',
  'user.create': 'Added a user',
  'user.seed_admin': 'Created the first admin',
  'user.update': 'Changed a user',
  'worker.create': 'Added a worker',
  'worker.state': "Changed a worker's state",
  'worker.token_rotate': 'Gave a worker a new token',
  'task.retry': 'Retried a task',
  'model.set': 'Changed a model',
}

/** yyyy-mm-dd from a date input, as the start of that day here, in UTC for the server. */
const dayStart = (day: string, plusDays = 0) => {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d + plusDays).toISOString()
}

export function Audit() {
  const [kind, setKind] = useState('')
  const [actor, setActor] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [entries, setEntries] = useState<AuditEntry[] | null>(null)
  const [more, setMore] = useState(false)
  const [error, setError] = useState('')
  const [names, setNames] = useState<{ users: Account[]; workers: Worker[] }>({ users: [], workers: [] })
  const latest = useRef(0) // the last load asked for: an older reply is for filters since changed

  useEffect(() => {
    Promise.all([admin.users(), admin.workers()]).then(
      ([users, workers]) => setNames({ users, workers }),
      () => {}, // the log still reads without names: targets stay ids
    )
  }, [])

  const load = useCallback(
    (before?: number) => {
      const ticket = ++latest.current
      const filters = new URLSearchParams({ limit: String(PAGE) })
      if (kind) filters.set('action', kind)
      if (actor) filters.set('actor_id', actor)
      if (from) filters.set('since', dayStart(from))
      if (to) filters.set('until', dayStart(to, 1)) // through the end of that day
      if (before) filters.set('before', String(before))
      return admin.audit(filters).then(
        (page) => {
          if (ticket !== latest.current) return
          setEntries((all) => (before ? [...(all ?? []), ...page] : page))
          setMore(page.length === PAGE)
          setError('')
        },
        (e: Error) => ticket === latest.current && setError(e.message),
      )
    },
    [kind, actor, from, to],
  )

  useEffect(() => {
    load()
  }, [load])

  const label = (id: string | null) =>
    id && (names.users.find((u) => u.id === id)?.email ?? names.workers.find((w) => w.id === id)?.name)

  return (
    <div className="stack">
      <Island seed="audit-island">
        <h1>Audit log</h1>
        <p className="muted">Who did what, and when. Entries can never be changed or deleted.</p>
        <div className="filters" role="group" aria-label="Filters">
          <label className="select-field">
            What
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {KINDS.map((k) => (
                <option key={k.prefix} value={k.prefix}>
                  {k.label}
                </option>
              ))}
            </select>
          </label>
          <label className="select-field">
            Who
            <select value={actor} onChange={(e) => setActor(e.target.value)}>
              <option value="">Anyone</option>
              {names.users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.email}
                </option>
              ))}
            </select>
          </label>
          <label className="select-field">
            From
            <input type="date" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label className="select-field">
            To
            <input type="date" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
          </label>
        </div>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
      </Island>

      <Island seed="audit-list-island" aria-label="Entries">
        {!entries && !error && <p className="muted">Loading…</p>}
        {entries?.length === 0 && <p className="muted">Nothing matches these filters.</p>}
        {entries && entries.length > 0 && (
          <div className="table-scroll">
            <table className="admin-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">What</th>
                  <th scope="col">On</th>
                  <th scope="col">From</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((e) => (
                  <tr key={e.id}>
                    <td className="nowrap">{new Date(e.at).toLocaleString()}</td>
                    <td>{e.actor_email ?? <span className="muted">no one signed in</span>}</td>
                    <th scope="row">
                      {ACTIONS[e.action] ?? e.action}
                      {Object.keys(e.detail).length > 0 && (
                        <div className="audit-detail">{JSON.stringify(e.detail)}</div>
                      )}
                    </th>
                    <td className="audit-detail">{label(e.target) || e.target}</td>
                    <td>{e.ip}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {more && entries && (
          <Button seed="audit-more" onClick={() => load(entries[entries.length - 1].id)}>
            Show older entries
          </Button>
        )}
      </Island>
    </div>
  )
}
