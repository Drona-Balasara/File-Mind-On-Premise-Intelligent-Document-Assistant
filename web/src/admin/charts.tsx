// Sketchy charts drawn with rough.js, the engine the borders already use. Each mark has a
// fixed seed, so a chart redrawn with the same numbers looks the same: no jitter on polling.
// The SVG is one labelled image; the numbers are also in a table, for screen readers.
import { type ReactNode, useLayoutEffect, useRef } from 'react'
import rough from 'roughjs'
import type { RoughSVG } from 'roughjs/bin/svg'
import { seedOf } from '../ui/seed'

const W = 640
const H = 250
const PAD = { left: 40, right: 16, top: 44, bottom: 36 }
const BOTTOM = H - PAD.bottom

/** A round top for the y axis: 4, 5, 10, 20, 25, 50, 100... */
function niceMax(n: number): number {
  if (n <= 4) return 4
  const p = 10 ** Math.floor(Math.log10(n))
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= n) ?? 10 * p
}

type Draw = (rc: RoughSVG, add: (node: SVGGElement, className: string) => void) => void

function Plot({ label, draw, children }: { label: string; draw: Draw; children: ReactNode }) {
  const marks = useRef<SVGGElement>(null)
  // Every render: the numbers change with each poll, and drawing a few dozen marks is cheap.
  useLayoutEffect(() => {
    const group = marks.current
    const svg = group?.ownerSVGElement
    if (!group || !svg) return
    group.replaceChildren()
    draw(rough.svg(svg), (node, className) => {
      node.setAttribute('class', className)
      group.appendChild(node)
    })
  })
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label={label}>
      <g ref={marks} />
      {children}
    </svg>
  )
}

function YAxis({ max, y }: { max: number; y: (v: number) => number }) {
  return (
    <>
      {[0, max / 2, max].filter(Number.isInteger).map((t) => (
        <text key={t} x={PAD.left - 8} y={y(t) + 5} textAnchor="end">
          {t}
        </text>
      ))}
    </>
  )
}

function axes(rc: RoughSVG, add: (n: SVGGElement, c: string) => void, id: string) {
  const o = { stroke: 'currentColor', strokeWidth: 1.2, roughness: 0.7 }
  add(rc.line(PAD.left, BOTTOM, W - PAD.right, BOTTOM, { ...o, seed: seedOf(`${id}-x`) }), 'axis')
  add(rc.line(PAD.left, BOTTOM, PAD.left, PAD.top - 10, { ...o, seed: seedOf(`${id}-y`) }), 'axis')
}

export type Series = { name: string; className: string; fill: 'hachure' | 'solid' | 'cross-hatch' }

/** Stacked bars, one per category; each series is one hand-drawn fill style. */
export function StackedBars({
  id,
  label,
  series,
  rows,
}: {
  id: string
  label: string
  series: Series[]
  rows: { label: string; values: number[] }[]
}) {
  const max = niceMax(Math.max(0, ...rows.map((r) => r.values.reduce((a, b) => a + b, 0))))
  const y = (v: number) => BOTTOM - (v / max) * (BOTTOM - PAD.top)
  const band = (W - PAD.left - PAD.right) / Math.max(rows.length, 1)
  const width = Math.min(band * 0.55, 70)
  const left = (i: number) => PAD.left + band * i + (band - width) / 2

  const draw: Draw = (rc, add) => {
    axes(rc, add, id)
    rows.forEach((row, i) => {
      let base = 0
      row.values.forEach((v, s) => {
        if (v <= 0) return
        const top = y(base + v)
        add(
          rc.rectangle(left(i), top, width, y(base) - top, {
            seed: seedOf(`${id}-${row.label}-${s}`),
            stroke: 'currentColor',
            fill: 'currentColor',
            fillStyle: series[s].fill,
            hachureGap: 5,
            roughness: 1.1,
            strokeWidth: 1.3,
          }),
          series[s].className,
        )
        base += v
      })
    })
  }

  return (
    <Plot label={label} draw={draw}>
      <YAxis max={max} y={y} />
      {rows.map((r, i) => (
        <text key={r.label} x={left(i) + width / 2} y={H - 12} textAnchor="middle">
          {r.label.length > 14 ? `${r.label.slice(0, 13)}…` : r.label}
        </text>
      ))}
    </Plot>
  )
}

