import { admin, type Stats } from '../api'
import { Island } from '../ui/sketch'
import { HoursLine, NumbersTable, type Series, StackedBars, Swatch } from './charts'
import { usePoll } from './usePoll'
import './admin.css'

const QUEUE_SERIES: Series[] = [
  { name: 'Running', className: 'series-running', fill: 'solid' },
  { name: 'Waiting', className: 'series-queued', fill: 'hachure' },
  { name: 'Failed', className: 'series-dead', fill: 'cross-hatch' },
]
const WORKER_SERIES: Series[] = [
  { name: 'Done', className: 'series-done', fill: 'hachure' },
  { name: 'Failed', className: 'series-dead', fill: 'cross-hatch' },
]

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

function Legend({ series }: { series: Series[] }) {
  return (
    <ul className="legend" aria-hidden="true">
      {series.map((s) => (
        <li key={s.name}>
          <Swatch className={s.className} fill={s.fill} />
          {s.name}
        </li>
      ))}
    </ul>
  )
}

/** The state of the cluster in one sentence, with the numbers that need attention marked. */
function Headline({ stats }: { stats: Stats }) {
  const waiting = stats.queue.reduce((n, q) => n + q.queued, 0)
  const failed = stats.queue.reduce((n, q) => n + q.dead, 0)
  const down = stats.workers_total - stats.workers_online
  return (
    <p className="headline">
      <mark className={down > 0 ? 'mark-bad' : ''}>
        {stats.workers_online} of {stats.workers_total}
      </mark>{' '}
      {stats.workers_total === 1 ? 'worker is' : 'workers are'} online.{' '}
      <mark className={waiting > 0 ? 'mark-busy' : ''}>{plural(waiting, 'task', 'tasks')}</mark>{' '}
      {waiting === 1 ? 'is' : 'are'} waiting
      {failed > 0 ? (
        <>
          , and <mark className="mark-bad">{failed}</mark> failed for good.
        </>
      ) : (
        '.'
      )}
    </p>
  )
}

export function Dashboard() {
  const { data: stats, error } = usePoll(admin.stats, 5000)
  const hourLabel = (i: number) => (i === 23 ? 'this hour' : `${23 - i} to ${24 - i} h ago`)

  return (
    <div className="stack">
      <Island seed="dashboard-island">
        <div className="admin-head">
          <h1>Dashboard</h1>
          <span className="muted updated">Updates every 5 s</span>
        </div>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {!stats && !error && <p className="muted">Loading…</p>}
        {stats && (
          <>
            <Headline stats={stats} />
            <p className="muted">
              {plural(stats.documents, 'document', 'documents')} in the library,{' '}
              {plural(stats.questions_24h, 'question', 'questions')} asked in the last 24 hours.
            </p>
          </>
        )}
      </Island>

      {stats && (
        <div className="chart-grid">
          <Island seed="chart-hours" className="chart-wide">
            <h2>Tasks finished, last 24 hours</h2>
            <HoursLine
              id="hours"
              hours={stats.throughput}
              label={`Tasks finished per hour over the last 24 hours: ${stats.throughput.reduce((n, h) => n + h.done, 0)} done, ${stats.throughput.reduce((n, h) => n + h.dead, 0)} failed.`}
            />
            <ul className="legend" aria-hidden="true">
              <li>
                <Swatch className="series-done" fill="line" />
                Done
              </li>
              <li>
                <Swatch className="series-dead" fill="dashed" />
                Failed
              </li>
            </ul>
            <NumbersTable
              caption="Tasks finished per hour"
              head={['Hour', 'Done', 'Failed']}
              rows={stats.throughput.map((h, i) => [hourLabel(i), h.done, h.dead]).reverse()}
            />
          </Island>

          <Island seed="chart-queue">
            <h2>The queue now</h2>
            <StackedBars
              id="queue"
              series={QUEUE_SERIES}
              rows={stats.queue.map((q) => ({ label: q.type, values: [q.running, q.queued, q.dead] }))}
              label={`Tasks by type: ${stats.queue.map((q) => `${q.type} ${q.running} running, ${q.queued} waiting, ${q.dead} failed`).join('; ')}.`}
            />
            <Legend series={QUEUE_SERIES} />
            <NumbersTable
              caption="Tasks in the queue by type"
              head={['Type', 'Running', 'Waiting', 'Failed']}
              rows={stats.queue.map((q) => [q.type, q.running, q.queued, q.dead])}
            />
          </Island>

          <Island seed="chart-workers">
            <h2>Work per worker, last 24 hours</h2>
            {stats.per_worker.length === 0 ? (
              <p className="muted">No worker has finished a task in the last 24 hours.</p>
            ) : (
              <>
                <StackedBars
                  id="per-worker"
                  series={WORKER_SERIES}
                  rows={stats.per_worker.map((w) => ({ label: w.name, values: [w.done, w.dead] }))}
                  label={`Tasks finished per worker: ${stats.per_worker.map((w) => `${w.name} ${w.done} done, ${w.dead} failed`).join('; ')}.`}
                />
                <Legend series={WORKER_SERIES} />
                <NumbersTable
                  caption="Tasks finished per worker"
                  head={['Worker', 'Done', 'Failed']}
                  rows={stats.per_worker.map((w) => [w.name, w.done, w.dead])}
                />
              </>
            )}
          </Island>
        </div>
      )}
    </div>
  )
}
