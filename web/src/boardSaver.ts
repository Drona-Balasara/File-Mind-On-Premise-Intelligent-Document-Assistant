// The board's save queue, kept out of React so it can be tested on its own.
// Saves run one at a time and always send the newest scene: an older save that finishes late
// can neither overwrite a newer one nor report "saved" while an edit is still waiting.
// Each save names the version it builds on; when another tab or PC saved since, the server
// refuses it (409) and saving stops: the board says to reload, and nothing is overwritten.

export type SaveStatus = 'saved' | 'saving' | 'failed' | 'conflict'

type Board = { elements: readonly object[]; updated_at: string | null }
type Save = (elements: readonly object[], base: string | null) => Promise<{ updated_at: string | null }>

/** JSON with object keys sorted: Postgres JSONB returns keys in its own order. */
const canonical = (json: string) =>
  JSON.stringify(JSON.parse(json), (_, v) =>
    v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v,
  )

export function boardSaver(
  save: Save,
  load: () => Promise<Board>,
  onStatus: (status: SaveStatus) => void,
  delayMs = 1000,
) {
  let lastSaved = '' // the scene on the server, as JSON
  let base: string | null = null // the server's version of lastSaved
  let pending: string | null = null // the newest unsaved scene, as JSON
  let unconfirmed: string | null = null // a scene whose save failed: it may have landed anyway
  let conflict = false
  let running: Promise<void> | null = null
  let timer: ReturnType<typeof setTimeout> | undefined

  async function drain() {
    while (pending !== null && !conflict) {
      const json = pending
      pending = null
      try {
        base = (await save(JSON.parse(json), base)).updated_at
        lastSaved = json
        unconfirmed = null
      } catch (e) {
        pending ??= json // retried with the next edit or flush
        if ((e as { status?: number }).status !== 409) {
          unconfirmed = json // the server may have saved it before the connection failed
          onStatus('failed')
          return
        }
        // Refused: another tab saved, or this tab's own failed save landed after all.
        if (unconfirmed !== null) {
          const server = await load().catch(() => null)
          if (!server) {
            onStatus('failed')
            return
          }
          if (canonical(JSON.stringify(server.elements)) === canonical(unconfirmed)) {
            lastSaved = unconfirmed
            base = server.updated_at
            unconfirmed = null
            continue // it landed: send the newest scene on top of it
          }
        }
        conflict = true
        onStatus('conflict')
        return
      }
    }
    if (pending === null) onStatus('saved')
  }

  /** Save what is waiting. The promise settles when no save is running. */
  function flush(): Promise<void> {
    clearTimeout(timer)
    running ??= drain().finally(() => {
      running = null
    })
    return running
  }

  return {
    /** The scene as loaded from the server, and its version. */
    loaded(elements: readonly object[], updatedAt: string | null) {
      lastSaved = JSON.stringify(elements)
      base = updatedAt
    },
    /** A scene changed; saved after a pause, unless it is the same scene (a selection or scroll). */
    change(elements: readonly object[]) {
      const json = JSON.stringify(elements)
      if (json === (pending ?? lastSaved)) return
      pending = json
      if (conflict) return // kept, so leaving still warns; never sent over the newer board
      onStatus('saving')
      clearTimeout(timer)
      timer = setTimeout(flush, delayMs)
    },
    /** Save now: on leaving the board, or for a note added on purpose. Settles when saved. */
    now(elements?: readonly object[]) {
      if (elements) pending = JSON.stringify(elements)
      return flush()
    },
    /** After a conflict: save this tab's scene over the newer board, on purpose. */
    async keepMine() {
      const server = await load().catch(() => null)
      if (!server) return // offline: still in conflict, so the choice stays on screen
      base = server.updated_at
      conflict = false
      unconfirmed = null
      onStatus('saving')
      return flush()
    },
    /** Something is not on the server yet. */
    unsaved: () => pending !== null || running !== null,
  }
}