/** Tasks finished per hour: a line for done, a dashed line for failed, and a hand-written
 *  note pointing at the busiest hour. */
export function HoursLine({ id, label, hours }: { id: string; label: string; hours: { done: number; dead: number }[] }) {
  const max = niceMax(Math.max(0, ...hours.map((h) => Math.max(h.done, h.dead))))
  const x = (i: number) => PAD.left + (i * (W - PAD.left - PAD.right)) / Math.max(hours.length - 1, 1)
  const y = (v: number) => BOTTOM - (v / max) * (BOTTOM - PAD.top)
  const peak = hours.reduce((best, h, i) => (h.done > hours[best].done ? i : best), 0)
  const peakDone = hours[peak]?.done ?? 0
  // The note sits on the side with more room, and its arrow curves down to the point.
  const noteX = peak > hours.length / 2 ? x(peak) - 120 : x(peak) + 40
  const noteY = 20

  const draw: Draw = (rc, add) => {
    axes(rc, add, id)
    const line = (key: 'done' | 'dead', className: string, dash?: number[]) =>
      add(
        rc.linearPath(
          hours.map((h, i) => [x(i), y(h[key])]),
          { seed: seedOf(`${id}-${key}`), stroke: 'currentColor', strokeWidth: 2, roughness: 0.9, strokeLineDash: dash },
        ),
        className,
      )
    line('dead', 'series-dead', [7, 6])
    line('done', 'series-done')
    if (peakDone > 0) {
      const [px, py] = [x(peak), y(peakDone)]
      add(rc.circle(px, py, 10, { seed: seedOf(`${id}-peak`), stroke: 'currentColor', fill: 'currentColor', fillStyle: 'solid' }), 'series-done')
      const start: [number, number] = [noteX + 50, noteY + 10]
      const end: [number, number] = [px + (noteX < px ? -7 : 7), py - 9]
      add(
        rc.curve(
          [start, [start[0] + (end[0] - start[0]) * 0.25, start[1] + (end[1] - start[1]) * 0.7], end],
          { seed: seedOf(`${id}-arrow`), stroke: 'currentColor', strokeWidth: 1.4, roughness: 1.2 },
        ),
        'annotation',
      )
    }
  }

  return (
    <Plot label={label} draw={draw}>
      <YAxis max={max} y={y} />
      <text x={x(0)} y={H - 12} textAnchor="start">
        24 h ago
      </text>
      <text x={x(Math.floor(hours.length / 2))} y={H - 12} textAnchor="middle">
        12 h ago
      </text>
      <text x={x(hours.length - 1)} y={H - 12} textAnchor="end">
        now
      </text>
      {peakDone > 0 && (
        <text className="annotation-text" x={noteX} y={noteY}>
          busiest: {peakDone}
        </text>
      )}
    </Plot>
  )
}

/** The numbers behind a chart, folded away under it. */
export function NumbersTable({ caption, head, rows }: { caption: string; head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="chart-numbers">
      <summary className="hand">Show the numbers</summary>
      <table>
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={String(r[0])}>
              {r.map((c, i) => (i === 0 ? <th key={i} scope="row">{c}</th> : <td key={i}>{c}</td>))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

/** A legend swatch drawn like the series it names. */
export function Swatch({ className, fill }: { className: string; fill: Series['fill'] | 'line' | 'dashed' }) {
  return <span className={`swatch swatch-${fill} ${className}`} aria-hidden="true" />
}
