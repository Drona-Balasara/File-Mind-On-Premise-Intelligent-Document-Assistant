// The board's save queue, kept out of React so it can be tested on its own.
// Saves run one at a time and always send the newest scene: an older save that finishes late
// can neither overwrite a newer one nor report "saved" while an edit is still waiting.
// Each save names the version it builds on; when another tab or PC saved since, the server
// refuses it (409) and saving stops: the board says to reload, and nothing is overwritten.

export type SaveStatus = 'saved' | 'saving' | 'failed' | 'conflict'

type Save = (elements: readonly object[], base: string | null) => Promise<{ updated_at: string | null }>

export function boardSaver(save: Save, onStatus: (status: SaveStatus) => void, delayMs = 1000) {
  let lastSaved = '' // the scene on the server, as JSON
  let base: string | null = null // the server's version of lastSaved
  let pending: string | null = null // the newest unsaved scene, as JSON
  let inFlight = false
  let conflict = false
  let timer: ReturnType<typeof setTimeout> | undefined

  function flush() {
    clearTimeout(timer)
    const json = pending
    if (inFlight || conflict || json === null) return
    pending = null
    inFlight = true
    save(JSON.parse(json), base)
      .then(
        (saved) => {
          lastSaved = json
          base = saved.updated_at
        },
        (e: { status?: number }) => {
          pending ??= json // retried with the next edit or flush, unless it conflicts
          conflict = e.status === 409
          onStatus(conflict ? 'conflict' : 'failed')
        },
      )
      .finally(() => {
        inFlight = false
        if (pending !== null && pending !== json) flush()
        else if (pending === null) onStatus('saved')
      })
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
    /** Save now: on leaving the board, or for a note added on purpose. */
    now(elements?: readonly object[]) {
      if (elements) pending = JSON.stringify(elements)
      flush()
    },
    /** Something is not on the server yet. */
    unsaved: () => pending !== null || inFlight,
  }
}
