import type { Worker } from '../api'

/** What a worker is doing, as the admin pages show it. The most urgent state wins. */
export type Look = 'disabled' | 'offline' | 'draining' | 'busy' | 'online'

export const LOOK_LABEL: Record<Look, string> = {
  disabled: 'Disabled',
  offline: 'Offline',
  draining: 'Draining',
  busy: 'Busy',
  online: 'Online',
}

export function look(w: Worker): Look {
  if (w.state === 'disabled') return 'disabled'
  if (!w.online) return 'offline'
  if (w.state === 'draining') return 'draining'
  return w.running.length ? 'busy' : 'online'
}

/** "12 s ago", "3 min ago", "5 h ago", or the date. */
export function ago(iso: string | null, now = Date.now()): string {
  if (!iso) return 'never'
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000))
  if (s < 60) return `${s} s ago`
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(iso).toLocaleDateString()
}

export const gb = (mb: number) => `${(mb / 1024).toFixed(1)} GB`
