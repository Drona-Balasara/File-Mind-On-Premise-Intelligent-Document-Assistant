import { useCallback, useEffect, useState } from 'react'

/** Load now, then again every ms while the tab is visible. load must be a stable function. */
export function usePoll<T>(load: () => Promise<T>, ms: number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [round, setRound] = useState(0)

  useEffect(() => {
    let live = true
    const run = () => {
      if (document.hidden) return
      load().then(
        (d) => {
          if (!live) return
          setData(d)
          setError('')
        },
        (e: Error) => live && setError(e.message),
      )
    }
    run()
    const timer = setInterval(run, ms)
    document.addEventListener('visibilitychange', run)
    return () => {
      live = false
      clearInterval(timer)
      document.removeEventListener('visibilitychange', run)
    }
  }, [load, ms, round])

  // After an action: load again at once instead of waiting for the next round.
  const reload = useCallback(() => setRound((r) => r + 1), [])
  return { data, error, reload }
}
