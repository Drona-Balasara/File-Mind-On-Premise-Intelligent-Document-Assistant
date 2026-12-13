// Hand-drawn primitives. rough.js draws each border as decorative SVG (aria-hidden); the
// element underneath stays a real button, input or region, so behaviour and a11y are native.
import {
  type ComponentPropsWithoutRef,
  type ElementType,
  type ReactNode,
  useLayoutEffect,
  useRef,
} from 'react'
import rough from 'roughjs'
import { seedOf } from './seed'
import './sketch.css'

type SketchProps<T extends ElementType> = {
  /** Unique, stable name for this element: it fixes the stroke shape. */
  seed: string
  as?: T
  children?: ReactNode
  /** Rounder, looser strokes for big panels; tighter for small controls. */
  roughness?: number
} & Omit<ComponentPropsWithoutRef<T>, 'as' | 'children'>

export function Sketch<T extends ElementType = 'div'>(props: SketchProps<T>) {
  const { seed, as, children, roughness = 1.5, className, ...rest } = props as SketchProps<'div'> & {
    as?: ElementType
  }
  const Tag: ElementType = as ?? 'div'
  const svgRef = useRef<SVGSVGElement>(null)

  useLayoutEffect(() => {
    const svg = svgRef.current
    const host = svg?.parentElement
    if (!svg || !host) return
    let shownAt = 0 // when the border first appeared: it draws in during its first second
    let drawnSize = ''
    const draw = () => {
      const { width, height } = host.getBoundingClientRect()
      // ResizeObserver also reports the first size, before the first paint: redrawing then
      // would replace the drawing-in border with a still one.
      if (`${width}x${height}` === drawnSize) return
      drawnSize = `${width}x${height}`
      svg.replaceChildren()
      if (width < 4 || height < 4) return
      svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
      const shape = rough.svg(svg).rectangle(2, 2, width - 4, height - 4, {
        seed: seedOf(seed),
        roughness,
        bowing: 1.2,
        stroke: 'currentColor',
        strokeWidth: 1.4,
      })
      shownAt ||= performance.now()
      const age = performance.now() - shownAt
      if (age < 1000) {
        // A resize this early (a web font arriving) redraws mid-stroke: carry on from there.
        shape.classList.add('draw-in')
        shape.style.setProperty('--drawn-for', `${-age}ms`)
        // Each stroke counts as length 1, so one dash pattern draws any size of border.
        for (const path of shape.querySelectorAll('path')) path.setAttribute('pathLength', '1')
      }
      svg.appendChild(shape)
    }
    draw()
    const observer = new ResizeObserver(draw)
    observer.observe(host)
    return () => observer.disconnect()
  }, [seed, roughness])

  return (
    <Tag className={`sketch ${className ?? ''}`} {...rest}>
      <svg ref={svgRef} className="sketch-border" aria-hidden="true" focusable="false" />
      {children}
    </Tag>
  )
}

type ButtonProps = {
  seed: string
  variant?: 'default' | 'primary' | 'quiet' | 'danger'
} & ComponentPropsWithoutRef<'button'>

export function Button({ seed, variant = 'default', className = '', type, ...rest }: ButtonProps) {
  return (
    <Sketch
      as="button"
      seed={seed}
      roughness={1.3}
      type={type ?? 'button'}
      className={`btn btn-${variant} ${className}`}
      {...rest}
    />
  )
}

/** A floating panel on the whiteboard. */
export function Island({
  seed,
  className = '',
  ...rest
}: { seed: string } & ComponentPropsWithoutRef<'section'>) {
  return <Sketch as="section" seed={seed} roughness={1.8} className={`island ${className}`} {...rest} />
}

type FieldProps = {
  seed: string
  label: string
  multiline?: boolean
} & ComponentPropsWithoutRef<'input'> &
  ComponentPropsWithoutRef<'textarea'>

/** A labelled text input or textarea inside a sketched box. */
export function Field({ seed, label, id, multiline, className = '', ...rest }: FieldProps) {
  const fieldId = id ?? `field-${seed}`
  return (
    <div className={`field ${className}`}>
      <label htmlFor={fieldId}>{label}</label>
      <Sketch seed={seed} roughness={1.2} className="field-box">
        {multiline ? (
          <textarea id={fieldId} {...rest} />
        ) : (
          <input id={fieldId} {...rest} />
        )}
      </Sketch>
    </div>
  )
}
