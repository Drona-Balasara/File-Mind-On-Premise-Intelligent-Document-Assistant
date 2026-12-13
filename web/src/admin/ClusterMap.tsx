// The live Cluster Map: the Main Server and its workers as a hand-drawn Excalidraw scene,
// view only, rebuilt from the heartbeats every few seconds. Arrows are tasks in flight.
import { convertToExcalidrawElements, Excalidraw, MainMenu } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import { useEffect, useRef, useState } from 'react'
import { admin, type Stats, type Worker } from '../api'
import { seedOf } from '../ui/seed'
import { ago, LOOK_LABEL, type Look, look } from './status'
import { usePoll } from './usePoll'
import './admin.css'

type Skeleton = Parameters<typeof convertToExcalidrawElements>[0] extends (infer S)[] | null ? S : never
type Api = Parameters<NonNullable<Parameters<typeof Excalidraw>[0]['excalidrawAPI']>>[0]
type Elements = ReturnType<typeof convertToExcalidrawElements>

const POLL_MS = 3000
const PER_ROW = 5
const BOX = { w: 240, h: 120 }
const GAP = 60

// Excalidraw's own pastels, so the map reads like a board someone coloured in.
const FILL: Record<Look, string> = {
  online: '#b2f2bb',
  busy: '#ffec99',
  draining: '#d0bfff',
  disabled: '#e9ecef',
  offline: '#ffc9c9',
}

const loadMap = async () => {
  const [workers, stats] = await Promise.all([admin.workers(), admin.stats()])
  return { workers, stats }
}

function detail(w: Worker): string {
  const state = look(w)
  const [task] = w.running
  if (state === 'offline') return `last seen ${ago(w.last_heartbeat)}`
  if (state === 'disabled') return 'token refused'
  if (task) return `running ${task.type}`
  if (state === 'draining') return 'takes no new work'
  const gpu = w.metrics.gpus?.[0]
  return gpu ? `idle, GPU ${gpu.util_percent}%` : 'idle'
}

function scene(workers: Worker[], stats: Stats): Elements {
  const waiting = stats.queue.reduce((n, q) => n + q.queued, 0)
  const running = stats.queue.reduce((n, q) => n + q.running, 0)
  const skeleton: Skeleton[] = [
    {
      type: 'rectangle',
      id: 'server',
      x: -150,
      y: 0,
      width: 300,
      height: 120,
      backgroundColor: '#a5d8ff',
      fillStyle: 'hachure',
      strokeWidth: 2,
      label: { text: `Main Server\n${waiting} waiting, ${running} running`, fontSize: 22 },
    },
  ]
  workers.forEach((w, i) => {
    const state = look(w)
    const row = Math.floor(i / PER_ROW)
    const inRow = Math.min(workers.length - row * PER_ROW, PER_ROW)
    const left = -(inRow * BOX.w + (inRow - 1) * GAP) / 2
    const id = `worker-${w.id}`
    const x = left + (i % PER_ROW) * (BOX.w + GAP)
    const y = 300 + row * (BOX.h + 120)
    skeleton.push({
      type: 'rectangle',
      id,
      x,
      y,
      width: BOX.w,
      height: BOX.h,
      backgroundColor: FILL[state],
      fillStyle: 'solid',
      strokeStyle: state === 'offline' ? 'dashed' : 'solid',
      roundness: { type: 3 },
      label: { text: `${w.name}\n${LOOK_LABEL[state]}: ${detail(w)}`, fontSize: 18 },
    })
    if (state === 'offline' || state === 'disabled') return // no line to a worker that is gone
    const [task] = w.running
    // Binding by id does not move an arrow: draw it from the server's bottom to the box's top.
    const [dx, dy] = [x + BOX.w / 2, y - 6 - 126]
    skeleton.push({
      type: 'arrow',
      id: `link-${w.id}`,
      x: 0,
      y: 126,
      width: Math.abs(dx),
      height: dy,
      points: [
        [0, 0],
        [dx, dy],
      ],
      start: { id: 'server' },
      end: { id },
      strokeWidth: task ? 2 : 1,
      strokeStyle: task ? 'solid' : 'dotted',
      strokeColor: task ? '#1e1e1e' : '#868e96',
      endArrowhead: task ? 'arrow' : null,
      ...(task ? { label: { text: `${task.type} #${task.id}`, fontSize: 16 } } : {}),
    })
  })
  // Fixed seeds: a box redrawn every poll keeps its strokes, as the page's own borders do.
  return convertToExcalidrawElements(skeleton, { regenerateIds: false }).map((e) => ({
    ...e,
    seed: seedOf(e.id),
  })) as Elements
}

const dark = () => matchMedia('(prefers-color-scheme: dark)').matches

export default function ClusterMap() {
  const { data, error } = usePoll(loadMap, POLL_MS)
  const [api, setApi] = useState<Api | null>(null)
  const shown = useRef('') // the worker ids last fitted to the view

  useEffect(() => {
    if (!api || !data) return
    const elements = scene(data.workers, data.stats)
    api.updateScene({ elements })
    const ids = data.workers.map((w) => w.id).join()
    if (ids !== shown.current) {
      shown.current = ids // zoom to fit only when workers come or go, not on every poll
      api.scrollToContent(elements, { fitToContent: true })
    }
  }, [api, data])

  return (
    <div className="cluster">
      <div className="admin-head">
        <h1 className="board-title">Cluster map</h1>
        <ul className="legend" aria-label="Colours">
          {(Object.keys(LOOK_LABEL) as Look[]).map((l) => (
            <li key={l}>
              <span className={`state state-${l}`}>{LOOK_LABEL[l]}</span>
            </li>
          ))}
        </ul>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {/* The canvas is a picture to screen readers: this list says the same in words. */}
      <ul className="visually-hidden" aria-label="Workers">
        {data?.workers.map((w) => (
          <li key={w.id}>
            {w.name}: {LOOK_LABEL[look(w)]}, {detail(w)}
          </li>
        ))}
      </ul>
      <div className="cluster-canvas" aria-hidden="true">
        <Excalidraw
          excalidrawAPI={setApi}
          viewModeEnabled
          zenModeEnabled
          theme={dark() ? 'dark' : 'light'}
          name="File Mind cluster"
          UIOptions={{ canvasActions: { loadScene: false, saveToActiveFile: false, export: false, clearCanvas: false } }}
        >
          {/* Only saving a picture: the default menu and help link to Excalidraw's own sites. */}
          <MainMenu>
            <MainMenu.DefaultItems.SaveAsImage />
          </MainMenu>
        </Excalidraw>
      </div>
      <p className="muted note">Redrawn from the workers' heartbeats every 3 s. Scroll or pinch to move around.</p>
    </div>
  )
}
