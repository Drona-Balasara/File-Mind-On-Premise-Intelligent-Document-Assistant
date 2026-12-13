import { type CSSProperties, useState } from 'react'
import { admin, type Task, type TaskStatus, type Worker } from '../api'
import { seedOf } from '../ui/seed'
import { Button, Island } from '../ui/sketch'
import { ago } from './status'
import { usePoll } from './usePoll'
import './admin.css'

const COLUMNS: { status: TaskStatus; title: string; empty: string }[] = [
  { status: 'queued', title: 'Waiting', empty: 'Nothing waiting.' },
  { status: 'running', title: 'Running', empty: 'No worker is busy.' },
  { status: 'done', title: 'Done', empty: 'Nothing finished yet.' },
  { status: 'dead', title: 'Failed', empty: 'No failures.' },
]
const SHOWN = 30 // newest notes per column

type BoardData = { tasks: Record<TaskStatus, Task[]>; workers: Worker[] }

const loadBoard = async (): Promise<BoardData> => {
  const [lists, workers] = await Promise.all([
    Promise.all(COLUMNS.map((c) => admin.tasks(c.status, SHOWN))),
    admin.workers(),
  ])
  return {
    tasks: Object.fromEntries(COLUMNS.map((c, i) => [c.status, lists[i]])) as BoardData['tasks'],
    workers,
  }
}

/** A note's tilt, from -1 to 1 degree, fixed by its id like a border's seed. */
const tilt = (id: number) => `${((seedOf(`task-${id}`) % 21) - 10) / 10}deg`

function When({ task }: { task: Task }) {
  if (task.status === 'queued') return <>added {ago(task.created_at)}</>
  if (task.status === 'running') return <>started {ago(task.started_at)}</>
  return <>finished {ago(task.finished_at)}</>
}

export function Tasks() {
  const { data, error, reload } = usePoll(loadBoard, 3000)
  const [failure, setFailure] = useState('')
  const names = new Map(data?.workers.map((w) => [w.id, w.name]))

  const retry = async (task: Task) => {
    setFailure('')
    try {
      await admin.retryTask(task.id)
    } catch (e) {
      setFailure((e as Error).message)
    }
    reload()
  }

  return (
    <div className="stack">
      <Island seed="tasks-island">
        <div className="admin-head">
          <h1>Tasks</h1>
          <span className="muted updated">Updates every 3 s</span>
        </div>
        <p className="muted">
          Every document is read, OCRed and embedded as tasks, and every answer is written as one. A task
          that failed three times, or could never work, waits in Failed until you retry it.
        </p>
        {(failure || error) && (
          <p role="alert" className="error">
            {failure || error}
          </p>
        )}
        {!data && !error && <p className="muted">Loading…</p>}
      </Island>

      {data && (
        <div className="task-board">
          {COLUMNS.map((c) => {
            const tasks = data.tasks[c.status]
            return (
              <section key={c.status} className="task-column" aria-labelledby={`col-${c.status}`}>
                <h2 id={`col-${c.status}`}>
                  {c.title}{' '}
                  <span className="muted">
                    {tasks.length}
                    {tasks.length === SHOWN ? '+' : ''}
                  </span>
                </h2>
                {tasks.length === 0 && <p className="muted">{c.empty}</p>}
                <ol className="task-notes">
                  {tasks.map((t) => (
                    <li key={t.id} className={`task-note task-note-${t.status}`} style={{ '--tilt': tilt(t.id) } as CSSProperties}>
                      <p className="hand">
                        {t.type} <span className="muted">#{t.id}</span>
                      </p>
                      <p>
                        <When task={t} />
                        {t.worker_id && <>, on {names.get(t.worker_id) ?? 'a removed worker'}</>}
                      </p>
                      {t.attempts > 1 && (
                        <p>
                          Attempt {t.attempts} of {t.max_attempts}
                        </p>
                      )}
                      {t.error && <p className="task-error">{t.error}</p>}
                      {t.status === 'dead' && (
                        <Button seed={`retry-${t.id}`} onClick={() => retry(t)} aria-label={`Retry ${t.type} task ${t.id}`}>
                          Retry
                        </Button>
                      )}
                    </li>
                  ))}
                </ol>
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}
