import { type FormEvent, Fragment, useState } from 'react'
import { admin, type Worker, type WorkerState, type WorkerToken } from '../api'
import { Confirm } from '../ui/Confirm'
import { Button, Field, Island } from '../ui/sketch'
import { ago, gb, LOOK_LABEL, look } from './status'
import { usePoll } from './usePoll'
import './admin.css'

function Facts({ w }: { w: Worker }) {
  const m = w.metrics
  const [task] = w.running
  return (
    <dl className="worker-facts">
      <dt>Can do</dt>
      <dd>
        {w.capabilities.length === 0 ? (
          <span className="muted">not known until it first connects</span>
        ) : (
          <ul className="tags" aria-label="Capabilities">
            {w.capabilities.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        )}
      </dd>
      {task && (
        <>
          <dt>Running</dt>
          <dd>
            {task.type} task {task.id}, started {ago(task.started_at)}
          </dd>
        </>
      )}
      {m.cpu_percent !== undefined && (
        <>
          <dt>CPU</dt>
          <dd>
            {Math.round(m.cpu_percent)}% of {m.cpu_count} cores
          </dd>
        </>
      )}
      {m.ram_total_mb !== undefined && (
        <>
          <dt>Memory</dt>
          <dd>
            {gb(m.ram_available_mb ?? 0)} free of {gb(m.ram_total_mb)}
          </dd>
        </>
      )}
      {m.gpus?.map((g, i) => (
        <Fragment key={`${g.name}-${i}`}>
          <dt>GPU</dt>
          <dd>
            {g.name}: {g.util_percent}% busy, {gb(g.vram_free_mb)} free of {gb(g.vram_total_mb)}
          </dd>
        </Fragment>
      ))}
      {m.models && m.models.length > 0 && (
        <>
          <dt>Models</dt>
          <dd>{m.models.filter((n) => !n.endsWith(':latest')).join(', ')}</dd>
        </>
      )}
      {m.os && (
        <>
          <dt>System</dt>
          <dd>
            {m.os}, worker {m.worker_version}
          </dd>
        </>
      )}
    </dl>
  )
}

type Ask = { kind: 'disable' | 'token'; worker: Worker }

export function Workers() {
  const { data: workers, error, reload } = usePoll(admin.workers, 3000)
  const [name, setName] = useState('')
  const [failure, setFailure] = useState('')
  const [asking, setAsking] = useState<Ask | null>(null)
  const [shown, setShown] = useState<WorkerToken | null>(null) // a new token, shown once

  const act = async (action: () => Promise<unknown>) => {
    setFailure('')
    try {
      await action()
    } catch (e) {
      setFailure((e as Error).message)
    }
    reload()
  }

  const setState = (w: Worker, state: WorkerState) => act(() => admin.setWorkerState(w.id, state))

  const add = (e: FormEvent) => {
    e.preventDefault()
    act(async () => {
      setShown(await admin.addWorker(name.trim()))
      setName('')
    })
  }

  const confirmed = () => {
    if (!asking) return
    const { kind, worker } = asking
    setAsking(null)
    act(async () => (kind === 'disable' ? setState(worker, 'disabled') : setShown(await admin.newToken(worker.id))))
  }

  return (
    <div className="stack">
      <Island seed="workers-island">
        <div className="admin-head">
          <h1>Workers</h1>
          <span className="muted updated">Updates every 3 s</span>
        </div>
        <p className="muted">
          A worker is a PC on the network that reads documents and writes answers. Add one here, then
          start the worker program on that PC with its token.
        </p>
        <form className="row" onSubmit={add}>
          <Field
            seed="worker-name"
            label="New worker's name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            pattern="[A-Za-z0-9._\-]+"
            title="Letters, digits, dot, dash and underscore"
            maxLength={64}
            required
          />
          <Button seed="add-worker" variant="primary" type="submit">
            Add worker
          </Button>
        </form>
        {(failure || error) && (
          <p role="alert" className="error">
            {failure || error}
          </p>
        )}
      </Island>

      {workers?.length === 0 && <p className="muted hand">No workers yet. Add the first one above.</p>}
      <div className="worker-list">
        {workers?.map((w) => {
          const state = look(w)
          return (
            <Island key={w.id} seed={`worker-${w.id}`} className="worker-card" aria-labelledby={`worker-${w.id}`}>
              <div className="admin-head">
                <h2 id={`worker-${w.id}`}>{w.name}</h2>
                <span className={`state state-${state}`}>{LOOK_LABEL[state]}</span>
              </div>
              <p className="muted">Last heartbeat {ago(w.last_heartbeat)}</p>
              <Facts w={w} />
              <div className="row">
                {w.state === 'active' && (
                  <Button seed={`drain-${w.id}`} onClick={() => setState(w, 'draining')}>
                    Drain
                  </Button>
                )}
                {w.state !== 'active' && (
                  <Button seed={`resume-${w.id}`} onClick={() => setState(w, 'active')}>
                    {w.state === 'disabled' ? 'Enable' : 'Resume'}
                  </Button>
                )}
                {w.state !== 'disabled' && (
                  <Button seed={`disable-${w.id}`} variant="quiet" onClick={() => setAsking({ kind: 'disable', worker: w })}>
                    Disable
                  </Button>
                )}
                <Button seed={`token-${w.id}`} variant="quiet" onClick={() => setAsking({ kind: 'token', worker: w })}>
                  New token
                </Button>
              </div>
            </Island>
          )
        })}
      </div>

      <Confirm
        open={asking !== null}
        title={
          asking?.kind === 'disable' ? `Disable ${asking.worker.name}?` : `Give ${asking?.worker.name ?? 'it'} a new token?`
        }
        confirmLabel={asking?.kind === 'disable' ? 'Disable' : 'Make a new token'}
        onConfirm={confirmed}
        onCancel={() => setAsking(null)}
      >
        {asking?.kind === 'disable'
          ? 'Its token stops working at once, and the task it is running goes back in the queue for another worker. Enable it to let it back in.'
          : 'The old token stops working at once. The worker needs the new one to connect again.'}
      </Confirm>

      <Confirm
        open={shown !== null}
        title={`Token for ${shown?.worker.name ?? ''}`}
        confirmLabel="Done"
        tone="primary"
        cancelLabel={null}
        onConfirm={() => setShown(null)}
        onCancel={() => setShown(null)}
      >
        <p>Copy it now. File Mind keeps only a fingerprint of it and cannot show it again.</p>
        <textarea
          className="token-box"
          readOnly
          rows={2}
          value={shown?.token ?? ''}
          aria-label="Worker token"
          onFocus={(e) => e.currentTarget.select()}
        />
        <p className="muted">
          On the worker PC, put it in <code>worker/.env</code> as <code>FILEMIND_WORKER_TOKEN</code>.
        </p>
      </Confirm>
    </div>
  )
}
