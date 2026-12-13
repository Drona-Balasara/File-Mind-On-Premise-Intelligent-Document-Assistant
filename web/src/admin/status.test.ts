import { describe, expect, it } from 'vitest'
import type { Worker } from '../api'
import { ago, look } from './status'

const worker = (w: Partial<Worker>): Worker => ({
  id: 'w',
  name: 'pc-1',
  capabilities: ['OCR'],
  state: 'active',
  last_heartbeat: null,
  metrics: {},
  created_at: '',
  online: true,
  running: [],
  ...w,
})

describe('look', () => {
  it('shows the most urgent state', () => {
    expect(look(worker({}))).toBe('online')
    expect(look(worker({ running: [{ id: 1, type: 'OCR', started_at: null }] }))).toBe('busy')
    expect(look(worker({ state: 'draining', running: [{ id: 1, type: 'OCR', started_at: null }] }))).toBe('draining')
    expect(look(worker({ state: 'draining', online: false }))).toBe('offline')
    expect(look(worker({ state: 'disabled', online: false }))).toBe('disabled')
  })
})

describe('ago', () => {
  const now = Date.parse('2026-12-13T12:00:00Z')
  it('counts back in the largest whole unit', () => {
    expect(ago(null, now)).toBe('never')
    expect(ago('2026-12-13T11:59:48Z', now)).toBe('12 s ago')
    expect(ago('2026-12-13T11:57:00Z', now)).toBe('3 min ago')
    expect(ago('2026-12-13T07:00:00Z', now)).toBe('5 h ago')
    expect(ago('2026-12-13T12:00:05Z', now)).toBe('0 s ago') // a clock a little ahead
  })
})
