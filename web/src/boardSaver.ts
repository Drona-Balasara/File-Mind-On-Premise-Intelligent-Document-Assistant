// The board's save queue, kept out of React so it can be tested on its own.
// Saves run one at a time and always send the newest scene: an older save that finishes late
// can neither overwrite a newer one nor report "saved" while an edit is still waiting.

export type SaveStatus = 'saved' | 'saving' | 'failed'

export function boardSaver(
  save: (elements: readonly object[]) => Promise<unknown>,
  onStatus: (status: SaveStatus) => void,
  delayMs = 1000,
) {
  let lastSaved = '' // the scene on the server, as JSON
  let pending: string | null = null // the newest unsaved scene, as JSON
  let inFlight = false
  let timer: ReturnType<typeof setTimeout> | undefined

  function flush() {
    clearTimeout(timer)
    const json = pending
    if (inFlight || json === null) return
    pending = null
    inFlight = true
    save(JSON.parse(json))
      .then(
        () => {
          lastSaved = json
        },
        () => {
          pending ??= json // retried with the next edit or flush
          onStatus('failed')
        },
      )
      .finally(() => {
        inFlight = false
        if (pending !== null && pending !== json) flush()
        else if (pending === null) onStatus('saved')
      })
  }

  return {
    /** The scene as loaded from the server. */
    loaded(elements: readonly object[]) {
      lastSaved = JSON.stringify(elements)
    },
    /** A scene changed; saved after a pause, unless it is the same scene (a selection or scroll). */
    change(elements: readonly object[]) {
      const json = JSON.stringify(elements)
      if (json === (pending ?? lastSaved)) return
      pending = json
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
