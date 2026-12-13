import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { boardSaver, type SaveStatus } from './boardSaver'

type Call = {
  elements: readonly object[]
  base: string | null
  ok: (version?: string) => Promise<void>
  fail: (status?: number) => Promise<void>
}

/** A save whose requests finish only when the test says so. */
function fakeServer() {
  const calls: Call[] = []
  const save = (elements: readonly object[], base: string | null) =>
    new Promise<{ updated_at: string | null }>((resolve, reject) => {
      calls.push({
        elements,
        base,
        ok: async (version = `v${calls.length}`) => {
          resolve({ updated_at: version })
          await vi.advanceTimersByTimeAsync(0)
        },
        fail: async (status = 0) => {
          reject(Object.assign(new Error('offline'), { status }))
          await vi.advanceTimersByTimeAsync(0)
        },
      })
    })
  // What a GET of the board returns: set by a test whose save landed though its reply was lost.
  const fake = {
    calls,
    save,
    stored: { elements: [] as readonly object[], updated_at: null as string | null },
    load: () => Promise.resolve(fake.stored),
  }
  return fake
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
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
    saver.loaded(scene('a'), null)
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
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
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
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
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
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
    saver.change(scene('old'))
    await vi.advanceTimersByTimeAsync(1000)
    saver.now(scene('old', 'note'))
    expect(server.calls).toHaveLength(1)
    await server.calls[0].ok()
    expect(server.calls.at(-1)?.elements).toEqual(scene('old', 'note'))
  })

  it('carries on when its own failed save landed after all, though the reply was lost', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
    saver.loaded([], 'v0')
    saver.change([{ id: 'a', x: 1 }])
    await vi.advanceTimersByTimeAsync(1000)
    server.stored = { elements: [{ x: 1, id: 'a' }], updated_at: 'v1' } // saved, keys reordered
    await server.calls[0].fail() // ...but the connection dropped before the reply
    expect(status.at(-1)).toBe('failed')

    saver.change([{ id: 'a', x: 1 }, { id: 'b', x: 2 }])
    await vi.advanceTimersByTimeAsync(1000)
    await server.calls[1].fail(409) // built on v0, but the board is at v1
    expect(server.calls.map((c) => c.base)).toEqual(['v0', 'v0', 'v1'])
    await server.calls[2].ok()
    expect(status.at(-1)).toBe('saved') // never a conflict with itself
  })

  it('lets the board wait for the save that leaving it started', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
    saver.change(scene('a'))
    let settled = false
    saver.now().then(() => (settled = true))
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBe(false)
    await server.calls[0].ok()
    expect(settled).toBe(true)
  })

  it('builds each save on the last version, and stops when another tab saved first', async () => {
    const server = fakeServer()
    const saver = boardSaver(server.save, server.load, (s) => status.push(s))
    saver.loaded(scene('a'), 'v-loaded')
    saver.change(scene('a', 'b'))
    await vi.advanceTimersByTimeAsync(1000)
    await server.calls[0].ok('v-mine')
    saver.change(scene('a', 'b', 'c'))
    await vi.advanceTimersByTimeAsync(1000)
    expect(server.calls.map((c) => c.base)).toEqual(['v-loaded', 'v-mine'])

    await server.calls[1].fail(409) // another tab saved in between
    expect(status.at(-1)).toBe('conflict')
    saver.change(scene('a', 'b', 'c', 'd'))
    saver.now()
    await vi.advanceTimersByTimeAsync(5000)
    expect(server.calls).toHaveLength(2) // never sent over the other tab's board
    expect(status.at(-1)).toBe('conflict')
    expect(saver.unsaved()).toBe(true) // so leaving the page still warns

    server.stored = { elements: scene('other'), updated_at: 'v-other' }
    saver.keepMine() // the asker chose this tab's board
    await vi.advanceTimersByTimeAsync(0)
    expect(server.calls.at(-1)?.elements).toEqual(scene('a', 'b', 'c', 'd'))
    expect(server.calls.at(-1)?.base).toBe('v-other')
    await server.calls.at(-1)?.ok()
    expect(status.at(-1)).toBe('saved')
  })
})
