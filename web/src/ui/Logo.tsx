import { useLayoutEffect, useRef } from 'react'
import rough from 'roughjs'
import { seedOf } from './seed'

/** File Mind's own mark: a hand-drawn folder with a spark of thought. */
export function Logo() {
  const ref = useRef<SVGSVGElement>(null)
  useLayoutEffect(() => {
    const svg = ref.current
    if (!svg) return
    const rc = rough.svg(svg)
    const o = { seed: seedOf('logo'), roughness: 1, stroke: 'currentColor', strokeWidth: 1.6 }
    const spark = rc.path('M18 15 L18 21 M15 18 L21 18', o)
    spark.style.color = 'var(--primary)' // currentColor strokes follow the theme
    svg.replaceChildren(rc.path('M3 9 L3 26 L33 26 L33 11 L17 11 L14 7 L3 7 Z', o), spark)
  }, [])
  return (
    <span className="logo">
      <svg ref={ref} viewBox="0 0 36 30" width="36" height="30" aria-hidden="true" focusable="false" />
      <span className="logo-name hand">File Mind</span>
    </span>
  )
}
