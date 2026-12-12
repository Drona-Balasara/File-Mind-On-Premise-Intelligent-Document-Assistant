import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { boardSaver, type SaveStatus } from './boardSaver'

/** A save whose requests finish only when the test says so. */
function fakeServer() {
  const calls: { elements: readonly object[]; ok: () => Promise<void>; fail: () => Promise<void> }[] = []
  const save = (elements: readonly object[]) =>
    new Promise<void>((resolve, reject) => {
      calls.push({
        elements,
        ok: async () => {
          resolve()
          await vi.advanceTimersByTimeAsync(0)
        },
        fail: async () => {
          reject(new Error('offline'))
          await vi.advanceTimersByTimeAsync(0)
        },
      })
    })
  return { calls, save }
}

const scene = (...ids: string[]) => ids.map((id) => ({ id }))

describe('boardSaver', () => {
  let status: SaveStatus[]
  beforeEach(() => {
    vi.useFakeTimers()
    status = []
  })
  afterEach(() => vi.useRealTimers())

  it('ignores changes that are not edits and saves an edit after a pause', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, (s) => status.push(s))
    saver.loaded(scene('a'))
    saver.change(scene('a')) // a selection or scroll: same scene
    expect(status).toEqual([])

    saver.change(scene('a', 'b'))
    await vi.advanceTimersByTimeAsync(999)
    expect(server.calls).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(1)
    expect(server.calls.map((c) => c.elements)).toEqual([scene('a', 'b')])
    await server.calls[0].ok()
    expect(status.at(-1)).toBe('saved')
    expect(saver.unsaved()).toBe(false)
  })

  it('sends one save at a time, the newest scene last, and says saved only at the end', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, (s) => status.push(s))
    saver.change(scene('1'))
    await vi.advanceTimersByTimeAsync(1000)
    saver.change(scene('1', '2'))
    await vi.advanceTimersByTimeAsync(1000)
    saver.change(scene('1', '2', '3'))
    await vi.advanceTimersByTimeAsync(1000)
    expect(server.calls).toHaveLength(1) // the first save is still running

    await server.calls[0].ok()
    expect(status.at(-1)).toBe('saving')
    expect(server.calls.map((c) => c.elements)).toEqual([scene('1'), scene('1', '2', '3')])
    await server.calls[1].ok()
    expect(status.at(-1)).toBe('saved')
  })

  it('keeps a failed scene and retries it on the next flush', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, (s) => status.push(s))
    saver.change(scene('x'))
    await vi.advanceTimersByTimeAsync(1000)
    await server.calls[0].fail()
    expect(status.at(-1)).toBe('failed')
    expect(saver.unsaved()).toBe(true)

    saver.now() // leaving the board
    expect(server.calls.map((c) => c.elements)).toEqual([scene('x'), scene('x')])
    await server.calls[1].ok()
    expect(status.at(-1)).toBe('saved')
  })

  it('saves a note at once, queued behind a running save', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, (s) => status.push(s))
    saver.change(scene('old'))
    await vi.advanceTimersByTimeAsync(1000)
    saver.now(scene('old', 'note'))
    expect(server.calls).toHaveLength(1)
    await server.calls[0].ok()
    expect(server.calls.at(-1)?.elements).toEqual(scene('old', 'note'))
  })
})
